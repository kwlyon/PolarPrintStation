"""Validate the installed dependency graph of the Pi release."""

from importlib import metadata
from platform import python_version
import sys

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name


def dependency_errors(project):
    pending = [(project, Requirement(project))]
    visited = set()
    errors = []
    while pending:
        parent, requirement = pending.pop()
        name = canonicalize_name(requirement.name)
        try:
            distribution = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            errors.append(f"{parent} requires {requirement}, which is missing")
            continue
        if requirement.url:
            errors.append(f"{parent} requires a direct reference {requirement}. Its source cannot be checked here")
        elif not requirement.specifier.contains(distribution.version, prereleases=True):
            errors.append(f"{parent} requires {requirement}, but {name}=={distribution.version} is installed")

        for extra in sorted({"", *map(canonicalize_name, requirement.extras)}):
            key = name, extra
            if key in visited:
                continue
            visited.add(key)
            if not extra and (python_requires := distribution.metadata.get("Requires-Python")):
                if not SpecifierSet(python_requires).contains(python_version(), prereleases=True):
                    errors.append(f"{name} requires Python {python_requires}, but Python {python_version()} is running")
            for entry in distribution.requires or ():
                child = Requirement(entry)
                if child.marker is None or child.marker.evaluate({"extra": extra}):
                    pending.append((name, child))
    return sorted(set(errors))


def main():
    errors = dependency_errors("PolarPrintStation")
    for error in errors:
        print(error, file=sys.stderr)
    if errors:
        return 1
    print("PolarPrintStation dependency tree is consistent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
