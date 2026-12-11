#!/usr/bin/env python3
"""Fast guard for the replay-backed single live Terminal configuration.

By default this checks the current retained raw replay evidence. Use ``--replay`` to
check a newly downloaded replay before promoting it.
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "configs"
CANONICAL = CONFIG_DIR / "special.json"
DEFAULT_REPLAY_DIR = Path("/Users/your-user/Downloads/replays/raw_jpaulson")
FIXTURE_NAMES = {"starter.json"}
FIXTURE_PREFIXES = ("pc_", "adversarial_crash_")
SOURCE_SUFFIXES = {".py", ".sh", ".sbatch", ".json"}
ACTIVE_ROOTS = (
    "engine", "pipelines", "tools", "aegis_tools", "aegis_tests",
)
ROOT_SOURCE_FILES = ("remote_smoke.sh", "remote_timing.sh")
SKIP_PARTS = {"results", "archive", "data", "aegis_docs", "__pycache__"}


def read_header(path: Path) -> dict[str, Any]:
    """Read the first JSON value, which is the engine configuration header."""
    try:
        text = path.read_text(encoding="utf-8")
        value, _ = json.JSONDecoder().raw_decode(text.lstrip())
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot parse replay header: {exc}") from exc
    if not isinstance(value, dict) or "unitInformation" not in value:
        raise ValueError("first JSON value is not an engine configuration header")
    return value


def gameplay_fields(config: dict[str, Any]) -> dict[str, Any]:
    """Drop non-gameplay diagnostics and the permitted local replay-save override."""
    value = copy.deepcopy(config)
    value.pop("debug", None)
    timing = value.get("timingAndReplay")
    if isinstance(timing, dict):
        timing.pop("replaySave", None)
        timing.pop("playReplaySave", None)
    return value


def first_difference(left: Any, right: Any, path: str = "config") -> str | None:
    if isinstance(left, dict) and isinstance(right, dict):
        for key in sorted(set(left) | set(right)):
            if key not in left:
                return f"{path}.{key}: missing from canonical"
            if key not in right:
                return f"{path}.{key}: missing from replay header"
            diff = first_difference(left[key], right[key], f"{path}.{key}")
            if diff:
                return diff
        return None
    if isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            return f"{path}: canonical length {len(left)} != replay length {len(right)}"
        for index, (a, b) in enumerate(zip(left, right)):
            diff = first_difference(a, b, f"{path}[{index}]")
            if diff:
                return diff
        return None
    if left != right:
        return f"{path}: canonical {left!r} != replay {right!r}"
    return None


def active_files() -> Iterable[Path]:
    for root_name in ACTIVE_ROOTS:
        root = ROOT / root_name
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if path.suffix not in SOURCE_SUFFIXES or not path.is_file():
                continue
            if any(part in SKIP_PARTS for part in path.relative_to(ROOT).parts):
                continue
            yield path
    for name in ROOT_SOURCE_FILES:
        path = ROOT / name
        if path.is_file():
            yield path


def run(replays: list[Path]) -> list[str]:
    errors: list[str] = []
    if not CANONICAL.is_file():
        return [f"missing canonical config: {CANONICAL}"]
    try:
        canonical = json.loads(CANONICAL.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"cannot parse canonical config: {exc}"]

    obsolete = CONFIG_DIR / ("competition" + ".json")
    duplicate_root = ROOT / ("game" + "-configs.json")
    duplicate_starter = ROOT / "C1GamesStarterKit" / ("game" + "-configs.json")
    for path in (obsolete, duplicate_root, duplicate_starter):
        if path.exists():
            errors.append(f"obsolete live config still exists: {path.relative_to(ROOT)}")

    allowed = {"special.json", "README.md", *FIXTURE_NAMES}
    for path in CONFIG_DIR.iterdir():
        if path.name in allowed or path.name.startswith(FIXTURE_PREFIXES):
            continue
        errors.append(f"unexpected config file (not canonical or approved fixture): {path.name}")

    removed_text = "configs/" + obsolete.name
    duplicate_text = "C1GamesStarterKit/" + duplicate_starter.name
    legacy_doc_texts = (
        "aegis_docs/" + ("competition" + "-config.json"),
        "aegis_docs/" + ("live" + "-config.json"),
    )
    for path in active_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        if removed_text in text:
            errors.append(f"active reference to deleted config: {path.relative_to(ROOT)}")
        if duplicate_text in text:
            errors.append(f"active reference to deleted StarterKit copy: {path.relative_to(ROOT)}")
        for legacy_text in legacy_doc_texts:
            if legacy_text in text:
                errors.append(f"active reference to legacy config copy: {path.relative_to(ROOT)}")

    if not replays:
        errors.append("no replay evidence supplied")
        return errors
    try:
        headers = [(path, gameplay_fields(read_header(path))) for path in replays]
    except ValueError as exc:
        errors.append(str(exc))
        return errors

    reference_path, reference = headers[0]
    for path, header in headers[1:]:
        diff = first_difference(reference, header)
        if diff:
            errors.append(
                f"inconsistent replay headers: {path.name} vs {reference_path.name}: {diff}"
            )
    diff = first_difference(gameplay_fields(canonical), reference)
    if diff:
        errors.append(f"canonical gameplay drift from {reference_path.name}: {diff}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--replay", action="append", type=Path,
                        help="replay to compare (repeatable); overrides --replay-dir")
    parser.add_argument("--replay-dir", type=Path, default=DEFAULT_REPLAY_DIR,
                        help=f"directory of current raw replay evidence (default: {DEFAULT_REPLAY_DIR})")
    args = parser.parse_args()
    replays = args.replay or sorted(args.replay_dir.glob("*.replay"))
    errors = run(replays)
    if errors:
        print("LIVE CONFIG GUARD FAILED", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print(f"LIVE CONFIG GUARD PASSED: {CANONICAL.relative_to(ROOT)} matches {len(replays)} replay header(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
