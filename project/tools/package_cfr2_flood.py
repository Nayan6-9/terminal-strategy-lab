#!/usr/bin/env python3
"""Build the clean, directly uploadable cfr2_flood folder and archive."""

from __future__ import annotations

import hashlib
import shutil
import tarfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "strat_zoo" / "cfr2_flood"
PACKAGE_ROOT = ROOT / "submission" / "latest_best_v92b_upload"
DESTINATION = PACKAGE_ROOT / "cfr2_flood"
ARCHIVE = ROOT / "submission" / "cfr2_flood_v92b_latest_best.tar.gz"


def ignored(_directory: str, names: list[str]) -> set[str]:
    ignored_names = set()
    for name in names:
        if (name in {"tests", "__pycache__"}
                or name.startswith("errorFile")
                or name.endswith((".pyc", ".orig"))):
            ignored_names.add(name)
    return ignored_names


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> None:
    if DESTINATION.exists():
        shutil.rmtree(DESTINATION)
    PACKAGE_ROOT.mkdir(parents=True, exist_ok=True)
    shutil.copytree(SOURCE, DESTINATION, ignore=ignored)

    ARCHIVE.unlink(missing_ok=True)
    with tarfile.open(ARCHIVE, "w:gz") as bundle:
        bundle.add(DESTINATION, arcname="cfr2_flood")

    print(f"upload folder: {DESTINATION}")
    print(f"archive:       {ARCHIVE}")
    print(f"sha256:        {sha256(ARCHIVE)}")


if __name__ == "__main__":
    main()
