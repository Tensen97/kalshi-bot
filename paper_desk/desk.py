"""AION Grok-style desk: offline/paper-only. No transport or live order API."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime
from decimal import Decimal, ROUND_CEILING
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo
import json
import re

D = Decimal
TZ = ZoneInfo("America/Los_Angeles")
SEATS = ("HEAD", "SCOUT", "FILTER", "MEMORY", "RISK", "EXECUTOR", "LOGGER")
VERSION = 1


def stamp(value: str) -> datetime:
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("timestamp must include timezone")
    return result


def money(value: Any) -> Decimal:
    x = D(str(value))
    if not x.is_finite():
        raise ValueError("nonfinite money")
    return x


def cents(value: Any) -> int:
    x = money(value)
    if x != x.to_integral_value() or not 1 <= x <= 99:
        raise ValueError("price must be an integer from 1 to 99 cents")
    return int(x)


def positive_int(value: Any) -> int:
    x = money(value)
    if x != x.to_integral_value() or x <= 0:
        raise ValueError("positive integer required")
    return int(x)


def fee(price_cents: int, n: int) -> Decimal:
    """Conservative configurable-style taker fee proxy used only in simulation."""
    p = D(price_cents) / 100
    return (D("0.07") * n * p * (1 - p)).quantize(D(".01"), rounding=ROUND_CEILING)


def cost(price_cents: int, n: int) -> Decimal:
    return D(price_cents * n) / 100 + fee(price_cents, n)


def bucket(ticker: str) -> str:
    return "weather" if ticker.startswith(("KXHIGH", "KXLOW", "KXRAIN", "KXSNOW",
                                          "KXTEMP", "KXWEATH", "KXHURR", "KXWIND")) else "other"


@dataclass(frozen=True)
class Policy:
    # Illustrative PAPER defaults. Private account values belong in a local file.
    starting_cash: Decimal = D("100")
    per_idea: Decimal = D("1")
    daily_loss: Decimal = D("5")
    weather: Decimal = D("5")
    other: Decimal = D("5")
    total: Decimal = D("10")
    freshness_seconds: int = 120
    min_price: int = 11
    max_price: int = 99
    max_spread: int = 3
    cooldown_seconds: int = 1800

    @classmethod
    def load(cls, raw: dict) -> "Policy":
        data = dict(raw)
        for field in ("starting_cash", "per_idea", "daily_loss", "weather", "other", "total"):
            if field in data:
                data[field] = money(data[field])
        for field in ("freshness_seconds", "min_price", "max_price", "max_spread", "cooldown_seconds"):
            if field in data:
                data[field] = positive_int(data[field])
        p = cls(**data)
        if min(p.starting_cash, p.per_idea, p.daily_loss, p.weather, p.other, p.total) <= 0:
            raise ValueError("risk amounts must be positive")
        if not 1 <= p.min_price <= p.max_price <= 99 or p.total > p.starting_cash:
            raise ValueError("invalid price or total cap")
        return p


@dataclass(frozen=True)
class Candidate:
    idea_id: str
    ticker: str
    side: str
    timestamp: str
    quote_timestamp: str
    resolution: str
    expiry: str
    bid: int
    ask: int
    ask_depth: int
    limit: int
    count: int
    probability: Decimal
    model_error_cents: Decimal
    source: str
    settlement_rule: str
    model: str
    post_only: bool
    macro_blackout: bool = False
    settlement_basis: str = ""
    base_rate: str = ""
    trade_plan: str = ""
    filter_review: str = "PASS"
    memory_review: str = "PASS"
    risk_review: str = "PASS"
    approve_borderline_cut: bool = False

    @classmethod
    def load(cls, raw: dict) -> "Candidate":
        values = dict(raw)
        values.pop("type", None)
        for field in ("bid", "ask", "limit"):
            values[field] = cents(values[field])
        for field in ("ask_depth", "count"):
            values[field] = positive_int(values[field])
        for field in ("probability", "model_error_cents"):
            values[field] = money(values[field])
        c = cls(**values)
        if c.side not in ("yes", "no") or not re.fullmatch(r"[A-Z0-9_-]+", c.ticker):
            raise ValueError("invalid market or side")
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", c.idea_id):
            raise ValueError("invalid idea ID")
        if not 0 < c.probability < 1 or not 0 <= c.model_error_cents <= 100:
            raise ValueError("invalid forecast or model error")
        for t in (c.timestamp, c.quote_timestamp, c.resolution, c.expiry):
            stamp(t)
        if type(c.post_only) is not bool or type(c.macro_blackout) is not bool:
            raise ValueError("boolean fields required")
        for review in (c.filter_review, c.memory_review, c.risk_review):
            if review not in ("PASS", "BORDERLINE", "HARD_BLOCK"):
                raise ValueError("invalid recorded review vote")
        if type(c.approve_borderline_cut) is not bool:
            raise ValueError("invalid paper cut approval")
        return c


@dataclass(frozen=True)
class Vote:
    seat: str
    verdict: str
    reason: str
    count: int | None = None


class Journal:
    """Append-only JSONL. Single controller only; no live account state."""
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.events: list[dict] = []
        if path.exists():
            for number, line in enumerate(path.read_text().splitlines(), 1):
                try:
                    event = json.loads(line)
                    if event["schema"] != VERSION or event["seq"] != number:
                        raise ValueError("bad event sequence")
                    self.events.append(event)
                except (ValueError, KeyError) as e:
                    raise ValueError(f"journal corrupt at line {number}") from e

    def append(self, event: str, timestamp: str, **fields: Any) -> dict:
        stamp(timestamp)
        if self.events and stamp(timestamp) < stamp(self.events[-1]["timestamp"]):
            raise ValueError("out of order event")
        row = dict(schema=VERSION, seq=len(self.events) + 1, event=event, timestamp=timestamp, **fields)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, default=str, sort_keys=True) + "\n")
            stream.flush()
        self.events.append(row)
        return row


class Desk:
    """HEAD coordinates SCOUT -> FILTER + MEMORY -> RISK -> EXECUTOR -> LOGGER.

    Candidates and later quote/settlement events are supplied by a replay source.
    No network, account credentials, API actions, orders, or fund transfers.
    """
    def __init__(self, journal: Journal, policy: Policy, lessons: list[dict] | None = None):
        self.journal, self.policy, self.lessons = journal, policy, lessons or []
        self.orders: dict[str, dict] = {}
        self.seen: set[str] = set()
        self.closed: list[dict] = []
        for event in journal.events:
            self._apply(event)

    def _apply(self, e: dict) -> None:
        k = e.get("idea_id")
        if e["event"] == "DECISION":
            self.seen.add(k)
        elif e["event"] == "PAPER_ORDER":
            self.orders[k] = dict(e, status="resting")
        elif e["event"] == "PAPER_FILL":
            self.orders[k].update(e, status="filled")
        elif e["event"] == "EXPIRE":
            self.orders[k]["status"] = "expired"
        elif e["event"] == "SETTLE":
            self.orders[k]["status"] = "settled"
            self.closed.append(e)

    def log(self, typ: str, ts: str, **fields: Any) -> dict:
        e = self.journal.append(typ, ts, **fields)
        self._apply(e)
        return e

    def active(self) -> list[dict]:
        return [o for o in self.orders.values() if o["status"] in ("resting", "filled")]

    def realized(self, ts: str) -> Decimal:
        day = stamp(ts).astimezone(TZ).date()
        return sum((money(e["pnl"]) for e in self.closed
                    if stamp(e["timestamp"]).astimezone(TZ).date() == day), D(0))

    def exposure(self, name: str | None = None) -> Decimal:
        return sum((money(o["reserved"]) for o in self.active()
                    if name is None or o["bucket"] == name), D(0))

    def scout(self, c: Candidate) -> Vote:
        p = self.policy
        now, quote, end, expiry = map(stamp, (c.timestamp, c.quote_timestamp, c.resolution, c.expiry))
        age = (now - quote).total_seconds()
        ttr = (end - now).total_seconds()
        fast = c.ticker.startswith(("KXBTC15M", "KXETH15M", "KXSOL15M"))
        if not (0 <= age <= p.freshness_seconds):
            return Vote("SCOUT", "HARD_BLOCK", "stale/future quote")
        if not now < expiry <= end or ttr < (300 if fast else 900):
            return Vote("SCOUT", "HARD_BLOCK", "invalid expiry or time-to-resolution")
        if c.macro_blackout or not p.min_price <= c.limit <= p.max_price:
            return Vote("SCOUT", "HARD_BLOCK", "blackout/price band")
        if c.bid >= c.ask or c.ask - c.bid > p.max_spread or c.ask_depth < c.count:
            return Vote("SCOUT", "HARD_BLOCK", "crossed/wide/thin quote")
        if c.ask - c.bid > 1 and not c.post_only:
            return Vote("SCOUT", "HARD_BLOCK", "maker preference")
        if c.post_only and c.limit >= c.ask:
            return Vote("SCOUT", "HARD_BLOCK", "post-only would cross")
        if not all(isinstance(x, str) and x.strip() for x in
                   (c.source, c.settlement_rule, c.model, c.base_rate, c.trade_plan)):
            return Vote("SCOUT", "HARD_BLOCK", "missing evidence, base rate or plan")
        if fast and not c.settlement_basis.strip():
            return Vote("SCOUT", "HARD_BLOCK", "missing crypto settlement basis")
        return Vote("SCOUT", "PASS", "mechanical snapshot complete")

    def filter(self, c: Candidate) -> Vote:
        # A probability must come from independent evidence. A replay records
        # provenance but cannot establish the truth of an externally supplied estimate.
        if c.model.lower().strip() in ("mid", "market", "market_mid", "book"):
            return Vote("FILTER", "HARD_BLOCK", "market price is not independent evidence")
        price = D(c.limit) / 100
        proxy = D(".07") * price * (1 - price)
        gross = c.probability - price
        net = gross - proxy
        hurdle = proxy + D(c.ask - c.bid) / 200 + c.model_error_cents / 100
        if net < 2 * proxy or gross <= hurdle:
            return Vote("FILTER", "HARD_BLOCK", "uncertainty/cost hurdle")
        return Vote("FILTER", c.filter_review, "recorded review plus mechanical uncertainty/cost check")

    def memory(self, c: Candidate) -> Vote:
        # Machine-readable lessons only. Never increases size or grants approval.
        for rule in self.lessons:
            if rule.get("status") != "ACTIVE":
                continue
            prefix = rule.get("ticker_prefix")
            limit = rule.get("max_entry_cents")
            side = rule.get("side")
            if not isinstance(prefix, str) or not prefix or type(limit) is not int or not 1 <= limit <= 99 or side not in (None, "yes", "no"):
                return Vote("MEMORY", "HARD_BLOCK", "unparsed active lesson")
            if c.ticker.startswith(prefix) and c.limit <= limit and side in (None, c.side):
                return Vote("MEMORY", "HARD_BLOCK", "matched active loss-pattern lesson")
        return Vote("MEMORY", c.memory_review, "recorded block-only review; no matching active lesson")

    def risk(self, c: Candidate) -> Vote:
        p = self.policy
        if self.realized(c.timestamp) <= -p.daily_loss:
            return Vote("RISK", "HARD_BLOCK", "daily loss stop")
        if any(o["ticker"] == c.ticker for o in self.active()):
            return Vote("RISK", "HARD_BLOCK", "duplicate/averaging-down exposure")
        for e in reversed(self.journal.events):
            if e["event"] == "PAPER_ORDER" and e["ticker"] == c.ticker and e["side"] == c.side:
                if (stamp(c.timestamp) - stamp(e["timestamp"])).total_seconds() < p.cooldown_seconds:
                    return Vote("RISK", "HARD_BLOCK", "ticker cooldown")
                break
        b = bucket(c.ticker)
        available_cash = p.starting_cash + sum((money(e["pnl"]) for e in self.closed), D(0))
        headroom = min(p.per_idea, getattr(p, b) - self.exposure(b),
                       p.total - self.exposure(), available_cash - self.exposure())
        count = c.count
        # Bound work even if invalid input proposes an unreasonable order size.
        if headroom <= 0:
            return Vote("RISK", "HARD_BLOCK", "no risk headroom", 0)
        count = min(count, int(headroom * 100 / c.limit))
        while count > 0 and cost(c.limit, count) > headroom:
            count -= 1
        if count == 0:
            return Vote("RISK", "HARD_BLOCK", "no risk headroom", 0)
        return Vote("RISK", c.risk_review, "size capped" if count < c.count else "risk caps satisfied", count)

    def evaluate(self, c: Candidate) -> dict:
        self.advance(c.timestamp)
        if c.idea_id in self.seen:
            return dict(event="DUPLICATE", idea_id=c.idea_id)
        votes = [self.scout(c)]
        if votes[-1].verdict == "PASS":
            votes.extend((self.filter(c), self.memory(c)))
        if len(votes) == 3 and all(v.verdict != "HARD_BLOCK" for v in votes):
            votes.append(self.risk(c))
        review_votes = votes[1:] if len(votes) == 4 else []
        passes = sum(v.verdict == "PASS" for v in review_votes)
        borderline = sum(v.verdict == "BORDERLINE" for v in review_votes)
        approved = len(review_votes) == 3 and (passes == 3 or
                    (passes == 2 and borderline == 1 and c.approve_borderline_cut))
        n = votes[-1].count if approved else 0
        if approved and borderline:
            # A one-contract order cannot be reduced by half; block it.
            n = min(n or 0, c.count // 2)
            if n <= 0:
                approved = False
        tally = "3/3" if approved and passes == 3 else "2/3-cut" if approved else "BLOCKED"
        result = self.log("DECISION", c.timestamp, idea_id=c.idea_id, ticker=c.ticker,
                          side=c.side, mode="paper", approved=approved, tally=tally,
                          paper_count=n if approved else 0,
                          quote={"bid": c.bid, "ask": c.ask, "timestamp": c.quote_timestamp},
                          evidence={"source": c.source, "settlement_rule": c.settlement_rule,
                                    "model": c.model, "probability": c.probability,
                                    "market_probability": D(c.ask)/100, "base_rate": c.base_rate,
                                    "model_error_cents": c.model_error_cents, "plan": c.trade_plan},
                          seat_trail=[dict(asdict(v), timestamp=c.timestamp) for v in votes])
        if approved:
            assert n and n <= c.count
            self.log("PAPER_ORDER", c.timestamp, idea_id=c.idea_id, ticker=c.ticker,
                     side=c.side, count=n, limit=c.limit, reserved=cost(c.limit, n),
                     bucket=bucket(c.ticker), expiry=c.expiry, resolution=c.resolution,
                     post_only=c.post_only, probability=c.probability,
                     market_probability=D(c.ask)/100,
                     reason="paper only; awaits subsequent quote; not a real order")
        return result

    def advance(self, ts: str) -> None:
        now = stamp(ts)
        if self.journal.events and now < stamp(self.journal.events[-1]["timestamp"]):
            raise ValueError("out of order input")
        for o in self.active():
            if o["status"] == "resting" and now >= stamp(o["expiry"]):
                self.log("EXPIRE", ts, idea_id=o["idea_id"], reason="paper expiry")

    def quote(self, raw: dict) -> None:
        ts = raw["timestamp"]
        now = stamp(ts)
        bid, ask = cents(raw["bid"]), cents(raw["ask"])
        depth = positive_int(raw["ask_depth"])
        if bid >= ask or raw["side"] not in ("yes", "no"):
            raise ValueError("invalid quote")
        self.advance(ts)
        for o in self.active():
            if o["status"] != "resting":
                continue
            k = o["idea_id"]
            if o["ticker"] == raw["ticker"] and o["side"] == raw["side"] and now > stamp(o["timestamp"]):
                # No optimistic fill-on-submit or maker rebate. Full-size touch is
                # only a simple conservative *proxy*, not proof of queue execution.
                if ask <= o["limit"] and depth >= o["count"]:
                    price = o["limit"] if o["post_only"] else ask
                    self.log("PAPER_FILL", ts, idea_id=k, ticker=o["ticker"],
                             count=o["count"], price=price, fee=fee(price,o["count"]),
                             reserved=cost(price,o["count"]), reason="simulated subsequent quote touch")

    def settle(self, raw: dict) -> None:
        ts = raw["timestamp"]
        now = stamp(ts)
        if raw["winning_side"] not in ("yes", "no"):
            raise ValueError("invalid settlement")
        self.advance(ts)
        for o in self.active():
            if o["ticker"] != raw["ticker"]:
                continue
            if now < stamp(o["resolution"]):
                raise ValueError("settlement before resolution")
            if o["status"] == "resting":
                self.log("EXPIRE", ts, idea_id=o["idea_id"], reason="unfilled at settlement")
            else:
                y = int(o["side"] == raw["winning_side"])
                pnl = D(o["count"] * y) - money(o["reserved"])
                self.log("SETTLE", ts, idea_id=o["idea_id"], ticker=o["ticker"], outcome=y,
                         pnl=pnl, probability=o["probability"], market_probability=o["market_probability"],
                         reason="provided replay outcome")

    def report(self) -> dict:
        rows = self.closed
        n = len(rows)
        def brier(key: str):
            return str(sum((money(r[key]) - r["outcome"]) ** 2 for r in rows) / n) if n else None
        return {"mode": "paper", "closed": n, "active": len(self.active()),
                "net_pnl": str(sum((money(r["pnl"]) for r in rows), D(0))),
                "brier_model": brier("probability"), "brier_market": brier("market_probability"),
                "warnings": ["simulation only; no proof of live fills or profitability",
                             "small samples are not promotion evidence"]}
