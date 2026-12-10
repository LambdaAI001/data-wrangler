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

### 9. Derived tables that outlive an answer (review issue 1)

Let the agent save a cleaned table for the conversation, so follow-ups start from it.
Saved tables go through the same privacy scan as uploaded datasets.

### 10. Privacy: languages and small groups (review issue 5) — needs a decision

Name detection is English-only. Small groups in aggregated output can identify people.
Suppressing small cells changes the numbers the model sees, which is a product and
compliance decision. To be agreed before building.

### 11. Method playbooks (review issue 9) — after phase 6

With caching, the long system prompt costs about a tenth on repeat steps, so splitting it
saves little; the remaining reason is focus. Do it only once evals guard prompt changes.

## Order and dependencies

0 → 1 → 2 → 3 → 4 → 5 → 6, then 7 (needs 3), 8, 9 (needs 3), 10 (decision), 11 (needs 6).
