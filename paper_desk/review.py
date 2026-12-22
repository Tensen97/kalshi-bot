"""Post-session review. Generates only candidate lessons; never changes policy."""
import argparse
import json
from collections import Counter, defaultdict
from decimal import Decimal as D
from pathlib import Path
from .desk import Journal


def review(journal: Journal) -> dict:
    orders = {e["idea_id"]: e for e in journal.events if e["event"] == "PAPER_ORDER"}
    blocked = Counter(v["reason"] for e in journal.events if e["event"]=="DECISION" and not e["approved"]
                      for v in e["seat_trail"] if v["verdict"] != "PASS")
    settled = [e for e in journal.events if e["event"]=="SETTLE"]
    bands = defaultdict(list)
    for e in settled:
        order = orders[e["idea_id"]]
        bands[(order["bucket"], (order["limit"]//20)*20)].append(D(str(e["pnl"])))
    candidates = []
    for (bucket, band), pnl in sorted(bands.items()):
        losses = sum(x<0 for x in pnl)
        winners = sum(x>0 for x in pnl)
        if losses:
            candidates.append({"status":"CANDIDATE","bucket":bucket,
                               "entry_band_cents":[max(1,band),min(99,band+19)],
                               "sample":len(pnl),"losses_observed":losses,
                               "winners_observed":winners,"net_pnl":str(sum(pnl)),
                               "reason":"hypothesis only; validate on unseen data before any rule activation"})
    return {"settled":len(settled), "net_pnl":str(sum((D(str(e["pnl"])) for e in settled),D(0))),
            "blocked_reasons":dict(blocked), "candidate_lessons":candidates,
            "mode":"paper", "policy_modified":False}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("journal",type=Path)
    args=p.parse_args()
    if not args.journal.is_file():
        p.error("journal missing")
    print(json.dumps(review(Journal(args.journal)),indent=2))

if __name__=="__main__":
    main()
