# Spawn brief: the one canonical block (#313)

A spawned or unattended agent starts cold: its brief is the only definition of done it will see. So
every spawn brief carries this block, even when a field is one line. Source:
`docs/ai-prompts-claude-5-5.md` §2.1; maintainer notes (lint scope, enforcement limits, the
clarification allowance): `docs/spawn-brief-maintainers.md`.

<!-- spawn-brief.v1 id=spawn-brief.canonical -->
```text
Goal: <outcome, for whom, why>
Context: <paths to read; settled decisions — do not reopen>
Non-goals: <out of scope; what must not change>
Open questions: material ones only (answers would change the work) — return once as
  needs.kind: clarification BEFORE starting; otherwise decide, note the assumption, proceed.
Done when: <checkable; cite DW-n where a design exists>
Stop when: done-when holds | the round bound is reached | blocked (state the blocker)
Report: what you did, what you found, what you need from the requester. If the environment is
  broken (missing file or tool, bad credential, a tool failing silently), say so and stop that part.
```

## How the fields are filled

- **Done when** is checkable by someone other than the author: tests named, files produced, criteria
  met. Where a design doc exists, cite its `DW-n` ids; a reviewer rules each `met | unmet | unverified`
  with evidence (`unverified` counts as not met).
- **Stop when** names the bound of the loop the spawn sits in (a D21 fix round, a qa re-review, a
  challenger re-challenge): at most 2 fix rounds, then the user decides. Exhausting it is a stop, never a pass.
- **Open questions**: only executors (bob via the Agent tool or `bob-stage`, and alf) may return
  `needs.kind: clarification`, once per approved brief, before any change: `status: PARTIAL`,
  `files_changed: []`, payload `{questions: [≤3, each with "work changes if…"], default_if_unanswered}`.
  Fix-round spawns and escalation retries may not ask; reviewers and challengers decide and proceed.
- **Which kind for a broken environment:** always `needs.kind: user-decision` with an `environment`
  payload, whenever the environment blocked the work; never `auth-or-missing-tool`, which the
  execution-report schema rejects.
- **A broken environment** (a missing file or tool, a bad credential, a tool that fails silently) is
  reported, not worked around: `status: PARTIAL` or `FAILED`, `needs.kind: user-decision`, payload
  `{"environment": "<what failed, how it showed>"}`. That kind never buys a stronger model, which is right:
  the fix is outside the agent. (A dedicated enum value would change the execution-report schema, whose
  hash the `workflows/` scripts pin; that is a separate change.)
- **Scratch space:** a spawn (and its brief) makes temporary files in its own `mktemp -d` directory, never
  a hardcoded `/tmp/<name>` path: parallel runs collide on a fixed path, and files leak between runs.
- Spawn templates keep the Non-goals, Done when and Stop when slots inline with a one-line pointer here;
  `skills/_meta/contract_lint.py` pins them (`SPAWN_BRIEFS`, `LOOPS`).

## Limits of the loop records

What the fix-loop and clarification checks cannot catch (full notes: `docs/spawn-brief-maintainers.md`,
in the repo only):
- The records are agent-writable JSONL (`.process-observations/spawn-runs.jsonl`): deleting rows resets
  the fix-round count and the clarification allowance.
- The D21 loop is keyed on the design doc's path: a renamed or copied doc starts a new loop.
- `--user-ref` is provenance, not authentication; why a second automatic fix round starts, and which
  disposition a re-review records, are dispatcher discipline that the code does not check.
- The checks target honest mistakes, not an agent set on editing the store or the design doc.

## The review bar

Every reviewer brief carries the exact `REVIEW_BAR` line from `skills/_meta/contract_lint.py` (copy it
from the constant). A blocker under the bar is critical or major; everything else is a follow-up. A
confirming review reports blockers only.

## Scale by ask size

Interactive asks skip this ceremony (CLAUDE.md "Ask size sets the contract"); only spawns always carry
the full block. Contract prose never feeds effort grading (`effort_policy.py` uses `complexity` and `files`).
