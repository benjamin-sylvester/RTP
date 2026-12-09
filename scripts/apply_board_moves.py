r"""Apply moves Ben made on the Pipeline Board artifact to the deal database.

The board saves each move as moves/<key> in the artifact db ({to, at, name}). The
board-refresh task dumps them to JSON and runs this script, which sets the matching
status through freshness.set_status (logged to listing_history). 'hold' is board-only:
the database has no on-hold status, so it is left alone.

    .venv\Scripts\python.exe scripts\apply_board_moves.py moves.json [--apply]

moves.json: [{"key": "listing-851", "to": "lost", "at": "2026-12-09T15:00:00Z"}, ...]
Dry run by default. Prints a JSON list of results.
"""
import json
import os
import sys

import psycopg
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ingest import freshness  # noqa: E402

TARGET = {"offer_out": "loi_sent", "underwriting": "underwriting",
          "under_contract": "under_contract", "passed": "passed", "lost": "lost",
          "lead": "lead", "hold": None}


def main():
    load_dotenv()
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    apply = "--apply" in sys.argv
    moves = json.load(open(args[0], encoding="utf-8"))
    conn = psycopg.connect(os.environ["DATABASE_URL"])
    out = []
    for m in moves:
        key, to = m.get("key", ""), m.get("to")
        kind, _, sid = key.partition("-")
        if kind not in ("listing", "package") or not sid.isdigit() or to not in TARGET:
            out.append({"key": key, "to": to, "result": "skipped: bad key or target"})
            continue
        status = TARGET[to]
        if status is None:
            out.append({"key": key, "to": to, "result": "board only (no DB status)"})
            continue
        table = "packages" if kind == "package" else "listings"
        row = conn.execute(f"SELECT status FROM {table} WHERE id=%s", (int(sid),)).fetchone()
        if not row:
            out.append({"key": key, "to": to, "result": "skipped: not found"})
            continue
        if row[0] == status:
            out.append({"key": key, "to": to, "result": f"already {status}"})
            continue
        if apply:
            freshness.set_status(conn, kind, int(sid), status,
                                 reason=f"moved on pipeline board {str(m.get('at', ''))[:10]}")
        out.append({"key": key, "to": to, "result": f"{row[0]} -> {status}" + ("" if apply else " (dry run)")})
    if apply:
        conn.commit()
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
