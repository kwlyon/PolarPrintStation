"""Read-only field diagnostics for one explicitly specified printer."""

import argparse
from ipaddress import IPv4Network
import json
from pathlib import Path
from queue import Empty, Queue
from time import monotonic

from .firmware import adapter_for
from .protocol import NATIVE_PROFILES, QUERIES, parse_identity
from .storage import printer_address
from .transport import NativeTransport, retrieve_onboard_profiles


def capture_configs(transport, destination):
    destination.mkdir(parents=True, exist_ok=True)
    profiles, errors = retrieve_onboard_profiles(transport)
    for name, config in profiles.items():
        path = destination / NATIVE_PROFILES[name]
        with path.open("x", encoding="utf-8", newline="") as output:
            output.write(config)
        print(f"{path.name} saved")
    for name, error in errors.items():
        print(f"{NATIVE_PROFILES[name]}: {error}")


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
    adapter = adapter_for("")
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
            elif event == "getVersion":
                identity = parse_identity(payload)
                if identity:
                    adapter = adapter_for(identity[1])
                    if adapter.camera_toggle:
                        transport.send("checkCamera")
            elif event == "statusUpdate":
                parsed = adapter.status(payload)
                payload = parsed.raw if parsed else "<malformed telemetry>"
            elif event == "disconnected":
                print(json.dumps({"event": event}))
                break
            print(json.dumps({"event": event, "data": payload}, ensure_ascii=False), flush=True)
    finally:
        transport.close()
    if args.configs:
        capture_configs(transport, args.configs)


if __name__ == "__main__":
    main()
