"""Local demo server for provensql (SIGMOD 2027 demonstration).

A thin viewer over the existing engines -- it adds NO equivalence logic. Each
request dispatches to one of three engines and returns a unified verdict shape
the front-end renders:

  * query  -> provensql.compare.compare        (Stage 0-4: proof + counterexample)
  * fp     -> provensql.precision.fp_equivalent (IEEE-754 disproof with witness)
  * error  -> provensql.error_semantics.error_equivalent (ERROR/NULL/value lattice)

Runs fully offline: scenarios and the LLM-judge responses are bundled as static
JSON, so a booth needs no network. Start with `python -m demo.app`.
"""
import json
import re
from fractions import Fraction
from pathlib import Path

import numpy as np
import z3
from flask import Flask, jsonify, request, send_from_directory
from sqlglot import exp

from provensql.compare import compare
from provensql.precision import _parse_scalar, fp_equivalent
from provensql.error_semantics import error_equivalent

HERE = Path(__file__).resolve().parent
# Disproving under IEEE-754 is fast, but give the solver headroom so a booth run
# reliably lands on DIVERGENT rather than a timeout abstention.
FP_TIMEOUT_MS = 20000
# Keep witnesses to everyday magnitudes so attendees see ordinary numbers, not
# subnormals or near-overflow values. Reported with every FP verdict.
BOOTH_RANGE = (0.01, 1000.0)
# (seed, timeout_ms) attempts per width; index False = Float32, True = Float64.
FP_SEED_PORTFOLIO = {
    False: [(0, FP_TIMEOUT_MS)],
    True: [(1, 4000), (2, 4000), (0, 12000)],
}

app = Flask(__name__, static_folder=None)

SCENARIOS = json.loads((HERE / "scenarios.json").read_text(encoding="utf-8"))
LLM_CACHE = json.loads((HERE / "llm_cache.json").read_text(encoding="utf-8"))

# EQUIVALENT-family verdicts render green; divergences red; abstention amber.
GOOD = {"EQUIVALENT", "EQUIVALENT_FP", "EQUIVALENT_ERR"}
BAD = {"DIFFERENT", "DIVERGENT", "SCHEMA_CHANGE"}


def _kind(verdict):
    if verdict in GOOD:
        return "good"
    if verdict in BAD:
        return "bad"
    return "unknown"


def _run_query(base, head):
    v = compare(base, head)
    return {
        "engine": "query",
        "verdict": v.type.value,
        "reason": v.reason,
        "assumptions": list(v.assumptions),
        "witness": v.witness or None,
        "reason_code": v.reason_code or None,
    }


_WITNESS_RE = re.compile(r"^\s*(-?[0-9.]+)\*\(2\*\*(-?\d+)\)\s*$")
_NP_BINARY = {exp.Add: np.add, exp.Sub: np.subtract, exp.Mul: np.multiply, exp.Div: np.divide}


def _exact_value(text, dtype):
    """Z3 prints FP model values as 'm*(2**e)'; rebuild the exact value."""
    m = _WITNESS_RE.match(str(text))
    if m:
        mant, e = Fraction(m.group(1)), int(m.group(2))
        return dtype(float(mant * (Fraction(2) ** e)))
    return dtype(float(text))


def _np_eval(node, env, dtype):
    """Evaluate the same scalar fragment precision.compile_fp accepts, in numpy
    at the solver's width: every intermediate result is rounded to `dtype`."""
    if isinstance(node, exp.Paren):
        return _np_eval(node.this, env, dtype)
    if isinstance(node, exp.Column):
        return env[node.name]
    if isinstance(node, exp.Literal):
        return dtype(float(node.this))
    if isinstance(node, exp.Neg):
        return dtype(-_np_eval(node.this, env, dtype))
    for cls, op in _NP_BINARY.items():
        if isinstance(node, cls):
            return dtype(op(_np_eval(node.this, env, dtype), _np_eval(node.expression, env, dtype)))
    raise ValueError(f"cannot re-execute {type(node).__name__}")


def _reexecute(base, head, witness, dtype):
    """Independently re-run both expressions at the witness (numpy, not Z3)."""
    env = {k: _exact_value(v, dtype) for k, v in witness.items()}
    with np.errstate(all="ignore"):
        lhs = _np_eval(_parse_scalar(base), env, dtype)
        rhs = _np_eval(_parse_scalar(head), env, dtype)
    differ = not (lhs == rhs or (np.isnan(lhs) and np.isnan(rhs)))
    return differ, repr(float(lhs)), repr(float(rhs))


