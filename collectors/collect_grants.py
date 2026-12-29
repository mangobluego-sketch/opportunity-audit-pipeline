#!/usr/bin/env python3
"""Structured grants collector (no browser): Circle + Interledger.

Circle: Questbook public GraphQL (api-grants.questbook.app/graphql, no auth)
for known Circle workspace ids + circle.com/grant page amounts/apply link.
Interledger: call-for-papers page extraction + RSS Grantmaking items.
Writes grants_latest.json snapshot, prints JSON report with diff vs previous.
"""
import json, os, re, time
import xml.etree.ElementTree as ET
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
LATEST = os.path.join(HERE, "grants_latest.json")
CIRCLE_WORKSPACES = [
    "69e755a68db097c0af02053b",  # Cohort 1 Spring 2026
    "6992785dfb7e884efacadb18",  # Cohort 2 Fall 2026
    "6a302954f9f18823355227be",  # Circle 2026 Cohort 2
]


def text_of(html):
    t = re.sub(r"<(script|style).*?</\1>", "", html, flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    return re.sub(r"\s+", " ", t)


def circle(s):
    out = {"programs": []}
    for wid in CIRCLE_WORKSPACES:
        q = ('query { grants(limit:20, filter:{workspace:"%s"}){ _id title '
             'acceptingApplications deadline numberOfApplications '
             'numberOfApplicationsSelected numberOfApplicationsPending '
             'totalGrantFundingDisbursedUSD createdAt updatedAt } }' % wid)
        r = s.post("https://api-grants.questbook.app/graphql",
                   json={"query": q},
                   headers={"Origin": "https://circle.questbook.app"}, timeout=40)
        if r.status_code == 429:
            out["degraded"] = "429 questbook"
            break
        for g in (r.json().get("data") or {}).get("grants", []):
            g["apply_url"] = "https://circle.questbook.app/"
            out["programs"].append(g)
        time.sleep(0.5)
    page = s.get("https://www.circle.com/grant", timeout=30)
    t = text_of(page.text)
    m = re.search(r"\$([\d,]+) to \$([\d,]+) in USDC.*?Most grants land between "
                  r"\$([\d,]+) and \$([\d,]+)", t)
    if m:
        out["amount_range_usd"] = [int(m.group(1).replace(",", "")),
                                   int(m.group(2).replace(",", ""))]
        out["typical_range_usd"] = [int(m.group(3).replace(",", "")),
                                    int(m.group(4).replace(",", ""))]
    out["apply_url"] = "https://circle.questbook.app/"
    out["grantee_announcements"] = sorted(set(re.findall(
        r'href="(https://www\.circle\.com/blog/[^"]*grant[^"]*)"', page.text)))
    out["open"] = any(p.get("acceptingApplications") for p in out["programs"])
    return out


def interledger(s):
    out = {}
    page = s.get("https://interledger.org/grant/call-for-papers/", timeout=30)
    t = text_of(page.text)
    m = re.search(r"Applications open ([A-Za-z]+ \d+, \d+) and close "
                  r"([A-Za-z]+ \d+, \d+), at ([\d:]+ [ap]\.m\. ET)", t)
    if m:
        out["applications_open"] = m.group(1)
        out["deadline"] = f"{m.group(2)} {m.group(3)}"
    m = re.search(r"\$([\d,]+) USD per selected paper", t)
    if m:
        out["amount_usd"] = int(m.group(1).replace(",", ""))
    out["apply_via"] = "Submittable" if "Submittable" in t else None
    out["url"] = "https://interledger.org/grant/call-for-papers/"
    rss = s.get("https://interledger.org/rss.xml", timeout=30)
    items = []
    for it in ET.fromstring(rss.content).findall(".//item"):
        cats = [c.text for c in it.findall("category")]
        if "Grantmaking" in cats:
            items.append({"title": it.findtext("title"),
                          "link": it.findtext("link"),
                          "pubDate": it.findtext("pubDate")})
    out["rss_grantmaking_latest"] = items[:10]
    return out


def main():
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0"})
    data = {"circle": circle(s), "interledger": interledger(s)}
    prev = {}
    if os.path.exists(LATEST):
        try:
            prev = json.load(open(LATEST)).get("data", {})
        except Exception:
            prev = {}
    changes = []
    for src in data:
        if prev.get(src) != data[src]:
            changes.append(src)
    with open(LATEST, "w") as f:
        json.dump({"fetched_at": int(time.time()), "data": data}, f,
                  ensure_ascii=False)
    print(json.dumps({"ok": True, "baseline": not prev,
                      "changed_sources": changes, "data": data},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
