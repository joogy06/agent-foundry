# Forge reference — agy analyst and convergence

Checklist step 6 — previous: step 5, the skill gap check; next: step 7, present design.
When this file is read, return to the SKILL.md checklist.

Convergence reads the Codex seats' output files and cites "the Quota wait bullet above": both are in `references/03-codex-seats.md`. "Stage 1.5" is the verification pass in `references/08-spec-review.md`.

## Contents

- The agy call: the stdin rule, the sandbox rule and flag order, the model rule, one call per round, the call
- Converging the Findings

#### The agy call (Medium and Complex, in parallel with the Codex seats)

Check `agy` availability first: `command -v agy`. If unavailable, skip and note the gap.

`agy -p` returns **plain text on stdout** — the lead parses the text reply, not JSON fields.
Raise `--print-timeout` above the 5m default for long analyses. Append a `served_by` probe
line to the prompt and capture it — self-reported model identity is unreliable.

**STDIN RULE (root-caused 2026-06-05, #135):** headless `agy` needs stdin closed —
`< /dev/null` on every call. agy waits on non-TTY stdin until EOF *before* the model call, and piped
text never reaches the model (2026-11-01, 1.4.12, rc 0); in
background/harness shells stdin never EOFs, so agy hangs forever producing 0 bytes and
`--print-timeout` never fires (it only guards the print phase). Also wrap in a shell `timeout`.

Prompt size is NOT a factor (verified: 30-char prompt hung; 11KB prompt with `< /dev/null`
answered in 9s).

**SANDBOX RULE (S052 rogue-commit incident, #157; #366):** the agy analyst is a READ-ONLY role, so
it is Pattern 1: `--sandbox --mode plan` from an empty cwd, content inline in `-p` (at most 100 KB per call), no `--add-dir`.
In S052 an un-sandboxed "analyst" auto-authored and git-committed broken code mid-design (a breach of the
design-approval rule). Codex is unaffected (it already runs `-s read-only`). FLAG ORDER (root-caused 2026-07-02):
`--sandbox` and every other flag BEFORE `-p`, prompt LAST — `agy -p --sandbox "X"` silently runs
UN-sandboxed with the literal prompt `--sandbox` and discards "X" (agy then improvises from implicit
memory — the "does work instead of consulting" failure mode). Measured 2026-11-01 on 1.4.12:
`--sandbox` restricts only the shell, `--mode plan` removes native writes and the shell, and the cwd
is the workspace, so a call from a repo can read that repo. Open the prompt with "Advisory only — do
not modify any files; answer on stdout". The table is in the `antigravity-cli` skill.

**MODEL RULE:** the model comes from the seat registry, never the account default (an older Gemini model of a family the roster no longer allows). `seat_model.py argv --role consultant_main --provider agy` prints `--model gemini-<newest>-<family>-high` (rev 9: `gemini-4-hydrogen-high`). It enforces the agy family rule (`model_roster.AGY_FAMILY`) in code, and on failure it exits non-zero with empty output, so the `&&` never runs agy unpinned. `$AGY_MODEL` goes before `-p` like every other flag.

**ONE CALL PER ROUND:** agy has no machine-readable quota and its record here is mixed (a hang, no-shows), so a forge round makes **one** agy call. A no-show (empty output) may be retried once from a fresh empty cwd after re-checking the stdin and flag-order rules; a capacity error (for example "at capacity" or a 429) is not retried. A call that still has no answer is a provider gap: record it.

**What the call is for.** agy is a third provider looking at the same approaches the challengers see. Its goal: find what would stop each approach meeting Done when, and say which approach it would pick and why. A useful answer names a concrete failure (what breaks, under what condition, with a real precedent where one exists) and is checkable; a generic list of concerns is not. Inline the approaches and any files it needs (the call has no workspace; at most 100 KB per call).

```bash
# agy — the round's third-provider challenge (consultant_main: the agy family's -high model)
AGY_MODEL="$(python3 ~/.claude/skills/_meta/seat_model.py argv --role consultant_main --provider agy)" \
  && C="$(tail -n +1 [FILES OR THE APPROACHES FILE])" \
  && (d="$(mktemp -d)" && cd "$d" && timeout 600 agy --sandbox --mode plan $AGY_MODEL -p "Advisory only — do not modify any files; answer on stdout.
Task: [TASK]. Done when: [SUCCESS CRITERIA / DW-n]. Constraints: [KEY CONSTRAINTS].
Goal: for each approach below, find what would stop it meeting Done when, then say which you would pick and why.
A useful finding names what breaks, under what condition, and how to tell; cite a real precedent where one exists.
Cycle elapsed: [elapsed]s since the forge cycle started (context only; not your limit).
Your time limit: 600s (the agy call's timeout), counted from when you start; finish early if done.
At the very end print one line: SERVED_BY=<model-id-you-are-running-as>.
$C" < /dev/null)
```

#### Converging the Findings

When collecting results, the lead:
1. Reads the Codex challenger output (`$CODEX_WORK/challenger.md`) and the agy output, and on Complex the Claude challenger output
2. On Complex, reads the Codex approach exploration (`$CODEX_WORK/approach.md`)
3. Identify where models **agree** (high confidence) vs **disagree** (needs deeper analysis)
4. Flag disagreements to the user: "Claude, Codex, and agy disagree on X — here are all perspectives"
5. Weight all model findings equally — each has different blind spots and strengths
6. agy findings that cite real-world precedents — flag these as evidence (and verify per Stage 1.5)
7. A `CODEX_SUBSTITUTE:` first line in a codex output file is a **substitution**, not a gap: that seat ran as a fresh Claude main-tier agent on the same brief. Attribute its findings to `<model from that line> (substituting codex: <reason>)`, weight them like any other seat's, and call the round a **Claude + Google round (provider gap: OpenAI)** in the convergence and in the design presentation — the Claude challenger and the substitute are two Claude contexts, so agreement between them is weaker evidence than cross-provider agreement. A `CODEX_QUOTA_WAIT:` line is neither yet: wait, re-admit or stand in as the Quota wait bullet above says, then attribute whatever served. A `CODEX_GAP:` line or a stopped agy call is a **provider gap**. Name the seat and the reason in the convergence and in the design presentation. Neither a gap nor a substitution is consent.
8. Where the round ends in ONE design direction chosen from rival approaches, choose it under **CONV-1** (`~/.claude/skills/_meta/convergence-rule.md`). Run its applicability test first and follow its exclusion table when the test fails; the rule is defined there and is not restated here. Record the winning approach and each borrowed part by name, with the approach it came from, in the design presentation.
