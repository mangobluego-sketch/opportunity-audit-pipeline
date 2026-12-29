#!/usr/bin/env python3
"""日常档三源采集: DoraHacks / Immunefi / 知赛 列表全量抓取 + 快照 diff。
只读公开渠道, 不登录/注册/报名/提交/付款/联系。429 立即停该源并标记降级。
已验证的抓取方法 (2026-12-27):
  DoraHacks: GET https://dorahacks.io/api/v1/hub/hackathons?status=ongoing|upcoming&page=N&page_size=50
             (公开 web API, count 字段对账; 全量历史 count=855)
  Immunefi : GET https://immunefi.com/bug-bounty/ 页面 RSC 内嵌 bounties 数组 (全量, 与页面
             "Showing all N bounty programs" 对账)
  知赛     : GET https://zhisai.zyaisoft.cn/public-data/catalog.json (公开数据文件, 全量 618 条;
             开放口径=报名截止与赛事结束均未过, 无截止日视为开放, 与站内 facets 一致)
建议频率: 每日 1 次 (日常档)。
输出: <source>_latest.json / snapshots/daily_sources_<ts>.json / runs/daily_sources_<ts>.json
"""
import json, os, re, sys, urllib.request, urllib.error
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
NOW = datetime.now(timezone.utc)
TS = NOW.strftime("%Y%m%dT%H%M%SZ")
UA = {"User-Agent": "Mozilla/5.0 Muse rewarded-task collector"}

def load(name, default):
    p = os.path.join(BASE, name)
    if os.path.exists(p):
        try:
            with open(p) as f: return json.load(f)
        except Exception: return default
    return default

