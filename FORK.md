# About this fork

This is a fork of [duolahypercho/z-stack](https://github.com/duolahypercho/z-stack), MIT licensed, copyright (c) 2026 duola. The upstream [LICENSE](LICENSE), history and attribution are kept. Fork changes are opt-in for each repository: they act only when a project has an evidence policy at `docs/agents/z-stack.md`. Without that file, every skill behaves as upstream does.

## What the fork changes

| Area | Change |
|---|---|
| `ui-demo` | A "Native desktop and spatial editors" section: native window sizes and UI scales, spatial scenarios (2D plan, 3D pose, stacked elements, invalid placement, undo, dense maps), a real or explicitly unavailable "Today", and what an HTML demo can't prove. The demo page itself stays phone-readable. |
| `evidence` | A Linux capture route (project command, else `hyprctl` + `grim`, X11 `import`, recorders for motion), recorded capture conditions (SHAs, fixture, seed, size, scale, theme, camera, overlays, renderer), spatial and temporal evidence, and worktree removal without `--force`. |
| `pr-evidence` | `publish.py` prints the evidence commit SHA and a pinned URL. `section.py --evidence-ref <sha>` pins every image to that commit, checks that the commit holds the evidence folder, and links the folder as the fallback when private-repository images don't embed. The skill covers private repositories, other PR templates, and required independent review. |
| Plugin | Version `0.6.6-fork.1`. The bundled ElevenLabs MCP (`plugins/z-stack/.mcp.json`) is removed, so installing the plugin configures no external provider. `bird` is unchanged and can still connect ElevenLabs on request (its SKILL.md gives the `claude mcp add` command). |

`game-audit` and `bird` are unchanged. Each changed SKILL.md marks its fork section with `<!-- fork: project evidence policy -->`.

## Install (Claude Code)

```sh
claude plugin marketplace add TrainerX493/z-stack
claude plugin install z-stack@z-stack
```

Don't also add the upstream marketplace: both are named `z-stack`.

## Update from upstream

```sh
cd ~/Projects/z-stack
git fetch upstream
git merge upstream/main        # resolve conflicts around the fork sections
python3 -m py_compile plugins/z-stack/skills/pr-evidence/scripts/*.py
git push origin main
claude plugin marketplace update z-stack && claude plugin update z-stack@z-stack
```

The `upstream` remote is fetch-only (its push URL is disabled). Never push to it.
