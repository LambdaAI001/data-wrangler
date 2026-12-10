# Agent reliability and cost: plan

Status: in progress (branch `feat/agent-reliability`). Started 2026-12-10.

This plan fixes the issues found in a review of Bella's agent: how it remembers work while
it answers, how it proves its figures, what it costs per answer, and how changes to it are
tested. Each phase ships on its own, with tests, and leaves `ruff`, `mypy --strict` and
`pytest` passing.

## Principles

- **Measure before and after.** Every phase adds the metric that shows whether it worked
  (cache hit rate, figures without a source, steps per answer, cost per answer).
- **One choke point per concern.** Provider differences stay in `ProviderAdapter`; privacy
  stays in `PrivacyGuard`; isolation stays in the executor. No provider `if`s in the agent.
- **Fail safe, degrade gracefully.** A feature that cannot work (no free sandbox session,
  a provider without caching) falls back to today's behaviour, never to an error.
- **No new trust in the model.** Checks that decide whether an answer is accepted are
  deterministic; a model may review, but never be the only gate.

## Phases

### 0. Clean baseline

`pytest` fails 35 executor tests on macOS (the runner's `RLIMIT_AS` cannot be set there),
and `mypy` reports 2 errors in tests. Fix both so every later phase starts green.

### 1. Prompt caching on every provider (review issue 4)

Researched against each provider's documentation on 2026-12-10, then checked live with
Bella's adapter (Gemini 4 Hydrogen: ~81% of a repeated 10.9k-token prompt read from cache;
NVIDIA MiniMax M3.1 Flash: ~54%; Anthropic could not be checked live, the account has no
credit). The live check also found two existing bugs, now fixed: the Anthropic Messages API
rejects `temperature` (Bella always sent it, so Anthropic did not work at all), and Gemini
reports thinking tokens apart from `completion_tokens` (Bella under-counted billed output).

| Provider | Mechanism | What Bella sends | Reported as |
|---|---|---|---|
| Anthropic | Automatic caching: one top-level `cache_control`; the breakpoint moves forward with the conversation. Writes 1.25x (5 min) or 2x (1 h), reads 0.1x or less. Min 512–4,096 tokens by model. | `cache_control: {"type": "ephemeral"}` (+ `ttl` when set to `1h`) | `cache_read_input_tokens`, `cache_creation_input_tokens` |
| OpenAI | Automatic for prompts of 1,024+ tokens. `prompt_cache_key` improves routing to a warm cache. | `prompt_cache_key` per conversation (hashed) | `prompt_tokens_details.cached_tokens`, `cache_write_tokens` |
| Azure OpenAI | As OpenAI; caches are per subscription. | `prompt_cache_key` | as OpenAI |
| Gemini | Implicit caching on 2.5 and later (4,096+ tokens on Gemini 3/4); explicit caches are not available on Gemini 4. Hits need an identical prefix. | nothing; keep the prefix stable | `cached_content_token_count` |
| NVIDIA NIM (hosted) | Not documented, but measured live: prefixes are cached automatically. | nothing | `prompt_tokens_details.cached_tokens` |

Work:
- `ProviderAdapter` translates a neutral `cache_key` setting into each provider's own
  parameters (or drops it), so the agent never knows which provider it talks to.
- Keep the prompt prefix byte-stable: tools, then system prompt, then history, then the
  new question with its glossary and notes on earlier work (already in this order; a test
  locks it in). Privacy placeholders are already stable within an answer.
- `TokenUsage` reads cached and cache-write tokens from every provider's usage format.
  Messages store them; cost estimates price them (`cached_input_per_million`,
  `cache_write_per_million`, optional, defaulting to the input price so existing prices
  never under-report); a metric reports the cache hit rate per model.

### 2. Enforce "no number without code" (review issue 2)

Today the figure check runs only when no code succeeded, so one `df.head()` disables it.

- Match figures against code output with tolerance for how analysts write numbers:
  rounding to the precision quoted, percentages of printed fractions, thousands
  separators, and K/M/B scales.
- Check every answer. Figures found nowhere (output, question, conversation) send the
  answer back once, naming them. What is still unsupported after that is recorded and
  shown in the answer's metadata, not silently accepted.
- Record, for each figure, the code run it came from (`figure_sources`), so the web app
  can later link a number to the code that produced it.

### 3. A Python session that lives for the whole answer (review issue 1) — done

Before this, every `run_python` call started a new process and uploaded the datasets
again, so the model re-ran its cleaning code at every step.

- `CodeExecutor.session()` gives the answer one runner process. Datasets are sent and
  loaded once, when a run first names them, and variables persist between runs. The
  session is closed, and its account purged, when the answer ends, even if the answer
  fails.
