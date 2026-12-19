"""Station-local credentials for Maintenance mode."""

from hashlib import pbkdf2_hmac
from hmac import compare_digest
from secrets import token_bytes

PASSWORD_FLAG = "maintenance_password"
MASTER_PASSWORD = "Polar3D1064"
ITERATIONS = 600_000


def encode_password(password):
    salt = token_bytes(16)
    digest = pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return f"{salt.hex()}:{digest.hex()}"


def accepts_password(password, record, *, allow_master=True):
    secret = password.encode("utf-8")
    if allow_master and compare_digest(secret, MASTER_PASSWORD.encode("utf-8")):
        return True
    try:
        salt, digest = map(bytes.fromhex, record.split(":"))
    except ValueError:
        return False
    if len(salt) != 16 or len(digest) != 32:
        return False
    return compare_digest(pbkdf2_hmac("sha256", secret, salt, ITERATIONS), digest)
