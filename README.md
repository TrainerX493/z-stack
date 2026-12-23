# z-stack

Proof-first workflows for [Claude Code](https://claude.com/claude-code). Show the options before building, then show the change, don't describe it.

## Skills

### `/z-stack:ambitious`

Pushes cautious, small goals into validated 10x–100x leaps—and compresses timelines by 30x or task/runtime speed by 10x (`10s → 1s`)—without shipping slop.

```text
/z-stack:ambitious [--rung <10x|100x|speed|backlog|funnel|bet|rival>] [--go] [--estimate <dur>] [--target-time <dur>] <goal or plan>
/z-stack:ambitious --impossible [list|rerun]
/z-stack:ambitious --scorecard
```

1. Checks the repo's **slop meter** (revert rate) first so you never add a zero faster than verification can hold.
2. Expands scope along the **2x → 5x → 10x → 100x** ladder (plus Backlog, Experiment Funnel, Build-for-Learning Bet, and Build-Your-Rival plays) and compresses delivery (`÷30`: 3 months → 3 days, 3 weeks → tomorrow) and task speed (`÷10`: 10s → 1s).
3. Sorts every blocker into **Real constraints** (start today), **Assumed constraints** (cut), and **Missing verification** (build first).
4. Lets you pick the rung (or pass `--go` to jump straight into the highest verifiable leap), builds automated checks and default kill dates *before* touching product code, executes end-to-end, and logs genuine walls in `IMPOSSIBLE.md` to re-run as models and checks improve.

The companion CLI also runs on its own:

```bash
python3 plugins/z-stack/skills/ambitious/scripts/ambition.py compress \
  --goal "Speed up search indexing" --estimate 90d --target-time 10s
python3 plugins/z-stack/skills/ambitious/scripts/ambition.py scorecard --repo .
python3 plugins/z-stack/skills/ambitious/scripts/ambition.py impossible list
python3 plugins/z-stack/skills/ambitious/scripts/ambition.py experiment list --status overdue
```

### `/z-stack:ui-demo`

Mocks up a UI change before any product code is touched, as one demo site with every design side by side, so people pick the design instead of reading about it.

1. Frames one open question and 2 to 4 options that differ in structure or behavior, each with trade-offs and a build cost in hours or days.
2. Draws every option live, with the project's own tokens, copy and window size, next to screenshots of the screen today in each theme.
3. Builds one site with three views over the same designs: **All side by side** with a "How they differ" table, **Compare two** side by side or with a slider, and **One at a time**. One click opens the same panel in every design at once.
4. Makes every design a working prototype with an interaction kit (`data-toggle`, `data-set`, `data-bind`, `data-busy`, `data-toast`): menus, dialogs, tabs, typing, loading and toasts work with no code. Scenarios (Typical, Empty, Error) flip every design at once, and `?audit=1` outlines any control that does nothing.
5. Opens the site live in the browser pane, and checks every view in light and dark, and at phone width, before anyone sees it.
6. Lets people choose: a question in the chat for one person, or a private Artifact with shared picks for a team.
7. Iterates in rounds (`<slug>-r2.html`), then writes the pick down in `<slug>.decision.md` as the build brief.

The site shell and the local server also run on their own:

```bash
python3 plugins/z-stack/skills/ui-demo/scripts/scaffold.py \
  --out docs/demos/settings-layout.html --title "Where Settings opens" \
  --option "a|Sidebar swaps|The sidebar turns into the Settings list." \
  --option "b|Tab with header|Settings opens in the card like any tab." \
  --recommend a --baseline-dark today-dark.png --baseline-light today-light.png
```

```bash
python3 -I plugins/z-stack/skills/ui-demo/scripts/serve.py "$PWD/docs/demos"
```

### `/z-stack:evidence`

Proves a change with before and after screenshots.

1. Finds the base ref (`HEAD` for uncommitted work, the merge-base for a branch).
2. Builds the **before** from a detached `git worktree`, so your working tree is never stashed or reset.
3. Captures the same screens, sizes and theme on both sides, using the project's own capture script when it has one (otherwise a browser, the iOS Simulator, or a Mac app screenshot).
4. Looks at every image and rejects blank or wrong frames.
5. Builds one `report.html` with side by side, a drag slider and a red pixel diff, plus a `manifest.json` with the sha256 of each image and the share of pixels changed.

The report generator also runs on its own:

```bash
python3 plugins/z-stack/skills/evidence/scripts/evidence.py \
  --out ./.evidence/my-change --title "New settings layout" --base main \
  --pair "settings-dark" before.png after.png "Groups moved into one column"
```

Pillow (`pip install pillow`) turns on the diff. Without it the report still builds.

### `/z-stack:pr-evidence`

Puts proof on a pull request, so a reviewer can trust it without checking out the branch.

- **Visible change:** before and after screenshots, made with `/z-stack:evidence`.
- **Change you measure** (speed, size, memory, failure rate): charts drawn from real runs on both sides. Every chart shows the median, the range of runs, the change in percent, and whether it moved the better way, the worse way, or stayed within noise. A regression is shown as plainly as a win.

The images go on an orphan branch, `z-stack-evidence`, one folder per PR, so the PR branch never carries them. The skill then writes an `## Evidence` section for the PR body.

With no PR yet, it makes the evidence first and opens the PR last, so the PR never shows up without its proof. Before the PR exists, the folder is named after the branch (`branch-<name>`).

```bash
python3 plugins/z-stack/skills/pr-evidence/scripts/chart.py metrics.json --out ./.evidence/pr-42
python3 plugins/z-stack/skills/pr-evidence/scripts/publish.py --dir ./.evidence/pr-42 --pr 42
python3 plugins/z-stack/skills/pr-evidence/scripts/section.py --dir ./.evidence/pr-42 --pr 42 > evidence.md

# No PR yet: leave out --pr, then open the PR with the section in its body
python3 plugins/z-stack/skills/pr-evidence/scripts/publish.py --dir ./.evidence/new
python3 plugins/z-stack/skills/pr-evidence/scripts/section.py --dir ./.evidence/new > evidence.md
```

`metrics.json` holds the raw samples and the command that made them. See the skill for the format.

### `/z-stack:game-audit`

A professional audit of your game against the whole craft, then a roadmap to close the gaps.

```text
/z-stack:game-audit                         full audit + improvement plan
/z-stack:game-audit --sections light,camera only these disciplines
/z-stack:game-audit "driving feels floaty"  focused audit from one complaint
```

1. Reads the project's own rules first (frame budget, quality bars, feature-flag conventions, owner priorities) so the plan never breaks them.
2. Runs five parallel read-only auditors over a **308-term industry vocabulary in 19 disciplines**: game feel, motivation, responsiveness, interface, multiplayer, systems correctness, testing, performance, lighting, shadows, materials, reflections, atmosphere and water, camera, anti-aliasing, geometry, nature, audio, production.
3. Grades every term **HAVE / PARTIAL / MISSING / N/A** with file:line evidence, verifies every headline bug itself, and counts totals with a script rather than estimating.
4. Triages each gap: build it, reframe it for this game (no combat, so hitstop becomes a crash freeze), or leave it out with the reason.
5. Writes `GAME-AUDIT.md` and `GAME-IMPROVEMENT-PLAN.md`: Phase 0 fixes and measurements, parallel lanes split by code ownership, and per-item work, kill switch, acceptance check and size, plus the decisions only the owner can make.

With a complaint instead of a whole-game request, it maps the symptom to the likely techniques, checks each in the code and returns a precise, testable prompt.

The tally script also runs on its own:

```bash
python3 plugins/z-stack/skills/game-audit/scripts/tally.py Docs/GAME-AUDIT.md --write
```

## Install

```bash
claude plugin marketplace add TrainerX493/z-stack
```

```bash
claude plugin install z-stack@z-stack
```

Then start a new session and run `/z-stack:ambitious`, `/z-stack:ui-demo`, `/z-stack:evidence`, `/z-stack:pr-evidence` or `/z-stack:game-audit`.

## Layout

```text
.claude-plugin/marketplace.json     marketplace entry
plugins/z-stack/
  .claude-plugin/plugin.json
  (.mcp.json and mcp_config.json removed in this fork; see FORK.md)
  plugin.json                       native plugin manifest (Antigravity)
  skills/ambitious/SKILL.md         10x–100x scope & ÷10–30x speed with verification first
  skills/ambitious/references/      prompts.md
  skills/ambitious/scripts/         ambition.py
  skills/ui-demo/SKILL.md           options to pick from, before building
  skills/ui-demo/scripts/           scaffold.py, template.html, serve.py
  skills/evidence/SKILL.md          the workflow
  skills/evidence/scripts/evidence.py   report builder
  skills/pr-evidence/SKILL.md       proof on a PR
  skills/pr-evidence/scripts/       chart.py, publish.py, section.py
```

## This fork

This fork adds opt-in project evidence policies to `ui-demo`, `evidence` and `pr-evidence`, commit-pinned PR evidence, and native Linux capture routes, and leaves out seven upstream 3D and lookdev skills and the bundled ElevenLabs MCP. See [FORK.md](FORK.md) for the changes, install and upstream updates.

## License

MIT
