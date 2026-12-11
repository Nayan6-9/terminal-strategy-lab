"""Create a deduplicated symlink corpus from replay/result directories."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("sources", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    seen = set()
    linked = []
    for source_dir in args.sources:
        for source in sorted(source_dir.rglob("*.replay")):
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            if digest in seen:
                continue
            seen.add(digest)
            target = args.out / f"{len(linked):04d}-{source.name}"
            if not target.exists():
                target.symlink_to(source.resolve())
            linked.append({"path": str(source.resolve()), "sha256": digest})

    manifest = {
        "sources": [str(path.resolve()) for path in args.sources],
        "replays": len(linked),
        "files": linked,
    }
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"linked {len(linked)} unique replays into {args.out}")


if __name__ == "__main__":
    main()
