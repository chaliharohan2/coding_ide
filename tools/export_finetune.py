"""Turn the IDE's interaction log into a fine-tuning dataset.

Every request the assistant handles is logged in .ide_history/interactions.jsonl
(full prompt + every step). This script keeps the good ones and writes them in
the standard chat format ({"messages": [...]}) that LoRA/SFT tools accept
(TRL, Unsloth, LLaMA-Factory, axolotl...).

"Good" = finished (done/answer), not undone, and not thumbs-down.

    python tools/export_finetune.py                      # -> finetune.jsonl
    python tools/export_finetune.py --out data.jsonl --only-liked
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from ide import config  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--history", default=str(config.HISTORY_DIR))
    ap.add_argument("--out", default="finetune.jsonl")
    ap.add_argument("--only-liked", action="store_true", help="keep only changes with a thumbs-up")
    args = ap.parse_args()

    hist = Path(args.history)
    log = hist / "interactions.jsonl"
    if not log.exists():
        sys.exit(f"No interactions logged yet at {log}")

    changes = {}
    for p in (hist / "changes").glob("*.json"):
        c = json.loads(p.read_text(encoding="utf-8"))
        changes[c["id"]] = c

    kept = skipped = 0
    with open(args.out, "w", encoding="utf-8") as out:
        for line in log.read_text(encoding="utf-8").splitlines():
            rec = json.loads(line)
            change = changes.get(rec["change_id"])
            good = rec["outcome"] in ("done", "answer")
            if change:
                good = good and change["status"] == "applied" and change.get("feedback") != "down"
                if args.only_liked:
                    good = good and change.get("feedback") == "up"
            elif args.only_liked:
                good = False
            if not good:
                skipped += 1
                continue
            out.write(json.dumps({"messages": rec["messages"]}) + "\n")
            kept += 1
    print(f"wrote {kept} conversations to {args.out} (skipped {skipped})")


if __name__ == "__main__":
    main()
