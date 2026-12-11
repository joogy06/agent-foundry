---
name: forge
description: "Structured design before code: architecture decisions, new features, system design, refactoring plans. Explores and challenges approaches, then hands an approved design to bob. Use when an idea or change needs exploration before implementation."
---

# Forge — Ideas Into Designs & Implementation

## Overview

Turn an idea into an approved design through dialogue with the user, then hand it to **bob** (the executor agent), who builds, verifies and reports. Design and build are separate so that nothing is built before the user has approved what it is.

Every design decision accounts for how real users see, navigate and use the product. Keep designs to what was asked (YAGNI).

## Rules, and why

- **Design approval comes before any implementation.** Write no code, scaffold nothing and take no implementation action until a design has been presented and the user has approved it, and bob has been spawned with the approved design doc. This holds for every project, however simple it looks: building before approval is rework when the design changes.
- **Independent models challenge MEDIUM and COMPLEX designs**, because a different provider catches what the lead's own model misses. Every MEDIUM or COMPLEX round runs the Codex challenger (pinned per role through `skills/_meta/seat_model.py`: the codex std tier; codex TOP stays in reserve for escalation and complex review) and one Antigravity (`agy`) call (`agy --sandbox --mode plan $AGY_MODEL -p`, model pinned the same way), in parallel. On SIMPLE tasks both are optional. If agy is unavailable, note the gap. If codex cannot serve a codex seat (the budget gate refuses it, the quota is exhausted, the CLI is missing, no eligible model is listed, or the call fails twice; after a capability failure on the std tier the one TOP retry comes first), a fresh-context Claude main-tier agent serves that seat with the same brief, never a codex std or support model (they draw the same plan quota), and the round is recorded as Claude + Google (provider gap: OpenAI). A codex failure the classifier calls a gap is still a gap: note it.
- **When stuck, ask Codex before the user.** After 2+ failed attempts, circular reasoning, or no clear solution, delegate the problem to Codex for a fresh view (`references/05-escalation.md`). Forge is the design workflow: it does not hand off to `superpowers:brainstorming`.
- **A design that introduces components needs a signed contract map before bob starts.** New services, modules, endpoints or integration points need a valid signed `progress/contract-map.yaml`; bob's G1 subprocess check enforces it, so a missing or unsigned map means bob is not spawned, with no "we'll add it later".
  - Forge invokes the `component-contract-mapping` skill at Step 8a to produce the map, and signs it with HMAC-SHA256 using `.forge/session.key` (spec section 7.4).
  - The signed payload includes `map_hash`, `map_revision`, `forge_session_id` and `signed_at`.
  - Pure refactors and single-file bugfixes with no new components are exempt.
- **A request with several independent subsystems becomes handoff docs, not nested cycles** (S038 Batch G). When Step 1 finds several independent subsystems (Large Project Decomposition), forge invokes the `handoff` skill to write one `/tmp/handoff-<sub>-<date>-<uuid>.md` per sub-project, with that sub-project's context and "Suggested skills: forge (MEDIUM cycle on this sub)". The user picks which to start; forge does not recurse into all of them. The recursion limit (depth ≥ 3 refused) still holds.

## How to use this skill

This file is the entry point: the rules above, the checklist, and three blocks that fail silently when skipped. Each step's detail is in one file under `references/`, named on that step's checklist line.

- Read a step's reference when you reach a step you have not done in this session, or after a compaction. A reference already read this session need not be read again.
- After a context compaction, re-read this file and the current step's reference. Only the first part of this file is re-attached (about 20,000 bytes): the Step 1 block starts inside it, and the Step 4 and Step 6 blocks sit after it.
- Every reference is named in this file. Where kept text says "see" a section or "below" and the section is not in this file, the index says which reference holds it.
- Spawned with `mode=amendment`: skip the checklist, read `references/amendment.md` and follow only that.

### Reference index

