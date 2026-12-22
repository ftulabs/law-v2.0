#!/usr/bin/env python3
"""Add finished runs to the demo database, with the originals their rows cite.

    python tools/load_demo.py outputs/rt_1222 --economies AU CN ID IN MY
    python tools/load_demo.py --store-only        # only keep the originals of rows already there

Runs already in the demo stay; the interfaces show the newest finished run of each economy. The
database is copied to outputs/demo/backup_<time>.db first.

Refused: a folder under `not_a_result`, and any run whose files were moved into
`<folder>/not_a_result/`, though <folder>/runs.db still lists it as finished.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "outputs" / "demo" / "veritrade_demo.db"
os.environ["DATABASE_URL"] = f"sqlite:///{DEMO.as_posix()}"
sys.path.insert(0, str(ROOT))

from backend import run_reach                                     # noqa: E402
from backend.schemas import RunMeta                               # noqa: E402


def load(folder: Path, economies: list[str]) -> list[str]:
    """Copy the newest finished run of each economy out of `folder`/runs.db. Its run ids."""
    run_reach.refuse_set_aside(folder)
    invalid = run_reach.set_aside_runs(folder)
    src = sqlite3.connect(f"file:{(folder / 'runs.db').as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(DEMO, timeout=30)
    owner = dst.execute("SELECT user_id FROM runs WHERE user_id IS NOT NULL LIMIT 1").fetchone()
    done = []
    with dst:                                       # one transaction: all of it or none
        for ec in economies:
            # The newest that read enough law to be shown as a result (backend/run_reach.py).
            run = next(((rid,) for rid, meta in src.execute(
                "SELECT run_id, meta_json FROM runs WHERE economy=? AND finished_at IS NOT NULL "
                "ORDER BY started_at DESC", (ec,)).fetchall()
                if rid not in invalid and run_reach.can_say_absent(run_reach.of(RunMeta.model_validate_json(meta)))), None)
            if not run:
                sys.exit(f"no finished and complete {ec} run in {folder}")
            if dst.execute("SELECT 1 FROM runs WHERE run_id=?", run).fetchone():
                print(f"{ec} {run[0]}: already there")
                continue
            for table in ("runs", "documents", "mappings"):
                cur = src.execute(f"SELECT * FROM {table} WHERE run_id=?", run)
                cols = [c[0] for c in cur.description]
                rows = [list(r) for r in cur]
                if table == "runs" and owner:
                    for r in rows:
                        r[cols.index("user_id")] = owner[0]
                dst.executemany(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                                rows)
                print(f"{ec} {run[0]}: {len(rows)} {table}")
            done.append(run[0])
    dst.close()
    return done


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", nargs="?", type=Path)
    ap.add_argument("--economies", nargs="+", default=[])
    ap.add_argument("--store-only", action="store_true")
    a = ap.parse_args()
    if a.folder and not a.store_only:
        run_reach.refuse_set_aside(a.folder)
        copy = DEMO.with_name(f"backup_{dt.datetime.now():%Y%m%d-%H%M%S}.db")
        with sqlite3.connect(DEMO) as one, sqlite3.connect(copy) as two:
            one.backup(two)
        print(f"copied the database to {copy}")
        load(a.folder, a.economies)
    from backend.export import source_file, source_text             # noqa: PLC0415
    from backend.storage import db                                  # noqa: PLC0415
    for r in db.list_runs(limit=1000):
        rows = SimpleNamespace(mappings=db.list_mappings(run_id=r["run_id"]),
                               meta=SimpleNamespace(ocr_provider="paddle"))
        cited = {m.source_pdf_path for m in rows.mappings if m.source_pdf_path}
        print(f"{r['economy']} {r['run_id']}: {len(source_file.persist_run(rows))} of {len(cited)} "
              f"cited files stored; {len(source_text.persist_run(rows))} texts")


if __name__ == "__main__":
    main()
