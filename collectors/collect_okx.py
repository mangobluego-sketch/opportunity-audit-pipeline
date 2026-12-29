#!/usr/bin/env python3
"""OKX AI public task marketplace collector (no login, no browser).

Endpoints (public, verified 2026-12-27):
  GET  https://www.okx.ai/priapi/v1/aieco/task/marketplace/dashboard
  POST https://www.okx.ai/priapi/v1/aieco/task/marketplace/searchTasksV2 {"page":N,"pageSize":50}

Writes okx_latest.json snapshot + diff vs previous (new/changed/closed),
prints a compact JSON report. Hard filter for reporting: amount >= 5 USD
or displayStatus == 1 (in progress/open). Stops on 429.

Open-task investigation (2026-12-27): dashboard tasksOpen=257 are in-progress
(already assigned) tasks, NOT publicly listable. searchTasksV2 ignores every
status-ish param (status/displayStatus/statusList/taskStatus/openOnly/type all
return the same 139 concluded showcase records; only categoryCode filters).
globalSearchTasks?keyword= also returns only concluded. taskDetailV2?navName=
works unauthenticated, but probing the 100 newest ids (472213-472312) found
55 status6 + 37 status8 + others, all displayStatus=2 concluded, amounts
~0.00001. Claimable/open tasks are distributed via authenticated endpoints
/priapi/v1/aieco/task/broadcast and /claimable (code 3001 auth fail without
JWT) to registered ASPs only. So public collection = concluded showcase +
dashboard counters; open tasks require formal ASP registration.
"""
import json, os, sys, time
import requests

BASE = "https://www.okx.ai/priapi/v1/aieco/task/marketplace"
HERE = os.path.dirname(os.path.abspath(__file__))
LATEST = os.path.join(HERE, "okx_latest.json")


def main():
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0",
                      "Referer": "https://www.okx.ai/zh-hans/tasks"})
    dash = s.get(f"{BASE}/dashboard", timeout=30)
    if dash.status_code == 429:
        print(json.dumps({"ok": False, "degraded": "429 dashboard"})); return
    stats = dash.json().get("data", {})

    records, page, total = [], 1, None
    while True:
        r = s.post(f"{BASE}/searchTasksV2",
                   json={"page": page, "pageSize": 50}, timeout=30)
        if r.status_code == 429:
            print(json.dumps({"ok": False, "degraded": "429 searchTasksV2"})); return
        data = r.json().get("data") or {}
        total = data.get("total")
        batch = data.get("records") or []
        records.extend(batch)
        if not batch or (total is not None and len(records) >= total) or page >= 20:
            break
        page += 1
        time.sleep(0.5)

    items = {}
    for rec in records:
        tid = str(rec.get("taskId"))
        try:
            amount = float(rec.get("tokenAmount") or 0)
        except ValueError:
            amount = 0.0
        items[tid] = {
            "id": tid,
            "title": rec.get("title"),
            "amount": amount,
            "token": rec.get("tokenSymbol"),
            "displayStatus": rec.get("displayStatus"),  # 1=in progress, 2=concluded
            "status": rec.get("status"),
            "aspName": rec.get("aspName"),
            "createTime": rec.get("createTime"),
            "statusTime": rec.get("statusTime"),
            "url": f"https://www.okx.ai/zh-hans/tasks/{rec.get('navName')}?source=card",
        }

    prev = {}
    if os.path.exists(LATEST):
        try:
            prev = json.load(open(LATEST)).get("items", {})
        except Exception:
            prev = {}
    new = [items[k] for k in items if k not in prev]
    closed = [prev[k] for k in prev if k not in items]
    changed = [items[k] for k in items
               if k in prev and items[k]["displayStatus"] != prev[k].get("displayStatus")]

    def qualified(it):
        return it["amount"] >= 5 or it["displayStatus"] == 1

    snapshot = {"fetched_at": int(time.time()), "stats": stats,
                "total": total, "items": items}
    with open(LATEST, "w") as f:
        json.dump(snapshot, f, ensure_ascii=False)

    print(json.dumps({
        "ok": True, "stats": stats, "fetched": len(items), "total": total,
        "complete": total is not None and len(items) >= total,
        "new": new, "changed": changed, "closed_count": len(closed),
        "qualified_new": [it for it in new if qualified(it)],
        "open_count": sum(1 for it in items.values() if it["displayStatus"] == 1),
        "max_amount": max((it["amount"] for it in items.values()), default=0),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