def _run_fp(base, head, width=32):
    sort, dtype, label = ((z3.Float64(), np.float64, "Float64 (DOUBLE)") if width == 64
                          else (z3.Float32(), np.float32, "Float32 (FLOAT)"))
    # Bit-blasted FP solve time depends heavily on the solver's random seed
    # (measured: one rewrite takes 0.4 s under one seed and >60 s under another,
    # repeatably). A fixed seed portfolio with short budgets keeps the booth fast
    # and deterministic. Seeds only change search order, never the answer: any
    # DIVERGENT is a real model, re-executed in numpy below.
    verdict, witness = "UNKNOWN", None
    for seed, budget in FP_SEED_PORTFOLIO[width == 64]:
        z3.set_param("smt.random_seed", seed)
        z3.set_param("sat.random_seed", seed)
        verdict, witness = fp_equivalent(base, head, sort=sort, timeout_ms=budget,
                                         input_range=BOOTH_RANGE)
        if verdict != "UNKNOWN":
            break
    reexec = None
    if verdict == "DIVERGENT":
        differ, lhs, rhs = _reexecute(base, head, witness, dtype)
        reexec = {"base": lhs, "head": rhs, "confirmed": differ}
        if not differ:  # never show a divergence numpy cannot reproduce
            verdict, witness = "UNKNOWN", None
        else:  # decimal that round-trips exactly (every float32 is exact as a double)
            witness = {k: repr(float(_exact_value(v, dtype))) for k, v in witness.items()}
    reason = {
        "DIVERGENT": "Real-number-valid, but the two expressions round to different IEEE-754 results "
                     "(witness re-executed in numpy at the same width).",
        "EQUIVALENT_FP": "Proven equal for all finite floating-point inputs.",
        "UNKNOWN": "Not resolved (solver budget, or witness not reproduced) -- honest abstention.",
    }.get(verdict, "")
    return {"engine": "fp", "verdict": verdict, "reason": reason,
            "assumptions": [f"inputs are 0 or {BOOTH_RANGE[0]:g} <= |x| <= {BOOTH_RANGE[1]:g} (everyday magnitudes)",
                            f"{label} model, round-to-nearest-even"],
            "witness": witness, "reexecuted": reexec if verdict == "DIVERGENT" else None}


def _run_error(base, head):
    verdict, witness = error_equivalent(base, head)
    reason = {
        "DIFFERENT": "The two expressions differ on ERROR vs NULL vs value for some input.",
        "EQUIVALENT_ERR": "Identical outcome (ERROR / NULL / value) on every input.",
        "UNKNOWN": "Outside the modeled error fragment -- honest abstention.",
    }.get(verdict, "")
    return {"engine": "error", "verdict": verdict, "reason": reason,
            "assumptions": [], "witness": witness}


ENGINES = {"query": _run_query, "fp": _run_fp, "error": _run_error}


@app.get("/")
def index():
    return send_from_directory(HERE, "index.html")


@app.get("/scenarios")
def scenarios():
    return jsonify(SCENARIOS)


@app.post("/run")
def run():
    data = request.get_json(force=True)
    engine = data.get("engine", "query")
    base = (data.get("base") or "").strip()
    head = (data.get("head") or "").strip()
    if engine not in ENGINES:
        return jsonify({"error": f"unknown engine '{engine}'"}), 400
    if not base or not head:
        return jsonify({"error": "both base and head are required"}), 400
    try:
        if engine == "fp":
            result = _run_fp(base, head, width=int(data.get("width") or 32))
        else:
            result = ENGINES[engine](base, head)
    except Exception as e:  # a demo should surface engine errors, not 500 silently
        return jsonify({"engine": engine, "verdict": "ERROR", "reason": str(e),
                        "assumptions": [], "witness": None, "kind": "bad"})
    result["kind"] = _kind(result["verdict"])
    return jsonify(result)


@app.post("/judge")
def judge():
    data = request.get_json(force=True)
    base = (data.get("base") or "").strip()
    head = (data.get("head") or "").strip()
    by_model = LLM_CACHE.get(f"{base}||{head}") or {}
    judgments = [{"model": m, **e} for m, e in sorted(by_model.items())]
    if not judgments:
        return jsonify({"judgments": [], "note": "No recorded judgment for this pair. "
                        "Record real ones with demo/record_llm.py.", "source": "cached"})
    return jsonify({"judgments": judgments, "source": "cached"})

if __name__ == "__main__":
    # Single-threaded: the FP seed portfolio sets Z3's process-global seed.
    app.run(host="127.0.0.1", port=5000, debug=False, threaded=False)
