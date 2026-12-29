#!/usr/bin/env python3
"""统一机会池 + 收益比初筛（纯脚本，无浏览器）。

读各源 *_latest.json 快照，统一成机会记录，跨源去重，硬过滤只留死刑项，
按收益比 = 期望收益 / 总成本 分档。估算假设见 ASSUMPTIONS，全部是估算不是事实。
输出 pool_latest.json + stdout 摘要。
"""
import json, os, re, difflib
from datetime import datetime, timezone, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
CNY = 7.2
NOW = datetime.now(timezone.utc)

ASSUMPTIONS = {
    "cny_usd_rate": CNY,
    "agent_hour_usd": 5, "token_per_agent_hour_usd": 1, "user_hour_usd": 30,
    "hours_by_type": {"deterministic": 3, "competition": 40, "grant": 20, "bounty": 80},
    "hours_by_source_override": {"superteam": 10, "okx": 1, "makefun": 3},
    "default_win_prob": {"deterministic": 0.3, "competition": 0.02, "grant": 0.02, "bounty": 0.0005},
    "assumed_places_when_pool": {"competition": 10, "superteam": 3},
    "win_prob_formula": "有参赛人数时 win=付费名额/(参赛人数+付费名额)，封顶0.9；无人数用类型默认并标注",
    "pool_obtainable": "奖池型可得金额=奖池/假设名额数，pool=true",
    "tiers": "收益比>=10 推决策 / 3-10 待选 / <3 留档",
}


def load(name):
    p = os.path.join(HERE, name)
    return json.load(open(p)) if os.path.exists(p) else None


