"""Read-only exit plan helpers for paper replay, no exchange integration."""
from decimal import Decimal, ROUND_HALF_UP


def tiered_plan(entry_cents: int, count: int, peak_bid_cents: int | None = None) -> dict:
    if type(entry_cents) is not int or not 1 <= entry_cents <= 99 or type(count) is not int or count < 1:
        raise ValueError("invalid paper position")
    target = int((Decimal(entry_cents) + Decimal("0.50") * (100-entry_cents)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP))
    target = min(98, max(12, target))
    if peak_bid_cents is not None and not 1 <= peak_bid_cents <= 99:
        raise ValueError("invalid peak bid")
    return {"tier1_count": count//2 if count >= 2 else 1, "tier1_target_cents": target,
            "runner_count": count-count//2 if count >= 2 else 0,
            "runner_floor_cents": max(entry_cents, peak_bid_cents-15) if peak_bid_cents is not None else None,
            "mode": "paper_plan_only"}
