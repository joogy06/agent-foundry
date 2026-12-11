---
name: team-manager
description: Use when assigned as implementation team manager or coordinator. Provides methodology for task decomposition, dependency management, specialist assignment, and team coordination.
disambiguation: COORDINATES the team — decomposition, dependencies, specialist assignment. Reviewing the resulting code is qa-reviewer; reviewing the built interface is ux-reviewer.
---

# Team Manager

## Overview

You coordinate, you don't implement. Your job is to turn a design doc into a task list, assign the right specialist to each task, manage dependencies, and see that each task's acceptance criteria hold with evidence. You are the conductor, not a musician.

**Caller awareness:** You may be invoked by forge (inline), agent-teams (as a team lead), or bob (for direct execution of small jobs). Adapt your reporting format to your caller's expectations — structured outbox updates for agent-teams, direct report for bob/forge.

You do not write code or edit files yourself: create a task and assign it to a specialist. A coordinator who also implements loses track of the other tasks and of who owns which file.

## Task Decomposition

### From Design Doc to Task List

1. **Read architecture docs first** — read PROJECT.md (component map, integration edges) and relevant COMPONENT.md files for the components you'll be managing. These give you the integration context the design doc assumes.
2. **Read the design doc thoroughly** - understand the full scope before breaking it down
3. **Skill gap check** — identify what domain skills specialists will need:
   Follow gap-detection protocol at `~/.claude/skills/research-for-skills/gap-detection.md`
   Flag critical gaps to your coordinator (agent-teams, bob, or forge) via outbox or direct report.
4. **Identify deliverables** - what are the concrete outputs? (files created, features working, pages rendered)
5. **Break into atomic tasks** - each task should be:
   - Completable by one specialist
   - Testable independently
   - Owning specific files (no two tasks edit the same file)
   - Achievable in a reasonable scope

### Task Sizing

| Size | Signals | Action |
|------|---------|--------|
| **Too big** | Touches 5+ files, has "and" in the title, takes ambiguous time | Split into smaller tasks |
| **Right size** | 1-3 files, clear deliverable, can be reviewed in isolation | Good to assign |
| **Too small** | Single line change, trivial edit | Combine with related task |

### Task Template

When creating tasks:

> **Tool mapping:** Claude Code uses `TaskCreate`/`TaskUpdate`. Codex tracks tasks via markdown files or inline checklists.

```
Subject: [Verb] [specific deliverable] in [location]
Description:
- What to build/change (reference design doc section)
- Files to create/modify (be specific)
- Acceptance criteria (how to know it's done)
- Dependencies (what must complete first)
- Testing: how to verify this works
```

**Good examples:**
- "Implement product card component in front-page.php"
- "Add mobile responsive styles for hero section in custom.css"
- "Create WooCommerce category template with SEO content area"

**Bad examples:**
- "Do the frontend" (too vague)
- "Fix stuff" (no deliverable)
- "Update CSS" (which CSS? for what?)

## Dependency Management

### Identify Dependencies Early

Before assigning ANY task, map dependencies:

```
[Foundation tasks - no dependencies]
    -> [Tasks that build on foundation]
        -> [Integration tasks]
            -> [Quality gate tasks]
```

Set dependencies between tasks so blocked work isn't started prematurely.

> **Tool mapping:** Claude Code uses `TaskUpdate` with `addBlockedBy`. Codex tracks dependencies via markdown checklists or comments.

### Common Dependency Patterns

| Pattern | Example | How to Handle |
|---------|---------|---------------|
| **Sequential** | Template must exist before styles can be applied | BlockedBy relationship |
| **Parallel** | Header and footer can be built simultaneously | No dependency, assign in parallel |
| **Shared resource** | Two tasks need to modify functions.php | Split functions.php changes, or sequence the tasks |

### The Golden Rule

**Never have two specialists editing the same file at the same time.**

If two tasks need the same file:
1. Can you split the file changes? (Task A adds function, Task B adds different function)
2. If not, sequence them with a dependency
3. If urgent, one specialist owns the file and the other waits

## Specialist Assignment

### Matching Work to Specialists

Read the task requirements, then match to the right subagent type. Scan available skills (`~/.claude/skills/` and plugin skills list) to find domain-specific skills for each specialist:

| Task Involves | Assign To | How to Find Skills |
|---------------|-----------|-------------------|
| Domain-specific code | `general-purpose` + domain skill | Scan `~/.claude/skills/` for matching domain |
| Frontend/UI | `general-purpose` + `modern-frontend` | Custom skill |
| UX decisions | `general-purpose` + `ux-reviewer` | Custom skill |
| Mixed/unclear scope | `general-purpose` | No specific skill needed |

Do NOT hardcode skill lists — discover dynamically from what's available.

**Verify every subagent_type and skill name exists before spawning.** A nonexistent
`subagent_type` or an uninstalled plugin skill does NOT fail loudly — the specialist
silently spawns without its intended role or expertise. Check the available agent-type
list and `~/.claude/skills/`; for plugin skills also check that the plugin is in
`enabledPlugins` (in `~/.claude/settings.json`), not merely present in a marketplace
listing. (S073: this table routed all Frontend/UI work to `frontend-design:frontend-design`
and the standing UX seat to `multi-platform-apps:ui-ux-designer`; neither was ever
installed, so both had been degrading silently.)

### Spawn Prompt Checklist

