# provensql showcase

What a sound checker returns that a bare verdict doesn't: evidence. It proves
the safe edits, catches the traps with an executable witness, flips its verdict
with the declared schema, and refuses rather than guesses. Every block below is
real output from:

```
python demo/showcase.py          # provensql only
python demo/showcase.py --llm    # add an OpenAI judge column (needs OPENAI_API_KEY)
```

## The one-screen summary

| SQL edit | provensql | Evidence it returns |
|---|---|---|
| Reorder `AND` conjuncts | **EQUIVALENT** | proof, with its assumptions |
| `COALESCE(x,…)` → `CASE` | **EQUIVALENT** | proof, with its assumptions |
| `COUNT(dept)` → `COUNT(*)` | **DIFFERENT** | witness: a table with a `NULL` row |
| `a > 1` → `a >= 1` | **DIFFERENT** | witness: a row with `a = 1` |
| add `DISTINCT` | **DIFFERENT** | witness: a duplicate row |
| `LEFT JOIN` → `JOIN` (no catalog) | **DIFFERENT** | witness: an order with no matching customer |
| `LEFT JOIN` → `JOIN` (+ catalog) | **EQUIVALENT** | proof; prints the FK/`UNIQUE` it used |
| window-function change | **UNKNOWN** | reason code (out of fragment) |

The safe edits and the traps can look alike at a glance. An LLM judge may
label them correctly — on the real edits we tested, `gpt-5` and
`claude-opus-5` agreed with provensql on every pair provensql decided — but a
label is all it returns. provensql returns something you can check: a proof
that states its assumptions, an instance you can replay in any SQL engine, or
an explicit refusal. Add `--llm` above to see a judge's answers next to these.
See [../docs/evaluation.md](../docs/evaluation.md) for coverage and limits.

## The trap: `COUNT(col)` vs `COUNT(*)`

It's easy to read this as "just counting rows." It isn't —
`COUNT(dept)` skips `NULL`s. provensql manufactures the exact instance that
breaks it:

```
COUNT(col) -> COUNT(*)   [classic trap]
  before: SELECT COUNT(dept) AS c FROM emp
  after : SELECT COUNT(*)    AS c FROM emp
  --> provensql: DIFFERENT
        witness: instance 'with_null_row'
            emp(dept) = { 'dept_0', 'dept_1', 'dept_2', 'dept_0', NULL }
            base  (COUNT(dept)) -> 4
            head  (COUNT(*))    -> 5
```

## Verdict flips with the schema: `LEFT JOIN` → `JOIN`

The *same* edit is unsafe in general and safe under an FK — and provensql says
which, printing the constraint it relied on:

```
LEFT JOIN -> JOIN, no catalog
  before: SELECT orders.id FROM orders LEFT JOIN customers ON orders.customer_id = customers.id
  after : SELECT orders.id FROM orders JOIN      customers ON orders.customer_id = customers.id
  --> provensql: DIFFERENT
        witness: an order whose customer_id matches no customer
                 base -> 4 rows, head -> 0 rows

LEFT JOIN -> JOIN, WITH catalog (demo/orders_catalog.yml)
  --> provensql: EQUIVALENT
        assuming: orders.customer_id is NOT NULL with a foreign key to
                  customers.id (declared UNIQUE) per catalog -- every row
                  always finds exactly one match, so LEFT JOIN and INNER
                  JOIN are identical here
```

## Honest refusal: out of fragment

```
Window-function change
  before: SELECT ROW_NUMBER() OVER (ORDER BY a) AS rn FROM t
  after : SELECT RANK()       OVER (ORDER BY a) AS rn FROM t
  --> provensql: UNKNOWN  (base_unsupported_window_function)
```

No guess. `UNKNOWN` with a reason code is the designed-for outcome when a query
falls outside what provensql can decide soundly.

## Interactive booth demo (`app.py`)

The static tour above is scripted; `app.py` is the **interactive** version built
for the SIGMOD demonstration (see [../docs/sigmod2027_demo_outline.md](../docs/sigmod2027_demo_outline.md)
and [../docs/demo_ui_scope.md](../docs/demo_ui_scope.md)). It is a thin local web
viewer over the existing engines — it adds no equivalence logic — and runs fully
offline.

```
pip install -e ".[demo]"     # adds Flask
python -m demo.app           # serve on http://127.0.0.1:5000
```

Attendees pick a scenario and press **Check equivalence**. The four acts:

1. **Prove, disprove, abstain** — proofs, `DIFFERENT` with a replayable witness
   (`COUNT(dept)` vs `COUNT(*)`, `a > 1` vs `a >= 1`), a `SCHEMA_CHANGE`, and an
   out-of-fragment `UNKNOWN` with its reason code (engine: `compare`).
2. **The exact-real blind spot** — `compare` proves `(a+b)+c = a+(b+c)` and prints
   that it modeled numbers as exact reals; the precision engine then disproves
   the same rewrite at Float32 and Float64 (DOUBLE) on everyday-magnitude inputs.
   Every divergence is re-executed in numpy at the same width before it is
   shown; a witness numpy cannot reproduce is downgraded to `UNKNOWN`.
3. **Runtime errors** — CALCITE-7145 and the `a/b` → `SAFE_DIVIDE` refactor
   (engine: `error` lattice).
4. **Prover vs LLM judge** — the same pair to provensql and an LLM judge. The
   booth is offline, so judge verdicts are replayed from real recorded calls.

### Recording LLM verdicts

`llm_cache.json` may only be written by `record_llm.py`, which calls a real model
with the evaluation's own judge prompt (`eval/baselines.py`) and stamps each
entry with the model id and UTC time. Never hand-edit it. Pairs with no
recording show "No recorded judgment".

```
python demo/record_llm.py --openai-model gpt-5          # needs OPENAI_API_KEY
python demo/record_llm.py --anthropic-model <model-id>  # needs ANTHROPIC_API_KEY
```

### Deep links

`http://127.0.0.1:5000/?s=<scenario id>&run=1` opens a scenario and runs it,
which is useful for jumping between acts and for capturing figures, e.g.
`?s=assoc64&run=1`.

### Notes on the precision engine at the booth

- Inputs are bounded to `0` or `0.01 <= |x| <= 1000` (`BOOTH_RANGE` in `app.py`)
  so witnesses are ordinary numbers; the bound is printed with every verdict.
- Bit-blasted FP solve time depends heavily on Z3's random seed (one Float64
  disproof: 0.4 s under one seed, >60 s under another, repeatably). The app
  tries a fixed seed portfolio with short budgets (`FP_SEED_PORTFOLIO`). Seeds
  change only search order, never what counts as a witness.
- The server runs single-threaded because the seed is process-global in Z3.

