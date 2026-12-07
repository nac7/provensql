# provensql: Sound, Catalog-Aware Detection of Behavior-Changing SQL Edits

**Nachiket Lele**, Independent Researcher · ORCID [0009-0000-7932-0952](https://orcid.org/0009-0000-7932-0952)

**Preprint, version 3, December 2026.** DOI: [10.5281/zenodo.21853966](https://doi.org/10.5281/zenodo.21853966).
All numbers below are reproducible from the harness in `mining/` and `eval/`;
see §9.

> **Correction notice (version 3).** Earlier versions described the 213-pair
> evaluation sample as hand-labeled and reported that an LLM judge (gpt-5)
> made 2 false `EQUIVALENT` calls against provensql's 0. Both statements were
> inaccurate. The labels were produced by LLM labeling agents and were not
> verified by a human; three of them are wrong. The two pairs behind the gpt-5
> count are pairs on which provensql abstains, so that count rests on the
> labels alone, and on every pair provensql decides, the LLM judges agree with
> it. This version corrects the abstract and §§1, 2, 5, 6 and 9, drops the title's subtitle ("and
> Why LLMs Can't Be Trusted To Do It"), and fixes an author name in reference
> [2]. The tool, the mutation study, and the other results are unchanged.
> Details: "Changes in this version" at the end.

---

## Abstract

Data engineers change production SQL constantly, and the reviewer's question is
always the same: *does this edit change the result?* Getting it wrong in one
direction — approving an edit that silently alters output — turns a review into
a regression. Manual inspection misses NULL- and join-semantics corner cases,
and Large Language Models, now widely used as ad-hoc equivalence oracles,
return a verdict that a reviewer has no way to check. We present
**provensql**, an open-source tool that decides SQL edit-safety *soundly*: it
returns `EQUIVALENT` only with a proof, `DIFFERENT` only with a concrete
database instance on which the queries diverge, and otherwise abstains
(`UNKNOWN`) rather than guess. Soundness — never a false `EQUIVALENT` under
the semantics it states — is enforced structurally and defended at runtime by
a cross-engine backstop that downgrades any proof its counterexample search can
refute. Across 511 equivalence-breaking mutations of real queries provensql
certifies **none** as equivalent, a Clopper–Pearson 95% upper bound of
**0.58%** on its false-`EQUIVALENT` rate on that distribution. On a 213-pair
sample of real edits it decides 10.8%; its verdicts there agree with
LLM-generated reference labels on 20 of 23, and on the other three it shows,
with checkable evidence, that the labels are wrong. LLM judges (OpenAI gpt-5,
Anthropic claude-opus-5) cover far more of the sample and agree with provensql
wherever it decides: the difference this paper documents is evidence, not
accuracy. We also characterize, honestly, where provensql does *not* apply: on the standard
Calcite/Cosette equivalence benchmarks it proves ~0.4%, because those sets
target aggregation and subquery rewrites outside its constraint-aware
conjunctive fragment. That negative result delineates the tool's niche —
production *change review*, not general query optimization — and yields a
concrete roadmap.

---

## 1. Introduction

A one-line change to a production query — `LEFT JOIN`→`JOIN`, `COUNT(x)`→
`COUNT(*)`, a moved `WHERE` predicate, a flipped `CASE` — either preserves the
result on every database instance or it does not. The reviewer must decide
which, and the cost of the two mistakes is asymmetric. Flagging a safe edit as
risky wastes time; **approving an unsafe edit as safe ships a silent data
regression** that surfaces days later in a dashboard or a downstream model.

Two things answer this question today, and neither gives the reviewer
something to check:

- **Manual review** relies on a human tracking three-valued NULL logic, bag vs.
  set semantics, and outer-join row multiplicities in their head. These are
  exactly the cases people get wrong.
- **LLM judges.** Asking a capable model "are these two queries equivalent?" is
  now common practice, and current models are good at it (§5.4). But the answer
  is a label. When it is wrong in the expensive direction — calling a behavior
  change equivalent — nothing in the answer reveals that, and a reviewer who
  trusts it ships the regression.

There is a rich literature on *proving* SQL equivalence — Cosette/HoTTSQL [1],
EQUITAS [2], SPES [3], WeTune [4] — but it targets the query-*optimization*
setting: proving that aggregation and subquery rewrites preserve results, often
under bag semantics. Production change review is a different distribution of
edits and a different set of practical requirements: verdicts a reviewer can
act on (a witness, not just a boolean), reasoning about the integrity
constraints a real schema declares, and — above all — a hard guarantee against
the false-positive that ends trust.

**provensql** targets that setting. It is explicitly *not* a new decision
procedure — the proving frontier (QED [5], VeriEQL [6]) is well ahead on that
axis (§6). Its contributions are a tool, a safety study, and an engineering
pattern:

1. **A sound-by-construction edit-safety checker** for the constraint-aware
   conjunctive fragment, with four actionable verdicts (`EQUIVALENT`,
   `DIFFERENT`, `SCHEMA_CHANGE`, `UNKNOWN`). Soundness is structural, not
   conventional: `DIFFERENT` cannot be constructed without a witness, and
   `EQUIVALENT` only ever comes from a proof (§4.1).
2. **Executable, replayable witnesses.** Every `DIFFERENT` ships the database
   instance, run in DuckDB, on which the queries diverge — a reviewer artifact,
   not a claim (§4.2).
3. **Catalog-aware refactor proofs** — `LEFT`↔`INNER`, `DISTINCT` elimination,
   `WHERE`↔`ON` pushdown, join reordering — each justified by declared
   `NOT NULL`/`UNIQUE`/`FK` and each printing the assumption it relied on (§4.4).
4. **A runtime soundness backstop**: the invariant "the SMT proof engine and the
   counterexample engine must never contradict" is promoted from a test to a
   shipped runtime check, so a bug in our own prover degrades coverage, never
   soundness (§4.5). We are not aware of a prior sound checker that ships this.
5. **A comparison with LLM judges** — the oracle practitioners actually use —
   on the same real edits (§5.4). Two current models agree with provensql on
   every pair it decides and cover far more pairs; we report this plainly and
   locate provensql's value in checkable evidence rather than accuracy.
6. **An adversarial, honest evaluation** — a labeled real-world sample (with
   the labels' provenance and errors reported), coverage ceiling, mutation
   testing with a statistical soundness bound, and a negative benchmark-scope
   result — including reporting the recall we *lost* to remove an unsound
   dependency (§5).

## 2. A motivating example

Consider a change that swaps a counted column for `COUNT(*)`:

```sql
-- before
SELECT COUNT(dept) AS c FROM emp
-- after
SELECT COUNT(*)    AS c FROM emp
```

It is tempting to read these as equivalent — "it's just counting rows." They
are not: `COUNT(dept)` skips rows where `dept` is `NULL`, while
`COUNT(*)` counts them. provensql's counterexample search constructs an `emp`
instance containing a `NULL`-`dept` row and returns `DIFFERENT`, reporting the
exact instance — base returns `4`, head returns `5` — as a replayable witness.
The reviewer sees what breaks, not a verdict to trust on faith.

Whether an edit is safe often depends on the schema. Consider replacing an
outer join with an inner one:

```sql
-- before
SELECT orders.id FROM orders LEFT JOIN customers ON orders.customer_id = customers.id
-- after
SELECT orders.id FROM orders JOIN customers ON orders.customer_id = customers.id
```

These are equivalent *iff* every `orders.customer_id` matches exactly one
`customers.id`. Given no catalog, provensql cannot assume that: it finds an
instance with an order whose `customer_id` matches no customer and returns
`DIFFERENT` with that witness. Given a catalog declaring `orders.customer_id`
`NOT NULL` with a foreign key to the `UNIQUE` `customers.id`, the *same* pair is
proven `EQUIVALENT`, and the verdict prints the constraint it relied on. A
single edit thus flips from `DIFFERENT` to `EQUIVALENT` as the declared schema
changes — and the assumption is always on the record.

## 3. Design goals

- **Soundness is non-negotiable and one-directional.** A false `DIFFERENT`
  costs review time; a false `EQUIVALENT` ships a regression. The entire tool
  is organized to make the latter impossible, and the entire evaluation to try
  to elicit it.
- **Abstention is a first-class outcome.** `UNKNOWN` with a reason code is the
  designed-for failure mode, not an embarrassment. Coverage is a dial we turn
  up only when we can do so soundly.
- **Verdicts must be actionable.** A `DIFFERENT` carries a runnable witness; an
  `EQUIVALENT` carries the assumptions it depended on. Both are machine-readable
  (§8).

## 4. Approach

### 4.1 Verdicts and the soundness contract

provensql returns one of four verdicts:

| Verdict | Meaning | Backed by |
|---|---|---|
| `EQUIVALENT` | same output on **every** instance | a proof (canonical or SMT) |
| `SCHEMA_CHANGE` | output columns differ in name/order/type | static comparison |
| `DIFFERENT` | outputs diverge on some instance | an executed witness |
| `UNKNOWN` | outside the decidable fragment | explicit refusal + reason code |

The contract is enforced in the type, not by discipline: the constructor for
`DIFFERENT` raises unless given a non-empty witness, and no stage below the
counterexample search can produce one; `EQUIVALENT` is only ever emitted by a
stage that produced a proof.

### 4.2 Pipeline

```
parse (S0) → canonicalize (S1) → canonical match?      → EQUIVALENT
                               → schema differs?        → SCHEMA_CHANGE
                               → SMT proof (S3)          → EQUIVALENT
                               → counterexample (S4)     → DIFFERENT
                               → otherwise               → UNKNOWN
```

- **Stage 0 (parse + fragment check).** Refuses anything outside a supported
  fragment — window functions, recursive CTEs, nested `ARRAY`/`STRUCT` types,
  nondeterministic functions, DML/DDL/scripting — each with a machine-readable
  reason code. Refusing loudly here is what keeps the downstream stages sound.
- **Stage 1 (canonicalize).** Applies only *semantics-preserving* transforms:
  identifier qualification plus the renderer's normalization (whitespace,
  casing, quoting). Notably it does **not** run a general simplifier — see §5.5
  for why that decision was forced by a bug the harness caught.
- **Stage 2 (canonical match).** If both queries render to the same canonical
  string, they are equivalent. Sound precisely because Stage 1 is
  semantics-preserving.
- **Stage 3 (SMT proof).** Proves equivalence of the conjunctive fragment:
  scalar expressions under three-valued NULL logic, `GROUP BY` reordering,
  catalog-justified `LEFT`↔`INNER` substitution, inner-join reordering,
  `WHERE`↔`ON` pushdown, and `DISTINCT` elimination (§4.3, §4.4).
- **Stage 4 (counterexample search).** Synthesizes small adversarial database
  instances, runs both queries in DuckDB, and returns the first instance whose
  result multisets differ as a witness. Absence of a counterexample is *not*
  taken as proof — it falls through to `UNKNOWN`.

Stage 3 is tried before Stage 4 because it is both cheaper and a stronger claim
(a proof, not "we tried some instances").

### 4.3 Three-valued encoding

Scalar expressions are compiled to Z3 as `(is_null, value)` pairs implementing
SQL's Kleene logic: comparisons and boolean connectives propagate a third
"unknown" truth value, `CASE`/`COALESCE`/`IN`/`BETWEEN` are encoded directly,
and any construct outside the modeled fragment — notably every aggregate — is
represented as a fresh *opaque atom* keyed by its own syntax. Two expressions
are proven equivalent when their encodings are equal under all assignments; an
aggregate therefore matches only if it is syntactically identical on both sides.
Division abstains rather than assume error-vs-NULL semantics, and numeric
columns are modeled as exact reals (a boundary we state explicitly for `FLOAT`
reassociation). The encoding is validated differentially against DuckDB (§5.1).

### 4.4 Catalog-aware refactor proofs

Many real refactors are equivalent only relative to integrity constraints.
Given a catalog of `NOT NULL`/`UNIQUE`/`FK` declarations, Stage 3 justifies:
`LEFT`↔`INNER` substitution (the outer join adds no rows when the key is a
non-null FK to a unique column), `DISTINCT` elimination (a projected `UNIQUE`
column, or a `GROUP BY` whose keys are all projected, already yields distinct
rows), and predicate pushdown across inner joins. Every catalog-dependent
verdict prints the specific assumption it relied on, so a reviewer can confirm
it against the real schema.

### 4.5 Defense-in-depth: the runtime backstop

The one error the tool forbids could still arise from a bug in our own SMT
encoder or the solver. To make that fail safe, the invariant that Stage 3 and
Stage 4 must never contradict — normally only asserted in the test suite — is
promoted to a runtime check: on the catalog-free path, whenever Stage 3 proves
`EQUIVALENT`, Stage 4's counterexample search is run on the same pair, and if it
finds a diverging instance the verdict is withheld and downgraded to `UNKNOWN`
carrying that instance. An encoder or solver soundness bug thus costs coverage,
never soundness. (The backstop is skipped when a catalog is supplied, because
Stage 4 does not enforce catalog constraints and could otherwise "refute" a
legitimately constraint-justified proof; without a catalog, Stage 3's proofs
hold on every instance by construction, so any witness is a genuine
contradiction.)

## 5. Evaluation

### 5.1 Methodology

No single experiment answers every question, so we use several, each attacking
a different threat:

- **Labeled real-world sample** — agreement with reference labels, and what
  the disagreements reveal.
- **Full corpus** — where the coverage ceiling actually is.
- **Mutation testing** — recall on the targeted rewrite classes, and
  adversarial soundness, with a statistical bound.
- **Differential encoder validation** — ~69k random expression evaluations,
  Z3 encoding vs. DuckDB, zero mismatches.
- **Cross-validation / runtime backstop** — the proof and counterexample
  engines never contradict (§4.5).
- **Baselines** — trivial string checks and an LLM judge, on the same data.
- **Benchmark scope** — honest placement against the academic sets (§5.5).

The corpus is 1,242 real `(before, after)` pairs mined from the commit history
of `mozilla/bigquery-etl`, `GoogleCloudPlatform/bigquery-utils`, and
`dbt-labs/jaffle-shop-classic` — every commit touching a `.sql` file. A
213-pair stratified sample was labeled `EQUIVALENT` / `DIFFERENT` /
`SCHEMA_CHANGE` / `UNKNOWN` by LLM labeling agents working in seven parallel
batches. These are **reference labels, not verified ground truth**: no human
checked them, and §5.2 shows three are wrong. According to the labels, about
76% of the sampled edits are semantically consequential
(`DIFFERENT`/`SCHEMA_CHANGE`) — query edits are rarely "just refactors."

### 5.2 Real corpus: agreement with the labels, and the coverage ceiling

On the 213 labeled pairs:

| Metric | Value |
|---|---|
| Coverage (definitive verdict) | 10.8% (23 of 213) |
| `EQUIVALENT` verdicts that contradict a label | **0** (all 3 match) |
| Agreement with the labels on decided pairs | 87.0% (20 of 23) |

The three disagreements are label errors. On two pairs the labels say
`EQUIVALENT` and provensql returns `DIFFERENT` with a witness instance,
executed in DuckDB, on which the queries return different results. Both edits
make an output column read from a differently-named source column
(`tap_new_downloads AS new_downloads` replacing `new_downloads`); the labeler
reasoned from the intent of an upstream rename, but by the labels' own
definition — the same result on every database instance — the queries differ.
On the third, the label says `DIFFERENT` and provensql says `SCHEMA_CHANGE`,
because the output columns changed. On this sample, then, provensql's verdicts
are not only consistent with the labels but checkable where the labels are
not.

Running the full 1,242-pair corpus gives 10.1% coverage — nearly identical, so
sample size is not the bottleneck. The ceiling is **corpus composition**: ~46%+
of pairs are refused at Stage 0 (Jinja templating, BigQuery scripting, window
functions), and most of the remainder are genuine behavior changes, not
refactors. bigquery-etl is production ETL, not a refactoring playground — it
exercises soundness heavily and the refactor-proving machinery barely at all.
That motivates mutation testing.

### 5.3 Mutation testing: recall and a soundness bound

We apply transformations whose ground-truth answer is known by construction to
421 real single-`SELECT` queries.

**Equivalence-preserving rewrites (want `EQUIVALENT`; recall):**

| Rewrite | Recall |
|---|---|
| `WHERE`→`ON` pushdown (inner joins) | **100%** (6/6) |
| Reorder inner-join chain | **75%** (6/8) |
| Redundant `DISTINCT` elimination | **88%** (43/49) |
| Reorder `WHERE` conjuncts | 3% (2/79) |
| Swap `=` operands | 13% (46/348) |
| Double negation | 7% (11/160) |

The last three are honestly low, and the reason is instructive (§5.5): they
used to resolve at Stage 2 via a simplifier we removed for soundness, and now
route through the SMT prover, which abstains whenever an expression contains a
function outside its modeled fragment. The join/`DISTINCT` rows — Stage 3's
actual target capabilities — are unaffected.

**Equivalence-breaking mutations (must never be `EQUIVALENT`; soundness):**
across **511** mutations (flip a comparison, bump a literal, drop a conjunct,
add a deduplicating `DISTINCT`), **zero** were wrongly certified equivalent.
Under a one-sided Clopper–Pearson 95% bound (the exact rule of three), that
puts the true false-`EQUIVALENT` rate on this distribution at **≤ 0.58%**, and
the ceiling only tightens as the corpus grows.

### 5.4 Baselines, including an LLM judge

Scored on the same 213 pairs against the reference labels of §5.1:

| Method | Coverage | Agreement with labels | `EQUIVALENT` on a pair labeled non-equivalent |
|---|---|---|---|
| String equality | 100% | 40.8% | 0 (never says `EQUIVALENT`) |
| `sqlglot`-normalized compare | 100% | 40.8% | 0 (never says `EQUIVALENT`) |
| LLM judge (OpenAI gpt-5) | 98.1% | about 86% | 2 of its 30 `EQUIVALENT` calls |
| LLM judge (Anthropic claude-opus-5) | — | about 88% | 1 |
| **provensql** | 10.8% | 87.0% of decided (20/23) | 0 of its 3 `EQUIVALENT` calls |

The trivial baselines' zeros are vacuous: they never claim equivalence. The
LLM judges are the informative comparison, and three observations constrain
what it shows. First, the judges' "false `EQUIVALENT`" counts involve two
distinct pairs (claude-opus-5's one is among gpt-5's two), and provensql
abstains on both — one uses an unsupported statement type, the other a window
function — so nothing independent confirms that the judges were wrong there;
the counts rest on the unverified labels. Second, on the 23 pairs provensql
decides, both judges agree with provensql on every pair, including the three
where the labels are wrong. Third, the judges cover nearly the whole sample
where provensql covers a tenth of it. This sample therefore does **not** show
provensql out-judging an LLM. What separates them is the form of the answer:
a judge returns a label, while provensql returns a proof that states its
assumptions, a database instance a reviewer can replay, or a reason for
abstaining. provensql's no-false-`EQUIVALENT` property is measured where ground
truth is known by construction — the mutation study of §5.3 — not on these
labels. (Accuracy figures for the judges vary by about a point between runs.)

### 5.5 What the harness caught (and the honest negatives)

The evaluation is not decoration; it has caught real defects, which is the
strongest evidence it measures something real.

- **A live false `EQUIVALENT` via a dependency.** A trust-boundary fuzz test
  found `sqlglot`'s `simplify()` collapsing
  `CASE WHEN flag THEN b WHEN TRUE THEN 2 ELSE 0 END` to `2`, which through
  canonicalization produced a real false `EQUIVALENT` at Stage 2. We removed
  `simplify()` from the pipeline entirely; the equivalences it used to catch
  now route through the SMT-validated Stage 3. The measured cost — the recall
  drop in §5.3 — is reported, not hidden: soundness bought with coverage.
- **A backwards `DISTINCT` rule** and **execution-layer bugs** (catalog-
  qualified names, query parameters, column-domain collisions) surfaced only by
  running against real queries.

### 5.6 Scope: placement against academic benchmarks (a negative result)

We ran provensql over the standard **Calcite 232** equivalence set (as
published with SPES, and independently in Cosette). Result: 84% of pairs parse,
but only **0.4% (1/232) are proven equivalent**, with **0 false `EQUIVALENT`**.
The reason is structural: of the parseable pairs, 107 contain aggregation/
`GROUP BY` and 87 contain a subquery — the set targets aggregation and subquery
rewrites, a *different fragment* from provensql's constraint-aware conjunctive
one. Nine pairs return `DIFFERENT`, and inspection shows these are *correct*:
they are Calcite rules (e.g. aggregate-pushdown-through-join) equivalent only
under integrity constraints, which provensql — given no catalog — rightly
declines, naming the missing constraint via its witness. Cosette's own
"sqlrewrites" set reproduces the picture (0/22 proven, 0 false either
direction): those rewrites are expressed via nested subqueries and comma-joins
that provensql does not flatten.

We report this deliberately. It is not a weakness disguised — it *delineates the
niche*: provensql is for production change-safety over flat SPJ SQL with
explicit joins and real constraints, not for optimizer-style aggregation/
subquery equivalence. It also yields a concrete roadmap (§7).

## 6. Related work

**Sound equivalence provers.** This is a mature, fast-moving line.
Cosette/HoTTSQL [1] proves rewrites via a mechanized denotational semantics;
EQUITAS [2] and SPES [3] use SMT and symbolic bag representations; WeTune [4]
discovers and verifies optimizer rewrite rules. The current frontier is
stronger still: **QED** [5] (VLDB'24) decides equivalence under bag semantics
with a normal-form calculus that handles integrity constraints and NULLs, and
**VeriEQL** [6] (OOPSLA'24) does bounded proving *and disproving* of a large
SQL fragment with rich integrity constraints, emitting counterexamples.

We state the relationship plainly: **provensql does not advance the
equivalence-proving frontier, and does not claim to.** Executable
counterexamples (VeriEQL, Polygon [7]), first-class integrity constraints
(QED, VeriEQL), and three-valued NULL logic (EQUITAS onward) are all prior
art. On the standard academic benchmarks provensql is deliberately far behind
these systems, because it targets a narrower fragment (§5.6). What is new here
is not an algorithm but (i) a *comparison with LLM judges* on real edits, the
oracle practitioners actually reach for, reported with its negative finding
(the judges agree with provensql wherever it decides); (ii) a *change-review tool* built around actionable
verdicts (printed assumptions, replayable witnesses) rather than optimizer
integration; and (iii) an engineering pattern — the runtime cross-engine
backstop (§4.5) — that makes a bug in the prover itself fail safe. The
contribution is a tool and a study, not a new decision procedure.

**LLMs as judges.** Using LLMs to assess semantic equivalence is increasingly
common. Our §5.4 comparison finds current models accurate on real edits; the
gap provensql fills is not accuracy but verifiability — a proof or witness a
reviewer can check, and an explicit abstention instead of a guess.

**Bounded/testing approaches.** Query-fuzzing and differential-testing systems
find divergences by execution; provensql's Stage 4 is in this tradition, but
subordinated to a proof-first pipeline and used to *manufacture witnesses*, not
to assert equivalence.

## 7. Limitations and roadmap

- **Fragment.** Conjunctive; aggregates opaque; no subquery unnesting, no
  set-operation reasoning, no window functions. Each yields a clean `UNKNOWN`.
- **Coverage on production ETL is ~10%**, bounded by Stage-0 refusal of
  templated/scripted SQL, not by proof power.
- **Catalog-dependent proofs** need declarations the tool cannot infer; each
  prints its assumption.
- **Alias resolution is best-effort without a catalog.** Heavily aliased
  queries (e.g. `orders o ... o.customer_id`) may abstain where the unaliased
  form resolves, because qualification without a schema cannot always map an
  alias back to its base table.
- **Roadmap, prioritized by the scope study (§5.6):** (0) subquery unnesting +
  comma-join normalization — the highest-ROI extensions, which the Cosette
  study shows would unlock a slice of both academic sets; (1) aggregation
  reasoning beyond opaque atoms; (2) a fair, fragment-restricted benchmark
  comparison that only becomes meaningful after (1).
- **A research direction the abstentions point to.** provensql deliberately
  abstains on division (error-vs-NULL semantics) and models numerics as exact
  reals. Notably, the entire proving frontier shares this blind spot: QED [5],
  VeriEQL [6], and the linear-integer-arithmetic approach [8] all encode
  numbers as mathematical integers/reals and assume total, error-free
  arithmetic. **Sound equivalence under floating-point/decimal rounding and
  under runtime-error semantics (division-by-zero, overflow, CAST failure) is
  therefore an open problem** — and the one most relevant to financial SQL,
  where a "safe" rewrite can silently change rounding or turn an error into a
  NULL. We flag it as the most promising avenue for a subsequent, deeper
  contribution.

## 8. Demonstration

The demo is the CLI and its audit artifact. `provensql diff before.sql
after.sql` prints the verdict, reason, and assumptions; `--json` emits a
machine-checkable certificate — for `DIFFERENT`, the embedded replayable
witness instance; for `EQUIVALENT`, confirmation that the verdict survived the
runtime backstop. Attendees bring or write query edits and watch the tool prove
a refactor safe, manufacture a counterexample for a subtle break, or abstain
with a reason — and compare each to an LLM judge's answer live.

## 9. Reproducibility

```
pip install -e ".[dev]"
python -m pytest tests/ -q                       # unit + fuzz + backstop
python eval/run_eval.py --catalog mining/output/udf_catalog.yml   # labeled sample
python mining/full_corpus_eval.py                # coverage ceiling
python mining/mutation_eval.py                   # recall + soundness bound
python eval/baselines.py --openai-model gpt-5    # baselines (billed; also --anthropic-model)
python eval/benchmark_triage.py eval/benchmarks/spes_calcite_tests.json  # scope
```

The single number to check across all of them is the false-`EQUIVALENT` count.
It is zero, and it is meant to stay zero.

The tool is open-source (Apache-2.0) at `github.com/nac7/provensql` and on PyPI
(`pip install provensql`). The evaluated release is archived at Zenodo,
DOI 10.5281/zenodo.21853826.

## Changes in this version

**Version 3 (December 2026)** corrects the following. No tool behavior or
mutation-study result changed.

- **Label provenance.** Versions 1–2 called the 213-pair sample
  "hand-labeled" and its labels "human ground truth." The labels were produced
  by LLM labeling agents and not verified by a human. §5.1 now says so, and
  §5.2 reports the three labels that provensql's verdicts show to be wrong.
- **The LLM-judge comparison (§5.4).** Versions 1–2 reported "gpt-5: 2 false
  `EQUIVALENT` vs provensql: 0" as evidence that LLM judges are unsafe. The two
  pairs are ones provensql abstains on, so the count rested on the unverified
  labels; and on the 23 pairs provensql decides, gpt-5 and claude-opus-5 agree
  with it on all 23. §5.4 now reports this, and the abstract, §1, §2 and §6
  no longer claim provensql is more reliable than an LLM judge. The previously
  reported gpt-5 accuracy (85.9%) is given as "about 86%", since repeated runs
  differ by about a point.
- **Title.** The subtitle "and Why LLMs Can't Be Trusted To Do It" is removed.
- **Real-corpus table (§5.2).** "False `EQUIVALENT`: 0" and "Precision 87.0%"
  are restated as what they measure: none of provensql's 3 `EQUIVALENT`
  verdicts contradicts a label, and its verdicts agree with the labels on 20
  of the 23 pairs it decides.
- **Reference [2].** The fifth author of EQUITAS is Dong Xu.

## References

- [1] Shumo Chu, Konstantin Weitz, Alvin Cheung, Dan Suciu. *HoTTSQL: Proving
  Query Rewrites with Univalent SQL Semantics.* PLDI 2017. (See also Shumo Chu,
  Chenglong Wang, Konstantin Weitz, Alvin Cheung. *Cosette: An Automated Prover
  for SQL.* CIDR 2017.)
- [2] Qi Zhou, Joy Arulraj, Shamkant Navathe, William Harris, Dong Xu.
  *Automated Verification of Query Equivalence Using Satisfiability Modulo
  Theories* (EQUITAS). PVLDB 12(11):1276–1288, 2019.
- [3] Qi Zhou, Joy Arulraj, Shamkant B. Navathe, William Harris, Jinpeng Wu.
  *SPES: A Symbolic Approach to Proving Query Equivalence Under Bag Semantics.*
  ICDE 2022.
- [4] Zhaoguo Wang, Zhou Zhou, Yicun Yang, Haoran Ding, Gansen Hu, Ding Ding,
  Chuzhe Tang, Haibo Chen, Jinyang Li. *WeTune: Automatic Discovery and
  Verification of Query Rewrite Rules.* SIGMOD 2022, pp. 94–107.
- [5] Shuxian Wang, Sicheng Pan, Alvin Cheung. *QED: A Powerful Query
  Equivalence Decider for SQL.* PVLDB 17(11):3602–3614, 2024.
- [6] Yang He, Pinhan Zhao, Xinyu Wang, Yuepeng Wang. *VeriEQL: Bounded
  Equivalence Verification for Complex SQL Queries with Integrity Constraints.*
  PACMPL (OOPSLA) 2024. arXiv:2403.03193.
- [7] Pinhan Zhao, Yuepeng Wang, Xinyu Wang. *Polygon: Symbolic Reasoning for
  SQL using Conflict-Driven Under-Approximation Search.* PLDI 2025.
  arXiv:2504.06542.
- [8] Haoran Ding, Zhaoguo Wang, Yicun Yang, Dexin Zhang, Zhenglin Xu, Haibo
  Chen, Ruzica Piskac, Jinyang Li. *Proving Query Equivalence Using Linear
  Integer Arithmetic.* PACMMOD (Proc. ACM Manag. Data) 1(4):227:1–227:26, 2023.
