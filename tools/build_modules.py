#!/usr/bin/env python3
"""Pack every module in modules/ and keep modules/index.json in step.

    python tools/build_modules.py            # pack into dist-modules/ and check index.json
    python tools/build_modules.py --update   # pack and rewrite index.json (sha256, size, url)

The archives are deterministic (see pack_module.py), so the SHA-256 written
into index.json on a developer machine is the same one the release workflow
gets when it packs the same files. ``--verify`` (the default) fails when they
differ, so a release never publishes a module the catalogue would reject.
The download URL points to the release of the current program version.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from is2_re import __version__  # noqa: E402
from pack_module import pack  # noqa: E402

INDEX = ROOT / "modules" / "index.json"
SKIP = {"example"}                       # the example is for authors, not for the catalogue
REPOSITORY = "mcwkrsk/PzKpfw"


def module_folders():
    return sorted(p for p in (ROOT / "modules").iterdir()
                  if p.is_dir() and p.name not in SKIP and (p / "module.json").is_file())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=ROOT / "dist-modules")
    parser.add_argument("--update", action="store_true", help="rewrite modules/index.json")
    parser.add_argument("--repository", default=REPOSITORY)
    parser.add_argument("--tag", default=f"v{__version__}")
    args = parser.parse_args(argv)
    entries = []
    for folder in module_folders():
        archive, entry = pack(folder, args.output)
        entry["url"] = f"https://github.com/{args.repository}/releases/download/{args.tag}/{archive.name}"
        entries.append(entry)
        print(f"{archive.name}  {entry['sha256']}")
    if args.update:
        INDEX.write_text(json.dumps({"format_version": 1, "modules": entries}, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
        print(f"updated {INDEX.relative_to(ROOT)}")
        return 0
    index = json.loads(INDEX.read_text(encoding="utf-8"))
    listed = {item["id"]: item for item in index.get("modules", [])}
    problems = []
    for entry in entries:
        item = listed.get(entry["id"])
        if item is None:
            problems.append(f"{entry['id']}: not in modules/index.json")
        elif item.get("sha256") != entry["sha256"] or item.get("version") != entry["version"]:
            problems.append(f"{entry['id']}: index.json is out of date (run tools/build_modules.py --update)")
    for problem in problems:
        print("ERROR:", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
