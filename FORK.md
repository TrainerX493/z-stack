# About this fork

This is a fork of [duolahypercho/z-stack](https://github.com/duolahypercho/z-stack), MIT licensed, copyright (c) 2026 duola. The upstream [LICENSE](LICENSE), history and attribution are kept. The changes are project-neutral and apply in every repository: native-app capture guidance, commit-pinned evidence links, a Pillow compatibility fix and no bundled provider. Project-specific rules come from a project's evidence policy at `docs/agents/z-stack.md`; the sections that read it say so, and without it they change nothing.

## What the fork changes

| Area | Change |
|---|---|
| `ui-demo` | A "Native desktop and spatial editors" section: native window sizes and UI scales, spatial scenarios (2D plan, 3D pose, stacked elements, invalid placement, undo, dense maps), a real or explicitly unavailable "Today", and what an HTML demo can't prove. The demo page itself stays phone-readable. |
| `evidence` | A Linux capture route (project command, else Hyprland's `grim -T`, X11 `import`, recorders for motion), short socket folders for headless compositors and browsers, the Sway renderer to use with and without a GPU, how to report a check that didn't finish, recorded capture conditions (SHAs, fixture, seed, size, scale, theme, camera, overlays, renderer), spatial and temporal evidence, and worktree removal without `--force`. `evidence.py` counts changed pixels with `histogram()` instead of `getdata()`, which Pillow deprecates. |
| `pr-evidence` | `publish.py` prints the evidence commit SHA and a pinned URL. `section.py --evidence-ref <sha>` pins every image to that commit, checks that the commit holds the evidence folder, and links the folder as the fallback when private-repository images don't embed. The skill covers private repositories, other PR templates, and required independent review. |
| Left out | `bird`, `car`, `game-cinematic`, `game-ref-audit`, `street-cad`, `tpose-turnaround` and `weapons`: 3D asset and photoreal lookdev skills we don't use, whose descriptions cost context in every session. |
| Plugin | Version `0.10.0-fork.2`. The bundled ElevenLabs MCP configs (`.mcp.json` and `mcp_config.json`) are removed: only `bird` used them, and installing the plugin should configure no external provider. A root `package.json` lets pi load the skills. |

`game-audit` and `ambitious` are unchanged. Each changed SKILL.md marks its fork section with `<!-- fork: project evidence policy -->`.

## Install

```sh
# Claude Code
claude plugin marketplace add TrainerX493/z-stack
claude plugin install z-stack@z-stack
# Codex
codex plugin marketplace add TrainerX493/z-stack
codex plugin add z-stack@z-stack
# pi
pi install git:github.com/TrainerX493/z-stack
```

Don't also add the upstream marketplace: both are named `z-stack`.

## Update from upstream

```sh
cd ~/Projects/z-stack
git fetch upstream
git merge upstream/main        # resolve conflicts around the fork sections
(cd plugins/z-stack/skills && git rm -rf --ignore-unmatch bird car game-cinematic game-ref-audit street-cad tpose-turnaround weapons)
git commit                     # if the merge stopped on conflicts, otherwise commit the removals
python3 -m py_compile plugins/z-stack/skills/pr-evidence/scripts/*.py
git push origin main
claude plugin marketplace update z-stack && claude plugin update z-stack@z-stack
codex plugin marketplace upgrade z-stack && codex plugin add z-stack@z-stack
pi update git:github.com/TrainerX493/z-stack
```

The `upstream` remote is fetch-only (its push URL is disabled). Never push to it.
