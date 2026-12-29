# Opportunity Audit Pipeline

An adversarial verification system for AI opportunity hunting: collector, judge, executor and reviewer are separate roles, and the reviewer exists to overturn the other three.

Companion repo for the article *"Don't Trust the Agent. Audit It."*

## Architecture

```
Collector (APIs/RSS/scripts, no browser) -> structured candidate pool
Judge (kill rules, paid-share math, net-of-fee bands) -> do / pending / kill + one reason
Executor (builds deliverables for approved items)
Reviewer (adversarial: re-verifies fields, brief fit, escrow/on-chain evidence)
Human gate: payment, KYC/ID, contracts, wallet signatures
```

## Collectors

`collectors/` contains the real collection scripts used in the article:

- `collect_sniping.py` — hourly tier: Superteam Earn, GitHub bounty issues, make.fun
- `collect_daily_sources.py` — DoraHacks, Immunefi, Zhisai
- `collect_aihunt.py` — AI Hunt structured extraction
- `collect_domestic.py` — Tianchi, iFLYTEK, ModelScope
- `collect_grants.py` — Circle (Questbook GraphQL), Interledger
- `collect_okx.py` — OKX AI public marketplace API
- `build_pool.py` — merge, dedupe, candidate pool

All collection is API/RSS/script only. Browser collection requires human approval.

## Rules that do the killing

- Paid-share = paid places / comparable participants. Participants > 5x paid places: kill.
- Net-of-fee prize bands: a paid place that nets negative after entry fee is not a paid place.
- Eligibility is question zero: region, student status, entity, age, AI-use policy, in-person.
- Missing field = "unverified", never "no prize". Missing data is a collector bug until proven otherwise.
- Rank lexicographically: payment certainty > speed > agent-only feasible > amount. Never formula ROI.
- Verify money externally: official rules text, test execution, on-chain escrow/transactions.

## Prompts

Judge and reviewer standing instructions are in the article. The one-line collector rule:

```
Collect via APIs/RSS/scripts only. Browser collection requires human approval.
```
