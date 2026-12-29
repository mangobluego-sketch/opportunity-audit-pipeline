#!/usr/bin/env python3
"""抢单档采集: Superteam Earn 全量快照 diff + GitHub Bounty 游标增量。
只读公开 API; 不提交/投标/付款/KYC/联系。429 立即停该源。
状态文件均在本目录: state.json / superteam_latest.json / github_cursor.json
每轮报告: runs/<ts>.json ; 事件追加 events.jsonl
"""
import json, os, re, sys, urllib.request, urllib.parse, urllib.error
from datetime import datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
NOW = datetime.now(timezone.utc)
TS = NOW.strftime("%Y%m%dT%H%M%SZ")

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

def get_json(url, timeout=90):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 Muse rewarded-task collector",
        "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, dict(r.headers), json.load(r)

state = load("state.json", {})
report = {"run_at_utc": NOW.isoformat(), "baseline": False, "sources": {}}
events = []

def mark(source, ok, detail):
    s = state.setdefault(source, {"consecutive_failures": 0, "degraded": False})
    if ok:
        s["consecutive_failures"] = 0; s["degraded"] = False
    else:
        s["consecutive_failures"] = s.get("consecutive_failures", 0) + 1
        s["degraded"] = True
    s["last_run_utc"] = NOW.isoformat(); s["last_detail"] = detail
    report["sources"][source] = {"ok": ok, "degraded": s["degraded"],
        "consecutive_failures": s["consecutive_failures"], **detail}

# ---------- Superteam Earn ----------
def superteam():
    prev = load("superteam_latest.json", None)
    try:
        status, hdr, data = get_json("https://superteam.fun/api/listings?take=100")
    except urllib.error.HTTPError as e:
        mark("superteam", False, {"error": f"HTTP {e.code}", "rate_limited": e.code in (403, 429)})
        return
    except Exception as e:
        mark("superteam", False, {"error": repr(e)}); return
    items = data if isinstance(data, list) else (data.get("listings") or data.get("data") or [])
    norm = []
    for i in items:
        norm.append({
            "id": i.get("id"), "title": i.get("title"),
            "rewardAmount": i.get("rewardAmount"), "token": i.get("token"),
            "deadline": i.get("deadline"), "type": i.get("type"),
            "agentAccess": i.get("agentAccess"), "status": i.get("status"),
            "slug": i.get("slug"),
            "link": f"https://superteam.fun/earn/listing/{i.get('slug')}/" if i.get("slug") else None,
            "sponsor": (i.get("sponsor") or {}).get("name"),
            "submissions": (i.get("_count") or {}).get("Submission"),
            "comments": (i.get("_count") or {}).get("Comments"),
            "compensationType": i.get("compensationType")})
    # 完整性验收
    ids = [x["id"] for x in norm]
    missing = sum(1 for x in norm if not x["title"] or x["rewardAmount"] is None
                  or not x["deadline"] or not x["link"])
    checks = {
        "count": len(norm),
        "duplicate_ids": len(ids) - len(set(ids)),
        "missing_required": missing,
        "missing_rate": (missing / len(norm)) if norm else 1.0,
        "pagination_complete": len(norm) < 100,  # take=100 未打满即全量
    }
    prev_items = (prev or {}).get("items", []) if prev else []
    if prev_items:
        change = abs(len(norm) - len(prev_items)) / max(len(prev_items), 1)
        checks["count_change_ratio"] = round(change, 3)
    else:
        checks["count_change_ratio"] = None
    ok = (checks["duplicate_ids"] == 0 and checks["missing_rate"] < 0.05
          and checks["pagination_complete"] and len(norm) > 0
          and (checks["count_change_ratio"] is None or checks["count_change_ratio"] <= 0.30))
    if not ok:
        mark("superteam", False, {"checks": checks, "note": "验收不过,保留上一份好快照"})
        return
    # diff
    prev_by_id = {x["id"]: x for x in prev_items}
    new_by_id = {x["id"]: x for x in norm}
    ev = {"new": [], "changed": [], "closed": []}
    if prev is None:
        report["baseline"] = True
        ev["baseline_items"] = norm
    else:
        for id_, x in new_by_id.items():
            if id_ not in prev_by_id:
                ev["new"].append(x)
            else:
                p = prev_by_id[id_]
                diffs = {k: [p.get(k), x.get(k)] for k in
                         ("rewardAmount", "deadline", "submissions", "agentAccess", "status")
                         if p.get(k) != x.get(k)}
                # 提交数小涨不算重要变更, 只记录金额/截止/agentAccess/status 或提交暴涨(>=50%且>=20)
                sig = {k: v for k, v in diffs.items() if k != "submissions"}
                if "submissions" in diffs:
                    old, new = diffs["submissions"]
                    if old is not None and new is not None and new - old >= 20 and new >= old * 1.5:
                        sig["submissions"] = diffs["submissions"]
                if sig:
                    ev["changed"].append({"id": id_, "title": x["title"], "link": x["link"],
                                          "agentAccess": x["agentAccess"], "diffs": sig})
        for id_, x in prev_by_id.items():
            if id_ not in new_by_id:
                ev["closed"].append(x)
    save("superteam_latest.json", {"fetched_at_utc": NOW.isoformat(), "items": norm})
    save(f"snapshots/superteam_{TS}.json", {"fetched_at_utc": NOW.isoformat(), "items": norm})
    for kind in ("new", "changed", "closed"):
        for x in ev[kind]:
            events.append({"at_utc": NOW.isoformat(), "source": "superteam", "kind": kind, "item": x})
    mark("superteam", True, {"checks": checks, "events": ev})

