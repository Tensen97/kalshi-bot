# AION desk — Grok-style paper reconstruction

This is a **paper-only, offline replay** implementation of the documented desk
architecture. It does not connect to a Kalshi account or call an exchange, sign
requests, transfer funds, place real orders, or launch an autonomous trading
service. The legacy AION files on this branch are unchanged; do not use the
legacy live startup command to launch this paper desk.

## Run (Python 3.10+; no dependencies)

From the repository root:

```bash
python3 -m unittest paper_desk.test_desk -v
python3 -m paper_desk --input paper_desk/example.jsonl --journal paper-demo.jsonl
python3 -m paper_desk.review paper-demo.jsonl
```

The example is **synthetic**, not a record of historical trading or evidence of
profitability. Choose a fresh journal filename each time. Do not commit session
journals or user-specific configuration.

## Documented behavior mapped to code

| Seat | Paper implementation |
| --- | --- |
| HEAD | Single orchestrator, persistent idea IDs and chronological replay |
| SCOUT | Read input snapshots; freshness, price, spread, depth, expiry and evidence gates |
| FILTER | Independently specified probability and cost/uncertainty checks |
| MEMORY | Block-only machine-readable lessons; offline post-loss candidate review |
| RISK | Cash headroom, position cost, weather/other/total caps, daily realized loss, deduplication and risk-only cuts |
| EXECUTOR | Paper order, later quote-touch proxy, expiry and settlement; no account access |
| LOGGER | Append-only decision trail, simulated fills, outcomes, Brier scores and post-review |

Three review votes use PASS / BORDERLINE / HARD_BLOCK. Missing evidence and
mechanical hard blocks fail closed. One borderline allows only an explicitly
recorded paper cut of at least half the proposed count; two borderlines or any
hard block reject. The sample never treats market midpoint as an independent
forecast. Risk can cut, never increase, size.

## Inputs

Use JSON Lines, ordered by timezone-aware timestamps. A candidate carries the
immutable ID, ticker, side, bid/ask, ask depth, limit, count, independent
probability, error allowance, source, exact settlement rule, base rate, model
label, plan, expiration and resolution. Optional recorded review fields
`filter_review`, `memory_review`, `risk_review` can only tighten a
mechanical pass; `approve_borderline_cut` applies to paper simulation only.
A quote carries `ticker`, `side`, `timestamp`, `bid`, `ask` and
`ask_depth`. Settlement is supplied by the replay with `winning_side` and
timestamp at or beyond resolution. See the synthetic fixture.

`--policy` accepts a local JSON file with illustrative paper defaults
overridable using `starting_cash`, `per_idea`, `daily_loss`, `weather`,
`other`, `total`, `freshness_seconds`, `min_price`, `max_price`,
`max_spread` and `cooldown_seconds`. No private account balances, credentials,
risk approvals, or state snapshots are included. `--lessons` accepts a JSON
array; an ACTIVE lesson must have a nonempty `ticker_prefix`, valid integer
`max_entry_cents`, and optional `side`. Active malformed rules block
rather than silently passing. The review utility emits hypotheses as
CANDIDATE only, never activates rules.

## Fidelity and limitations

Reconstructed from supplied descriptions of the seven-seat desk, not a
byte-identical copy. A single Python controller represents seat boundaries;
it does not run separate LLM agents, independent forecast generation, remote
webhooks, or a 24/7 market scanner. Those original sources were not available.
A source label and probability are supplied assertions, not verified predictions.
The paper executor assumes full-size later quote touch for simulated fills;
actual queue position, fill probability, fees and partial fills can differ.
The risk fee is a conservative proxy, not a confirmed current exchange fee.
No full market universe, official settlement feed, historical evidence,
or live account reconciliation is included. `exits.py` calculates the
documented tiered exit plan but does not submit or simulate mid-position exits.
Calibration uses the provided settlement outcomes only. A replay cannot
establish real-world profitability. The previously approved live configuration
and logs intentionally remain private and are not carried into this package.

Before making any performance claims: retrieve the missing original sources,
supply independent timestamped historical inputs and settlement outcomes, validate
out-of-sample calibration and execution assumptions, compare both systems on the
same inputs, and keep any real-money action under the user's control.
