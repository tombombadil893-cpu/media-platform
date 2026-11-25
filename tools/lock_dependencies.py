"""Record the tested Python 3.14 Linux environment; run after an intentional dependency update."""

import importlib.metadata as metadata
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

root = Path(__file__).resolve().parents[1]
project = tomllib.loads((root / "pyproject.toml").read_text())["project"]
resolved = {}
visited = set()


def resolve(spec):
    requirement = Requirement(spec)
    key = canonicalize_name(requirement.name)
    extras = tuple(sorted(requirement.extras))
    if (key, extras) in visited:
        return
    visited.add((key, extras))
    package = metadata.distribution(key)
    resolved[key] = package.version
    for dependency in package.requires or []:
        child = Requirement(dependency)
        if child.marker is None or any(
            child.marker.evaluate({"extra": extra}) for extra in ("", *extras)
        ):
            resolve(dependency)


for dependency in project["dependencies"]:
    resolve(dependency)
header = "# Tested on Ubuntu 26.04 / Python 3.14; regenerate intentionally with tools/lock_dependencies.py.\n"
(root / "requirements.lock").write_text(
    header + "\n".join(f"{k}=={v}" for k, v in sorted(resolved.items())) + "\n"
)
for dependency in project["optional-dependencies"]["dev"]:
    resolve(dependency)
(root / "requirements-dev.lock").write_text(
    header + "\n".join(f"{k}=={v}" for k, v in sorted(resolved.items())) + "\n"
)
print("Recorded runtime and development dependency locks.")
