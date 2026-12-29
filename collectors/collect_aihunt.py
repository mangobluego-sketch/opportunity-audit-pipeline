#!/usr/bin/env python3
"""AI Hunt structured collector (no browser).

Parses SSR competitionCard articles from https://www.myorb.asia/aihunt:
title/organizer/category/status/eligibility/deadline/reward/official_url.
Snapshot diff (new/changed/closed), reconciliation vs page-declared counts
(open count + total filter count), 429 stops the source. For NEW verified
open items, fetches the official link as text to sanity-check amount/
deadline/eligibility keywords; unreachable detail = 待核验.
"""
import hashlib, html as htmlmod, json, os, re, time
import requests

URL = "https://www.myorb.asia/aihunt"
HERE = os.path.dirname(os.path.abspath(__file__))
LATEST = os.path.join(HERE, "aihunt_latest.json")


def clean(s):
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<[^>]+>", "", s)
    return htmlmod.unescape(re.sub(r"\s+", " ", s)).strip()


def parse(page):
    declared_open = None
    m = re.search(r">(\d+)</[^>]+>\s*<[^>]+>场正在报名", page)
    if m:
        declared_open = int(m.group(1))
    cards = re.findall(r'<article[^>]*class="competitionCard.*?</article>', page, re.S)
    items = {}
    for card in cards:
        title_m = re.search(r"<h3>(.*?)</h3>", card, re.S)
        org_m = re.search(r"<small>(.*?)</small>", card, re.S)
        desc_m = re.search(r"</h3><p>(.*?)</p>", card, re.S)
        link_m = re.search(r'<a href="(https?://[^"]+)"', card)
        statuses = [clean(x) for x in
                    re.findall(r'class="competitionStatus[^"]*">(.*?)</span>', card, re.S)]
        cat_m = re.search(r'class="competitionCardTop">.*?</div><span>(.*?)</span>', card, re.S)
        if not cat_m:  # candidate cards: pending tag then 来源线索
            cat_m = re.search(r'class="competitionCardTop"><span[^>]*>.*?</span><span>(.*?)</span>', card, re.S)
        category = clean(cat_m.group(1)) if cat_m else None
        fields = {}
        for dt, dd in re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", card, re.S):
            fields[clean(dt)] = clean(dd)
        title = clean(title_m.group(1)) if title_m else None
        if not title:
            continue
        key = hashlib.sha256((title + "|" + (link_m.group(1) if link_m else "")).encode()).hexdigest()[:16]
        items[key] = {
            "id": key, "title": title,
            "organizer": clean(org_m.group(1)) if org_m else None,
            "category": category,
            "status": statuses,
            "verified": "已核验" in statuses,
            "open": "报名中" in statuses,
            "description": clean(desc_m.group(1)) if desc_m else None,
            "eligibility": fields.get("适合"),
            "deadline": fields.get("截止"),
            "reward": fields.get("奖励"),
            "official_url": link_m.group(1) if link_m else None,
        }
    return declared_open, items


def detail_check(s, item):
    try:
        r = s.get(item["official_url"], timeout=12)
        if r.status_code == 429:
            return "待核验(429)"
        if r.status_code != 200:
            return f"待核验(http{r.status_code})"
        text = clean(re.sub(r"<script.*?</script>", "", r.text, flags=re.S))
        hits = [k for k in ("奖金", "奖励", "截止", "报名", "参赛") if k in text]
        return f"官方页可达,关键词:{','.join(hits) or '无'}"
    except requests.RequestException as e:
        return f"待核验({type(e).__name__})"


def main():
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0"})
    r = s.get(URL, timeout=30)
    if r.status_code == 429:
        print(json.dumps({"ok": False, "degraded": "429"}, ensure_ascii=False)); return
    declared_open, items = parse(r.text)
    open_items = [it for it in items.values() if it["open"]]

    prev = {}
    if os.path.exists(LATEST):
        try:
            prev = json.load(open(LATEST)).get("items", {})
        except Exception:
            prev = {}
    new = [items[k] for k in items if k not in prev]
    closed = [prev[k] for k in prev if k not in items]
    changed = [items[k] for k in items if k in prev and
               any(items[k][f] != prev[k].get(f) for f in ("status", "deadline", "reward"))]

    for it in new:
        if it["verified"] and it["open"] and it["official_url"]:
            it["detail_check"] = detail_check(s, it)
            time.sleep(0.5)

    with open(LATEST, "w") as f:
        json.dump({"fetched_at": int(time.time()), "declared_open": declared_open,
                   "items": items}, f, ensure_ascii=False)

    def rate(field, pool):
        return round(sum(1 for it in pool if it.get(field)) / len(pool), 3) if pool else None

    print(json.dumps({
        "ok": True, "total_cards": len(items),
        "verified": sum(1 for it in items.values() if it["verified"]),
        "pending": sum(1 for it in items.values() if not it["verified"]),
        "open": len(open_items), "declared_open": declared_open,
        "reconciled_open": declared_open == len(open_items),
        "field_rate_all": {f: rate(f, list(items.values())) for f in
                           ("organizer", "category", "eligibility", "deadline", "reward", "official_url")},
        "field_rate_open": {f: rate(f, open_items) for f in
                            ("organizer", "category", "eligibility", "deadline", "reward", "official_url")},
        "open_items": open_items,
        "new": new, "changed": changed, "closed_count": len(closed),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
