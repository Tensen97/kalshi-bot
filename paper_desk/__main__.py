"""Read replay events; never reaches a broker or an exchange."""
import argparse
import json
from pathlib import Path
from .desk import Candidate, Desk, Journal, Policy, stamp


def main():
    parser = argparse.ArgumentParser(description="AION offline paper desk")
    parser.add_argument("--input", type=Path, required=True, help="JSONL replay, chronological")
    parser.add_argument("--journal", type=Path, required=True, help="paper-only append-only log")
    parser.add_argument("--policy", type=Path, help="local paper policy JSON")
    parser.add_argument("--lessons", type=Path, help="local validated memory rules JSON")
    args = parser.parse_args()
    policy = Policy.load(json.loads(args.policy.read_text())) if args.policy else Policy.load({})
    lessons = json.loads(args.lessons.read_text()) if args.lessons else []
    if not isinstance(lessons,list):
        parser.error("lessons must be a JSON array")
    if args.input.resolve() == args.journal.resolve():
        parser.error("input and journal must be different")
    if args.journal.exists() and args.journal.stat().st_size:
        parser.error("use a fresh journal for a replay; do not replay into an existing journal")
    engine = Desk(Journal(args.journal), policy, lessons)
    previous = None
    for number, line in enumerate(args.input.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
            current = stamp(obj["timestamp"])
            if previous and current < previous:
                raise ValueError("replay timestamps must be chronological")
            previous = current
            kind = obj.get("type")
            if kind == "candidate":
                engine.evaluate(Candidate.load(obj))
            elif kind == "quote":
                engine.quote(obj)
            elif kind == "settle":
                engine.settle(obj)
            else:
                raise ValueError("unknown event type")
        except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
            parser.error(f"line {number}: {exc}")
    print(json.dumps(engine.report(), indent=2))


if __name__ == "__main__":
    main()