def save(name, obj):
    p = os.path.join(BASE, name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w") as f: json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)

def fetch(url, accept="application/json"):
    req = urllib.request.Request(url, headers={**UA, "Accept": accept})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.status, r.read().decode("utf-8", "replace")

def diff(prev, cur, key="id"):
    p = {x[key]: x for x in (prev or [])}
    c = {x[key]: x for x in cur}
    return {"new": sorted(set(c) - set(p)), "closed": sorted(set(p) - set(c)),
            "changed": sorted(k for k in set(c) & set(p) if c[k] != p[k])}

def checks(items, required):
    ids = [x["id"] for x in items]
    missing = sum(1 for x in items if any(x.get(f) in (None, "", []) for f in required))
    return {"count": len(items), "duplicate_ids": len(ids) - len(set(ids)),
            "missing_required_items": missing,
            "missing_rate": round(missing / len(items), 4) if items else 1.0}

report = {"run_at_utc": NOW.isoformat(), "sources": {}}
snapshot = {}

def run_source(name, fn, required):
    prev = load(f"{name}_latest.json", None)
    try:
        items, extra = fn()
    except urllib.error.HTTPError as e:
        report["sources"][name] = {"ok": False, "error": f"HTTP {e.code}",
                                   "rate_limited": e.code in (403, 429)}
        return
    except Exception as e:
        report["sources"][name] = {"ok": False, "error": repr(e)}
        return
    ck = checks(items, required)
    ok = ck["duplicate_ids"] == 0 and ck["missing_rate"] < 0.05 and extra.get("reconciled", True)
    entry = {"ok": ok, **extra, "checks": ck,
             "events_vs_prev": diff(prev, items) if prev is not None else "baseline"}
    report["sources"][name] = entry
    if ok:  # 验收不过保留旧快照
        save(f"{name}_latest.json", items)
        snapshot[name] = items

# ---------- DoraHacks ----------
def dorahacks():
    items, declared = [], {}
    for status in ("ongoing", "upcoming"):
        page = 1
        while True:
            _, body = fetch(f"https://dorahacks.io/api/v1/hub/hackathons"
                            f"?status={status}&page={page}&page_size=50")
            d = json.loads(body)
            declared[status] = d["count"]
            for x in d["results"]:
                items.append({
                    "id": x["id"], "slug": x.get("uname"), "title": x.get("title"),
                    "status": status, "prize_amount": x.get("bonus_price"),
                    "prize_token": x.get("bonus_token"),
                    "deadline_utc": datetime.fromtimestamp(x["timeline_end"], timezone.utc).isoformat()
                                    if x.get("timeline_end") else None,
                    "start_utc": datetime.fromtimestamp(x["timeline_start"], timezone.utc).isoformat()
                                 if x.get("timeline_start") else None,
                    "organizer": (x.get("owner") or {}).get("name"),
                    "venue_form": x.get("venue_form"), "tags": x.get("tags"),
                    "ecosystem": x.get("ecosystem"),
                    "buidls_count": x.get("buidls_count"), "hackers_count": x.get("hackers_count"),
                    "link": f"https://dorahacks.io/hackathon/{x.get('uname')}"})
            if not d.get("next") or len(items) >= sum(declared.values()):
                break
            page += 1
    total = sum(declared.values())
    return items, {"declared_open": total, "declared_by_status": declared,
                   "reconciled": len(items) == total}

# ---------- Immunefi ----------
def immunefi():
    _, html = fetch("https://immunefi.com/bug-bounty/", accept="text/html")
    m = re.search(r"Showing all (\d+) bounty programs", html)
    declared = int(m.group(1)) if m else None
    # RSC payload: bounties 数组以转义 JSON 内嵌在页面中
    text = html.replace('\\"', '"').replace("\\/", "/")
    i = text.find('"bounties":[')
    if i < 0:
        raise ValueError("bounties array not found in page payload")
    arr, _ = json.JSONDecoder(strict=False).raw_decode(text[i + len('"bounties":'):])
    items = [{
        "id": x.get("slug"), "title": x.get("project"),
        "max_bounty_usd": x.get("maxBounty"),
        "updated_utc": x.get("updatedDate"), "launch_utc": x.get("launchDate"),
        "kyc": x.get("kyc"), "invite_only": x.get("inviteOnly"),
        "paused_at": x.get("pausedAt"),
        "link": "https://immunefi.com" + x["url"] if x.get("url") else None,
    } for x in arr]
    return items, {"declared_total": declared, "reconciled": len(items) == declared}

# ---------- 知赛 ----------
def parse_dt(v):
    if not v: return None
    try: return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except Exception: return None

def zhisai():
    _, body = fetch("https://zhisai.zyaisoft.cn/public-data/catalog.json")
    d = json.loads(body)
    all_items = d["competitions"]
    def is_open(c):  # 与站内口径一致: 报名截止或赛事结束已过 = ended; 无截止日 = open
        for f in ("registrationEndAt", "eventEndAt"):
            t = parse_dt(c.get(f))
            if t and t < NOW: return False
        return True
    items = [{
        "id": c["id"], "title": c.get("title"), "organizer": c.get("organizer"),
        "registration_deadline_utc": c.get("registrationEndAt"),
        "prize": c.get("prize"), "audience": c.get("audience"),
        "regions": c.get("regions"), "format": c.get("format"),
        "official_url": c.get("officialUrl"),
        "link": f"https://zhisai.zyaisoft.cn/competitions/{c['id']}",
    } for c in all_items if is_open(c)]
    china = [x for x in items if "中国" in (x["regions"] or [])]
    return items, {"catalog_total": len(all_items), "catalog_generated_at": d.get("generatedAt"),
                   "open_total": len(items), "open_china": len(china),
                   "reconciled": len(all_items) > 0}

if __name__ == "__main__":
    run_source("dorahacks", dorahacks, ["title", "deadline_utc", "link"])
    run_source("immunefi", immunefi, ["title", "max_bounty_usd", "updated_utc", "link"])
    run_source("zhisai", zhisai, ["title", "organizer", "link"])
    save(f"snapshots/daily_sources_{TS}.json", snapshot)
    save(f"runs/daily_sources_{TS}.json", report)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    sys.exit(0 if all(s.get("ok") for s in report["sources"].values()) else 1)
