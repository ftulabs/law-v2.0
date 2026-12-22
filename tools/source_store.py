#!/usr/bin/env python3
"""Move the store of cited laws to another place, and prove nothing was lost.

    python tools/source_store.py status                       # what is stored, how big, is it sound
    python tools/source_store.py copy  //server/veritrade     # copy it there, then verify by hash
    python tools/source_store.py verify //server/veritrade    # verify again later

The store is `source_files/` (published PDFs and pages, named by their own SHA-256) and
`source_texts/` (extracted text). To move it:

  1. `copy` to the new place. It copies what is missing, never deletes, can be repeated.
  2. When it says "verified", set SOURCE_STORE_DIR to the new place in `.env` on every machine
     that shows results or runs analyses, and restart them. One setting serves both.
  3. Only then delete the two folders here, by hand.

`data/cache` is NOT part of the store: it is a working cache of everything a run downloaded, read
at every run, so it stays on the machine that runs analyses (or moves with CACHE_DIR). A machine
that only shows results needs the store alone.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
FOLDERS = ("source_files", "source_texts")


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def files(root: Path) -> list[Path]:
    return sorted(p.relative_to(root) for d in FOLDERS if (root / d).is_dir()
                  for p in (root / d).iterdir() if p.is_file() and p.suffix != ".part")


def unsound(root: Path) -> list[str]:
    """Files whose content is not what their name or format promises."""
    bad = []
    for rel in files(root):
        p = root / rel
        if rel.suffix == ".json":
            try:
                json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                bad.append(f"{rel}: not readable")
        elif not _sha(p).startswith(rel.stem):
            bad.append(f"{rel}: content does not match its name")
    return bad


def copy(src: Path, dst: Path) -> int:
    """Copy what `dst` lacks or holds in another size. Returns how many files were copied."""
    n = 0
    for rel in files(src):
        a, b = src / rel, dst / rel
        if b.is_file() and b.stat().st_size == a.stat().st_size and _sha(a) == _sha(b):
            continue
        b.parent.mkdir(parents=True, exist_ok=True)
        tmp = b.with_name(b.name + ".part")
        shutil.copyfile(a, tmp)
        os.replace(tmp, b)
        n += 1
    return n


def compare(src: Path, dst: Path) -> list[str]:
    out = []
    for rel in files(src):
        if not (dst / rel).is_file():
            out.append(f"{rel}: missing")
        elif _sha(src / rel) != _sha(dst / rel):
            out.append(f"{rel}: different content")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    for c in ("copy", "verify"):
        sub.add_parser(c).add_argument("target")
    a = ap.parse_args()
    from backend.config import settings
    here = settings.source_store_path
    if a.cmd == "status":
        for d in FOLDERS:
            fs = [here / f for f in files(here) if f.parts[0] == d]
            print(f"{here / d}: {len(fs)} files, {sum(f.stat().st_size for f in fs) / 1024 ** 2:.0f} MB")
        bad = unsound(here)
    else:
        target = Path(a.target)
        if target.resolve() == here.resolve():
            sys.exit("that is where the store already is")
        if a.cmd == "copy":
            print(f"copied {copy(here, target)} of {len(files(here))} files to {target}")
        bad = compare(here, target) + unsound(target)
    for b in bad:
        print("  BAD", b)
    print(f"{len(bad)} problem(s)" if bad else "verified: every file matches its hash")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