def parse_dt(s):
    if not s:
        return None
    if isinstance(s, (int, float)):
        return datetime.fromtimestamp(s / 1000 if s > 1e11 else s, timezone.utc)
    s = str(s).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            d = datetime.strptime(s.replace("+00:00", "+0000"), fmt)
            return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d
        except ValueError:
            continue
    m = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日", s)  # 中文月日，无年份
    if m:
        mo, da = int(m.group(1)), int(m.group(2))
        year = NOW.year + (1 if mo < NOW.month else 0)
        try:
            return datetime(year, mo, da, 23, 59, tzinfo=timezone.utc)
        except ValueError:
            return None
    m = re.search(r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s+(\d{4})", s)
    if m:
        return datetime.strptime(m.group(0), "%B %d, %Y").replace(tzinfo=timezone.utc)
    return None


def parse_money_text(text):
    """从奖励文本提取最大现金金额 USD；纯证书/积分/算力返回 0；无金额返回 None。"""
    if not text:
        return None
    t = str(text)
    amounts = []
    for num, unit in re.findall(r"([\d,]+(?:\.\d+)?)\s*(万元|万|元|美元|USD|USDC|USDT|\$|¥)", t):
        v = float(num.replace(",", ""))
        if unit in ("万元", "万"):
            amounts.append(v * 10000 / CNY)
        elif unit in ("元", "¥"):
            amounts.append(v / CNY)
        else:
            amounts.append(v)
    for num in re.findall(r"\$\s*([\d,]+(?:\.\d+)?)", t):
        amounts.append(float(num.replace(",", "")))
    if amounts:
        return max(amounts)
    if re.search(r"证书|积分|算力|Token|token|会员|实习|荣誉", t):
        return 0.0
    return None


def rec(source, oid, title, typ, amount, deadline, participants, places, link,
        pool=False, user_min=0, entry_fee=0, student_only=False, closed=False, raw=None):
    return {
        "id": f"{source}:{oid}", "title": title, "source": source, "merged_sources": [source],
        "type": typ, "obtainable_usd": round(amount, 2) if amount is not None else None,
        "pool": pool, "deadline_utc": deadline.isoformat() if deadline else None,
        "participants": participants, "paid_places": places, "link": link,
        "user_time_min": user_min, "entry_fee_usd": entry_fee or 0,
        "student_only": student_only, "closed": closed, "raw": raw or {},
    }


def collect():
    out = []
    d = load("superteam_latest.json")
    if d:
        for i in d["items"]:
            out.append(rec("superteam", i["id"], i["title"], "deterministic",
                           (i.get("rewardAmount") or 0) / ASSUMPTIONS["assumed_places_when_pool"]["superteam"],
                           parse_dt(i.get("deadline")), i.get("submissions"), None,
                           i.get("link"), pool=True, user_min=30, raw=i))
    d = load("makefun_latest.json")
    if d:
        for i in d["items"]:
            out.append(rec("makefun", i["id"], i["title"], "deterministic",
                           i.get("firstPrize"), parse_dt(i.get("deadline")),
                           i.get("submissionCount"), i.get("paidPlaces"),
                           i.get("link") or f"https://make.fun/bounty/{i.get('slug')}",
                           user_min=10, entry_fee=i.get("entryFee"), raw=i))
    d = load("dorahacks_latest.json")
    if d:
        for i in d:
            amt = i.get("prize_amount") or 0
            out.append(rec("dorahacks", i["id"], i["title"], "competition",
                           amt / ASSUMPTIONS["assumed_places_when_pool"]["competition"] if amt else 0,
                           parse_dt(i.get("deadline_utc")), i.get("hackers_count"), None,
                           i.get("link"), pool=True, user_min=30,
                           closed=i.get("status") not in ("ongoing", "upcoming"), raw=i))
    d = load("immunefi_latest.json")
    if d:
        for i in d:
            out.append(rec("immunefi", i["id"], i["title"], "bounty",
                           i.get("max_bounty_usd"), None, None, None, i.get("link"),
                           user_min=30 if i.get("kyc") else 0,
                           closed=bool(i.get("paused_at")) or bool(i.get("invite_only")), raw=i))
    d = load("zhisai_latest.json")
    if d:
        for i in d:
            aud = i.get("audience") or []
            amt = parse_money_text(i.get("prize"))
            places = ASSUMPTIONS["assumed_places_when_pool"]["competition"]
            out.append(rec("zhisai", i["id"], i["title"], "competition",
                           amt / places if amt else amt,
                           parse_dt(i.get("registration_deadline_utc")), None, None,
                           i.get("official_url") or i.get("link"), pool=bool(amt), user_min=30,
                           student_only=(aud == ["学生"]), raw=i))
    d = load("okx_latest.json")
    if d:
        for i in d["items"].values():
            out.append(rec("okx", i["id"], i["title"], "deterministic", i.get("amount"),
                           None, None, 1, i.get("url"),
                           closed=i.get("displayStatus") != 1, raw=i))
    d = load("aihunt_latest.json")
    if d:
        for i in d["items"].values():
            amt = parse_money_text(i.get("reward"))
            places = ASSUMPTIONS["assumed_places_when_pool"]["competition"]
            elig = i.get("eligibility") or ""
            out.append(rec("aihunt", i["id"], i["title"], "competition",
                           amt / places if amt else amt,
                           parse_dt(i.get("deadline")), None, None,
                           i.get("official_url"), pool=bool(amt), user_min=30,
                           student_only=("学生" in elig and "全社会" not in elig and "开发者" not in elig),
                           closed=not i.get("open"), raw=i))
    d = load("domestic_latest.json")
    if d:
        for src, v in d["sources"].items():
            for i in v["items"].values():
                if src == "tianchi":
                    amt = (i.get("bonus") or 0) / CNY
                    places = ASSUMPTIONS["assumed_places_when_pool"]["competition"]
                    out.append(rec("tianchi", i["id"], i["title"], "competition",
                                   amt / places if amt else 0, parse_dt(i.get("signup_end")),
                                   i.get("teams"), None, i.get("url"), pool=True, user_min=30, raw=i))
                elif src == "xfyun":
                    amt = float(i.get("bonus") or 0) / CNY
                    out.append(rec("xfyun", i["id"], i["title"], "competition",
                                   amt, parse_dt(i.get("register_end")),
                                   int(i["teams"]) if str(i.get("teams", "")).isdigit() else None,
                                   None, i.get("url"), pool=True, user_min=30, raw=i))
                else:
                    amt = parse_money_text(i.get("reward"))
                    places = ASSUMPTIONS["assumed_places_when_pool"]["competition"]
                    out.append(rec("modelscope", i["id"], i["title"], "competition",
                                   amt / places if amt else amt, parse_dt(i.get("signup_end")),
                                   i.get("participants"), None, i.get("url"), pool=bool(amt),
                                   user_min=30, closed=i.get("status") != "进行中", raw=i))
    d = load("grants_latest.json")
    if d:
        c = d["data"]["circle"]
        typical = c.get("typical_range_usd") or [10000, 20000]
        for p in c["programs"]:
            out.append(rec("circle", p["_id"], p["title"], "grant",
                           sum(typical) / len(typical), parse_dt(p.get("deadline")),
                           p.get("numberOfApplications"), p.get("numberOfApplicationsSelected"),
                           p.get("apply_url"), user_min=60,
                           closed=not p.get("acceptingApplications"), raw=p))
        il = d["data"]["interledger"]
        out.append(rec("interledger", "call-for-papers", "Interledger Call for Papers",
                       "grant", il.get("amount_usd"), parse_dt(il.get("deadline")),
                       None, None, il.get("url"), user_min=60, raw=il))
    # pages_latest 只有链接 diff，与 aihunt/grants 重复，不入池
    return out


def norm_title(t):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (t or "").lower())


