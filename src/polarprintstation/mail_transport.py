"""Single-recipient messages and Microsoft Graph app-only delivery."""

from base64 import b64encode
from dataclasses import dataclass
from datetime import datetime
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from hashlib import sha256
from html import escape
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile
from urllib.parse import quote
from uuid import UUID
from zoneinfo import ZoneInfo

import requests

DEFAULT_SENDER = "eshop@uark.edu"
DEFAULT_NAME = "UA Physics Electronics Shop"
DEFAULT_MESSAGE = "Your 3D print has finished and is ready for pickup."
DEFAULT_PICKUP = "Pick up your print at the University of Arkansas Physics Electronics Shop."
LOCAL_PART = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*")
DOMAIN_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


def validate_address(value):
    value = value.strip()
    local, separator, domain = value.rpartition("@")
    try:
        domain = domain.encode("idna").decode("ascii").lower()
    except UnicodeError:
        domain = ""
    labels = domain.split(".")
    if (not separator or not LOCAL_PART.fullmatch(local) or len(local) > 64 or len(labels) < 2
            or not all(DOMAIN_LABEL.fullmatch(label) for label in labels)
            or len(local) + len(domain) + 1 > 254):
        raise ValueError("Enter one valid email address, such as name@example.com.")
    return f"{local}@{domain}"


@dataclass(frozen=True)
class MailSettings:
    enabled: bool = False
    sender: str = DEFAULT_SENDER
    display_name: str = DEFAULT_NAME
    tenant: str = ""
    client: str = ""
    retention_days: int = 30
    message: str = DEFAULT_MESSAGE
    pickup: str = DEFAULT_PICKUP

    def verify_auth(self):
        try:
            UUID(self.tenant)
            UUID(self.client)
        except ValueError:
            raise ValueError("Enter the Directory (tenant) ID and Application (client) ID from UARK IT.") from None


class SecretFile:
    """Store the app credential outside station data, release and backup trees."""

    def __init__(self, profile, name="graph"):
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        key = sha256(os.fsencode(Path(profile).resolve())).hexdigest()[:24]
        self.path = root / "polarprintstation" / f"{name}-{key}.secret"

    def read(self):
        try:
            fd = os.open(self.path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        except FileNotFoundError:
            return ""
        with os.fdopen(fd, encoding="utf-8") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode)
                    or os.name == "posix" and (info.st_uid != os.getuid() or info.st_mode & 0o077)):
                raise OSError("The email credential file must belong to the station user and have mode 0600.")
            return stream.read(1024).strip()

    def save(self, secret):
        if not secret:
            self.path.unlink(missing_ok=True)
            return
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = None
        try:
            with NamedTemporaryFile(dir=self.path.parent, delete=False, mode="w", encoding="utf-8") as stream:
                path = Path(stream.name)
                stream.write(secret)
                stream.flush()
                os.fsync(stream.fileno())
            path.replace(self.path)
        finally:
            if path:
                path.unlink(missing_ok=True)


def central_time(epoch):
    value = datetime.fromtimestamp(epoch, ZoneInfo("America/Chicago"))
    return f"{value:%B} {value.day}, {value.year}, at {value:%I:%M %p %Z}".replace("at 0", "at ")


def make_message(item, settings):
    message = EmailMessage(policy=SMTP)
    message["From"] = Address(settings.display_name, addr_spec=settings.sender)
    message["To"] = Address(addr_spec=item.recipient)
    message["Message-ID"] = f"<{item.id}@{settings.sender.split('@', 1)[1]}>"
    rows = []
    if item.test:
        message["Subject"] = "PolarPrintStation email test"
        intro = "The Electronics Shop print station sent this test message."
    else:
        message["Subject"] = "Your 3D print is ready for pickup!"
        intro = settings.message
        rows = [("Print", item.filename), ("Printer", item.printer), ("Completed", central_time(item.completed))]
    signature = f"University of Arkansas\nPhysics Electronics Shop\n{settings.sender}"
    details = "\n".join(f"{name}: {value}" for name, value in rows)
    body = ["Hello,", intro, details, settings.pickup, "Thank you for using our 3D printing station!", signature]
    message.set_content("\n\n".join(part for part in body if part))

    def paragraph(value):
        return escape(value).replace("\n", "<br>\n")

    table = "".join(f"<tr><th align='left'>{name}</th><td>{escape(value)}</td></tr>" for name, value in rows)
    message.add_alternative(
        f"<html><body><p>Hello,</p><p>{paragraph(intro)}</p>"
        + (f"<table cellpadding='5'>{table}</table>" if rows else "")
        + f"<p>{paragraph(settings.pickup)}</p><p>Thank you for using our 3D printing station!</p>"
        f"<p>{paragraph(signature)}</p></body></html>",
        subtype="html",
    )
    return message