- The runner speaks a line protocol on a private copy of its stdout. The code's own
  stdout goes to the log, so the code can't forge the end of a run. Each run gets a CPU
  allowance under the session's hard limit.
- A timeout or crash kills the process. The next run starts a fresh one, reloads the
  datasets and reports `session_restarted`; the tool result tells the model its variables
  are gone. A closed session refuses to run code, so its account can't be reused by
  mistake.
- Sandbox: `POST /v1/sessions`, `POST /v1/sessions/{id}/execute` and `DELETE
  /v1/sessions/{id}`.
  - There are `slots + sessions` accounts, so single runs never wait on sessions.
  - Idle and over-age sessions are reaped.
  - When no session frees up within `BELLA_SANDBOX_SESSION_WAIT_S`, or the sandbox loses
    one twice, the answer falls back to one process per run, and the model is told
    variables don't persist.
- `BELLA_EXECUTOR_SESSIONS=false` restores the old behaviour.
- Bugs found while testing: `move_on_after(0)` refused leases even when one was free; a
  request racing the reaper could have run code on an account already handed back.
  Both are fixed and covered by tests.
- Found only by `scripts/check_sandbox.py` against the real container (macOS has no
  separate accounts), both fixed and now 14/14:
  - the server, without `CAP_DAC_OVERRIDE`, could not create a run's artifacts directory
    inside the session directory it had handed to the code's account. The runner now
    creates, and later removes, its own run files; the server only reads.
  - runners gained a stdout pipe for the protocol, and a process the code left running
    inherited it, so a single run waited until that process ended. Runners now point
    fd 1 at the log in both modes, and the protocol channel is a non-inheritable
    duplicate. The server reads it with bounded line length and queue, so a flood can't
    exhaust the server's memory.

### 4. Context budget for long answers (review issue 4) — done

The message list grows every step and every step re-sends it. Shortening old tool output
saves tokens but changes the prompt prefix, which costs a cache miss. So
`app/agent/budget.py` (`ContextBudget`, a generator wrapper and one choke point like the
privacy guard) works in jumps:
- past `BELLA_AGENT_CONTEXT_HIGH_TOKENS` (60k), the oldest tool outputs, except the latest
  two, are shortened (head and tail kept) until the prompt is under `_LOW_TOKENS` (36k);
- an output once shortened is always sent the same way, so the prefix is byte-identical
  and cached until the next jump: one miss per jump, not one per step;
- token estimates use characters per token, recalibrated after every call from the
  provider's billed prompt tokens;
- only what is sent changes: the trace and the figure check keep full outputs (tested).

### 5. Deep mode: an independent reviewer (review issue 3) — done

- The reviewer is given the deterministic findings as facts: the figures in the draft that
  no output supports, or that no code ran at all. It is told each one is an issue unless
  the draft explains it. The findings are saved with the review.
- `BELLA_LLM_REVIEW_PROVIDER` / `_MODEL` choose the reviewer, privacy-guarded like every
  other call, with no fallback (a failed review leaves the draft as it is). The
  reviewer's model is saved with the review.
- Decision: unset, the reviewer is the deep model, not the fallback as first planned. The
  default fallback is a small "flash" model, and a weaker reviewer raises spurious issues,
  each of which costs a full revision. Independence is one setting away and documented;
  the evals (phase 6) should decide whether to change the default.

### 6. Evals that protect changes (review issue 8) — done

- A smoke suite (`tests/evals/cases.py` `SMOKE`, 7 cases across levels: data traps, the
  `sql()` path, charts, an unanswerable question, multi-step work and a senior method
  case) runs on pull requests touching `app/agent`, `app/executor`, `app/privacy`,
  `app/sandbox` or the evals. It needs 6 of 7 to pass; superseded runs are cancelled; it
  is skipped where the secret is unavailable (forks).
- Reports (`report.md`, `report.json`, and `tests.evals.compare`) add the health metrics:
  cache hit rate, steps and failed steps, send-backs for unsourced figures, figures
  without a source, tokens and cost per answer.

### 7. Resume an answer after a crash (review issue 6) — done

Before this, every deploy killed in-flight answers: a turn cancelled at shutdown was
saved as interrupted, so the released job found it already answered.

- Haystack 3.5's agent hooks do the work. An `after_tool` hook saves a checkpoint after
  every step: messages, step count, token usage, the tool trace, the code that
  succeeded, and the answer's stage. A one-shot `before_run` hook restores it.
  (`app/agent/checkpoint.py`; table `turn_checkpoints`, one row per question, deleted in
  the same transaction that saves the answer.)