# ---------- GitHub Bounty ----------
AMOUNT_RE = re.compile(
    r"(?:\$|USD|USDC|USDT)\s?([0-9][0-9,]*(?:\.[0-9]+)?)\s?(k|K)?\b"
    r"|([0-9][0-9,]*(?:\.[0-9]+)?)\s?(?:USD|USDC|USDT|dollars)\b")
EXCLUDE_TEXT = re.compile(
    r"\bTBD\b|to be determined|pending approval|awaiting approval|not yet approved"
    r"|amount (?:is )?unknown|待批准|金额待定|待定金额", re.I)
INTERMEDIARY_REPO = re.compile(
    r"bounty[-_]?(board|plaza|hub|list|market|exchange|aggregator|hunter)"
    r"|awesome[-_]?bount|open[-_]?bounties|bounties[-_]?(board|list)", re.I)
REPOST_TITLE = re.compile(r"[\w.-]+/[\w.-]+#\d+")  # 标题引用别仓 issue = 转贴

def parse_amount(text):
    best = None
    for m in AMOUNT_RE.finditer(text or ""):
        raw = m.group(1) or m.group(3)
        if not raw: continue
        try: val = float(raw.replace(",", ""))
        except ValueError: continue
        if m.group(2): val *= 1000
        if 5 <= val <= 100000 and (best is None or val > best):
            best = val
    return best

