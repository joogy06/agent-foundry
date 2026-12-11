# Copilot harness migration (VS Code 1.147, task #386)

VS Code 1.147 (2026-11-18): "the Local harness is deprecated and will be removed in February 2027."
Since 1.146 it is "functionally frozen". Its replacement is the **Copilot harness** ("Copilot harness
sessions run through the Agent Host", built on the Copilot SDK). The harness is picked per session in
the **Session Target** control. Sources: the 1.146 and 1.147 release notes, and
`code.visualstudio.com/docs/agents/run/move-to-copilot` and `.../agent-customization/migrate-customizations`
(read 2026-11-25; items marked [S] came from a summary of the guide, not its readable text).

## What our design depends on

VSPrime is the hand-authored master agent. `render_handles.py` writes one handle agent per roster
entry (`@sol`, `@gem`, `@opus`, `@sonnet`, `@haiku`, `@sol-mini`, `@gem-flash`), each with its own
prioritised `model:` list, and `install.py` places them in `~/.copilot/agents/`. The roster is
filled per machine and re-rendered when a new model appears. Priming is VSPrime's first-turn routine
plus the `folderOpen` task. No hand-offs and no hooks are used.

| piece | Copilot harness | status |
|---|---|---|
| hand-offs | "supported only in the **Local** harness" | not used: no impact |
| SessionStart hooks | new format, no automatic conversion | not used: priming is the task + VSPrime |
| `.agent.md` with `model:` | "selecting an agent applies its preferred model" | expected to work: **check 1** |
| VSPrime calling a handle on the handle's model | not documented | **check 1, the one real risk** |
| skills from `~/.claude/skills` | docs list `~/.copilot/skills`, `~/.agents/skills` [S] | **check 2** |
| `prime.prompt.md` | "Convert recurring prompts to skills"; prompt files not loaded [S] | change 1 |
| `.vscode/mcp.json` | moves to `.mcp.json` at the workspace root | change 2 |
| `AGENTS.md`, `CLAUDE.md`, `.instructions.md` | not covered by the readable docs | **check 3** |
| `folderOpen` task, `.foundry/session-state.json` | VS Code tasks, not a harness feature | **check 4** (should be unaffected) |

## Checks (on a Windows machine with VS Code 1.147+, Session Target = **Copilot**)

Record each result with the date, VS Code version and the Copilot plan (models differ by plan).

1. **Handle routing and model.** Select VSPrime and ask: "Send the one-line question 'Which model
   are you?' to @sol and to @gem, and report each answer." Then check the model shown in the chat
   UI for each sub-call; a model's own answer about its identity is not evidence.
   - Pass: each handle runs on its own roster model.
   - Fail: a handle runs on the session's model. Cross-vendor review is then silently same-vendor,
     and VSPrime's routing needs a redesign (forge) before February 2027.
   - Also try selecting `@sol` directly: does the picker switch to its model?
2. **Skills.** Open **Chat: Open Customizations → Skills**. Is a foundry skill (for example
   `model-eval-pack`) listed from `%USERPROFILE%\.claude\skills`? If not, note which locations are
   listed.
3. **Instructions.** In a new Copilot-harness session in a foundry project, ask what standing
   instructions are loaded. Are `AGENTS.md` and `CLAUDE.md` (with `chat.useClaudeMdFile` on) read?
4. **Priming.** Open the folder: does the `foundry: session prime` task run and write
   `.foundry/session-state.json`, and does VSPrime report `primed (task)` on its first turn?
5. **Migrations view.** Open **Chat: Open Customizations → Migrations** and write down every
   proposed item. Do not press **Migrate** yet: "Original and migrated files don't sync."

## Changes (after the checks)

1. `prime.prompt.md` becomes a skill (`/prime`), placed by `install.py`.
2. `install.py --vscode-workspace` writes `.mcp.json` at the workspace root (keep `.vscode/mcp.json`
   while the Local harness exists).
3. If check 2 fails: place or link the skills where the Copilot harness looks.
4. If check 1 fails: redesign VSPrime's delegation through forge.
5. Update `vs-code/README.md` (parity matrix, the 1.130 baseline line, REVIEW-BY).

Deadline: before February 2027. Results go in this file.