- Stages: `work`, `verify` (the one send-back for unsourced figures) and `revise` (deep
  mode's fix after review). A resumed answer is never sent back or reviewed twice, and
  keeps its plan.
- Resuming replays the successful code in a fresh session to rebuild the variables, then
  continues. If the replay fails, the model is told with its next output. Charts and
  output from the replay are dropped.
- Turn jobs get two attempts when `BELLA_AGENT_RESUME` is on. A cancelled turn is no
  longer saved as interrupted: a shutdown releases the job (the attempt doesn't count)
  and a lost lease requeues it. Only when the second attempt is lost too does the
  abandoned handler mark it interrupted. `longest_turn_s` now covers both attempts plus
  the lease.
- Found while testing: Haystack's `after_tool` runs before the step is counted. Saving
  the raw count would have given every resumed answer one step beyond its limit (tested).
- Tested end to end against Postgres and Redis: a real cancellation mid-answer, then a
  second runner resumes, replays, saves once and deletes the checkpoint.

### 8. Structured clarifying questions (review issue 7) — done

- `ask_user(question, options)`, 2 to 5 options, is an exit condition of the agent: it
  ends the turn, and the question is the answer. Invalid input raises, so Haystack
  records a failed tool call and the turn does not end on it; the model fixes it.
- It is not a step: no tool events, not in the trace. Figure check, send-back, deep
  review and follow-up suggestions are skipped for a question. Survives a resume
  (checkpointed with the toolbox).
- Contract: `answer.clarification {question, options}` on the stream, and
  `messages.clarification` (migration). The web app shows the options under "Choose
  one" in place of related questions, with no verification badge (tested).
- The system prompt now says to call `ask_user` instead of replying with a question.

### 9. Derived tables that outlive an answer (review issue 1) — done

Let the agent save a cleaned table for the conversation, so follow-ups start from it.
Saved tables go through the same privacy scan as uploaded datasets.

Decisions (delegated to engineering):

- **Scope: the conversation.** A saved table is the agent's working state for one line of
  questioning, not a curated dataset; it is deleted with the conversation. Promoting one to
  the workspace's datasets would be a separate, explicit user action (not built).
- **Its own table (`saved_tables`), not a kind of dataset.** Datasets are listed, counted,
  scoped and refreshed across the workspace; keeping derived tables apart means none of
  that can expose them by accident.
- **Deleted with any source dataset.** Each table records the datasets its answer's code
  drew on (a saved table counts as its own sources). Deleting a dataset deletes the tables
  made from it, so none keeps data its owner removed.
- **Treated as an upload.** The Parquet the sandbox returns is checked for shape, then read
  and rewritten by DuckDB (the ingestion path), profiled, and scanned: column names, values
  (Presidio), and lineage, so a renamed copy of a name or ID column stays masked.
- **Only successful runs save.** A run that failed may have saved half-made tables.
- **Replacing by name**, each version under a new object key, so caches never serve a stale
  copy; the old object is removed after the row points at the new one.
- **Limits:** 3 tables per run, 50 MB each as Parquet, 20 per conversation.

Checked by unit tests (runner, executors, sandbox client, toolbox, lineage), integration
tests (real runner, Postgres and MinIO: lineage marks a renamed name column, follow-ups load
the table, deletes cascade) and `scripts/check_sandbox.py` in the container.

### 10. Privacy: languages and small groups (review issue 5) — done

Name detection was English-only, and small groups in aggregated output could identify
people. Still Presidio throughout.

**Names in Swahili and Sheng.** A multilingual token-classification model runs next to
spaCy on every text, as a Presidio `HuggingFaceNerRecognizer`; what either finds is masked.
No language is guessed first: one sentence often mixes English and Swahili. Measured with
`scripts/eval_name_detection.py` on 40 labelled sentences (`tests/privacy/data/names.jsonl`:
Swahili, code-mixed, English, with sentences that hold no name), name characters masked:

| Detector | All | Swahili | Mixed | English | False-positive chars | ms/sentence |
|---|---|---|---|---|---|---|
| spaCy `en_core_web_lg` (before) | 64% | 61% | 52% | 80% | — | 2 |
| + DistilBERT MasakhaNER | 74% | 72% | 52% | 93% | 11 | 9 |
| + XLM-R base MasakhaNER | 73% | 75% | 52% | 80% | 12 | 13 |
| + GLiNER multi PII | 81% | 78% | 73% | 93% | 43 | 42 |
| **+ AfroXLM-R large MasakhaNER 2.0** | **87%** | **89%** | **73%** | **93%** | **5** | 48 |

Decisions (delegated to engineering):

- **`masakhane/afroxlmr-large-ner-masakhaner-1.0_2.0`**: the best recall, and the fewest
  false positives (none in Swahili). GLiNER found fewer names and masked 4x more non-names.
- **Exported to ONNX and quantised to 8 bits** at image build time
  (`scripts/export_name_model.py`, from a pinned revision), run by onnxruntime: 0.56 GB
  instead of 2.1 GB, no torch (0.7 GB), loads in a second. Measured on the same sentences,
  it loses nothing: 87.0% recall (Swahili 88.5%, mixed 72.6%, English 92.8%), 28/37 names
  fully masked, 7 false-positive characters instead of 5, and about a third of the time
  (~17 ms per sentence).
- **Only the worker carries it.** The Dockerfile builds one image per service: `api` (no
  models, no analysis libraries), `worker` (spaCy and the name model) and `sandbox` (the
  libraries agent code uses, from the `sandbox` dependency group). Before, one 8 GB image
  served all of them, so the sandbox, which runs untrusted code, held the models too.
  `--build-arg NAME_MODEL=` builds a worker without it; `BELLA_PRIVACY_NAME_MODEL` points
  at the exported directory.
- **Fails closed**: if the model cannot load, the detector is unavailable and answers fail
  with `privacy_unavailable`, as for spaCy.

**Small groups.** Aggregates computed over fewer than *k* rows of data about people are
hidden from the model (NaN), counted, and the model is told to report them as too few to
show, never to estimate them.

- **Which data is about people:** datasets and saved tables with personal-data columns
  (their rows are people, claims or policies). Others are untouched.
- **k = 5 by default** (`BELLA_PRIVACY_MIN_GROUP_SIZE`), the common floor in
  statistical disclosure control; each workspace's owner can set 0–100 (Settings →
  Privacy, or `PATCH /workspaces/{id}` with `min_group_size`; audited). Applies only with
  privacy on.
- **pandas:** loaded frames carry a mark that filters, selections, merges, joins and concat
  keep. groupby aggregations, `value_counts`, `pivot_table`, `crosstab` and whole-frame
  reductions on marked data hide values from fewer than *k* rows. Results are not marked
  (they are about groups).
- **SQL:** the query's syntax tree (DuckDB `json_serialize_sql`) decides. A top-level
  aggregate gets `count(*)` added and small rows' aggregate columns hidden. Aggregates the
  count would not describe are refused with a message the model can act on: in subqueries,
  CTEs, UNIONs, windows, or with FILTER; so is anything but one SELECT. Row results are
  marked for pandas.

Known limits (it is a safeguard against accidental disclosure, not a security boundary):
the code runs in the same process and could undo it; differencing between published
figures (pivot margins, a total minus the visible groups) and `len()` of a filtered frame
can still reveal a small group; there is no complementary suppression; min/max of a group
of k can still show one person's value (dominance); `CASE` inside an aggregate can single
out rows; a saved table whose code dropped every personal-data column is no longer treated
as about people in later answers; rows stand in for people, so a group of five claims may
be one person's.

Checked by unit tests (runner: pandas and SQL; executors, sessions, sandbox; toolbox;
rule parsing), integration tests (the workspace minimum through the API with the real
runner; the default), web tests, and the image check (model loads offline in the
container).

### 11. Method playbooks (review issue 9) — measured: not needed

The idea: detailed step-by-step guides per analysis method, loaded only when a question
needs one. With caching, splitting the prompt saves little; the only reason was answer
quality, so it was measured first.

Baseline (2026-12-10, gemini-4-hydrogen): the 15 eval questions that test a method:
significance tests, confounders, trend-adjusted impact, survival with censoring,
forecasting, elasticity, Simpson's paradox, segmentation, anomalies, joins. **15 of 15
correct.** Two were first scored as failures by broken checks, now fixed and tested
(`tests/test_eval_cases.py`): an elasticity of 1.278 did not match a pattern that wanted
two decimals, and a correct "significant" answer was failed for saying, correctly, that
one department's difference on its own was not significant. The significance cases now
judge the headline, not every caveat. The answers were senior-grade: confidence
intervals, controls, robustness checks, residual diagnostics and causal caveats.

Decision: **no playbooks.** The short method guide in the system prompt is enough for
this model, and playbooks would add a step and a prompt to maintain for no measured gain.
Revisit if a cheaper model is adopted or the weekly evals show method failures.

Seen in the run, for later: the forecast took 15 steps and 312k prompt tokens (median 7
steps, ~60k), and 5 of 15 answers were sent back once for figures they had not printed.

## Order and dependencies

0 → 1 → 2 → 3 → 4 → 5 → 6, then 7 (needs 3), 8, 9 (needs 3), 10, 11 (needs 6).
