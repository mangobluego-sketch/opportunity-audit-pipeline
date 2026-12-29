#!/usr/bin/env python3
"""Domestic official competition platforms collector (no login, no browser).

Verified 2026-12-27:
- Tianchi (阿里云天池): GET https://tianchi.aliyun.com/v3/proxy/competition/api/race/page
  ?visualTab=&raceName=&pageNum=N&isActive=1  (isActive=1 = ongoing, data.total reconciles)
- Xfyun (科大讯飞): GET https://challenge.xfyun.cn/2020/ai-contest/api/contests/contests-list
  (full list, 672 items; filter registerEnd >= today for open registration)
- ModelScope (魔搭): SSR list https://modelscope.cn/events?page=N (8/page, ~25 pages);
  parse cards, stop when a page has no 进行中 items. No public JSON API found
  (/api/v1/events* 404); SSR HTML carries title/status/reward/deadline/participants.
- DataFountain: homepage reachable but /competitions/ returns 403 and site now
  presents a single event; no list API found. Probed each run, marked degraded.

Snapshot diff vs domestic_latest.json; 429 stops that source; one site failing
marks it degraded and keeps its old snapshot without affecting others.
Prints compact JSON report.
"""
import json, os, re, time
from datetime import date
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
LATEST = os.path.join(HERE, "domestic_latest.json")
TODAY = date.today().isoformat()


class Degraded(Exception):
    pass


def get(s, url, **kw):
    try:
        r = s.get(url, timeout=30, **kw)
    except requests.RequestException as e:
        raise Degraded(type(e).__name__)
    if r.status_code == 429:
        raise Degraded("429")
    if r.status_code != 200:
        raise Degraded(f"http{r.status_code}")
    return r


def collect_tianchi(s):
    items, page, total = {}, 1, None
    while True:
        r = get(s, "https://tianchi.aliyun.com/v3/proxy/competition/api/race/page",
                params={"visualTab": "", "raceName": "", "pageNum": page, "isActive": 1},
                headers={"Referer": "https://tianchi.aliyun.com/competition/activeList"})
        data = r.json().get("data") or {}
        total = data.get("total")
        batch = data.get("list") or []
        for x in batch:
            rid = str(x["raceId"])
            items[rid] = {
                "id": rid, "title": x.get("name"), "bonus": x.get("bonus"),
                "currency": x.get("currency"), "signup_end": x.get("signupEndTime"),
                "race_end": x.get("raceEndTime"), "teams": x.get("teamCount"),
                "url": f"https://tianchi.aliyun.com/competition/entrance/{rid}/introduction",
            }
        if not batch or (total is not None and len(items) >= total) or page >= 20:
            break
        page += 1
        time.sleep(0.5)
    return items, {"declared_total": total, "complete": total is not None and len(items) >= total}


def collect_xfyun(s):
    r = get(s, "https://challenge.xfyun.cn/2020/ai-contest/api/contests/contests-list")
    data = r.json().get("data") or []
    items = {}
    for x in data:
        if (x.get("registerEnd_basic_problem") or "") < TODAY:
            continue
        cid = str(x.get("contest_name"))
        items[cid] = {
            "id": cid, "title": x.get("name_basic_problem"),
            "bonus": x.get("bonus_basic_problem"), "industry": x.get("industry"),
            "register_end": x.get("registerEnd_basic_problem"),
            "teams": x.get("team_count"), "status": x.get("status"),
            "url": x.get("external_link") or f"https://challenge.xfyun.cn/topic/info?type={x.get('type_basic_problem')}&id={cid}",
        }
    return items, {"declared_total": len(data), "complete": True,
                   "note": "full list fetched; open = registerEnd>=today"}


CARD_RE = re.compile(r'href="/events/(\d+)/[^"]*"[^>]*>(.*?)</a>', re.S)
TAG_RE = re.compile(r"<[^>]+>")


def parse_modelscope_page(html):
    out = []
    for eid, body in CARD_RE.findall(html):
        text = re.sub(r"\s+", " ", TAG_RE.sub(" ", body)).strip()
        if "报名截止" not in text and "进行中" not in text and "已结束" not in text:
            continue
        status = "进行中" if "进行中" in text else ("已结束" if "已结束" in text else None)
        deadline = re.search(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\s*报名截止", text)
        reward = re.search(r"类型\s*(.+?)\s*奖励", text)
        participants = re.search(r"已有([\d.]+[kK]?)\s*人参与", text)
        title = text.split(" 进行中")[0].split(" 已结束")[0].strip()
        out.append({
            "id": eid, "title": title[:120], "status": status,
            "reward": reward.group(1).strip() if reward else None,
            "signup_end": deadline.group(1) if deadline else None,
            "participants": participants.group(1) if participants else None,
            "url": f"https://modelscope.cn/events/{eid}",
        })
    return out


def collect_modelscope(s):
    items, page, pages_seen = {}, 1, 0
    while page <= 30:
        r = get(s, "https://modelscope.cn/events", params={"page": page})
        cards = parse_modelscope_page(r.content.decode("utf-8", "ignore"))
        pages_seen = page
        ongoing = [c for c in cards if c["status"] == "进行中"]
        for c in ongoing:
            items[c["id"]] = c
        if not cards:
            break
        page += 1
        time.sleep(0.5)
    return items, {"pages_scanned": pages_seen, "complete": True,
                   "note": "SSR parse; scanned all pages (sort is not by status)"}


def collect_datafountain(s):
    # Homepage reachable; competition list path 403, no list API found (2026-12-27).
    r = get(s, "https://www.datafountain.cn/competitions/")
    raise Degraded(f"unexpected http{r.status_code}")


COLLECTORS = {
    "tianchi": collect_tianchi,
    "xfyun": collect_xfyun,
    "modelscope": collect_modelscope,
    "datafountain": collect_datafountain,
}


def main():
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0", "Accept-Language": "zh-CN"})
    prev = {}
    if os.path.exists(LATEST):
        try:
            prev = json.load(open(LATEST)).get("sources", {})
        except Exception:
            prev = {}
    report, snap = {}, {}
    for name, fn in COLLECTORS.items():
        old = prev.get(name, {}).get("items", {})
        try:
            items, meta = fn(s)
        except Degraded as e:
            report[name] = {"ok": False, "degraded": str(e), "kept_old": len(old)}
            if name in prev:
                snap[name] = prev[name]
            continue
        snap[name] = {"items": items, "meta": meta}
        report[name] = {
            "ok": True, "count": len(items), **meta,
            "new": [items[k] for k in items if k not in old],
            "closed_count": sum(1 for k in old if k not in items),
            "baseline": name not in prev,
        }
        time.sleep(0.5)
    with open(LATEST, "w") as f:
        json.dump({"fetched_at": int(time.time()), "sources": snap}, f, ensure_ascii=False)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
