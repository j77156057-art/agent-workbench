# Agent Workbench

> **An Agent Runtime (Harness) for engineering codebases** — it turns "an agent that runs" into an **observable, orchestrable, regressable** system.

[![CI](https://github.com/j77156057-art/agent-workbench/actions/workflows/harness.yml/badge.svg)](https://github.com/j77156057-art/agent-workbench/actions/workflows/harness.yml)
![Python](https://img.shields.io/badge/Python-%3E%3D3.11-3776AB?logo=python&logoColor=white)
![Node](https://img.shields.io/badge/Node-%3E%3D22-339933?logo=node.js&logoColor=white)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)
![Vue](https://img.shields.io/badge/UI-Vue%203.5-42b883?logo=vuedotjs&logoColor=white)
![Offline](https://img.shields.io/badge/offline-zero--API--key-8b949e)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

**▶ Run it without installing anything: [Releases · DocMind-20261227-ca82477-win64.zip](https://github.com/j77156057-art/agent-workbench/releases/tag/v1.1.0-beta.3)** (v1.1.0-beta.3 prerelease) — unzip, double-click `DocMind.exe`. No Python, no API key, no network; the default local mock model runs the whole flow.

**▶ 60-second demo** — five steps on a real Godot project: ask → the model writes a values file and hands you a clickable artifact card → the relation graph unfolds class inheritance and scene mounts → edit a node property in the scene canvas and write it back to the `.tscn` → undo it in one click.

<div align="center">
  <img src="docs/screenshots/demo-poster.png" alt="60-second demo: ask, artifact card, relation graph, scene canvas and undo" width="760" />
</div>

<sub>Every step in the demo is a real operation: the written file lands in the project, the relation graph comes from real inheritance and mount parsing, the property is really written back to the `.tscn`, and undo really restores it.
[Watch the MP4 (1440×900, 62s)](https://raw.githubusercontent.com/j77156057-art/agent-workbench/main/docs/screenshots/demo.mp4) · [file in the repo](docs/screenshots/demo.mp4)</sub>

<div align="center">
  <img src="docs/screenshots/trace-ledger.png" alt="Trace ledger: per-turn tokens, latency, tool sequence and outcome — metadata only" width="49%" />
  <img src="docs/screenshots/scene-canvas.png" alt="Scene canvas: a visual, editable node graph of a Godot .tscn" width="49%" />
</div>

<sub>Left: the trace ledger — per-turn tokens / latency / tool sequence / outcome, **metadata only; prompt and answer text are never written to disk**.
Right: the scene canvas — a visual, editable node graph of a Godot `.tscn`; every edit is undoable and undo restores the file byte-for-byte.</sub>

**▶ Online showcase** — the whole product on one page: six-layer architecture, 21 panels, real UI screenshots, and an 84-second guided walkthrough (project overview → streaming reasoning with the process timeline → themes and your own font → side panel → context memory).

<sub>[Open the showcase](https://37kr9u7jhirnnrv8qde.traesite.cn) · [page source](landing-site/index.html) · [recording (84s, 1600×1000)](landing-site/assets/demo.mp4)</sub>

---

## What it is

Agent Workbench has two identities that only make sense together:

| | |
|---|---|
| **Harness (the core)** | An agent runtime that runs fully offline. A systematic tool registry, HTTP endpoints and a full backend test suite, plus a per-turn trace ledger, capability leases, a human approval ledger, region governance, DAG multi-agent orchestration, golden-set regression gates — **observable, orchestrable, regressable**. |
| **Workbench (the landing)** | A local workbench for game / Mod projects: code Q&A, controlled rewriting, scene canvas, runtime timeline, engine embedding, GPU coordination, EDA acceptance. |

The workbench is not a skin over the core — it is the Harness's **real landing environment**: a complex, side-effect-heavy engineering project that can actually break. Without such an environment, guardrails are just paperwork.

**Runs with zero API key**: the default provider is a local `mock`. Install the dependencies and you can ask questions, edit code and run acceptance checks. Switch to a cloud model whenever you like — the change takes effect in the UI, no restart.

## Why it exists

When an agent meets a real codebase, it falls into the same two traps:

**Hallucination.** The AI confidently says "damage is calculated in `player.py`" — and that file does not exist. The engineering answer is not "please be more careful in the prompt" but **making every claim carry checkable evidence**: file line numbers, code-block hashes, retrieval hit counts, raw tool output.

**Loss of control.** After an edit you don't know what changed, how many tokens it burned, or whether it will happen again. The answer is to split the agent into six layers, each with a guardrail that **can be tested** — rather than a prayer written into the system prompt.

<div align="center">
  <img src="docs/architecture.svg" alt="Agent Workbench — the six layers of the Agent Harness" width="86%" />
</div>

| Layer | Responsibility | Key implementation |
|---|---|---|
| **E Execution loop** | ReAct + reflection retry, native function-calling, plan mode, sub-agent delegation, parallel read-only batches, DAG multi-agent orchestration with failure re-planning | `agent.py` · `orchestrator.py` |
| **T Tool registry** | A declarative tool registry; argument validation, domain allowlist, **controlled writes** (read-before-write + size cap + syntax check + human approval) | `tools.py` · `agent_runtime/tool_domains.py` |
| **C Context management** | prompt token budget, observation truncation, trail pruning (system prompt and current question never dropped), rolling history summary | `agent.py::_fit_budget` |
| **S State storage** | per-turn trace ledger (**metadata only, never prompt/answer text**), session isolation & persistence; a SQLite WAL external Run state machine stores event cursors, checkpoints, tool-side-effect claims and an outbox, with multi-instance writes and resume generations | `agent_trace.py` · `sessions.py` · `agent_runtime/run_store.py` |
| **L Lifecycle hooks** | hot-pluggable hooks / skills, human approval gate, per-provider pricing with cost circuit breaker; tool policy is decided by one gateway while path / DNS / redirect / idempotency hard checks remain as defense in depth | `hooks.py` · `skills.py` · `pricing.py` · `agent_runtime/policy_gateway.py` |
| **V Evaluation** | golden-set rule scoring + optional LLM-judge + **baseline regression gate**; the unified `eval-v1` protocol separates rules from model judging, treats judge failures as inconclusive, and never lets a judge override a rule failure | `agent_eval.py` · `run_golden.py` · `agent_runtime/eval_protocol.py` · `golden/` |

### Harness control plane and executors

- **One policy authority**: `PolicyContext` / `ToolCall` / `PolicyDecision` cover sequential, parallel, programmatic (PTC) and write-confirmation dispatch. Argument and policy-pack hashes are computed in one place. Allowlists, web access, leases, project stage, budget and deadline are decided by the gateway; realpath boundaries, DNS resolution, redirects, command denylists and tool idempotency ledgers stay intact. Top-level chat no longer guesses write intent from prose; every delegated mutation requires a `ToolSpec` allowlist and a parent capability lease, including EXEC/ADMIN tools. A top-level parent derives that lease only from the child's effective allowlist; delegated agents cannot widen it themselves.
- **One external Run ledger**: `turn_id` is reused as `run_id`, so SSE frame contracts do not change. Events append with a monotonic `seq` under `BEGIN IMMEDIATE`; checkpoints are content-addressed, dispatch claims block duplicate side effects, and ambiguous side effects become sticky `unknown`. `turn.started` / `turn.finalized` form resume generations, and atomic settlement prevents an old pending write from finalizing a newer turn.
- **Four executor families share the state model**: Plan resumes in place after interruption; completed DAG nodes are not rerun; workflows keep their existing event sequence while projecting into RunStore; background jobs restore metadata only after restart and never resurrect OS processes. During migration, legacy JSON / journal state remains the specialized recovery source while RunStore records unified events.
- **Unified evaluation data plane**: `POST /api/evals` creates golden or workflow evaluations; `GET /api/evals`, `/api/evals/{id}` and the event cursor read results. The server binds the current project and real policy-pack / tool-registry hashes. `baseline_ref` resolves by project, dataset and case; pass→fail regressions and threshold misses affect the verdict, while missing or cross-project baselines are inconclusive. The AI console's Evaluation tab shows rule, model-judge and baseline-regression status.
- **PTC deferred-write confirmation**: staging freezes project, session, Run, code root, stage scope, memory scope, read proof, journal turn, and the source Agent's lease, allowlist, `ToolSpec`, tool implementations and dispatch generation. Confirmation restores that scope and rechecks policy against the frozen source authorization instead of a newly cached Agent's current permissions. Pending → in-flight → outcome handoff is lock-atomic, multiple pending writes aggregate per Run, and settlement happens only after all are resolved. With `EDIT_CONFIRM=1`, bridge confirmation is rejected so an inner staged edit cannot be misreported as successful.

Three design commitments run through all of it:

1. **Reuse the guardrails** — native function-calling and parallel batches go through the existing guardrails instead of opening new execution paths. One set of semantics, not two.
2. **Bounded** — trails, observations, history and batches are all truncated or summarized; context and prompts never explode.
3. **No overreach** — the orchestrator only rewrites *not-yet-executed* tasks, writes are never concurrent, hook exceptions are always swallowed.

## The workbench

The Q&A page and the coding workbench are **two modes of one Web UI**; the desktop app is just that UI in a native window. Since December 2026 the default is **Zhiyuan White · DocMind** (internal key `harness`): mist-teal canvas, plain white cards, a teal-green primary accent and amber evidence markers, with no glass material by default.

| Layer | Current values |
|---|---|
| **Default skin** | Zhiyuan White · DocMind (`harness`) |
| **Optional skins** | Zinc · Graphite Night · Paper · Observatory · Seed (re-rollable) · Warm White (brick orange) · Ink Night |
| **Workbench palettes** | Light · Observatory · Warm Paper · Ink Night |
| **Top navigation** | Only the product modes “AI Q&A / Code Workbench”; conversations, knowledge, evidence, trace and insights all belong to the current conversation |

- **Unified shell**: the global top bar owns mode switching, the platform assistant, subagents, memory and new-chat; the right “Sessions & Knowledge” rail holds the project knowledge base, workspace sessions (search / fork / delete), model and settings. The main pane has six tabs: **Chat / Evidence / Trace / Knowledge / Context / Fleet**. Tabs wrap and icon targets stay touchable on narrow screens.
- **Conversation-scoped insights**: Context reports turns, text volume, trace events, tool usage and model-window occupancy for the current conversation only. Fleet lists only its main agent and subagents — a single main agent gets a compact summary instead of an empty network. The cross-session ledger and project archive are shown only after explicitly switching to “History ledger”.
- **Per-turn context usage**: live during generation, and each successful turn persists a whitelist-only numeric snapshot (no prompts or answer text). Reopening Context shows “saved usage”; older sessions without snapshots honestly stay in a waiting state — no estimates and no borrowing another conversation's ledger.
- **Collapsible, filterable trace**: the latest turn opens by default and older turns collapse to a two-line question summary. Filters cover failed steps and tool steps only; failure follows structured success/error fields, not the mere presence of words like “failed” in tool logs. The standalone `/trace` entry separates real-model, unlabeled and test/simulated ledgers (default: real only) with source, result, search and pagination controls.
- **Checkable evidence**: file references (`path:line`) and produced artifacts are grouped by turn; only paths that really exist are listed. The empty state says how many turns were checked and distinguishes “a tool read it” from “the answer cited it”.

Panels are grouped by what you are trying to do:

| Group | Panels | What it answers |
|---|---|---|
| **Understand the code** | AI assistant · Symbol map · Relation graph · Unity graph · Flow graph · Change overview · Region map | Symbol-level search, inheritance and reference relations, the decision chain of every turn, uncommitted changes, region dependency DAG |
| **Change & accept** | Selection AI · Scene canvas · Runtime timeline · EDA multimodal acceptance · Live conversation | Explain / rewrite a selection; visualize and edit `.tscn`; the gameplay event timeline; three-state acceptance of Vivado / KLayout reports; camera and voice straight into a local realtime model |
| **Engineering facilities** | Tasks & generation · GPU monitor · Run & engine · AI console · Asset center | Task branches and ComfyUI generation, VRAM leases and queuing, engine launch and embedding, conversations / operation history / skills / unified evaluations, asset library and generation |
| **Foundations** | Work overview · File tree / editor · Unified settings · Model settings | Only continue-work, project tools and “Ask AI”; multi-tab CodeMirror, one place for model / MCP / Agent policy / voice config |

A few worth calling out:

- The **relation graph** uses a **left-to-right layered inheritance tree**, not force-directed. On a real project it measured 1485 nodes and 1245 inheritance edges — force-directed turns that scale into a hairball. The layered tree makes inheritance readable at a glance; the cost is that wide fan-outs fold into an "N subclasses" card (click to expand), and search narrows to the relevant subtree.
- **Artifact cards**: files the model wrote and screenshots it took are rendered **directly under the answer** — images as thumbnails, files as clickable names. No more hunting through paths for "what did it actually produce".
- The **scene canvas** draws Godot `.tscn` as a node graph, parent edges and instance edges in separate colors, properties and positions editable, **everything undoable and undo restores the file byte-for-byte**.
- **Live conversation** streams camera / screen-share frames and voice into a local realtime multimodal model over WebSocket.
- The **task panel** carries four actions: scope validation, snapshot, snapshot rollback and impact analysis — you first pin down which paths the task is allowed to touch, and a violation is rejected on the spot; rollback restores files to their snapshot content **byte for byte** (files created after the snapshot are removed; before 2026-11-01 the snapshot stored decoded text, so a non-UTF-8 file was permanently rewritten with replacement characters during "snapshot → revert" — and the revert still reported `ok: True`. Snapshots now carry `content_b64` + `sha256`, and a hash mismatch is reported as a failure); a task branch opens a git branch named `docmind/<task>` and refuses to switch while the worktree has uncommitted changes.
- **Three rollback granularities**: **per turn** (`dev_undo_turn`) — every write inside the
  project automatically leaves both its pre-write **and post-write** content behind (a single
  write funnel + an append-only journal + content-addressed blobs; since 2026-11-01 the
  post-write bytes are stored too, so a file removed by something outside the journal can
  still be recovered by its fingerprint), so **no commit and no manual "take
  snapshot" click is required**; it dry-runs by default and only lands with `apply: true`;
  files changed after that turn are skipped with an honest conflict report instead of being
  overwritten; the same turn cannot be undone twice; the journal keeps 200 turns / 7 days
  (blobs are truncated on the same window; the price is at most 2× storage, held down by
  content addressing deduplicating identical writes).
  **Per task** — the task panel's snapshot/rollback above, restoring the files the task
  declared. **Per changeset** (`dev_rollback_changeset`) — `git revert` inside each region's
  own git repository, producing inverse commits without rewriting history, and it does not
  count as done if any region fails. There is also restoring a single file to a given commit
  (which lands as an ordinary uncommitted change, so it can itself be rolled back).
- **Context memory**: “Memory” inside the composer's More menu opens a right-hand drawer with the content actually injected next turn — L0 constitution / L1 profile / L2 shared memory / L3 task book / L4 session hooks / history summary. Constitution, profile, task book and hooks are editable; candidates can be adopted or promoted; relation edges can be added/removed; the index can be rebuilt.
- **Voice models**: the endpoint, model and voice of STT / TTS / realtime Omni are edited and persisted from the settings page — **no `.env` edit and no restart**.
- **Plan runs**: “Plan” inside the composer's More menu opens the Plan panel — give it a goal and a review interval and the model keeps executing the task book in the background, **and does not stop until every item is crossed off**; once closed out it switches to periodic review (reviewed every change? actually ran the tests? anything obviously missing? what could still improve?). Each turn's actions and the trade-offs the model logs itself land in the decision ledger for later review. When a real approval gate blocks a child agent, its `needs_confirmation` event is surfaced and the Plan persists as `waiting_approval` without advancing; the panel can approve or reject, and that answer is injected into the next turn. **Only the user can stop it**: closing the panel does not, the model has no stop tool, and ordinary chat requests return 409 while a Plan runs or waits for approval.
- **The UI keeps work entries, not telemetry**: the overview no longer shows file counts, semantic coverage, onboarding checklists or empty recent-file boilerplate; the composer no longer repeats model / context status or quick prompts. Normal resource status stays hidden, degradation appears automatically, and “More → System resources” opens details on demand. Chat history and the AI console live under More; there is no permanent right-edge chat handle.

## Capabilities

### The tool surface: declarative, grouped by domain

Classification is **declarative** (`agent_runtime/tool_domains.py`), never inferred from names — a new tool that doesn't declare a domain fails the gate. The full list is available at runtime via the `tool_catalog` tool.

| Domain | Covers |
|---|---|
| `files` | Read/write inside the project, content / symbol / glob search, reference location, atomic multi-file rewrite, read/write/delete outside the allowlist |
| `verify` | Run tests, CI conclusions, contract validation, dependency reconciliation, index rebuild, changeset rollback, **per-turn undo**, approval status |
| `frontend` | Start a dev server, click / type / read in a real browser, capture and drive the desktop, **visual locate + visual click**, Vue component-level and app-level acceptance |
| `preview_adapter` | Design a declarative preview adapter for a new file type or runtime: draft → approve → controlled refresh → rollback → fixture test |
| `mcp` | Connector config and probing, calls, official Registry search, **candidate discovery from a natural-language need**, capability approval, isolated install and audit |
| `plan` | Plans, region proposals and application, region read/write/verify, workflow start, lanes, handoff, pricing, refactoring; session timers (`timer_set` / `timer_list` / `timer_cancel`) and Plan decision logging (`plan_decision`) |
| `task` | Defect registration and updates, skill creation and approval, asset registration and catalog |
| `git` | diff, log, per-region commit, commit-all with a recorded changeset |
| `data` | Data file inspection and generation, DOCX / PDF / PPTX / XLSX artifacts, numeric evaluation, video prompts |
| `jobs` | Run commands, run Python (sandboxed subprocess), inspect and cancel background jobs |
| `web` | Search, fetch page text, bulk research, subtitles, translation, weather, **built-in browser** (public web only) |
| `knowledge` | Search uploaded material, memory read/write, recall experience |
| `game` | Launch / stop / hot-reload the engine, engine screenshot, numeric simulation, impact analysis, pre-release check, task registration |
| `eda` | Really run Vivado / KLayout / simulation and parse the output, turn online reports into structured facts, produce a three-state acceptance verdict |
| `net` | HTTP requests constrained by an allowlist (SSRF defense) |
| `catalog` | Look up tool inventory and usage by domain |

### Long-term memory: layered, retrievable, auditable

Enable **Layered memory v2** in Settings; when off, the old verbatim memory path and prompts are unchanged. Memory is **file-first, with SQLite as a rebuildable index** — a broken index cannot lose facts, and legacy stores migrate per project instead of leaking into a global bucket.

| Layer | What it holds | Mechanism |
|---|---|---|
| **L0 Constitution** | Working principles the model cannot change; the user can edit them | Injected every turn, 600-char cap; version / hash / gate checks; critical clauses bind real code gates |
| **L1 Profile** | Explicitly stated name, language, timezone, location, notes; observed usage habits | File-first (`profile/declared.md`); declared and learned data are separate; no inference of unstated attributes; learned habits can be cleared |
| **L2 Shared memory** | Cross-project facts and lessons | Promotion gate: passing receipt + adoption/4–5 stars + genericization; unpromoted project candidates stay retrievable on demand; new evidence can mark an outdated candidate `superseded`; shared items carry `superseded_by/valid_until`, and a replacement takes effect only after promotion |
| **L3 Task book** | todo / doing / done board for long tasks | Drafted from plans or sustained action; **completion requires a test/acceptance/merge receipt**, visible across windows |
| **L4 Session hooks** | Key agreements, error signatures and next step for this window | Survive compaction; errors roll up across sessions; 80-item cap, unpinned old items evicted first |
| **L5 Archive** | Compacted early turns and legacy memory | Append-only; the UI can replay full history — compaction only shrinks the model's working window |

Retrieval and consolidation:

- **Hybrid recall**: keyword + bge-m3 semantic vectors (1024-d) + importance / confidence / recency, then 1–2-hop Personalized PageRank over relation edges. If embeddings are unavailable it falls back to keywords without blocking chat.
- **Per-turn async consolidation**: a single worker extracts reusable facts/lessons, skipping greetings, empty summaries and explicitly unverified turns; candidates stay project-scoped and are never auto-promoted. Measured consolidation cost with deepseek-v4.1-flash is about **¥0.001/turn** (model- and input-dependent).
- **Auditable**: test / acceptance / merge / review receipts are immutable; a `test/pass` receipt is granted **only for `[exit code 0]`** from `run_command` — never by the "does the output contain failure wording" judge, which cannot recognise a pytest failure and would hand a credential to a test suite that never ran; 4–5-star feedback adopts or promotes, 1–2 stars freezes promotion; cross-session error ledgers and L4 injection are char-budgeted.
- **Failure judging is structural**: `run_command` success is decided by **exit code + command family**, never by "does the output contain failure wording". The old judge only recognised a handful of Chinese tool-error strings, so `[exit code 1] FAILED tests/...` read as success — a genuinely failing command wrote no L4 "easy to trip over" hook, was not charged to the retry budget, never fed the 3-strike circuit breaker, and the model was told the step worked. Commands whose non-zero code *is* the answer still pass (`grep` / `diff` / `test` / `which` / `pgrep` and friends at code 1; ≥2 is still a failure), which is exactly why this hole was **not** patched by adding `FAILED` to the marker table.
- **Eval traffic is isolated**: golden runs (`run_golden.py`) send memory **writes** — both the legacy store and the layered v2 store — to a dedicated `eval-golden` scope while still reading from the project under test (changing the read path would change the prompt and break baseline comparability). The reason is concrete: 55 of the 56 memory sessions in the real project were golden runs, and 54 of the 136 episode rows in the legacy store match a question from the bank verbatim — while the promotion gate only accepts receipts from real turns. Pass `--memory-write-project ""` to opt back in for memory regressions.
- **Editable panel**: the "Context memory" drawer shows what is actually injected, supports editing the constitution/profile/hooks/task book, adopting/promoting candidates, adding/removing relation edges and rebuilding the index; the "project long-term memory" layer supports per-item retire/delete (ownership-guarded, cross-agent deletes rejected); "Last turn" shows the actual injection snapshot.
- **Injection budgets**: L0 constitution (600) and L1 profile (500) chars are **fixed** — a bigger model does not make them longer, and neither layer has a "skip this turn" fallback. L2 shared (800), L3 task book (400) and L4 hooks (600) are **floors**; the discretionary pool grows a ceiling of `prompt budget × 2%` (capped at 3200/1200/2400), so an 8k local model gets exactly today's values while a 1M-window model still cannot exceed 6488 chars. Tune with `DOCMIND_MEMORY_INJECT_RATIO`.
- **Where compaction actually fires**: the trigger is this model's prompt budget × 0.8 (`COMPACT_TRIGGER_RATIO`), plus a 200-turn hard cap (`DOCMIND_SESSION_MAX_TURNS`) and a 7000-token fallback (`DOCMIND_COMPACT_TRIGGER_TOKENS`). Measured: of 923 session files only 3 carry a summary, all of them probe/verification fixtures, and the longest real session is 10 turns — so **on large-window models compaction effectively never fires**; it genuinely serves small-window local models (the 7000-token fallback path). No absolute token cap is added on purpose: that would introduce unverified truncation behaviour on large windows, while "never fires" is currently a fact, not a misconfiguration.
- **Invalidation and maintenance**: shared items can be marked superseded manually (kept for audit, removed from recall); `python -m agent_runtime.memory maintain` is a dry run by default, and with `--apply` it dedupes candidates and shared items (pinned items are skipped), archives expired superseded/merged items under `archive/memory/`, and rebuilds the index. The **Health** button at the bottom shows shared/candidate/duplicate/missing-vector/stale counts, the context budget and 7-day consolidation metrics, with preview/apply maintenance actions.
- **Learning-loop funnel**: a row at the bottom of the Health panel shows the seven counts **with the unit of each stage spelled out** — the first four (real turns → changed files → ran tests → got a receipt) count *turns*, the next two (adopted → promoted) count *items*, and shared-layer re-injection counts *sessions that received an injection* (event count is shown alongside, since 63 injection events can come from as few as 21 sessions). Adjacent stages in different units or scopes are **never** reported as a break: the panel marks the handoff ("⇢ units: turns→items") and the verdict reads either "breaks at A → B (unit: turns)" for same-unit pairs or "stops at the handoff A (turns) → B (items)" across units. A stage whose judging field is missing on every row is labelled "undecidable" instead of a breakpoint — a blind gauge is not a dry spell. The last stage covers L2 shared recall reaching the prompt only; L3/L4 injection is not in that metric, so the label does not claim to cover all injection.

### Vision and video: from "visible" to evidence-based acceptance

- **Semantic UI acceptance**: the memory-health panel uses a real browser to cross-check project name, project ID, active tab, item counts and shared state. DOM/API evidence, screenshot hashes and runtime diagnostics are retained; missing evidence, truncated text or hidden elements produce `inconclusive`, never a pass based only on "the page opened".
- **Task utility for memory**: the panel labels items as useful now, useful later, needs validation or not recommended for injection. Cross-project reuse, retired items and sensitive content are hard-suppressed. Rule scoring stays separate from the calibrated judge; insufficient samples or agreement/coverage below 0.8 cannot override conclusions outside the hard-suppression set.
- **Video timeline**: `POST /api/vision/video` probes the whole clip for scene changes and prioritises keyframes. Each frame yields state, event, confidence and visible evidence, followed by start/end coverage, ordering and maximum-gap checks. User-supplied SRT/VTT/JSON subtitles or timestamped transcripts align to keyframe timestamps; transcript text remains untrusted observation.
- **Event annotation evaluation**: the endpoint accepts `video-events-v1` JSON annotations and performs ordered one-to-one matching within timestamp tolerances. It reports precision, recall, F1, misses, false positives, forbidden events and low-confidence events; required-event metrics are separate from optional events, and matching prioritises required events. Annotation timestamps must strictly increase, and a missing timeline returns `inconclusive`. `tests/fixtures/video-events/` contains a synthetic seed annotation file plus `real_workbench/`, a real workbench dataset explicitly labelled `model_assisted` rather than human-labelled, contains three non-overlapping clips for chat-to-graph opening, Web-preview interaction with graph restoration, and a stable-graph negative sample, covering event localisation, ordering and false-positive suppression; the manifest records source-media hashes and intervals and can be checked with `--lint-only`.
- **Annotation review and gold gate**: annotations may carry `review_status`, `reviewer_id`, timezone-aware `reviewed_at`, `review_notes` and `reviewed_content_sha256`. Approval requires reviewer, timestamp and content hash; the hash covers normalized annotation semantics, so changing title, events, duration or media hash invalidates the review and lint reports `annotation_review_stale`. Only `human` or `model_assisted` origins with a still-valid review derive `gold_eligible=true`; `synthetic`/`unspecified` cannot be promoted even when marked approved. Lint and benchmark reports show the gold-case count and distinguish `evaluated_cases` from `dataset_cases`, so fail-fast partial runs are never labelled as full-dataset gold; history keeps evaluated/dataset totals and reported gold counts but marks them `verified=false`, so a history record is not itself treated as gold evidence; Ordinary `--save-baseline` remains compatible, while `--save-gold-baseline` and `--gold-baseline` additionally require every case to pass valid human review and, on load, bind each case's media hash, annotation content hash and review summary back to the current dataset, so editing hashes inside the baseline alone cannot forge gold status. The three model-assisted `real_workbench/` clips are not human-reviewed, so their gold count remains 0/3. Local review entry point: `python -m agent_runtime.video_annotation_review --dataset <dir> list` reads statuses; `... packet --output <new-dir> --max-frames-per-case 24` builds an offline review packet (FFmpeg-PTS event-boundary frames, contact sheet, static HTML and JSON, with no vision-model call; frames are downsampled to 640×360, media copies are capped at 2GB, PTS parsing at 200k frames/300s, and the output directory must not exist and is published without replacement); `... approve --case <id> --reviewer <id> --notes <text> --reviewed-at <timezone-aware ISO time>` approves and `reject` rejects. The command computes the content hash, reloads under the dataset lock and atomically rewrites the annotation, and appends to `<dataset>/annotation-reviews.jsonl` by default while refusing to overwrite dataset files; the v2 ledger uses prepared/committed/aborted phases, stores the original annotation backup in prepared, and can commit, abort or restore a missing annotation from the current hash on the next review; it checks the 50MB total capacity before append, truncates a torn trailing line, accepts closed v1 records and explicitly rejects unclosed v1 prepared records. Reviewer identity is asserted by the local command and is not authentication—the gold gate verifies review records, content binding and process consistency, not the operator's real-world identity.
- **Multi-reviewer agreement and adjudication**: `submit --case <id> --reviewer <id> --input <review.json>` stores independent ballots under `<dataset>/independent-reviews/`; one reviewer may cast only one ballot per dataset version, media and annotation content, and ballots never overwrite each other. The `video-independent-review-v1` input must cover every event with `confirm`, `correct` or `reject`; corrections carry `timestamp_s`, and reviewers may vote to retain original forbidden events. `agreement --case <id> --min-reviewers 2 --min-agreement 0.8` reports per-event vote counts, acceptance and its Wilson 95% interval, Fleiss κ, pairwise agreement, median timestamp and absolute deviation, plus forbidden-event retention; the summary includes both macro Fleiss κ (mean of per-event κ) and pooled Fleiss κ (merged marginal categories). thresholds must exceed 0.5 and ties or insufficient agreement are conflicts. `adjudicate` produces a candidate by default, while `--apply` rechecks under the same dataset lock, applies majority timestamp corrections or removals, preserves raw event metadata and writes gold with `reviewer_id=adjudication`; `synthetic`/`unspecified` never become gold. Use `round-create --case <id> --reviewers <id1,id2> --min-reviewers 2 --min-agreement 0.8` to assign a round and `round-list`/`round-close` to manage it; `submit`, `agreement` and `adjudicate --round <id>` then count only that round's assigned reviewers, round thresholds can only be raised, and closing a round blocks new ballots while preserving existing agreement. The legacy ad-hoc flow without `--round` remains compatible. `reliability --case <id> [--round <id>]` read-only reports each reviewer's confusion matrix, precision/recall/F1, false-accept/false-reject rates, timestamp-correction MAE/median error/within-tolerance rate and assignment completion against the current adjudicated annotation; unmatched new gold events count as misses and assigned reviewers with zero ballots remain visible. With `--leave-one-out --min-agreement 0.8`, the other reviewers' majority forms a temporary event gold before evaluating the reviewer; at least three same-round reviewers and an original annotation snapshot are required, events where the others form no majority count as unresolved, and unavailable cases return an explicit reason. These are descriptive consistency metrics, not independent calibration, because the current gold may include the reviewer's own ballot. `report --output <new-dir> [--round <id>]` builds a read-only management report (HTML + JSON) with dataset gold counts, open/closed rounds, submissions, reviewers, per-case events, round assignments and reviewer reliability; a scoped round includes only its case, non-adjudication stale rounds are rejected, and the expected pre-adjudication hash is explicitly marked. `export --output <audit.zip>` writes an audit ZIP containing the dataset manifest, current annotations, rounds, independent ballots, review ledger, summary and SHA256SUMS, with no original media by default; expanded content is capped at 200MB and 20k entries, files are read under the manifest lock and verified against existing hashes, an explicitly named missing ledger is an error, and publication is no-overwrite atomic with a fallback copy. `verify-export --input <audit.zip>` validates a bundle without a dataset: it rejects duplicate paths, absolute/backslash/colon/dot-segment names, non-regular files, unknown paths, oversized expansion, missing or duplicate SHA256SUMS, per-file hash mismatches, manifest version/summary identity mismatches and invalid annotations. `import-export --input <audit.zip> --output <new-dir>` verifies the bundle before restoring it, rechecks each member's SHA-256, path and expansion limit, writes files with mode 600 and rechecks that the source ZIP was not replaced before publishing; annotations and subtitles are moved from the `annotations/`/`subtitles/` members back to their manifest-declared relative paths, independent ballots and review rounds are moved from `reviews/` back into the dataset's `independent-reviews/`, and the review ledger is moved to the dataset root with each record's `dataset_root`/`annotation_path` rebound to the restored paths (the ledger chain is re-validated after rebinding, so the restored directory can keep calling `approve`/`reject` and `reliability` keeps its historical snapshots); a pre-adjudication round whose content hash changed is accepted as a historical round; once media is restored the directory can be exported again, yielding an equivalent bundle with the same `dataset_hash`, case/event/gold counts, submissions, rounds and reviewer count as the original; media-free bundles return `media_required=true` with the missing case list. `restore-media --restored <restored-dataset-dir> --source <source-media-dir>` restores clip media and source media by the manifest-declared `media` and `source.media` relative paths and their SHA-256: an existing target is hash-checked before being skipped (so the command is repeatable), a source hash mismatch fails, writes use a temp file + fsync + no-overwrite publish, symlinked targets and escaping paths are rejected, the result reports `copied`/`already_present`/`missing`/`complete`, and the exit code is 1 when media is incomplete. Web entry: the workbench chat dock's 审阅 drawer reads the dataset under the current project's `.docmind/video-review`, showing case status, per-event agreement and reliability read-only; a reviewer enters an identifier and marks each event confirm/correct/reject to submit an independent ballot, and can create/close rounds — write calls require `X-DocMind-Surface: workbench` (the same gate as Plan long runs), the dataset path is pinned inside that directory and arbitrary external paths are refused, and the reviewer identifier is asserted by the page rather than authenticating identity.
- **Batch event benchmark**: a `video-event-dataset-v1` manifest references media and annotations by dataset-relative paths and validates media SHA-256, path boundaries, thresholds and case count. A case may use `source` to record source media, source hash and start/end seconds; datasets can forbid overlapping source intervals and validate interval length against annotation duration. A case may also reference an SRT/VTT/JSON subtitle or transcript file; the default analyzer feeds timestamped text into per-frame visual reasoning, and the subtitle hash is part of the dataset fingerprint. Each case runs sequentially and the report includes micro- and macro-averages. `--lint-only` checks required-event subtitle evidence, subtitle-to-event coverage, timeline bounds and forbidden-event conflicts without calling a vision model, writing a `video-event-dataset-lint-v1` report; cases without subtitles remain valid and report `null` coverage. `python -m agent_runtime.video_event_benchmark --dataset <dir> --output result.json` writes JSON and exits 0 on pass, 1 on failure/inconclusive, and 2 on dataset/runtime errors; `--fail-fast` stops after the first failed case. Baseline regression uses `--baseline <prior-result.json> --max-regression 0.02`; dataset ID/version/content fingerprint must match (the fingerprint covers manifest, media and annotation content), and a micro- or macro-metric drop beyond tolerance fails. Baselines are recomputed from case counts and checks, and `--output` cannot overwrite the baseline file. `--save-baseline <path>` saves only a result that passed every gate. `--history <history.jsonl> --trend-limit 5` appends a summary and shows micro/macro F1 period-over-period deltas and consecutive regressions; history cannot share a path with output, baseline or saved baseline. Help: `python -m agent_runtime.video_event_benchmark --help`.
- **Real audio transcription**: video attachments attempt transcription by default through the server-side speech model already configured in Settings, without adding a local model dependency. FFmpeg extracts only mono 16kHz audio and requests timestamped segments. Successful text enters visual context; user-supplied subtitles/transcripts always win. The per-clip limit is 600 seconds. Missing configuration, no audio track, timeout or service failure is recorded in `audio_transcript.audit` while visual analysis continues; failure is never reported as transcription success.

### Waiting and unattended runs: timers + Plan

- **Internal memory check**: the "Memory check interval (minutes, 0 = off)" setting drives a background thread that runs the health report plus conservative maintenance (dedupe / archive stale items / rebuild the index). **The default is 1440 (once a day)** — shipping it at 0 meant the feature existed but never ran in a real install. Scheduling is computed from *when the check last actually ran* (`maintenance-last.json`, also shown in the Health panel), not from process start, so a daily-rebooted machine with a 24 h interval still gets its pass; if it never ran or is overdue, it fires ~20 s after startup. An explicitly saved 0 still means off. The same background pass also computes **disk retention** (`agent_runtime/disk_retention.py`): disposable copies under `.docmind/project_stages`, `.docmind/project_checkpoints` and `dist/` are judged by "workflow reached a terminal status + idle past the retention window + the N most recent stage areas stay protected". **You decide how often it runs** — the Health panel's "Disk retention" section has three fields: reclaim interval in days (**default: every 30 days**, 0 = automatic reclaim off), idle days before a copy counts as expired (default 30), and a whitelist (matching names are never deleted; the built-in `release` / `installer` / `*.zip` entries cannot be removed). The background pass acts once the interval is due, and **the first pass only records a baseline — it deletes nothing**, so an upgrade never wipes several GB on the spot; the first real reclaim lands 30 days later. The same section offers "Rescan" (dry run, measured at 13 s for the whole tree) and "Reclaim now" (a confirmation dialog; the backend returns 400 without `confirm`). Copies whose workflow status cannot be determined go to a "needs review" bucket and are only released if you tick "include unrecognised copies". The CLI has the same semantics: `python -m agent_runtime.disk_retention --state-root .docmind --project-root .` only reports, `--apply` deletes.
- **Model-set timers**: `timer_set` / `timer_list` / `timer_cancel` — for "wait for a background build", "poll a long job", "check back in a while". Reminders are injected **right before the model composes its next message**, so a timer raised inside a turn can fire within that same turn. Repeating timers never self-close: the reminder text carries the matching `timer_cancel(timer_id)`, and the model must cancel once the work is done.
- **Plan runs (workbench only)**: the "长跑 / Plan" chip in the composer opens the Plan panel. Give it a goal and a review interval, and it drives the real agent unattended. **The task book is the stop gate**: nothing stops until every item is `done` / `done_pending_merge`; after that it switches to periodic review, asking four questions each interval — did you review every change, did you actually run the tests, is anything obviously missing, what could still improve? New work gets appended to the task book and execution resumes.
- **Only the user can close it**: the model has no stop tool; `/api/plan/stop` requires `confirm=true` behind a second confirmation dialog, and **closing the panel is not stopping**. While a Plan runs, ordinary chat requests return 409 so a user message and the background runner never drive the same session. Every `/api/plan/**` route checks `X-DocMind-Surface: workbench` (403 otherwise), and the panel only exists in the workbench.
- **Decision ledger**: each turn's goal, action list, conclusion and task-book snapshot — plus the trade-offs the model records itself via `plan_decision` — append to that session's `plan-log.jsonl` and render in the panel's ledger. That is what you review afterwards instead of trusting the model's recap.

### A few deliberate design choices

The tool inventory answers "what exists"; it cannot answer "why it is cut this way". The following are choices made on purpose in the implementation:

- **Browsing and page interaction live in two separate session domains.** The built-in browser (`browser_action`) is public-web only, behind **five gates**: protocol, hostname suffix, IP range, DNS resolution and re-check after navigation. Local page interaction (`dev_page_action`) is loopback-only. The two **share no session domain** — the model cannot use the "look at my machine" channel to read the public web.
- **Visual locate and visual click are two tools** (`vision_locate_click` / `vision_click`). Merge them and the model concludes "locate succeeded, so clicking is allowed". The click is released only when a **human approval record** says so; the model saying "confirmed" counts for nothing.
- **Engine control and the HTTP endpoints share one implementation** (`engine_start` / `engine_stop` / `engine_reload` ↔ `POST /api/engine/start|stop|reload`), including the GPU lease and the engine logs — there is no state where "the UI stopped the engine but the model can still start it".
- **EDA acceptance judges, it never rolls back** (`eda_run_script` / `eda_report_gate`). It really runs the script and parses the output (fail-closed: `tool_unavailable` when the tool isn't installed), turns online reports into structured facts and returns a **met / unmet / uncertain** verdict. A real rollback still goes through the human approval gate.
- **Programmatic tool calling is an independent switch** (`DOCMIND_PTC_BRIDGE` / `DOCMIND_PTC_BRIDGE_WRITE`, off by default). When enabled, the model can call other tools programmatically from inside a single `python_exec`; writes go through out-of-band confirmation + project / session isolation + restoration of the original execution scope + a hard-floor re-check. Pending writes hand off to in-flight and outcome under one lock, aggregate per Run, and settle only after all are resolved; a resumed turn never reuses an older turn's final event.
- **Prompt-cache hit rates, reported as two numbers.** The usage panel shows both the **by-token** rate (88% on this machine) and the **by-turn** rate (13% before the change) — the token rate alone hides the fact that cross-turn reuse barely happens, since re-sending within a long turn hits naturally. The thing that broke the cross-turn prefix was the second-precision `current time` block; on 2026-11-01 the trimmer was changed first and the message moved second: `_fit_budget` now uses two boundaries and deletes **whole history units** (the prunable region lies between the fixed head and a protected volatile tail; a unit carrying an "unfinished last turn" resume note is 3 messages and is deleted as one, which also fixes a latent bug where the old pair deletion orphaned the resume message). The time block now sits after the history and before the current question, so `[fixed blocks + full history]` is a stable cross-turn prefix. A new by-turn number will only be reported once real traffic has accumulated again — not pre-claimed.

### Workflows: two systems, don't mix them

| | Development workflow | Tool-flow orchestrator |
|---|---|---|
| Entry | `start_workflow` / `POST /api/agent/workflow/**` (a group of endpoints) | `POST /api/flows` |
| Lifecycle | plan choice → plan approval → execute → staged apply/review/cleanup → acceptance → visual feedback → checkpoint / rollback → interrupt / resume / revise | list / save / delete / run-step |
| Character | Persists across windows, human gates, SSE event stream (with replay and heartbeat) | Lightweight |

The backend can use LangGraph (falling back to a deterministic manager when it isn't installed); the frontend shows an in-conversation card, a human-gate modal, and a product preview.

## Guardrails

This is where Agent Workbench separates itself from "call an API and call it an agent". Every mechanism below is **testable**:

| Guardrail | Mechanism |
|---|---|
| **Evidence floor** | Claims must land: file line numbers, code-block hashes and retrieval hit counts are hard thresholds. A truncated retrieval result may **not** be presented as the full set — the deterministic count self-check turns that red. |
| **Capability leases** | Read-project / read-external / write-project / write-external / execute / network / admin are leased **separately**. A model quietly reading outside the project is visible. |
| **Human approval ledger** | MCP connector & capability assembly, tool installs, preview-adapter rollbacks, skill rollback/update and **visual clicks** all pass `require_approval`. The ledger is appended to `.docmind/approvals.jsonl` and is queryable. **An agent cannot approve itself** — `dev_approve` only accepts a human's action in the workbench. Reversible desktop clicks / typing / drags **run without per-action approval** (see "Scope & limits"); dangerous key combos are stopped by the `desktop_actions._VK` whitelist instead. |
| **Tiered execution confirmation** | `DOCMIND_EXEC_APPROVAL` / `TIER2_CONFIRM` / `TIER3_CONFIRM`; the third tier takes three deliberate clicks. |
| **Region governance** | One button slices a project into assets / values / behaviors / levels / ui / audio / net / bugs, each with its **own git repo**. Cross-region writes are rejected; dependencies form a one-way DAG and contract validation prevents cyclic coupling. |
| **Self-reported artifacts** | A tool reports what it actually wrote **at the moment it wrote it** (path / label / size / evidence chain), shipped with the observation event. A failed write is not an artifact. |
| **No overreach** | The orchestrator only rewrites *not-yet-executed* tasks and never rolls back side effects that already happened; writes are never concurrent; hook exceptions are always swallowed. |

## Quality

| | |
|---|---|
| Backend tests | The full suite lives in `tests/`, mostly `unittest.TestCase`; CI runs all of it every time but **sharded across 4 parallel jobs by file** (deterministic size-descending round-robin assignment, `python -m unittest <this shard's modules>`), with a separate pytest lane for module-level `def test_*` (sharded the same way) — both `pytest` and `unittest` collect them |
| Frontend tests | `node --test` runs the production modules directly, no post-bundle testing |
| CI | One GitHub Actions workflow, SQLite sharded into 4 parallel jobs + a Postgres 16 matrix, 60-minute job timeout: dependency install (torch comes from PyTorch's official CPU index — hosted runners have no GPU, so a 3.27 GB nvidia-*-cu13/triton payload never gets installed) → frontend build → frontend tests → **frontend lint (eslint)** → **privacy gate (machine paths / real session ids / key shapes)** → **doc-reference gate (git-tracked paths + line ranges)** → compile check → **static defect gate (ruff F821/F811/F402/F541/F841/F401/W605/SIM115)** → full test suite (sharded) → strict Postgres integration → live LLM smoke → **browser regression gate (six browser suites on chrome + mock backend + deterministic seed)**. The **eval gates / mutation-test battery / retrieval regression / offline workflow acceptance** are repo-wide, so they live in a separate `capability-gates` job that runs once, in parallel with the test shards (previously they ran on every shard — 4× duplicated — and lengthened the slowest shard). The **changed-line coverage gate** (did any test execute the lines this push touched — not a repo-wide percentage) is its own `coverage-gate` job: each test shard uploads shard-suffixed coverage data, and the gate job `coverage combine`s all 4 shards before judging — reading only half the data would misflag lines covered by another shard as uncovered. When either test lane fails it renders the red list as check-run annotations (`tools/ci_red_summary.py`), readable via `gh api repos/{o}/{r}/commits/{sha}/check-runs` plus `/annotations` — no dependency on the objects.githubusercontent.com log-download host that is blocked on some networks. The runner label is pinned to `ubuntu-24.04` (not the floating `-latest`), and `checkout` / `setup-python` / `setup-node` are all on node24 majors (v7), so runs no longer carry a "Node.js 20 is deprecated" warning |
| Mutation testing | Break the implementation on purpose; the gate must catch it. A test that cannot fail is no better than no test. |
| Baseline regression gate | A golden set spanning L1 single-hop / L2 multi-hop / L3 distractor tiers; pass→fail raises **exit code 1**; wired into the frozen release flow |
| Visual regression | Multiple baselines compared pixel-by-pixel; failing when more than 200 pixels differ by more than 4 channels |
| **Design acceptance** | Three tiers: **L1 usable / L2 shippable / L3 scalable**. ① **11 static gates** (font sizes must go through `--fs-*` tokens, spacing on the 2px grid, per-skin token overrides, no `var(--x, colour)` fallbacks, accent readable, motion ≤260 ms, `prefers-reduced-motion` respected, hover implies focus, empty/loading/error states present, neutral hues share a family…). ② **6 measured checks** run in a real browser instead of counting CSS (font-size buckets ≤3, off-grid spacing ≤10%, per-element text contrast resolved from colour values, keyboard reachability, no horizontal overflow, visible focus). ③ **An L3 matrix of 60 combinations** (4 skins × 5 layouts × 2 materials, plus workbench 2 palettes × 5 × 2), each judged on overflow / contrast / rail hierarchy — **a single failing combination fails the tier**. Re-runnable: `python tools/design_acceptance.py --gate` · `node tools/verify_design_acceptance_a.mjs` · `node tools/verify_l3_matrix.mjs --all` |
| **Documented commands** | Every **in-repo script** referenced by this README (both language versions) must actually run: `tests/test_readme_commands.py` extracts the commands, checks the files exist, and asserts `--help` exits 0 for each. It guards against "signature changed or script moved, docs silently rot, reader finds out after pasting". Environment commands (`pip install` / `npm ci` / `uvicorn` startup) are **out of scope** — their outcome depends on the machine and network, and we do not pretend to have verified them |
| Real engines | Godot / Unity / Unreal HWND embedding verified on a real Win32 host: reparenting, style stripping, resize tracking, **real synthesized keyboard and mouse** delivered into the engine, restore-on-detach, DPI consistency |

## Getting started

### Download and run

Grab `DocMind-20261227-ca82477-win64.zip` (167,391,092 bytes, about **160 MiB**) from [Releases](https://github.com/j77156057-art/agent-workbench/releases/tag/v1.1.0-beta.3) and **double-click `DocMind.exe`**.

This is the **v1.1.0-beta.3** prerelease, built from `ca82477` (2026-12-27), SHA-256 `480766ec75873dfcf31f33513a2e8914a855d43fff063ad5047767201a6ab55a`; a `.zip.sha256` sidecar is provided. Compared with v1.1.0-beta.2, this build fixes the realtime voice gateway overflowing its 2-second queue and dropping whole turns with `audio_backpressure` when upstream TLS writes stall at 1x audio pacing: the bounded audio jitter buffer is now 24 seconds, the Omni write timeout is 20 seconds, and retryable `send_failed` / `stream_broken` events trigger reconnect and replay of unfinished audio. The frozen `/api/voice/status` also no longer advertises local Whisper when transformers/torch are absent, so transcription falls back to the browser with a clear message. To repackage, use `packaging/build_release.ps1` with `docmind.spec`.

The package already contains the latest build described in this README (unified Q&A/workbench, in-conversation insights, collapsible and filterable traces, per-turn saved context snapshots). Both the packaged directory and the extracted zip were cold-started with a minimal PATH, an isolated state root and a neutral working directory: `/api/health`, `/api/config` (mock, zero warnings), `/`, `/workbench`, `/trace` and every first-screen asset returned 200, and a mock streaming answer completed (185 SSE events: 171 token events, one final and one done). v1.1.0-beta.3 additionally verified the voice fixes on the frozen package: `/api/voice/status` reports `stt_local_available=false` with a clear browser fallback, and a real 1x WebSocket voice session returned 26 transcript events, 11 text deltas, 2 final replies and 7 model-audio chunks with no `audio_backpressure`.

No Python install, no API key, no network — the bundled local mock model runs the full flow out of the box.

### Run from source

A blank machine needs **Python ≥ 3.11** and **Node 24** (`.nvmrc` and CI both use 24; Node 22 can still build, but the npm guard silently no-ops — see below).

**Network**: only the first dependency install needs the network. After that the default `mock` model runs fully offline with no API key. Cloud models need network and a key.

These commands target **Windows `cmd.exe`** and can be pasted line by line (`REM` lines are comments — harmless if pasted). On PowerShell, replace `.venv\Scripts\activate` with `.\.venv\Scripts\Activate.ps1`.

```bat
REM 1. Python version and dependencies (needs >= 3.11)
python -V
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/ --timeout 300 --retries 10
REM The default install is about 762 MB; direct PyPI can read-timeout on large wheels in China, while
REM the mirror + patient retries finish the job and report failures explicitly — just rerun.
REM To use your own index, set PIP_INDEX_URL.

REM 2. Frontend bundle (build first, then start the backend; the backend also picks up a later build without restart)
cd frontend
npm ci
npm run build
cd ..

REM 3. Configuration (optional — the default mock mode needs no key)
REM Note: this overwrites an existing .env — skip the line on a machine that is already configured.
if not exist .env copy .env.example .env

REM 4. Backend
.venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8000

REM 5. Open
REM   Workbench : http://127.0.0.1:8000/workbench
REM   Q&A page  : http://127.0.0.1:8000
```

> **The default install is about 762 MB** (1.67 GB before the split, roughly 54% smaller) and **does not include torch or `sentence-transformers`**: both only serve the optional cross-encoder reranker. Install `pip install -r requirements-ml.txt` when you want it — that is the only tier with torch (about 3.27 GB on Linux, not part of the default install). The default `heuristic` reranker needs nothing extra.
>
> **Starting the backend before building also works**: `/assets` checks the directory per request, so after `npm run build` just refresh — no backend restart. If nothing has been built yet, `/` and `/workbench` return **HTTP 404 + JSON** (`{"ok": false, "error": "…not built…run npm ci && npm run build…"}`), and `/assets/*.js` is also 404 — not a 200 hint page, not a blank 500.
>
> On Windows, `启动DocMind.bat` is the short path: the first launch creates `.venv`, installs dependencies, installs the frontend lockfile and builds `web/`; after that, double-click and go. It runs `dependency_bootstrap.py`, whose pip step passes `--timeout` / `--retries`, falls back to the Aliyun mirror when the default index fails, and prints each step. Tune it with `DOCMIND_PIP_TIMEOUT` / `DOCMIND_PIP_RETRIES` (default index) and `DOCMIND_PIP_MIRROR` / `DOCMIND_PIP_MIRROR_TIMEOUT` / `DOCMIND_PIP_MIRROR_RETRIES` (mirror); when `PIP_INDEX_URL` is set, that source is used exclusively and no mirror fallback happens.
>
> Use `127.0.0.1` rather than `localhost` (IPv6 resolution on some machines won't connect).
>
> `frontend/.npmrc` sets `min-release-age=2`: npm will not install a package version published less than two days ago — a supply-chain guard. **It requires npm ≥ 11.6 (bundled with Node 24); Node 22 ships npm 10, where the key is silently ignored** — that is why `.nvmrc` is 24: it matches CI and makes the guard real. `npm ci` is unaffected (it installs strictly from the lockfile and does not resolve versions).
>
> **Scope of the old-Python check**: only entries that go through `启动DocMind.bat` / `run_desktop.bat` / `dependency_bootstrap.py` check `Python ≥ 3.11` before installing and print an actionable message. A manual `pip install` + `uvicorn` bypasses it; an old interpreter will fail later with a syntax error — run `python -V` first on the manual path.

### Clean-machine checklist

Run these seven steps on a fresh machine to know whether it will work at all:

| # | Check | Command / expectation |
|---|---|---|
| 1 | Python is new enough | `python -V` → ≥ 3.11. The one-click script rejects an old version **before installing**; the manual `uvicorn` path does not, so check first |
| 2 | Python dependencies install | `pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/ --timeout 300 --retries 10` → no errors |
| 3 | Frontend dependencies install | `cd frontend && npm ci` → exact restore from `package-lock.json` (Node 24 / npm ≥ 11.6, see `.nvmrc`) |
| 4 | Frontend builds | `npm run build` → output lands in `../web` (`web/workbench.html` + `web/assets/`) |
| 5 | Backend starts | `python -m uvicorn api:app --port 8000` → `GET /api/health` returns `{"ok":true}` |
| 6 | It works with no configuration | Start **without creating `.env`** → the provider defaults to `mock` and `POST /api/chat` returns a complete SSE answer |
| 7 | The pages load | Build first, then start (or build after starting — neither needs a restart): `/` and `/workbench` return 200 and every `assets/*.js` referenced by `/workbench` is served; **before building they return 404 + JSON, not a blank page** |

### Two logs that look like failures

- `pynvml ... is deprecated`: a deprecation warning from the GPU-monitoring dependency; it does not affect startup or Q&A and also appears without an NVIDIA GPU.
- When a browser drops the SSE connection mid-stream, Windows' asyncio Proactor may print a `ConnectionResetError` / `_ProactorBasePipeTransport` traceback: that is post-disconnect cleanup noise, not a server crash; reopen the page.

### Using a real model

Switch in the UI (recommended, no restart): top-right of the Q&A page → **⚙ Model settings** → pick a provider, paste the key → it takes effect on save. API keys are never written to the ordinary state file; they are stored per project in the machine's protected secret store and loaded at startup.

Or edit `.env`: `LLM_PROVIDER=qwen` / `EMBEDDING_PROVIDER=qwen` / `DASHSCOPE_API_KEY=...`.

```bash
curl -X POST http://127.0.0.1:8000/api/chat -F "question=Agent 工作台 支持哪些文件格式？"
```

### Retrieval and embedding choices

**Reranking has two tiers**, selected by `DOCMIND_RERANKER`:

| Tier | Value | Needs | Behavior |
|---|---|---|---|
| Default | `heuristic` | nothing | Deterministic secondary ordering by lexical overlap; it does not overturn the RRF order of hybrid retrieval |
| Cross-encoder | `cross_encoder` | optional tier `pip install -r requirements-ml.txt` | Rescores with `DOCMIND_RERANKER_MODEL` (default `BAAI/bge-reranker-base`); **without the optional tier it silently falls back to the original order**, so Q&A still works |

`DOCMIND_RETRIEVAL_MODE` (`dense` / `hybrid` / `hybrid_rerank`) is a separate switch for the retrieval strategy itself, not the reranker.

**Three embedding providers** (`EMBEDDING_PROVIDER`):

| Value | What it is | Needs |
|---|---|---|
| `local` | Character n-gram hashing into fixed-size vectors, **not semantic** — only guarantees the pipeline runs | Nothing, and **no torch** |
| `ollama` | The local Ollama `/v1/embeddings`, default `bge-m3` (the model lives in the Ollama repository, about 1.2 GB), zero key | Ollama running locally |
| `qwen` | DashScope `text-embedding-v3` | `DASHSCOPE_API_KEY` |

When saved through the model settings (or a one-click preset activation), an invalid `EMBEDDING_PROVIDER` is **rejected with HTTP 400 before it is written**, and the response lists the valid values (`local` / `ollama` / `qwen`). Boundary: a value set directly in `.env` does not go through this check — it still falls back to local hashing and shows `degraded` in `embedding_status` on `/api/config`.

## Code map

```
agent-workbench/
├── api.py                 # HTTP / SSE entry point
├── api_routes/            # Domain routers: agent (incl. workflow) · engine · gpu ·
│                          #   eda · projects · resources (assets & ComfyUI)
├── agent.py               # ReAct loop, reflection retry, code-first routing, evidence guardrails;
│                          #   native FC, plan mode, sub-agent delegation, parallel batches
├── tools.py               # The tool registry (grouped declaratively by domain)
├── agent_runtime/         # Runtime contracts and capability implementations
│   ├── policy_gateway.py  # Unified tool-policy decisions and argument / policy-pack hashes
│   ├── run_store.py       # SQLite WAL Run events, checkpoints, dispatch claims, outbox, atomic settlement
│   ├── run_adapters.py    # Plan / DAG / workflow / job state-machine adapters
│   └── eval_protocol.py   # eval-v1 rules / judge / baseline / evaluation store
├── regions.py             # Regions 2.0: declarative config, contract validation, changesets, rollback
├── scene_runtime.py       # Scene canvas core: .tscn block parsing → graph model → controlled edits
├── workbench_fs.py        # Sandboxed file tree, read/write, git history & rollback, symbol map, relation graph
├── game_workbench.py      # Engine catalog / launch / embed, tasks & assets, approval ledger
├── desktop_bridge.py      # Win32: find host window / SetParent embed / resize / focus (pure ctypes)
├── desktop.py             # Desktop launcher (single instance + pywebview window, falls back to browser)
├── dependency_bootstrap.py # Clean-machine bootstrap: create .venv, install deps, install & build the frontend
├── agent_trace.py         # Per-turn trace + token ledger (JSONL, metadata only)
├── sessions.py            # Session isolation + persistence + rolling summary
├── pricing.py / hooks.py / skills.py
├── artifact_tools.py      # Structured DOCX / PDF / PPTX / XLSX generation with read-back verification
├── orchestrator.py        # Multi-agent orchestration: task DAG + parallelism + re-planning + synthesis
├── agent_eval.py / run_golden.py / golden/   # Golden set and the baseline regression gate
├── tools/                 # Acceptance and gate scripts (re-runnable standalone)
│   ├── design_acceptance.py            # 11 static design gates + frozen-tree baseline
│   ├── verify_design_acceptance_a.mjs  # Measured checks A1–A6 in a real browser
│   └── verify_l3_matrix.mjs            # L3 matrix: skins × layouts × materials
├── frontend/              # Vue 3 + Vite workbench (output to ../web)
│   └── src/workbench/
│       ├── components/    # workbench components
│       ├── composables/   # compositional logic
│       └── lib/           # Pure modules (directly runnable by node's test runner)
├── tests/                 # full backend test suite
└── docs/                  # design docs and defect write-ups
```

## Configuration

`.env.example` is a **flat list of optional** knobs, not a required checklist. Groups:

| Group | Representative variables |
|---|---|
| LLM provider | `LLM_PROVIDER` (`mock` / qwen / deepseek / ollama / llamacpp), `LLM_MODEL`, `LLM_API_KEY` |
| Harness vision assist | `DOCMIND_VISION_PROVIDER/MODEL/BASE_URL/API_KEY`, `DOCMIND_VISION_ALLOW_UNVERIFIED` |
| Embedding | `EMBEDDING_PROVIDER`, `EMBEDDING_MODEL` |
| Paths & retrieval | `CHROMA_DIR`, `CHUNK_SIZE`, `TOP_K`, `DOCMIND_RETRIEVAL_MODE` (dense / hybrid / hybrid_rerank) |
| Agent ledger / sessions / resilience | `DOCMIND_TRACE`, `DOCMIND_LANGSMITH_*`, `DOCMIND_CHECKPOINT_POSTGRES_DSN`, `DOCMIND_SESSION_*` |
| Harness policy / runs / evaluation | `DOCMIND_APPROVAL_TTL_SECONDS`, `DOCMIND_CAPABILITY_LEASE_RENEW_MARGIN_S`, `DOCMIND_RUN_STORE_DB`, `DOCMIND_EVAL_DIR` |
| Voice STT / TTS / realtime Omni | `DOCMIND_STT_URL/API_KEY/MODEL`, `DOCMIND_TTS_URL/API_KEY/MODEL/VOICE`, `DOCMIND_OMNI_*` |
| LLM call / web budget | `DOCMIND_LLM_TIMEOUT/RETRIES`, `DOCMIND_WEB_SEARCH_FAIL_LIMIT` |
| Tool channel / sub-agents / planning | `DOCMIND_TOOL_MODE`, `DOCMIND_SUBAGENT_MAX_DEPTH`, `DOCMIND_PARALLEL_TOOLS` |
| Cost circuit breaker | `DOCMIND_BUDGET_CNY`, `DOCMIND_SESSION_BUDGET_CNY` |
| Hot-plug directories | `DOCMIND_HOOKS_DIR`, `DOCMIND_SKILLS_DIR` |

**Some configuration does not live in `.env`:**

- The **web search / URL fetch providers** (`WEB_SEARCH_PROVIDER`, `WEB_FETCH_PROVIDER`, `EXTERNAL_API_ALLOWLIST`) are read only in `config.py` and are not listed in `.env.example`.
- **Approval and access modes** (`DOCMIND_EXEC_APPROVAL`, `EDIT_CONFIRM`, `DOCMIND_ACCESS_MODE`, `DOCMIND_DESKTOP_APPROVAL`, `DOCMIND_MCP_UNPROVEN`) are listed in the Harness group of `.env.example`; in-app settings still override and persist them with the existing precedence.
- **MCP connectors / region governance / engine connectors** go through the in-app settings page and land in files (`/api/config`, `/api/agent/connectors`, `/api/engine/config`, `regions.json`).

## Scope & limits

This section states **what the project applies to** and **the trade-offs it accepts**. (Per-project defect notes exist locally but are deliberately kept out of this repo as working documents — see `docs/` for what *is* published.)

**The git history still carries the internal working documents and the shape of the developer machine** — a deliberate trade-off, not an oversight. The internal process notes (handoffs / defect lists / methods) were removed from the current version in `6308336`, and `.gitignore` keeps them out from then on; but **the commit history was not rewritten**. History *is* this project's process evidence (every criterion change, every real run is in it), and rewriting it to make the names clean would erase that evidence along with it. The cost: anyone who clones this repo can still read those documents out of history, together with the local directory layout of the machine they were written on (drive-letter paths with developer directory names).

The current version (HEAD) is clean under the [`tools/privacy_scan.py`](tools/privacy_scan.py) gate: real session ids, workflow session ids, machine-local absolute paths (**including the escaped forms used in source and JSON**) and key-shaped strings are all treated as leaks. Workflow session ids are uniformly faked into placeholders of the shape "eight zeros plus a number", and the real session ids and machine-local session paths in the evaluation baseline were replaced with `<repo>` / `<tmp>`-style placeholders. The gate has its own **judgement self-test** ([`tests/test_privacy_scan_gate.py`](tests/test_privacy_scan_gate.py)) — a gate that goes blind on its own produces no red light for anyone to notice.

| Dimension | Status |
|---|---|
| Single-user, local | No auth on localhost by default; a single-token check can be enabled. **No** multi-user collaboration or role permissions |
| Desktop-action approval | Reversible clicks / typing / drags **execute directly**, with no per-action approval — the cost of a confirmation card for every click outweighs the benefit. The disaster floor that remains: a key-name whitelist (`Win+r` dispatches zero events), coordinates must fall inside the target window's client area, and engine windows resolve only against the current project root. **Visual clicks** still go through the approval ledger — the model asserting "confirmed" counts for nothing |
| Platform | Desktop packaging targets 64-bit Windows; the server and frontend are cross-platform |
| Distributed build | Bundled validation and DOCX / PDF / PPTX / XLSX generation run in-process; playtest, cProfile and `python_exec` need a real Python environment |
| Engine embedding coverage | Verified on Godot 4.7.2 with a real Win32 host; 100% / 125% display scaling is not covered (this machine runs 150%) |
| Scale | Single-machine, single-user scenarios are verified; multi-project / multi-engine / long-running evaluation is not |
| License | **MIT** (full text in [`LICENSE`](LICENSE)). The licenses under `docs/` and `dist/` belong to their respective upstream projects and are not covered by it |

## Documentation

- [`docs/integrations.md`](docs/integrations.md) — product-level usage and boundaries for the MCP bridge and Web playtest export
- [`docs/DESIGN-ACCEPTANCE.md`](docs/DESIGN-ACCEPTANCE.md) — design acceptance: L1/L2/L3 tiers, 11 static gates, 6 measured checks, the 60-combination matrix, and the measurements behind each rule
- [`docs/agent-architecture-review.md`](docs/agent-architecture-review.md) — architecture review
- [`docs/capability-boundary.md`](docs/capability-boundary.md) — what is actually verified end-to-end, and what is not
- [`docs/screenshots/`](docs/screenshots/) — real UI captures
