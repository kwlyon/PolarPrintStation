"""Derive a build-plate support preset from a controller's own stock config."""

import argparse
from hashlib import sha256
from pathlib import Path
import re

from .protocol import NATIVE_PROFILES, SUPPORT_PROFILES


def support_config(stock):
    if "\x00" in stock or not re.search(r"(?m)^supportEverywhere[ \t]*=[ \t]*0[ \t]*\r?$", stock):
        raise ValueError("Expected the stock build-plate-only support setting")
    if len(re.findall(r"(?mi)^\s*support(?:Angle|Everywhere)\s*=", stock)) != 2:
        raise ValueError("Expected one support angle and one support placement setting")
    result, count = re.subn(r"(?m)^(supportAngle[ \t]*=[ \t]*)-1([ \t]*\r?)$", r"\g<1>60\2", stock)
    if count != 1:
        raise ValueError("Expected a single disabled stock support angle")
    return result


def config_digest(text):
    return sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock", type=Path, help="Directory containing the four stock files captured from this printer")
    parser.add_argument("output", type=Path, help="New local output directory")
    args = parser.parse_args()
    try:
        variants = {}
        for name, resource in NATIVE_PROFILES.items():
            with (args.stock / resource).open(encoding="utf-8-sig", newline="") as stream:
                variants[SUPPORT_PROFILES[name + " + supports"]] = support_config(stream.read())
        args.output.mkdir()
        for resource, text in variants.items():
            with (args.output / resource).open("x", encoding="utf-8", newline="") as stream:
                stream.write(text)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
