"""Read-only field diagnostics for one explicitly specified printer."""

import argparse
from http.client import HTTPConnection
from ipaddress import IPv4Network
import json
from pathlib import Path
from queue import Empty, Queue
from time import monotonic

from .protocol import NATIVE_PROFILES, QUERIES, Telemetry
from .storage import printer_address
from .transport import NativeTransport


def capture_configs(address, destination):
    destination.mkdir(parents=True, exist_ok=True)
    for name in NATIVE_PROFILES.values():
        connection = HTTPConnection(address, timeout=4)
        try:
            connection.request("GET", "/files/config/" + name)
            response = connection.getresponse()
            if response.status != 200:
                print(f"{name} HTTP {response.status}")
                continue
            content = response.read(131073)
            if not content or len(content) > 131072:
                print(f"{name} empty or exceeds capture limit")
                continue
            path = destination / name
            with path.open("xb") as output:
                output.write(content)
            print(f"{name} saved")
        finally:
            connection.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("address")
    parser.add_argument("--printer-network", default="192.168.10.0/24")
    parser.add_argument("--seconds", type=int, default=12)
    parser.add_argument("--configs", type=Path, help="Save source-confirmed onboard configs in a fresh local directory")
    args = parser.parse_args(argv)
    try:
        address = printer_address(args.address, IPv4Network(args.printer_network))
        if not 1 <= args.seconds <= 120:
            raise ValueError("Capture duration must be 1–120 seconds")
    except ValueError as error:
        parser.error(str(error))
    inbox = Queue()
    transport = NativeTransport(address)
    try:
        transport.connect(lambda event, payload: inbox.put((event, payload)))
        deadline = monotonic() + args.seconds
        while monotonic() < deadline:
            try:
                event, payload = inbox.get(timeout=max(0.01, deadline - monotonic()))
            except Empty:
                break
            if event == "connected":
                for query in QUERIES:
                    transport.send(query)
            elif event == "statusUpdate":
                parsed = Telemetry.parse(payload)
                payload = parsed.raw if parsed else "<malformed telemetry>"
            elif event == "disconnected":
                print(json.dumps({"event": event}))
                break
            print(json.dumps({"event": event, "data": payload}, ensure_ascii=False), flush=True)
    finally:
        transport.close()
    if args.configs:
        capture_configs(address, args.configs)


if __name__ == "__main__":
    main()