- `references/01-intake.md` — steps 1, 3, 5: Skill Gap Detection, what the lead asks in Step 1, Large Project Decomposition and the Recursion Limit.
- `references/02-design-team.md` — step 6: who explores by size, the fast path, the avengers recursion guard, the approach, UX and Claude-challenger briefs.
- `references/03-codex-seats.md` — step 6, and the codex reviewer seat of step 11: the guarded seat call, admit, substitution, quota wait, the challenger and explorer briefs.
- `references/04-agy-and-converge.md` — step 6: the one agy call and Converging the Findings.
- `references/05-escalation.md` — any step where Claude is stuck: Codex Escalation. Read `references/03-codex-seats.md` with it.
- `references/06-present-and-doc.md` — steps 2, 7, 7b, 8: Present Design, the design doc, Visual Companion, the skeleton freeze.
- `references/07-contract-map.md` — step 8a: Contract Map Generation, Steps 8a.0 to 8a.4.
- `references/08-spec-review.md` — steps 8b, 8c, and the Stage 1.5 verification that steps 6 and 11 run.
- `references/09-bob-handoff.md` — step 9: Spawn bob, Execution Method Selection.
- `references/10-close-out.md` — step 11: Collect Results, the advisory code review and its fix loop (D21).
- `references/amendment.md` — out of band (`mode=amendment`): the Amendment Mode protocol.
- `references/external-finding-verification.md` — step 8b and the step 11 fix loop: verifying an external model's finding.
- `superpowers-tracked.md` — not a step: the superpowers plugin version tracker.

---

## Checklist

**Goal:** an approved design doc handed to bob, then a reviewed result presented to the user. **Done when:** the user has approved the design (and on MEDIUM/COMPLEX the spec file), bob's result has been through the step 11 review, and the close-out block has run. Track the steps however suits you. The order matters only where a later step consumes an earlier one's output:

- The cycle id comes first: every codex seat of the cycle bills the budget keyed on it.
- The design is approved (step 7) before the doc is written and bob is spawned: bob builds what was approved.
- When the design introduces components, the map is signed, G1 passes and the retro-scan is re-pinned (8a) before bob: bob's G1 refuses to start without them.
- The step 11 review runs before the close-out `rm -f`: `.forge/cycle-id` is its budget key and `.forge/size` its size source.

1. **Explore project context** — read PROJECT.md and the relevant COMPONENT.md files; check history.md (if >400 lines, head and tail only; older context is in `history/INDEX.md`) and session_control.md. Invoke `project-documentation` only when PROJECT.md is missing. **If a wiki exists for the project** (CWD contains `.wiki/` or `~/.wiki-registry.yaml` lists it), grep its `wiki/` directory for prior decisions on the topic and put what you find in `shared_context` as "Prior Wiki Knowledge".

   **Dependency currency (advisory, MEDIUM and COMPLEX):** when a manifest is at the project root (`pyproject.toml`, `package.json`, `Cargo.toml`, `go.mod`, `Gemfile`, `pom.xml`), invoke `dep-currency-check` to fill `shared_context.dependency_health`. This step only informs the design and never fails Step 1 (hence `|| true`); blocking checks are the `G_DEP_CURRENCY` gate in `skills/_meta/gates.py` and the pre-commit hooks, outside this cycle. Skip it on SIMPLE tasks.
   ```bash
   if find "$PWD" -maxdepth 4 \( -name 'pyproject.toml' -o -name 'package.json' -o -name 'Cargo.toml' -o -name 'go.mod' -o -name 'Gemfile' -o -name 'pom.xml' \) 2>/dev/null | grep -q .; then
     PYTHONPATH="$HOME/.claude/skills/dep-currency-check" python3 -m dep_currency_check "$PWD" \
       --format json --severity high --quiet \
       --output "/tmp/forge-dep-currency-${FORGE_SESSION_ID:-default}.json" 2>&1 || true
   fi
   ```
   Read the JSON if present. Payload shape: `~/.claude/skills/dep-currency-check/references/integration-forge.md`.
   Read references/01-intake.md for this step. Run the cycle-start block under "Step 1: Understanding (Lead Only)" below first.
2. **Offer visual companion** (if the topic involves visual questions), as its own message.
   Read references/06-present-and-doc.md for this step.
3. **Ask clarifying questions, scaled by ask size** (CLAUDE.md "Ask size sets the contract") — Simple: restate the ask and its done-when in one line, zero or one material question; Medium/Complex: ONE bounded round of material questions (answers that would change the work), bundled in one message, then commit. Settle purpose (`**Purpose:**`), non-goals, labelled constraints and success criteria (`## Done when` DWs). If the request describes several independent subsystems, decompose first (Large Project Decomposition). **Founder intent** ("I have a startup idea", "validate my idea", "what should I build"): route to the `founder` skill first; it hands back at the Scope→Launch gate with a `forge_brief` (`founder/references/forge-handshake.md`).
   Read references/01-intake.md for this step.