class DeliveryError(Exception):
    def __init__(self, message, state="Failed", delay=0):
        super().__init__(message)
        self.state, self.delay = state, delay


class GraphTransport:
    """Submit MIME over HTTPS. A 202 confirms acceptance for processing."""

    def send(self, item, settings, secret, *, canceled=lambda: False):
        if not secret:
            raise DeliveryError("Configure a Microsoft Graph application credential.")
        try:
            settings.verify_auth()
        except ValueError as error:
            raise DeliveryError(str(error)) from None
        message = make_message(item, settings)
        with requests.Session() as session:
            token = self._token(session, settings, secret)
            if canceled():
                raise DeliveryError("Notification canceled before submission.", "Dismissed")
            endpoint = f"https://graph.microsoft.com/v1.0/users/{quote(settings.sender, safe='')}/sendMail"
            try:
                reply = session.post(endpoint, data=b64encode(message.as_bytes()),
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "text/plain"},
                                     timeout=(5, 10), allow_redirects=False)
            except requests.ConnectTimeout:
                raise DeliveryError("Could not connect to Microsoft Graph.", "Pending") from None
            except requests.RequestException:
                raise DeliveryError("The Graph submission result is unknown. Check Sent Items.", "Uncertain") from None
            code = reply.status_code
            if code == 202:
                return
            if code == 429:
                raise self._retry_after(reply)
            if code in (401, 403):
                raise DeliveryError("Graph refused the sending authorization. Check the app and mailbox scope.")
            if code >= 500 or code == 408:
                raise DeliveryError("Graph could not confirm submission. Check Sent Items.", "Uncertain")
            raise DeliveryError(f"Microsoft Graph rejected the message (HTTP {code}).")

    @staticmethod
    def _retry_after(reply):
        try:
            delay = max(0, int(reply.headers.get("Retry-After", "0")))
        except ValueError:
            delay = 0
        return DeliveryError("Microsoft throttled the request.", "Pending", delay)

    def _token(self, session, settings, secret):
        try:
            reply = session.post(
                f"https://login.microsoftonline.com/{UUID(settings.tenant)}/oauth2/v2.0/token",
                data={"client_id": settings.client, "client_secret": secret,
                      "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"},
                timeout=(5, 10), allow_redirects=False,
            )
        except requests.RequestException:
            raise DeliveryError("Could not reach Microsoft sign-in. The station will retry.", "Pending") from None
        if reply.status_code == 429:
            raise self._retry_after(reply)
        if reply.status_code >= 500 or reply.status_code == 408:
            raise DeliveryError("Microsoft sign-in is temporarily unavailable.", "Pending")
        if reply.status_code != 200:
            raise DeliveryError(f"Microsoft sign-in rejected the application (HTTP {reply.status_code}).")
        try:
            token = reply.json()["access_token"]
            if isinstance(token, str) and token:
                return token
            raise ValueError
        except (KeyError, ValueError, TypeError):
            raise DeliveryError("Microsoft sign-in did not return an access token.") from None


def main():
    """Provision a separate password for the email console from the station account."""
    from argparse import ArgumentParser
    from getpass import getpass
    from .maintenance_password import MASTER_PASSWORD, encode_password

    parser = ArgumentParser(description=main.__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    profile = args.data_dir / "live"
    if not (profile / "station.sqlite3").is_file():
        parser.error("Use the existing station data directory that contains live/station.sqlite3.")
    password = getpass("Email administration password: ")
    if len(password) < 12 or not password.strip() or password == MASTER_PASSWORD:
        parser.error("Use a private password of at least 12 characters.")
    if password != getpass("Confirm email administration password: "):
        parser.error("Passwords did not match.")
    SecretFile(profile, "email-admin").save(encode_password(password))
    print("Email administration password saved.")


if __name__ == "__main__":
    main()