def github():
    cur = load("github_cursor.json", None)
    baseline = cur is None
    if baseline:
        since = NOW - timedelta(hours=24)
        seen = set()
    else:
        since = datetime.fromisoformat(cur["cursor_created_at"].replace("Z", "+00:00"))
        seen = set(cur.get("seen_ids", []))
    since_str = since.strftime("%Y-%m-%dT%H:%M:%SZ")
    q = f"label:bounty is:issue is:open no:assignee created:>{since_str}"
    items, total, pages, incomplete = [], None, 0, False
    try:
        for page in range(1, 4):  # 每轮最多 3 页
            url = ("https://api.github.com/search/issues?q=" + urllib.parse.quote(q)
                   + f"&sort=created&order=desc&per_page=100&page={page}")
            status, hdr, data = get_json(url, timeout=60)
            pages += 1
            total = data.get("total_count")
            incomplete = bool(data.get("incomplete_results"))
            batch = data.get("items", [])
            items.extend(batch)
            if len(batch) < 100:
                break
    except urllib.error.HTTPError as e:
        mark("github", False, {"error": f"HTTP {e.code}", "rate_limited": e.code in (403, 429),
                               "note": "限速立即停,不重试"})
        return
    except Exception as e:
        mark("github", False, {"error": repr(e)}); return

    fresh = [i for i in items if i["id"] not in seen]
    qualified, rejected = [], {"no_amount": 0, "author": 0, "intermediary": 0, "tbd": 0, "assigned": 0}
    for i in fresh:
        repo = i["repository_url"].split("/repos/")[-1]
        title, body = i.get("title") or "", i.get("body") or ""
        amount = parse_amount(title) or parse_amount(body[:2000])
        if i.get("assignee") or i.get("assignees"):
            rejected["assigned"] += 1; continue
        if INTERMEDIARY_REPO.search(repo) or REPOST_TITLE.search(title):
            rejected["intermediary"] += 1; continue
        if EXCLUDE_TEXT.search(title) or EXCLUDE_TEXT.search(body[:2000]):
            rejected["tbd"] += 1; continue
        if i.get("author_association") not in ("OWNER", "MEMBER", "COLLABORATOR"):
            rejected["author"] += 1; continue
        if amount is None:
            rejected["no_amount"] += 1; continue
        qualified.append({
            "id": i["id"], "title": title, "amount_usd": amount, "repo": repo,
            "author": (i.get("user") or {}).get("login"),
            "author_association": i.get("author_association"),
            "comments": i.get("comments"), "created_at": i["created_at"],
            "link": i["html_url"],
            "labels": [l["name"] for l in i.get("labels", [])]})
    # 完整性验收
    ids = [i["id"] for i in items]
    missing = sum(1 for i in items if not i.get("title") or not i.get("created_at") or not i.get("html_url"))
    overflow = total is not None and total > len(items) and pages == 3
    checks = {"query_since_utc": since_str, "total_count": total, "fetched": len(items),
              "pages": pages, "incomplete_results": incomplete,
              "duplicate_ids": len(ids) - len(set(ids)),
              "missing_required": missing,
              "missing_rate": (missing / len(items)) if items else 0.0,
              "overflow_beyond_3_pages": overflow}
    ok = checks["duplicate_ids"] == 0 and checks["missing_rate"] < 0.05 and not incomplete
    if not ok:
        mark("github", False, {"checks": checks, "note": "验收不过,游标不推进"})
        return
    # 推进游标: 溢出时只推进到已抓最旧一条,避免跳过未抓区间; 否则推进到最新
    if items:
        created = sorted(i["created_at"] for i in items)
        new_cursor = created[0] if overflow else created[-1]
    else:
        new_cursor = since_str
    new_seen = list(seen | set(ids))[-2000:]
    save("github_cursor.json", {"cursor_created_at": new_cursor, "seen_ids": new_seen,
                                "updated_at_utc": NOW.isoformat(), "baseline": baseline})
    prev_q = load("github_qualified.json", {"items": []})
    known_q = {x["id"] for x in prev_q.get("items", [])}
    new_q = [x for x in qualified if x["id"] not in known_q]
    save("github_qualified.json", {"updated_at_utc": NOW.isoformat(),
                                   "items": (prev_q.get("items", []) + new_q)[-500:]})
    for x in new_q:
        events.append({"at_utc": NOW.isoformat(), "source": "github",
                       "kind": "baseline_qualified" if baseline else "new_qualified", "item": x})
    mark("github", True, {"checks": checks, "baseline": baseline,
                          "fresh": len(fresh), "qualified": qualified,
                          "new_qualified": new_q, "rejected": rejected,
                          "new_cursor": new_cursor})