**Explicit founder handoff**: If the spawn prompt or user message includes `came_from_founder: true` with a `venture_brief_path`, read that file and use its `forge_brief` block as the pre-clarified task statement:

- `forge_brief.problem` -> the design challenge (skip "what are we building?" questions)
- `forge_brief.success_criteria` -> pass to design agents as constraints
- `forge_brief.non_goals` -> pass as explicit scope boundaries
- `forge_brief.complexity_hint` -> seed Step 4 complexity assessment
- `forge_brief.open_questions` -> ask ONLY these in Step 3 (skip all other questions)
- `ideas_considered` / `assumptions` / `experiments` -> include as "Prior founder exploration" in shared_context for all design agents

If `came_from_founder` is absent or false, proceed with normal forge flow. Forge NEVER reads `.founder/venture-brief.yaml` at session start -- only on explicit handoff.

**Explicit avengers handoff**: If the spawn prompt or user message includes `came_from_avengers: true` with an `avengers_brief_path`, read that file and use its `avengers_brief` block as the pre-clarified task statement (mirrors `came_from_founder`; the avengers build path enters forge HERE at Step 3 intake, then flows through forge's own Step 4–9 gates — classification, contract map, spec review, bob):

- `avengers_brief.problem` -> the design challenge (skip "what are we building?" questions)
- `avengers_brief.constraints` -> passed to design agents as constraints
- `avengers_brief.success_criteria` -> passed to design agents as constraints
- `avengers_brief.ruled_out_approaches` -> non-goals + hard "do not explore" signals (each carries which seat killed it; same treatment as the founder phase-2 rule)
- `avengers_brief.recommended_direction` -> seed front-runner for Step 6 exploration (**advisory, NEVER locked** — design agents may reject it)
- `avengers_brief.dissent[]` -> surfaced **verbatim** to the user during Step 7 presentation (never summarized away)
- `avengers_brief.confidence` -> input to Step 4 complexity assessment (high+narrow MAY downgrade team size; low/speculative FORCES full exploration)
- `avengers_brief.deliberation_record` -> listed as a prior-exploration reference in shared_context (path, never inlined)

`avengers_brief.contract_map_signed` and `avengers_brief.bob_ready` are **mechanically always-false** — avengers NEVER signs a contract map or marks anything bob-ready; forge owns those gates. If either is true in the brief, treat the brief as malformed and re-clarify with the user.

If `came_from_avengers` is absent or false, proceed with normal forge flow. Forge NEVER reads an avengers session directory at session start -- only on explicit handoff. **Recursion guard**: a forge-convened avengers session (forge itself invoked avengers for design exploration, carrying `forge_session_id`) MUST NOT emit a brief back into forge — see the Step 6 recursion-guard note.
4. **Assess complexity** — Simple, Medium or Complex (Complexity Assessment below); it sets who explores in step 6 and whether step 8b dispatches a reviewer.
4b. **Check tool availability** — run `bash ~/.claude/skills/env-adoption/scripts/probe.sh get session.capabilities` (prints the capabilities as JSON; it probes first when this session has no state yet, and `probe.sh get capabilities.<name>` prints one as `true`/`false`). `capabilities.codex_challenger` true: run every codex seat through the guarded seat call (`references/03-codex-seats.md`). `capabilities.agy_analyst` true: make the one agy call (`references/04-agy-and-converge.md`). Do not re-probe within the session. A missing tool is a gap to note, not a stop.
5. **Skill gap check** — identify the skills needed and check they exist (Skill Gap Detection).
   Read references/01-intake.md for this step.
6. **Phase 1: Design Exploration** — Medium: the lead explores the approaches itself, then the Codex challenger and one agy call challenge them; Complex: the design team (approach agents, Claude and Codex challengers, the Codex explorer, one agy call).
   Read references/02-design-team.md, references/03-codex-seats.md and references/04-agy-and-converge.md for this step, and Stage 1.5 in references/08-spec-review.md before converging the findings.
7. **Present design** — Simple/Medium: the whole design, one approval; Complex: section by section, approval for each.
   Read references/06-present-and-doc.md for this step.
7b. **Freeze the design skeleton (UI designs only)** — after the user approves the HTML mockup and before Step 8a signing: invoke `skeleton-extractor` then `visual-architect` (Visual Companion, Step 2.5).
   Read references/06-present-and-doc.md for this step.
8. **Write design doc** — save to `docs/plans/YYYY-MM-DD-<topic>-design.md`.
   Read references/06-present-and-doc.md for this step. Then run the `.forge/size` block under "Step 4: Write Design Doc" below.
8a. **Generate & sign contract map** (if the design introduces components) — `component-contract-mapping`, G2, HMAC signature (Contract Map Generation).
   Read references/07-contract-map.md for this step.
8b. **Spec review** — the self-review checklist always; the reviewer subagent on Complex always, and on Medium only when the design introduces components, changes a public interface or a gate, or you are unsure the spec can be planned as written.
   Read references/08-spec-review.md and references/external-finding-verification.md for this step.
8c. **User reviews spec** — ask the user to review the spec file; wait for approval.
   Read references/08-spec-review.md for this step.
9. **Spawn bob** — the design doc path and shared context.
   Read references/09-bob-handoff.md for this step.
10. **Wait for bob** — bob decomposes, executes and verifies.
11. **Final integration** — collect the results, spot-check, run the advisory code review and its fix loop (D21: verified critical/major findings are fixed, bar goal-fit (1a)), present to the user, then delete `.forge/cycle-id` and `.forge/size` (close-out, every status; Step 6: Collect Results).
   Read references/10-close-out.md and references/03-codex-seats.md for this step, and Stage 1.5 in references/08-spec-review.md with references/external-finding-verification.md before the review's fix loop. The close-out block is under "Step 6: Collect Results" below.

At any step where Claude is stuck (the escalation rule above), read references/05-escalation.md and references/03-codex-seats.md before escalating.

### Step 1: Understanding (Lead Only)

**Start the cycle first**, every cycle, before anything is edited: write a fresh cycle id and record the cycle base. Run from the project root:

```bash
mkdir -p .forge
if command -v uuidgen >/dev/null 2>&1; then
  uuidgen > .forge/cycle-id.tmp
else
  python3 -c "import uuid; print(uuid.uuid4())" > .forge/cycle-id.tmp
fi
if [[ -s .forge/cycle-id.tmp ]]; then
  mv -f .forge/cycle-id.tmp .forge/cycle-id
else
  rm -f .forge/cycle-id.tmp .forge/cycle-id
  echo "forge: could not generate a cycle id: this cycle's codex budget keys on adhoc-<date>-<cycle-base>"
fi
if git rev-parse --verify -q HEAD >/dev/null 2>&1; then
  git rev-parse HEAD > .forge/cycle-base
else
  echo "forge: no git HEAD here (not a repo, or no commits yet): .forge/cycle-base not recorded"
fi
```

`.forge/cycle-id` is the per-cycle astra budget key: `skills/_meta/codex_quota.py` `cycle_id_for` reads it first, so the codex `admit` calls made from this project root during the cycle count against this cycle's budget. It has three lifecycle points: it is written fresh here at Step 1 of every cycle, deleted at close-out (Phase 2 "Step 6: Collect Results", after the results are presented), and ignored once it is more than 24 hours old (`codex_quota.CYCLE_ID_MAX_AGE_S`), which covers abandoned sessions that never reach close-out. `.forge/session-id` is NOT the budget key: it is the contract-signing id (Step 8a.2) and is never re-minted. `.forge/cycle-base` has two readers: the advisory code reviewer's diff base (`git diff <cycle-base>..HEAD`; foundry-lab `docs/plans/2026-09-14-top-tier-model-roles-design.md` §4.6, not wired yet), and `cycle_id_for`, which builds the fallback key `adhoc-<YYYYMMDD>-<first 7 chars>` from it when no usable `.forge/cycle-id` exists.

**`.forge/size` lives and dies with the cycle id** (S081 revision 4, design §2.1 "Where size comes from"), and the two are documented together here precisely so they cannot drift apart. It is this cycle's review size — one line, `light` (Simple), `medium` (Medium) or `complex` (Complex) — written at **Step 4: Write Design Doc**, once forge's complexity assessment is settled, and deleted at close-out with the cycle id. `seat_model.read_forge_size` reads it, and inside a forge cycle forge's size WINS over the caller's (a genuine conflict takes the larger), so on a `light` or `medium` cycle the one sized codex seat — `code_reviewer` — resolves to the codex std tier instead of codex TOP (the models: codex-orchestration "Seat Models"). Since the astra reserve (roster rev 4) `consultant_main` (challenger, approach explorer) is the codex std tier at EVERY size and `escalation` is codex TOP at every size, so neither moves with the size; both still receive it, and it is recorded on their budget rows. That is why it must not outlive its cycle: a stale `size` would silently bill the NEXT cycle's seats at the wrong model class. Absent, the size resolves as `complex` with `size_source: default`, the back-compat rule that keeps every un-migrated call site working — so a failed write degrades to today's behaviour rather than to a wrong one. Nothing else writes it: Step 4 and close-out are its only two lifecycle points.

The rest of Step 1, what the lead asks and checks, is in `references/01-intake.md`.

---

## Complexity Assessment

Settle the size before step 6; it decides who explores and who reviews the spec.

| Complexity | Signals | Design exploration |
|------------|---------|---------------------|
| **Simple** | Config change, single-file tweak, obvious solution | The lead proposes directly; Codex/agy optional |
| **Medium** | 2-3 valid approaches, touches 3-5 files | The lead explores the approaches in its own context; the Codex challenger and one agy call challenge them; a Claude challenger only when codex cannot serve |
| **Complex** | Architecture decision, 4+ approaches, cross-layer | A design team: approach agents, the Claude challenger, the Codex challenger, the Codex approach explorer, one agy call |

Why Medium has no team: separate Claude approach agents and a Claude challenger share the lead's model family, so they add little independence over the lead's own exploration, while the Codex and agy seats are different providers. Complex keeps the team because the exploration is large enough to bloat one context and the Claude challenger has caught gaps other workstreams missed.

### Adaptive Checklist

| Step | Simple | Medium | Complex |
|------|--------|--------|---------|
| 1. Project context | Read if exists | Read | Read |
| 2. Visual companion | Skip | If UI-facing | If UI-facing |
| 3. Clarifying questions | 0-1 material question; one-line done-when | One bounded round (material only) | One bounded round (material only) |
| 4b. Codex + agy check | Skip | Check both | Check both |
| 5. Skill gap check | Skip | Check | Check |
| 6. Design exploration | Lead proposes directly | Lead explores + Codex challenger + 1 agy | Team + Codex + 1 agy |
| 7. Present design | Brief, one approval | Whole design, one approval | Sections with approval each |
| 8. Write design doc | Optional (skip if <20 lines change) | Yes | Yes |
| 8b. Spec review | Self-review only | Self-review; reviewer subagent when components, a public interface or a gate change, or unsure | Self-review + reviewer subagent |
| 8c. User reviews | Quick confirm | Review file | Review file |
| 9-11. Bob | Direct or bob | Bob | Bob |

### Time lines in briefs

Every brief this cycle writes (approach agents, challengers, the agy call, the spec reviewer, bob, the D21 reviewers) carries two labelled lines, so the agent can pace itself:

```text
Cycle elapsed: <N>s since the forge cycle started (context only; not your limit).
Your time limit: <B>s, counted from when you start; finish early if done.
```

The cycle starts when `.forge/cycle-id` is written; `<N>` is:

```bash
python3 -c "import os,time; print(int(time.time() - os.path.getmtime('.forge/cycle-id')))" 2>/dev/null
```

`<B>` is this seat's own cap, which runs from the seat's own start, not the cycle's: a codex seat's `seat_model.py timeout --role R --provider codex`, an agy call's `timeout`; otherwise the lead states one, for example per work package for bob. With no `.forge/cycle-id`, leave out the first line. The limit is advisory: the caps and the watchdog stay the hard stops.

## Step 4b: Orchestration tier (S055 — feature-detected)

Before Step 6, decide HOW design exploration runs. This is a fast-path choice,
never a dependency — the documented main path (Step 6B below) completes with
ZERO orchestration primitives.

- Read `bash ~/.claude/skills/env-adoption/scripts/probe.sh get capabilities.workflow_tool`
  (the ONLY capability API — never inline-probe, never raw jq) AND confirm the
  live context via `probe.sh context` (must be `main-loop`). The decision rule,
  restated: `can_orchestrate = capabilities.workflow_tool AND context == main-loop`.
  See `env-adoption/references/context-detection.md` — `capabilities.*` alone
  NEVER authorizes orchestration (session files are shared with subagents).
- **If both true (Step 6A fast path):** the main loop MAY run the
  `design-tournament` saved workflow (parallel approach/challenge/converge fan-out
  that returns a DRAFT synthesis + a script-computed disagreement matrix). The
  converge DECISION, all user questions/approvals, and the design-doc write STAY
  inline in forge (Workflow Boundary, below). External challengers are
  PRE-LAUNCHED inline by forge and passed as transcripts (agy is UNREACHABLE from
  workflow stages — WP-2 live finding).
- **Else (Step 6B portable, canonical):** run design exploration inline
  (`references/02-design-team.md`). Codex/Copilot/VS Code/older-Claude hosts
  always take this path. Medium cycles take it too: their approaches are the
  lead's own, so there is no fan-out to run.

## The three fail-silent blocks

These three blocks stay in this file because skipping one raises no error. A cycle that does not mint a fresh `.forge/cycle-id` draws on a budget that is not its own. A cycle that does not record `.forge/size` has its sized codex seat resolved at `complex`. A `.forge/cycle-id` or `.forge/size` left behind at close-out is read by the next cycle. Run each block at its step; the rest of each step is in the reference named under its heading.

The Step 1 block is not under this heading: it sits directly after the Checklist, so that it starts inside the part of this file that is re-attached after a compaction. The Step 4 and Step 6 blocks follow here.

### Step 4: Write Design Doc

What the design doc must contain is in `references/06-present-and-doc.md`. Write the doc first, then record the size:

**Record the cycle size** (S081 revision 4, design §2.1). The complexity assessment is settled by now, so write it next to `.forge/cycle-id` — `light` for Simple, `medium` for Medium, `complex` for Complex. Same atomic temp-file-and-move shape as the Step 1 mint, so a half-written file is never left behind for `seat_model` to read. Run from the project root, substituting this cycle's size:

```bash
mkdir -p .forge
printf '%s\n' "<light|medium|complex>" > .forge/size.tmp
if [[ -s .forge/size.tmp ]]; then
  mv -f .forge/size.tmp .forge/size
else
  rm -f .forge/size.tmp .forge/size
  echo "forge: could not record the cycle size: codex main seats resolve at complex (the back-compat default)"
fi
```

This is what makes a light or medium cycle's `code_reviewer` codex seat serve the codex std tier rather than spending scarce codex TOP quota (`consultant_main` is the std tier and `escalation` codex TOP at every size since the astra reserve); see the `.forge/size` paragraph at Step 1 for the full lifecycle and for why close-out must delete it.

### Step 6: Collect Results

Read `references/10-close-out.md` before this step. It holds the report template, the spot-check, and the advisory code review with its fix loop (D21). All of them run before the block below.

**Close the cycle — last, after the results are presented and the review's fix loop has settled, for EVERY status (COMPLETE, PARTIAL or FAILED).** Run from the project root:

```bash
rm -f .forge/cycle-id .forge/size
```

The cycle's astra budget ends here: out-of-round codex work afterwards keys on `adhoc-<date>-<cycle-base>`, and a `.forge/cycle-id` left behind by an abandoned session is ignored after 24 hours (`codex_quota.CYCLE_ID_MAX_AGE_S`). `.forge/size` is deleted in the same breath and has no such age fallback: a stale size is read as authoritative for as long as it survives, so the NEXT cycle's `code_reviewer` codex seat (the one seat a size moves since the astra reserve) would be billed at this cycle's model class, and every seat's budget row would record the wrong size. Deleting it restores the `complex` / `size_source: default` back-compat reading until the next Step 4 decides afresh.

---

## Red Flags — stop and reassess

- Starting design-team exploration before the user has validated their idea via `founder-ideation` (Phase 1) / `founder-validation` (Phase 2) — pre-execution founder intent belongs in the founder family first, then hands back at the Scope->Launch gate
- Reading `.founder/venture-brief.yaml` at session start without an explicit `came_from_founder` handoff — ambient coupling creates stale-state bugs
- Reading an avengers session directory at session start without an explicit `came_from_avengers` handoff — same ambient-coupling stale-state bug class
- Letting a forge-convened avengers session emit a `forge_brief` back into forge (recursion) — a forge-convened avengers is `decision`-only, build path blocked (see Step 6 recursion guard)
- Treating `avengers_brief.contract_map_signed` / `bob_ready` as anything but always-false — avengers never signs a map or marks bob-ready
- Starting to code before the design is approved — rework when the design changes
- Skipping the Codex challenger on a Medium or Complex round without checking codex first — it is the round's cross-provider check; when codex truly cannot serve, the Claude stand-in runs its brief
- Presenting the design before the Codex challenger and agy have reported, or ignoring their findings because they disagree with Claude
- Staying stuck on a problem without escalating to Codex
- Forge building work packages or directing bob's team decisions — forge owns design, bob owns execution
- A spawn prompt without enough context (design doc path, architecture docs, constraints, Done when) — spawned agents do not inherit the conversation
- (S055) Letting a workflow stage make a user decision, sign a contract map, interpret a gate, classify, or write a durable doc — that is the Workflow Boundary (below); workflows return RECORDS, humans and gates DECIDE
- (S055) Inline-probing `claude --version` or raw-jq'ing `inventory.json` for orchestration capability instead of `probe.sh get capabilities.workflow_tool` + `probe.sh context == main-loop`
- (S055) Calling `agy`/`codex` LIVE from inside a `design-tournament` workflow stage — agy is UNREACHABLE from stages (WP-2); external challenger transcripts are PRE-LAUNCHED inline by forge and passed via args

**Cycle cost (S055, observe-only #147):** when the fast path runs the
`design-tournament` workflow, the dispatch log (`progress/workflow-runs.jsonl`)
records the run for cost correlation; forge reports captured spend observe-only
(no enforcement this cycle).

---

## Workflow Boundary (D1 — what NEVER moves into a Workflow)

Saved workflows are mechanical fan-out/fan-in only. The following NEVER execute
inside a workflow stage, on any harness, at any version. Workflows return
RECORDS; humans and gates DECIDE.

1. **User interaction of any kind.** Clarifying questions, section-by-section
   design approval, spec-review sign-off, amendment decisions (Q3b),
   unresolved-token approvals, NEEDS-FOLLOWUP adjudication. A workflow that
   needs user input is mis-scoped — split it; the judgment half stays inline.
2. **Contract-map HMAC signing and session-key custody.** Signing (Step 8a.2,
   visual-architect freeze) runs ONLY as main-loop Bash, outside any workflow.
   No workflow file, args object, or stage prompt may contain the signing-key
   string (W-KEY lint, mechanically checked). Honesty note: stages run with real
   tool access as the same OS user — this boundary is procedural + linted
   defense-in-depth within one trust perimeter, NOT cryptographic isolation. (A
   mechanical signing-event log is deferred hardening.)
3. **Gate verdict authority.** Gates stay Bash subprocesses callable from any
   context (CB3/CB4 unchanged; gates are NOT workflow-aware). A stage MAY run a
   gate where its role already does. A workflow SCRIPT only propagates a gate
   failure fail-closed — it never interprets, retries-around, waives, or
   overrides a gate exit code. Amendment is the only legal bypass and it is a
   user act.
4. **Classification authority.** Emitting `.forge/classification.json` and
   resolving a G_CLASSIFY exit 3 stay inline.
5. **The decision to orchestrate.** Choosing to invoke any workflow, spawning
   bob, accepting bob's report, bridge-mode computation — main-loop judgment.
6. **Durable doc writes.** docs/plans/, history.md, tasks.md, index.md — main
   loop only. (Ledger writes are bob-only per CB4 — separate, unchanged.)
7. **Test execution provenance.** The trusted runner
   (`~/.claude/skills/_meta/trusted_runner.py`) is bob-only (CB3). Any workflow
   stage whose evidence requires EXECUTED tests returns
   `needs_inline_verification`; the canonical bob loop (or the inline caller
   under trusted-runner discipline) executes.