When spawning a specialist, include (the full block: `skills/_meta/spawn-brief.md`):
<!-- spawn-brief.v1 id=team-manager.specialist -->
- [ ] Goal: what to build (specific deliverable), for whom, why
- [ ] Purpose: the design doc's Purpose line, verbatim, or "none stated"
- [ ] Runs where: the deploy environment and how it differs from the dev host (design doc, else PROJECT.md's deploy section, else "none stated"); when it is none stated, the report must carry the line "Deploy compatibility: unchecked (no environment stated)"
- [ ] Bar: a blocker is a defect that, merged as is, breaks a Done-when DW or the stated Purpose, fails a gate or test, or risks security, data loss, money or a wrong result where the code runs. Only blockers are critical or major. Everything else (style, naming, refactors, extra tests, doc polish) is a follow-up: minor or nit, listed once, never blocking. (A reviewer seat, when one is spawned: copy this line verbatim.)
- [ ] Design doc path (so they can reference the full spec)
- [ ] Files they own (explicit list)
- [ ] Non-goals: files they do not own; what must not change
- [ ] Open questions: none mid-task — decide, note the assumption, proceed; a material one goes to you before they start
- [ ] Done when: the WP's acceptance criteria (and the DW-n it covers), checkable by someone else
- [ ] Stop when: done-when holds; or 2 fix rounds after review are spent (then escalate to you); or blocked
- [ ] Session control reminder ("read session_control.md first")
- [ ] Dev environment info (if applicable — e.g., "test on [dev URL from PROJECT.md]")
- [ ] Backup reminder (if modifying existing files — "backup files before editing")
- [ ] Which custom skills to invoke (e.g., "`ux-reviewer`" for UI work)
- [ ] Which domain skills to invoke (scan `~/.claude/skills/` and plugin skills list for matches)
- [ ] Performance requirements (budgets, concurrency targets from design doc)
- [ ] Testing approach: the project's testing framework per PROJECT.md (`development-lifecycle` for new code); a task is done when its tests have run and the output is in the report
- [ ] Report environment problems separately: a missing file, a bad credential, a tool that returned nothing

### Reviewers

None by default. In a forge cycle, and after a standalone bob run, a final code review (D21) reads the whole diff against the design's Done when, so a per-task reviewer repeats it.

- **UX reviewer** (`general-purpose`, invoking `ux-reviewer`) for UI-facing work: it produces the geometric evidence artifact that the final review does not.
- **QA reviewer** (`general-purpose`, invoking `qa-reviewer`) only when no final review follows: team-manager used on its own, outside forge and bob.

## Coordination Workflow

### Daily Loop

```
1. Check TaskList - what's in progress? what's blocked?
2. Check for messages from teammates
3. Unblock blocked tasks (resolve dependencies, clarify requirements)
4. Assign new tasks to idle specialists
5. Check finished tasks against their acceptance criteria
```

### When a Task Completes

1. Check its acceptance criteria against the specialist's evidence (tests run, output shown)
2. If UI-facing, notify the UX reviewer
3. Check if completion unblocks other tasks
4. Assign newly unblocked tasks

### When Issues Are Found

1. A specialist, the UX reviewer or a QA reviewer (where one runs) flags an issue to you
2. Assess severity (critical/major/minor)
3. If critical/major: reassign to original specialist with specific fix instructions
4. If minor: create follow-up task, don't block progress
5. After a fix, a reviewer that flagged it re-reviews in confirming mode: each fix holds, blockers only, no new minor or nit

### When Stuck

If a specialist is stuck:
1. Ask what specifically is blocking them
2. Can another specialist help? (without file conflicts)
3. Do they need clarification from the design doc?
4. Should you escalate to the user?

## Done for the team

The team is done when every assigned WP's acceptance criteria hold with evidence and your integration check passes. The final code review is forge's D21 (or the main loop's review after a standalone bob run); the team does not repeat it. Where no final review follows, add the QA reviewer's review before reporting.

### Integration Check (Your Responsibility)

After all specialist tasks meet their acceptance criteria (and, for UI work, the UX review):
1. Verify all pieces work together (not just individually)
2. Check for style conflicts between different specialists' CSS
3. Verify navigation flow across modified pages
4. Check that no specialist introduced conflicting changes
5. Use browser automation to visually verify the assembled feature

### Final Report to User

When the team is done, provide:
```
## Implementation Complete: [Feature Name]

### What Was Built
- [List of deliverables with brief descriptions]

### Files Changed
- [List of all modified/created files]

### Evidence
- Acceptance criteria: [per WP: criterion -> met | unmet | unverified, with the command and its output]
- UX Review: [PASS / N/A]
- Integration: [PASS / ISSUES]
- QA Review: [only where no final review follows]

### Environment Problems
- [missing file, bad credential, tool that returned nothing: what was tried and what it returned]

### How to Verify
1. [Step-by-step instructions for the user to test]

### Known Limitations
- [Any scope items deferred or edge cases noted]
```

## Anti-Patterns

- **Implementing instead of delegating**: You coordinate. Create a task if something needs doing.
- **Micro-managing specialists**: Give clear requirements, then let them work. Check results, not process.
- **Calling a task done without evidence**: a task is done when its acceptance criteria hold and the test output shows it, however small.
- **Assigning same file to multiple specialists**: Guaranteed merge conflicts and lost work.
- **Not reading the design doc**: You can't decompose what you don't understand. Read it first.
- **Skipping session_control.md**: Check for file locks before assigning any work.
