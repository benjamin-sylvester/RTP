"""Pipeline cleanup, 12/9/26.

The 12/3 backlog re-parse (after the API key fix) created duplicate rows with
"Unknown" cities, and the engagement module promoted them to loi_sent /
underwriting because Ben had replied in those threads. This undoes that, using
the deal notes in pipeline/CLAUDE.md as the source of truth. Every change goes
through freshness.set_status (logged to listing_history). Nothing is deleted.

Backup taken first: backups/rtp_db_20261209_143925Z

Dry run by default; pass --apply to write.
"""
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from scripts._conn import connect  # noqa: E402
from ingest import freshness  # noqa: E402

TAG = "cleanup 12/9/26"

# duplicate id -> keeper id (dupes get merged_into_id and comp_only)
MERGES = {
    # 371 Manchester St (Baxter Manchester-Nashua 6 asset), keeper #339
    907: 339, 910: 339, 916: 339, 918: 339, 934: 339, 936: 339,
    # 396-398 Cedar St (Baxter), keeper #338
    908: 338, 911: 338, 917: 338, 919: 338, 935: 338, 937: 338,
    # 32 / 34 Pine St, Rochester (Griffin), keepers #653 / #652
    901: 653, 902: 652,
    # 50 Summer St, Dover = 50-52 Summer + 11 1/2 Hamilton, keeper #626
    922: 626,
    # "Unknown" 6u $1M from Lefebvre 12/4 = 3 South Ave, Derry, keeper #977
    972: 977,
}

# id -> (new status, reason)
STATUS = {
    896: ("comp_only", "Baxter Manchester-Nashua 6 asset (111 Walnut); deal tracked as package #14; "
                       "engagement auto-promotion on 12/3 re-parse"),
    897: ("comp_only", "Baxter Manchester-Nashua 6 asset (453 Maple); deal tracked as package #14; "
                       "engagement auto-promotion on 12/3 re-parse"),
    912: ("lost", "Manchester 35u (Tyler Haugh): Ben offered $5.25M then $5.8M; seller wants $195-200K/door; "
                  "dead 11/18 per pipeline/deals/manchester-35u-portfolio"),
    943: ("lead", "Condor/Stebbins off-market ask (RR/T12 requested 11/19, no answer); "
                  "engagement auto-promotion on 12/3 re-parse"),
    944: ("lead", "Condor/Stebbins Pine View MHP, 39 pads (RR/T12 requested 11/19, no answer); "
                  "engagement auto-promotion on 12/3 re-parse"),
    949: ("comp_only", "8 Tolend Rd SFR offered with Green Hill MHP; 2.9% as a rental; not pursued"),
    950: ("passed", "Calef Hwy land offered with Green Hill MHP; Ben passed 11/23"),
    958: ("underwriting", "Saks MHP: Ben pricing it (Weissman 12/7, Sunstone call 12/8, drive 12/11)"),
}

# id -> fields to fix
FIELDS = {
    906: {"address": "Rochester 36u portfolio (Unified Properties)", "city": "Rochester"},
}

# Baxter assets that belong to package #14 (Manchester-Nashua 6)
PACKAGE = {896: 14, 897: 14}


def main(apply):
    conn = connect(autocommit=False)
    cur = conn.cursor()

    def show(i):
        return cur.execute("SELECT id, address, city, status, merged_into_id, package_id FROM listings WHERE id=%s",
                           (i,)).fetchone()

    for dup, keep in MERGES.items():
        print("MERGE", show(dup), "->", show(keep)[:4])
        freshness.set_status(conn, "listing", dup, "comp_only", reason=f"{TAG}: duplicate of #{keep}")
        cur.execute("UPDATE listings SET merged_into_id=%s WHERE id=%s", (keep, dup))

    for i, (st, why) in STATUS.items():
        print("STATUS", show(i), "->", st)
        freshness.set_status(conn, "listing", i, st, reason=f"{TAG}: {why}")

    for i, fields in FIELDS.items():
        print("FIX", show(i), "->", fields)
        for k, v in fields.items():
            cur.execute(f"UPDATE listings SET {k}=%s WHERE id=%s", (v, i))

    for i, pkg in PACKAGE.items():
        print("PACKAGE", show(i), "->", pkg)
        cur.execute("UPDATE listings SET package_id=%s WHERE id=%s", (pkg, i))

    if apply:
        conn.commit()
        print("\nAPPLIED")
    else:
        conn.rollback()
        print("\nDRY RUN (rolled back). Pass --apply to write.")


if __name__ == "__main__":
    main("--apply" in sys.argv)
