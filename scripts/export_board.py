"""Export the live acquisitions pipeline as JSON for the RTP Pipeline Board artifact.

Stage logic (12/9/26):
  under_contract  status under_contract
  offer_out       status loi_sent, or any non-dead deal whose latest offer is pending/countered
  underwriting    status underwriting with no open offer
  dead            moved to lost/passed in the last 30 days (shown collapsed)

Leads are not on the board unless they have an open offer. Hand-picked leads and
off-market conversations live in the board's own Watching list (artifact db).

Usage:  .venv\\Scripts\\python.exe scripts\\export_board.py [out.json]
Prints the JSON (or writes it to out.json).
"""
import datetime as dt
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from scripts._conn import connect  # noqa: E402

LIVE = ("underwriting", "loi_sent", "under_contract")
DEAD = ("lost", "passed")
OPEN_RESP = ("pending", "countered", None)

DEALS_SQL = """
WITH d AS (
  SELECT 'listing' AS kind, l.id, l.address AS name, l.city, l.state, l.units,
         l.asking_price, l.status, l.broker_name, l.drive_folder_id, l.notes, l.last_seen_at
  FROM listings l
  WHERE l.package_id IS NULL AND l.merged_into_id IS NULL
    AND l.status NOT IN ('comp_only','needs_review','owned')
  UNION ALL
  SELECT 'package', p.id, p.name, p.market, p.state,
         COALESCE(p.total_units, (SELECT sum(units) FROM listings m WHERE m.package_id=p.id)),
         p.asking_price,
         p.status, p.broker_name, p.drive_folder_id, p.notes, p.last_seen_at
  FROM packages p
  WHERE p.status NOT IN ('comp_only','needs_review','owned')
)
SELECT d.*,
  o.offer_type, o.offer_date, o.price_cents AS offer_cents, o.response, o.response_date,
  o.notes AS offer_notes,
  (SELECT count(*) FROM offers x WHERE (d.kind='listing' AND x.listing_id=d.id)
                                    OR (d.kind='package' AND x.package_id=d.id)) AS n_offers,
  (SELECT max(h.changed_at) FROM listing_history h WHERE d.kind='listing' AND h.listing_id=d.id
      AND h.field='status') AS status_changed_at,
  (SELECT h.changed_at FROM listing_history h WHERE d.kind='listing' AND h.listing_id=d.id
      AND h.field='status' AND h.new_value IN ('lost','passed') ORDER BY h.changed_at DESC LIMIT 1) AS died_at,
  (SELECT max(i.occurred_at) FROM interactions i WHERE (d.kind='listing' AND i.listing_id=d.id)
                                                  OR (d.kind='package' AND i.package_id=d.id)) AS last_touch,
  au.score, au.implied_cap_current, au.implied_cap_stabilized, au.model_file, au.model_synced_at
FROM d
LEFT JOIN LATERAL (
  SELECT * FROM offers o WHERE (d.kind='listing' AND o.listing_id=d.id) OR (d.kind='package' AND o.package_id=d.id)
  ORDER BY o.offer_date DESC NULLS LAST, o.price_cents DESC NULLS LAST LIMIT 1) o ON true
LEFT JOIN auto_underwriting au ON (d.kind='listing' AND au.listing_id=d.id) OR (d.kind='package' AND au.package_id=d.id)
"""

ACTIONS_SQL = """
SELECT listing_id, package_id, title, due_on FROM action_items
WHERE status='open' AND (listing_id IS NOT NULL OR package_id IS NOT NULL)
ORDER BY due_on NULLS LAST
"""


def dollars(cents):
    return None if cents is None else round(cents / 100)


def iso(v):
    if v is None:
        return None
    return v.isoformat() if hasattr(v, "isoformat") else str(v)


def stage(r, now):
    st = r["status"]
    open_offer = r["offer_date"] is not None and r["response"] in OPEN_RESP
    if st == "under_contract":
        return "under_contract"
    if st in DEAD:
        died = r["died_at"] or r["status_changed_at"]
        if died and (now - died).days <= 30:
            return "dead"
        return None
    if st == "loi_sent" or open_offer:
        return "offer_out"
    if st == "underwriting":
        return "underwriting"
    return None  # plain leads stay off the board


def main():
    now = dt.datetime.now(dt.timezone.utc)
    conn = connect()
    cur = conn.cursor()
    cur.execute(DEALS_SQL)
    cols = [c.name for c in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]

    actions = {}
    for lid, pid, title, due in conn.execute(ACTIONS_SQL).fetchall():
        key = f"listing-{lid}" if lid else f"package-{pid}"
        actions.setdefault(key, {"title": title, "due": iso(due)})

    deals = []
    for r in rows:
        s = stage(r, now)
        if not s:
            continue
        key = f"{r['kind']}-{r['id']}"
        dates = [d for d in (r["last_touch"], r["status_changed_at"],
                             r["response_date"], r["offer_date"]) if d]
        last = max((d if isinstance(d, dt.datetime) else
                    dt.datetime.combine(d, dt.time(12), dt.timezone.utc)) for d in dates) if dates else None
        units = r["units"]
        ask = dollars(r["asking_price"])
        deals.append({
            "key": key, "kind": r["kind"], "id": r["id"], "stage": s, "status": r["status"],
            "name": r["name"], "city": r["city"], "state": r["state"], "units": units,
            "ask": ask, "ask_per_unit": round(ask / units) if ask and units else None,
            "broker": r["broker_name"],
            "drive_url": f"https://drive.google.com/drive/folders/{r['drive_folder_id']}" if r["drive_folder_id"] and not any(ch in r["drive_folder_id"] for ch in ":/\\ ") else None,
            "offer": None if r["offer_date"] is None else {
                "type": r["offer_type"], "date": iso(r["offer_date"]), "price": dollars(r["offer_cents"]),
                "response": r["response"], "response_date": iso(r["response_date"]),
                "per_unit": round(dollars(r["offer_cents"]) / units) if r["offer_cents"] and units else None,
            },
            "n_offers": r["n_offers"],
            "last_activity": iso(last),
            "days_quiet": (now - last).days if last else None,
            "score": r["score"],
            "cap_now": float(r["implied_cap_current"]) if r["implied_cap_current"] is not None else None,
            "model": r["model_file"],
            "next_action": actions.get(key),
        })

    order = {"under_contract": 0, "offer_out": 1, "underwriting": 2, "dead": 3}
    deals.sort(key=lambda d: (order[d["stage"]], -(d["units"] or 0)))
    out = {"generated_at": now.isoformat(timespec="seconds"), "deals": deals}
    text = json.dumps(out, indent=1, default=str)
    if len(sys.argv) > 1:
        pathlib.Path(sys.argv[1]).write_text(text, encoding="utf-8")
        print(f"wrote {len(deals)} deals to {sys.argv[1]}")
    else:
        print(text)


if __name__ == "__main__":
    main()
