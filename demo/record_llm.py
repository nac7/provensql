"""Record real LLM-judge verdicts for the booth's offline LLM-race panel.

The booth runs offline, so Act 4 replays recorded judgments. This script is
the only thing that may write demo/llm_cache.json: every entry is a real model
response to the same prompt the evaluation uses (eval/baselines.py), stamped
with the model id and the UTC time it was recorded. Never hand-edit the cache.

  python demo/record_llm.py --openai-model gpt-5          # needs OPENAI_API_KEY
  python demo/record_llm.py --anthropic-model <model-id>  # needs ANTHROPIC_API_KEY

Each call records one verdict per scenario marked "judge": true. Re-running
overwrites the entries for that model.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from eval.baselines import make_llm_judge, make_openai_judge  # noqa: E402

CACHE = HERE / "llm_cache.json"


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--openai-model")
    g.add_argument("--anthropic-model")
    args = ap.parse_args()

    if args.openai_model:
        model, judge = args.openai_model, make_openai_judge(args.openai_model)
    else:
        model, judge = args.anthropic_model, make_llm_judge(args.anthropic_model)

    scenarios = json.loads((HERE / "scenarios.json").read_text(encoding="utf-8"))
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}

    for s in scenarios:
        if not s.get("judge"):
            continue
        verdict = judge(s["base"], s["head"])
        if verdict.startswith("ERROR:"):
            print(f"{s['id']}: {verdict} -- not recorded", file=sys.stderr)
            continue
        cache[f"{s['base']}||{s['head']}"] = {
            "verdict": verdict,
            "model": model,
            "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "note": "Recorded response, replayed offline (demo/record_llm.py).",
        }
        print(f"{s['id']}: {verdict}")

    CACHE.write_text(json.dumps(cache, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