# ---------- make.fun ----------
def makefun():
    prev = load("makefun_latest.json", None)
    items, cursor, pages = [], None, 0
    try:
        while pages < 10:  # status=open&limit=200, cursor 分页走完
            qs = {"status": "open", "limit": 200}
            if cursor: qs["cursor"] = cursor
            url = "https://make.fun/api/competitions?" + urllib.parse.urlencode(qs)
            status, hdr, data = get_json(url, timeout=90)
            pages += 1
            batch = data.get("items", []) if isinstance(data, dict) else []
            items.extend(batch)
            cursor = data.get("next_cursor") if isinstance(data, dict) else None
            if not cursor or not batch:
                break
    except urllib.error.HTTPError as e:
        mark("makefun", False, {"error": f"HTTP {e.code}", "rate_limited": e.code in (403, 429),
                                "note": "限速立即停,不重试"})
        return
    except Exception as e:
        mark("makefun", False, {"error": repr(e)}); return
    pagination_complete = not cursor
    norm = []
    for i in items:
        dl = i.get("deadline")
        try:
            dl_dt = datetime.fromisoformat(dl.replace("Z", "+00:00")) if dl else None
        except Exception:
            dl_dt = None
        if dl_dt is None or dl_dt <= NOW:
            continue  # 只保留 deadline 在未来且未关闭(status=open 已过滤)
        bands = i.get("prizeBands") or []
        first = None
        for b in bands:
            if b.get("from") == 1:
                first = b.get("usd"); break
        fee = i.get("entryFeeUsd")
        norm.append({
            "id": i.get("id"), "slug": i.get("slug"), "title": i.get("title"),
            "rewardAmount": i.get("rewardAmount"), "prizeBands": bands,
            "firstPrize": first, "paidPlaces": i.get("paidPlaces"),
            "entryFee": float(fee) if fee is not None else 0.0,
            "deadline": dl, "submissionCount": i.get("submissionCount"),
            "sponsor": (i.get("sponsor") or {}).get("name"),
            "status": i.get("status"),
            "link": f"https://make.fun/bounty/{i.get('slug')}" if i.get("slug") else None})
    ids = [x["id"] for x in norm]
    missing = sum(1 for x in norm if not x["title"] or x["rewardAmount"] is None
                  or not x["deadline"] or not x["link"])
    prev_items = (prev or {}).get("items", []) if prev else []
    checks = {
        "open_fetched": len(items), "kept_future": len(norm), "pages": pages,
        "duplicate_ids": len(ids) - len(set(ids)),
        "missing_required": missing,
        "missing_rate": (missing / len(norm)) if norm else 0.0,
        "pagination_complete": pagination_complete,
        "count_change_ratio": (round(abs(len(norm) - len(prev_items)) / max(len(prev_items), 1), 3)
                               if prev_items else None),
    }
    ok = (checks["duplicate_ids"] == 0 and checks["missing_rate"] < 0.05
          and pagination_complete
          and (checks["count_change_ratio"] is None or checks["count_change_ratio"] <= 0.30))
    if not ok:
        mark("makefun", False, {"checks": checks, "note": "验收不过,保留上一份好快照"})
        return
    prev_by_id = {x["id"]: x for x in prev_items}
    new_by_id = {x["id"]: x for x in norm}
    ev = {"new": [], "changed": [], "closed": []}
    if prev is None:
        ev["baseline_items"] = norm
    else:
        for id_, x in new_by_id.items():
            if id_ not in prev_by_id:
                ev["new"].append(x)
            else:
                p = prev_by_id[id_]
                diffs = {k: [p.get(k), x.get(k)] for k in
                         ("rewardAmount", "deadline", "paidPlaces", "entryFee", "submissionCount")
                         if p.get(k) != x.get(k)}
                sig = {k: v for k, v in diffs.items() if k != "submissionCount"}
                if "submissionCount" in diffs:
                    old, new = diffs["submissionCount"]
                    if old is not None and new is not None and new - old >= 20 and new >= max(old, 1) * 1.5:
                        sig["submissionCount"] = diffs["submissionCount"]
                if sig:
                    ev["changed"].append({"id": id_, "title": x["title"], "link": x["link"],
                                          "firstPrize": x["firstPrize"], "paidPlaces": x["paidPlaces"],
                                          "entryFee": x["entryFee"], "deadline": x["deadline"],
                                          "submissionCount": x["submissionCount"], "diffs": sig})
        for id_, x in prev_by_id.items():
            if id_ not in new_by_id:
                ev["closed"].append(x)
    save("makefun_latest.json", {"fetched_at_utc": NOW.isoformat(), "items": norm})
    save(f"snapshots/makefun_{TS}.json", {"fetched_at_utc": NOW.isoformat(), "items": norm})
    for kind in ("new", "changed", "closed"):
        for x in ev[kind]:
            events.append({"at_utc": NOW.isoformat(), "source": "makefun", "kind": kind, "item": x})
    mark("makefun", True, {"checks": checks, "events": ev})

superteam()
github()
makefun()
save("state.json", state)
save(f"runs/{TS}.json", report)
if events:
    with open(os.path.join(BASE, "events.jsonl"), "a") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
print(json.dumps(report, ensure_ascii=False, indent=1))
