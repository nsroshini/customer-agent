# Final held-out evaluation: frozen protocol

Frozen on 2026-12-22 at 16:16 UTC, before any held-out answer was produced or any held-out
question text was read in this campaign. The machine-readable fingerprints are in
`protocol_freeze.json`, next to this file. Nothing below may change after the first held-out run.

## 1. What is frozen

| Item | Value |
|---|---|
| Git HEAD | `9baa4ff` (the final-release changes are uncommitted) |
| Uncommitted source fingerprint | sha256 `1f4810f08eb0d439…` over 39 files (the method and per-file hashes are in `protocol_freeze.json`) |
| Dataset | `evaluation/datasets/retrieval_v2.json`, sha256 `be091f6f6e32a207…`, frozen 2026-12-22 |
| Split counts (from the `split` field) | dev 73, held-out 52: verified |
| Scorer | `answer_scoring.py` v2.1, sha256 `b41a497f76a0a352…` (v1 summaries are kept for continuity) |
| Corpus | the 8 files in `data/sample_documents`, hashed in `protocol_freeze.json`; every bench run also checks each labelled chunk against its frozen hash and stops on a mismatch |
| Embedding model | all-MiniLM-L6-v2, ONNX (onnxruntime 1.32.0), `model.onnx` sha256 `4f148ba8ae9c2c7f…` |
| Generation model | Ollama 0.40.25, `qwen3:1.7b`, digest `8f68893c685c`, Q4_K_M, on the GPU |
| Generation settings | structured answer calls at temperature 0.0, `num_ctx` 4096, Qwen3 thinking off. The application sets no seed (Ollama's default). GPU inference is not bit-reproducible, so outputs can vary between runs. |
| Prompt | the RAG `SYSTEM_PROMPT` in `backend/app/rag/answer.py`, sha256 `3ab33035d22cbdac…` |
| Numeric validation | C-v2 (`backend/app/rag/numeric_validation.py`, sha256 `d13c2f26be787b0d…`), the release default. The historical digit check is evaluation-only (`evaluation/phase1e_rejected.py`, `digit_check`). |
| Thresholds | application defaults (`protocol_freeze.json`, `settings_defaults`): top_k 4, min_score 0.35, score margin 0.15, min grounding 0.5, candidate pool 10, RRF k 60. Fallback profiles `validated_1b` and `validated_1d` are as defined in `evaluation/retrieval_bench.py`. |
| Hardware | Windows 11 Home, Intel i5-11320H, 7.8 GB RAM, NVIDIA GTX 1650 4 GB (driver 621.40) |
| Software | Python 3.11.8, chromadb 1.5.9, fastapi 0.165.1, langgraph 1.2.25, pydantic 2.14.4 |

## 2. History of the held-out split (disclosure)

The held-out split is **not completely unseen**:

- During Phase 1C, held-out labels were read to check split separation. These were intent
  groups, query types and relevant chunk keys. Held-out question text was not read.
- A label-consistency test reported two held-out query ids whose terms needed inflection
  matching. That report led to the first, broader version of the inflection rule.
- The rule was then re-derived from dev examples and synthetic tests alone. One of those
  held-out ids stayed unmatched, and this was not acted on.

See `docs/EVALUATION.md`, "Held-out handling (disclosure)". The held-out benchmark itself
has never been run before this campaign. No held-out information has shaped the
configurations below.

## 3. Configurations

| Config | Meaning | Bench config name | Retrieval | Fallback | Numeric check | Other experiments |
|---|---|---|---|---|---|---|
| A | historical baseline | `semantic+original` | semantic | original | digit check (evaluation-only) | none |
| B | **release default** | `semantic+original+e4n` | semantic | original | C-v2 | none |
| C | validated fallback reference | `semantic+validated_1b+e4n` | semantic | validated_1b | C-v2 | none |
| D | improved validated fallback | `semantic+validated_1d+e4n` | semantic | validated_1d | C-v2 | none |
| E | Phase 1E candidate E5n | `semantic+validated_1d+e5n` | semantic | validated_1d | C-v2 | citation_check, multi_passage |
| F | hybrid candidate | `hybrid+validated_1d+e5n` | hybrid | validated_1d | C-v2 | citation_check, multi_passage |

No other combination, and no BM25-only configuration, is evaluated.

**Expected collapses, verified rather than assumed:**

- *Model off.* The numeric check and citation_check act only on generated answers, so A
  and B are expected to be identical, as are D and E. All six configurations still run,
  and identity is checked row by row.
- *Model on.* A to E use the same retrieval (semantic), and the prompt does not depend on
  the fallback, numeric check, citation_check or multi_passage settings. They therefore
  share **one inference path (P1)**. F uses hybrid retrieval, so its retrieved context
  differs: this is the **second inference path (P2)**.

## 4. Execution plan

All commands run from `backend/` with `--split heldout --final --dataset retrieval_v2.json`.
Full outputs go to `evaluation/results/tmp/final_heldout/`, which is git-ignored.

1. **Live P1, 3 runs** (config B): `--retrieval semantic --fallback original --experiments e4n
   --answers nollm,llm --runs 3 --llm-record <tmp>/rec`.
2. **Live P2, 3 runs** (config F): `--retrieval hybrid --fallback validated_1d --experiments e5n
   --answers nollm,llm --runs 3 --llm-record <tmp>/rec`.
3. **Replays of P1** from `<tmp>/rec/semantic_original_e4n`, 3 runs each, with
   `--answers nollm,llm --runs 3 --llm-replay`:
   - (a) `--fallback original --experiments e0,e4n` gives A and B;
   - (b) `--fallback validated_1b --experiments e4n` gives C;
   - (c) `--fallback validated_1d --experiments e4n,e5n` gives D and E.
4. **Replay equivalence check.** For each of the 3 runs, the replayed B rows must equal the
   live B rows in every field except timings. A replay never calls the model: a prompt
   without a recording stops the run.
   - If equivalence fails, the replayed results of A, C, D and E are not used. Each of
     them then gets 3 live runs instead, recorded as such.
5. **Model-off determinism.** Each configuration's model-off pass runs a second time
   (`--answers nollm`; same grouping as steps 1 to 3). The repeated rows are compared
   with the first pass, ignoring timings.

Order and isolation:

- Steps 1 and 2 use the GPU, with no other benchmark running and no other model loaded.
- Steps 3 and 5 make no model calls.
- The model is not warmed up separately. The first call of run 1 may include model
  loading, and this is reported if it is visible.

Labelling: results from steps 1 and 2 are **live**. Model-on results from step 3 are
**replays** of the live P1 recordings. Nothing is inferred without a run.

## 5. Invalid infrastructure runs

A run is **invalid** if any of these happens:

- the index preflight fails;
- any vector query returns nothing from the non-empty index (`QueryWatch`);
- the corpus integrity check stops the bench;
- in a live run, any model call fails with `LLMUnavailableError` (Ollama unreachable);
- the process stops before it writes its result file.

These are **valid outcomes**, scored as results: model timeouts (`LLMTimeoutError`),
malformed model output (`LLMResponseError`), refusals, wrong answers and slow runs.

An invalid run is handled as follows:

- it is kept on record, and its cause is documented;
- it is repeated **once**, with the identical command and code;
- if the repeat is invalid too, the campaign stops and is reported.

There are no selective reruns, and no valid run is discarded.

## 6. Metrics

All metrics are reported as counts with denominators.

- **Retrieval:** Hit@1, Hit@3, MRR@10, Recall@4, Recall@10, evidence recall, evidence
  precision and component evidence recall, from the bench's retrieval section. These are
  shared by all configurations that use the same retrieval mode.
- **Answers:** scorer v2.1 outcomes, from `rows_v2` and `summary_v2`:
  - correct and grounded, correct but miscited, partial, contradictory, unsupported;
  - incorrect affirmative and incorrect negative;
  - false refusals, correct refusals, acceptable redirects, clarifications;
  - manual review required;
  - citation precision, citations that cite relevant chunks, and component completeness.
- **Reliability:**
  - validity: retrieval and infrastructure failures;
  - refusal reasons: generation failures, timeouts and errors;
  - fallback activation, counted as model-on answers given in extractive mode;
  - unhandled exceptions, which stop the process.
- **Performance:**
  - retrieval p50 and p95;
  - live end-to-end answer p50 and p95, which include generation;
  - replay answer time, which is the pipeline without generation and is used for
    validation overhead;
  - benchmark-process peak RAM.
- **Model-on runs:** every run is reported, with the mean and range across the 3 runs.
  These are 52 queries run 3 times, not 156 independent samples.
- The 178-case agent evaluation (eval_v1) is reported separately and never merged into
  these numbers.

## 7. Acceptance criteria (decided before the run)

**Consistently better than B on a metric.** Candidate X (A, C, D, E or F) must be:

- no worse than B in the model-off pass;
- no worse than B in each of the 3 model-on runs;
- better than B by at least 2 queries on the mean.

Anything less is **inconclusive**.

**Qualifies for a promotion recommendation.** Candidate X must meet all of these:

- no regression on contradictory, unsupported, incorrect-affirmative or
  incorrect-negative answers, in any run;
- a consistent improvement on at least one of grounded correctness, citation
  reliability, false refusals or completeness;
- no more than 10% added end-to-end p95 latency;
- a memory footprint within the 8 GB target.

Otherwise **B stays the release default**.

- Even a qualifying candidate is not enabled: the result is a recommendation only.
- Authorization, security and business rules are not measured by this benchmark. They
  are covered by the test suite and the eval_v1 gate (`evaluation/results/eval_v1_final_gate.json`).

## 8. Manual review method

The review starts only after every automated result file has been written. Their sha256
values are recorded first.

**Scope.** For B against each candidate:

- every query whose v2 outcome differs in the model-off pass or in any model-on run;
- every contradictory answer;
- every unsupported answer, or answer given without support;
- every incorrect affirmative or incorrect negative answer;
- every partial answer;
- every `manual_review_required` case;
- every false refusal by B;
- every multi-part answer with completeness below 1;
- every ambiguous-type query;
- every answer that contains a number.

**Reviewer.** The AI assistant that ran the campaign is the only reviewer, and it is not
blinded to configuration.

**What is recorded for each case.** The reviewer reads the question, the labelled evidence,
the cited chunks and the answer. It records:

- a manual verdict: correct, partial, incorrect, unsupported, acceptable refusal or false
  refusal;
- whether it agrees with the automated outcome.

**Rules.**

- Disagreements are reported as scorer disagreements.
- Automated scores are never changed.
- Notes that quote held-out text stay in the git-ignored folder. Committed files hold
  query ids, categories and counts only.

## 9. After the run

There are no changes to code, prompts, thresholds, scoring or labels after the first
held-out run. Any new issue is documented as a limitation. The held-out benchmark is not
rerun after documentation changes.