def completeness(r):
    return sum(1 for k in ("obtainable_usd", "deadline_utc", "participants", "paid_places", "link")
               if r.get(k) not in (None, 0, ""))


def dedupe(records):
    kept, merged = [], 0
    for r in records:
        dup = None
        for k in kept:
            same_link = r["link"] and k["link"] and r["link"].rstrip("/") == k["link"].rstrip("/")
            sim = difflib.SequenceMatcher(None, norm_title(r["title"]), norm_title(k["title"])).ratio()
            if same_link or (sim >= 0.85 and r["source"] != k["source"]):
                dup = k
                break
        if dup is None:
            kept.append(r)
        else:
            merged += 1
            winner, loser = (r, dup) if completeness(r) > completeness(dup) else (dup, r)
            winner["merged_sources"] = sorted(set(dup["merged_sources"] + r["merged_sources"]))
            if winner is r:
                kept[kept.index(dup)] = r
    return kept, merged


def score(r):
    reasons = []
    dl = parse_dt(r["deadline_utc"])
    if r["closed"]:
        reasons.append("已关闭/已结束")
    if dl and dl < NOW:
        reasons.append("已截止")
    if r["obtainable_usd"] is None:
        reasons.append("金额不明")
    elif r["obtainable_usd"] <= 0:
        reasons.append("无现金奖励")
    if r["student_only"]:
        reasons.append("学生-only")
    if r["entry_fee_usd"] > 0 and not r["obtainable_usd"]:
        reasons.append("收费参赛且金额不明")
    r["reject_reasons"] = reasons
    if reasons:
        r["tier"] = "淘汰"
        return r
    places = r["paid_places"] or (ASSUMPTIONS["assumed_places_when_pool"].get(r["source"])
                                  or ASSUMPTIONS["assumed_places_when_pool"].get(r["type"], 1))
    if r["participants"]:
        win = min(0.9, places / (r["participants"] + places))
        win_note = f"名额{places}/参赛{r['participants']}"
    else:
        win = ASSUMPTIONS["default_win_prob"][r["type"]]
        win_note = f"无人数数据，{r['type']}默认胜率"
    hours = ASSUMPTIONS["hours_by_source_override"].get(
        r["source"], ASSUMPTIONS["hours_by_type"][r["type"]])
    expected = r["obtainable_usd"] * win
    cost = (hours * (ASSUMPTIONS["agent_hour_usd"] + ASSUMPTIONS["token_per_agent_hour_usd"])
            + r["user_time_min"] / 60 * ASSUMPTIONS["user_hour_usd"] + r["entry_fee_usd"])
    r.update({"assumed_places": places, "win_prob": round(win, 4), "win_note": win_note,
              "agent_hours": hours, "expected_usd": round(expected, 2),
              "cost_usd": round(cost, 2), "roi": round(expected / cost, 2) if cost else None})
    r["tier"] = "推决策" if r["roi"] >= 10 else ("待选" if r["roi"] >= 3 else "留档")
    return r


def main():
    records = collect()
    total_in = len(records)
    records, merged = dedupe(records)
    records = [score(r) for r in records]
    records.sort(key=lambda r: r.get("roi") or -1, reverse=True)
    from collections import Counter
    tiers = Counter(r["tier"] for r in records)
    reject_reasons = Counter(x for r in records for x in r["reject_reasons"])
    out = {"built_at_utc": NOW.isoformat(), "assumptions": ASSUMPTIONS,
           "stats": {"input": total_in, "merged_duplicates": merged, "pool": len(records),
                     "tiers": dict(tiers), "reject_reasons": dict(reject_reasons)},
           "records": records}
    with open(os.path.join(HERE, "pool_latest.json"), "w") as f:
        json.dump(out, f, ensure_ascii=False)
    print(f"入池前 {total_in} 条，去重合并 {merged}，池内 {len(records)}")
    print("分档:", dict(tiers))
    print("淘汰原因:", dict(reject_reasons))
    print("\nTop 15（收益比）:")
    for r in records[:15]:
        if r["tier"] == "淘汰":
            break
        print(f"{r['roi']:>7}x [{r['tier']}] {r['title'][:52]} | {r['source']} | "
              f"可得${r['obtainable_usd']}{'池折算' if r['pool'] else ''} | "
              f"截止{(r['deadline_utc'] or '无')[:10]} | 胜率{r['win_prob']}({r['win_note']}) | "
              f"期望${r['expected_usd']} 成本${r['cost_usd']}")


if __name__ == "__main__":
    main()
