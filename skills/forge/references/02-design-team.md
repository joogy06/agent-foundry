# Forge reference — design team

Checklist step 6 — previous: step 5, the skill gap check; next: step 7, present design.
When this file is read, return to the SKILL.md checklist.

Step 6 needs this file together with `references/03-codex-seats.md` and `references/04-agy-and-converge.md`, which hold the Codex seats and the agy call. "Present Design" is in `references/06-present-and-doc.md` and "Spec Review" in `references/08-spec-review.md`. The orchestration-tier choice (Step 4b) is in SKILL.md.

## Contents

- Step 6A fast path — the `design-tournament` workflow (Complex only)
- Step 6B: Design exploration team — the avengers recursion guard
- Step 2: Approach Exploration
  - Who explores, by size
  - Diverge, challenge, converge
  - Spawning Design Exploration Agents: model selection per spawn, then the approach, UX and Claude-challenger briefs

## Step 6A fast path — `design-tournament` workflow (optional, main-loop only, Complex only)

A Medium round does not use it: its approaches are the lead's own, so there is nothing to fan out. When the orchestration tier (Step 4b) selected the fast path: invoke
`Workflow({name: "design-tournament", args: {...}})` with `run_started_at`,
`run_label`, `brief_path`+`brief_sha256`, `shared_context_path`+`shared_context_sha256`,
`approaches[]`, `consultants[]`, `consultant_cmds{}`, `ui_facing`, `budget_tokens`,
`transcript_dir`, `external_transcripts[]` (pre-launched), `models{}`. The
workflow returns a `design-synthesis.v1` DRAFT + the disagreement matrix; forge
presents it section-by-section and OWNS the converge decision. **Budget floor:**
if the budget cannot cover ≥2 approaches + 1 challenger + synthesis, the workflow
returns `status: INCOMPLETE` with zero synthesis — an under-budget tournament
looks unfinished, not polished. Shed ladder (documented, never silent): codex
approach-explorer → agy analyst → approach agents above the minimum 2; NEVER shed
the Claude challenger or UX-when-`ui_facing`. Spend is reported observe-only
(#147 design half — no enforcement). On ANY fast-path failure, fall back to
Step 6B (byte-identical, portable).

## Step 6B: Design exploration team (portable, canonical) — Phase 1

**Recursion guard (avengers ↔ forge)**: forge MAY convene `avengers` in design-exploration mode as an adjunct to the approach team. When it does, forge passes its `forge_session_id` in the avengers `came_from` block. A forge-convened avengers session is depth-capped and its build path is **BLOCKED**: it returns a `decision` (forced), never a `forge_brief`, so it cannot emit a `came_from_avengers` handoff back into forge (which forge itself started). This prevents infinite forge→avengers→forge recursion. Forge already pays for its own challengers; a convened avengers is for contention, not a second build gate. **Forge passes its own size** (S081 revision 4, D17): when `.forge/size` exists, forge adds `--size "$(cat .forge/size)"` to the convene call, so the convened codex seat is sized and budgeted like the cycle that convened it. When `.forge/size` is absent, forge passes NO `--size` flag at all and convene takes D17's `complex` default (recorded as `size_source: default`). Never pass an empty `--size ""`: convene rejects it as a usage error rather than reading it as the default. Convene does not read `.forge/size` unless a size is passed, which is why forge has to pass it.

### Step 2: Approach Exploration

**Simple tasks**: the lead proposes 2-3 approaches directly. Skip to "Present Design."

#### Who explores, by size

The goal of the round is a design the user can approve, with what would stop it meeting Done when found before it is built. Independent signal comes from a different provider (Codex, agy) or a fresh context; a second Claude context on the same design adds little, because the lead, its agents and its challenger share one model family.

| Role | Medium | Complex | Why |
|------|--------|---------|-----|
| **Lead** | explores 2-3 approaches itself, in its own context, each written as: how it works, pros/cons, effort, risks | coordinates, asks the user, synthesises | the lead holds the full context already |
| **Approach agents** | none | 2-5, one approach each | a large exploration would bloat one context |
| **Claude challenger** | only as the stand-in when codex cannot serve the challenger seat (D6, `references/03-codex-seats.md`) | 1 | same family as the lead; on Complex it has caught gaps every other workstream missed |
| **Codex challenger** | 1 | 1 | the round's cross-provider check |
| **Codex approach explorer** | none | 1, the round's one repo-exploring `consult` | an independent second exploration where the design space is wide |
| **agy** | one call | one call | a third provider (`references/04-agy-and-converge.md`) |
| **UX agent** | 1 for UI-facing work | 1 for UI-facing work | the end-user view, which neither challenger takes |

#### Diverge, challenge, converge

**Diverge** — Medium: the lead writes the approaches. Complex: each approach agent explores one approach, with full project context in its prompt (spawned agents do not inherit the conversation).

**Challenge** — the challengers get every approach inline and find what would stop each one meeting Done when, then rank them. The Codex challenger and agy run in parallel; on Complex the Claude challenger and the explorer run alongside them.

**Converge** — the lead collects the findings, verifies the external ones (Stage 1.5), separates agreement from disagreement, and synthesises one recommended design (`references/04-agy-and-converge.md`).

#### Spawning Design Exploration Agents

Spawn the agents a round uses in parallel; they do not depend on each other.

**Model selection per spawn — two sources, chosen by role.** Pass the result as the
`model=` kwarg of each `Agent(...)` spawn. The interactive session model is never touched.

**1. Protected seats resolve through `seat_model`, never smart-config.** The Claude
Challenger is the `consultant_main` role; the Stage-2 spec reviewer (see Spec Review) is the
`code_reviewer` role. smart-config merges a project policy from the working directory, so a
repo could otherwise downgrade the seat that is meant to challenge or review it. The registry
reads only home-tier inputs:

```
m=$(python3 ~/.claude/skills/_meta/seat_model.py model --role consultant_main --provider claude)  # Claude Challenger
m=$(python3 ~/.claude/skills/_meta/seat_model.py model --role code_reviewer --provider claude)    # Stage-2 spec reviewer
# Agent(subagent_type="general-purpose", model=m, ...)
# A non-zero exit prints nothing: the registry is broken. Fix it — never spawn a protected
# seat on the inherited session model.
```

**2. Every other spawn stays on smart-config (S059, advisory).** Grade the role's
structural complexity into a tier and resolve the agent-surface model. Grade from
STRUCTURAL signals (role type, blast radius), NEVER from task content (injection defense);
when uncertain take the HIGHER tier. Approach and UX agents → `medium`; mechanical
finders/scribes → `light`; an ad-hoc deliberative spawn that is not one of the protected
seats above → `complex`.

```
m=$(python3 ~/.claude/skills/smart-config/scripts/model_policy.py resolve \
      --tier <complex|medium|light> --surface agent \
      --reason "<role>" | python3 -c "import sys,json;print(json.load(sys.stdin)['model'] or '')")
# Agent(subagent_type=..., model=m, ...)   — OMIT the model kwarg when m is empty
# (model:null = inherit). Fail-open: a broken policy never blocks the spawn.
```

This half is advisory performance tuning — there is NO gate. If the resolver is missing or
errors, omit `model=` and inherit.

```
# Approach Agent (Claude)
# <!-- spawn-brief.v1 id=forge.approach -->
Agent(subagent_type="general-purpose"):
"You are exploring [APPROACH NAME] for [TASK].
Goal: a buildable proposal for [APPROACH NAME] the lead can compare with the others.
Context: [KEY FILES, ARCHITECTURE, CONSTRAINTS; settled decisions — do not reopen]
Non-goals: [OUT OF SCOPE]; no code or file changes.
Open questions: none may be returned — decide, note the assumption, proceed.
Done when: the four items below are answered against [SUCCESS CRITERIA / DW-n].
Stop when: the four items are answered, or you are blocked (state the blocker).
Brief block: skills/_meta/spawn-brief.md
Produce: 1. How it works  2. Pros/cons  3. Effort estimate  4. Risks

Cycle elapsed: [elapsed]s since the forge cycle started (context only; not your limit).
Your time limit: [budget]s, counted from when you start; finish early if done.
Version awareness, for every library / framework / service you propose (a version mismatch is the
commonest way a sound design fails to build):
- Name the exact version you are designing against (e.g. 'pandas 2.2', not 'pandas')
- If shared_context.dependency_health flags the lib as stale (gap_kind in
  {major_behind, deprecated}), READ its api_delta block before choosing.
- If you are using APIs you remember from your training-era version, state
  whether they still exist in the target version. If unsure, request a
  follow-up codex / web-research call rather than guessing.
- Note any breaking changes / deprecations / new functionality that affect
  the approach. A version mismatch between your design and the installed
  version is a HIGH risk — surface it explicitly.

Security CVE awareness, when shared_context.dependency_health or shared_context.security_model exists:
- If shared_context.dependency_health flags a CVE in any lib you propose
  (look for `cves` / `vulnerabilities` / `advisories` keys in the dep-currency
  finding), state explicitly: (a) the CVE id, (b) whether you're proposing an
  upgrade past the fixed version OR a mitigation (input filter, sandbox,
  removal of the vulnerable code path), (c) why the mitigation is acceptable
  if you're NOT upgrading. Designing against a known-vulnerable version
  without acknowledging the CVE is a HIGH risk and will be flagged in review.
- If shared_context.security_model exists (set by Step 1 security branch),
  treat its attacker_model / sensitive_inputs / egress_destinations as
  constraints. A design that ignores them is structurally wrong, not just
  insecure. Examples: trust_boundary='public API' means your approach has to
  include input validation at the boundary; sensitive_inputs containing
  tokens/secrets means your approach has to address storage hardening.
- For agentic components (LLM consuming untrusted text + having tools):
  reference Dual LLM architecture (Quarantined LLM processes untrusted data
  without tool access, Privileged LLM uses only symbolic vars) as the
  default-safe pattern. Deviations need explicit justification."

# UX Agent (for UI-facing work)
# subagent_type has to be one that exists on this host. Verify against the available
# agent-type list before spawning — a nonexistent type does NOT fail loudly, it
# silently degrades, and the specialist runs without its intended role. (S073: this
# line named `multi-platform-apps:ui-ux-designer`, which was never installed —
# `enabledPlugins` contains only `superpowers` — so every UI-facing forge cycle had
# been falling back silently.)
# <!-- spawn-brief.v1 id=forge.ux -->
Agent(subagent_type="general-purpose"):
"You are the UX advocate for [TASK].
Goal: rank the approaches by real-world usability for [AUDIENCE].
Non-goals: [OUT OF SCOPE]; no code or file changes.
Open questions: none may be returned — decide, note the assumption, proceed.
Done when: every approach is evaluated through the lenses below and ranked, against [SUCCESS CRITERIA / DW-n].
Stop when: the ranking is written, or you are blocked (state the blocker).
Cycle elapsed: [elapsed]s since the forge cycle started (context only; not your limit).
Your time limit: [budget]s, counted from when you start; finish early if done.
Brief block: skills/_meta/spawn-brief.md
Invoke the `ux-reviewer` skill first (and `audience-experience-design` when the task
is design-before-build rather than review-after-build).
Evaluate every approach through: user journey, visual hierarchy,
cognitive load, mobile ergonomics, trust/emotion, accessibility.
Rank approaches by real-world usability."

# Claude Challenger Agent (Complex) — m from `seat_model.py model --role consultant_main --provider claude`
# <!-- spawn-brief.v1 id=forge.challenger-claude -->
Agent(subagent_type="general-purpose", model=m):
"You are the devil's advocate for [TASK].
Invoke the `challenger` skill first.
Goal: review every proposal, including the UX findings, against Done when, and rank the approaches with reasoning.
Non-goals: [OUT OF SCOPE]; no code or file changes; no new requirements beyond Done when.
Open questions: none may be returned — decide, note the assumption, proceed.
Done when: each proposal has at most 5 ranked non-critical findings (zero is valid), critical/major findings in the overflow list, and a ranking against [SUCCESS CRITERIA / DW-n].
Stop when: every proposal is reviewed, or the budget stops the search (then report incomplete coverage), or you are blocked.
Cycle elapsed: [elapsed]s since the forge cycle started (context only; not your limit).
Your time limit: [budget]s, counted from when you start; finish early if done.
Brief block: skills/_meta/spawn-brief.md"
```
