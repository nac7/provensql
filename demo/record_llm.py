"""Record real LLM-judge verdicts for the booth's offline LLM-race panel.

The booth runs offline, so Act 4 replays recorded judgments. This script is
the only thing that may write demo/llm_cache.json: every entry is a real model
response to the same prompt the evaluation uses (eval/baselines.py), stamped
with the model id and the UTC time it was recorded. Never hand-edit the cache.

  python demo/record_llm.py --openai-model gpt-5          # needs OPENAI_API_KEY
  python demo/record_llm.py --anthropic-model <model-id>  # needs ANTHROPIC_API_KEY

Each run asks the model once per distinct SQL pair among scenarios marked
"judge": true and stores the answer under that pair and model, so verdicts
from several models sit side by side. Re-running a model overwrites only that
model's entries.

Cache layout: {"<base>||<head>": {"<model>": {"verdict", "recorded_at", "note"}}}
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
    # Older single-model layout {pair: {"verdict", "model", ...}}: nest it by model.
    for key, entry in list(cache.items()):
        if "model" in entry and "verdict" in entry:
            m = entry.pop("model")
            cache[key] = {m: entry}

    asked = set()
    for s in scenarios:
        key = f"{s['base']}||{s['head']}"
        if not s.get("judge") or key in asked:
            continue
        asked.add(key)
        verdict = judge(s["base"], s["head"])
        if verdict.startswith("ERROR:"):
            print(f"{s['id']}: {verdict} -- not recorded", file=sys.stderr)
            continue
        cache.setdefault(key, {})[model] = {
            "verdict": verdict,
            "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "note": "Recorded response, replayed offline (demo/record_llm.py).",
        }
        print(f"{s['id']}: {verdict}")

    CACHE.write_text(json.dumps(cache, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
