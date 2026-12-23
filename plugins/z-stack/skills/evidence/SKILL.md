---
name: evidence
description: "Prove a change with before and after screenshots. Captures the same screen from the base ref (before) and the working tree (after), measures how many pixels changed, and builds one side-by-side report with a drag slider. Use for /z-stack:evidence, \"show me proof\", \"before and after\", \"screenshot the change\", or before handing back any change a person will look at."
---

# z-stack:evidence

Show the change. Do not describe it.

The deliverable is a folder with `before/`, `after/`, a `report.html` that puts each pair side by side, and a `manifest.json` that says exactly what was captured from which commit. The reply leads with the report, then a table of pairs.

## 1. Scope the change

1. Pick the base. Uncommitted work: `HEAD`. A branch: `git merge-base HEAD <main branch>`. The person can name another ref.
2. `git diff --stat <base>` (plus untracked files). Name the surfaces a person would see change: screens, states, sizes, light and dark.
3. Pick 1 to 6 pairs. Each pair is one surface in one state. Prefer the state that shows the change most directly over a tour of the app.
4. Nothing visible changed (a refactor, a pure backend fix)? Say so in one line, and give the evidence that does apply instead (a failing then passing test, a log line, a timing) as before and after output in the reply, and skip the screenshots.

## 2. Find the capture route

Use the first that fits. Read the project's README, AGENTS.md / CLAUDE.md and `scripts/` first: a project's own capture script beats anything generic.

| Project has | Capture with |
|---|---|
| Its own preview or screenshot script (`scripts/*preview*`, `*screenshot*`, `*capture*`) | That script, same flags for both sides |
| A web dev server (`.claude/launch.json`, `package.json` dev script) | `preview_start` + `computer` screenshot, or Playwright `page.screenshot` |
| A static page | Built-in browser `navigate` to the file, screenshot |
| An iOS app | iOS Simulator `screenshot` |
| A native Mac app with no preview mode | computer-use `app_screenshot` |
| A native Linux app (for example Bevy and egui) | The project's own capture command. Otherwise run the app in a real session and capture its window: on Hyprland, float the window, take its `stableId` from `hyprctl clients -j` and run `grim -T <stableId> <out.png>`, which captures only the window's own pixels (`grim -g` with its geometry would also catch notifications and overlapping windows); on X11, `import -window <id>`. For motion, `gpu-screen-recorder` or `wf-recorder`. |

Same fixture, same window size, same appearance, same flags on both sides. Synthetic data only: never capture personal tabs, accounts, cookies or private files.

A headless compositor or browser you start yourself makes its sockets in `XDG_RUNTIME_DIR` (Sway, Weston) or `TMPDIR` (Chromium). Make those folders short, such as `mktemp -d /tmp/cap.XXXXXX`. Linux caps a socket path at 107 bytes, and past that Sway crashes on start and Chromium aborts at launch.

On headless Sway, `WLR_RENDERER` must suit the machine. With a GPU use `gles2`: a Vulkan app can fail to open its window on `pixman` (`ERROR_SURFACE_LOST_KHR`). Use `pixman` where Vulkan runs in software. Open the app and take one frame before scripting any input, so a startup failure isn't mistaken for an input failure.

## 3. Capture before, then after

- **Before** comes from a detached worktree at the base: `git worktree add --detach <scratch>/before-src <base>`. Build and capture there. Never stash, reset or check out over the person's working tree.
- **After** comes from the working tree as it is.
- Builds are slow. Start both in the background at once, and write the plan or the report command while they run.
- Name files the same on both sides: `before/<pair>.png`, `after/<pair>.png`.
- Remove the worktree when done: check that `git -C <scratch>/before-src status --short` prints nothing, then `git worktree remove <scratch>/before-src`. When it prints changes, leave the worktree and report them.

## 4. Look at every image

Open each capture with Read before building the report. A blank frame, the wrong screen, a loading spinner, a crash dialog, or a before and after that are byte-identical when the change should be visible: recapture, don't ship. Note in one line what each after image shows that the before does not.

## 5. Build the report

```bash
python3 <this skill's base directory>/scripts/evidence.py \
  --out <folder> --title "<change in a few words>" \
  --base <base ref> --after "working tree" \
  --pair "<pair-name>" <before.png> <after.png> "<what changed, one line>" \
  --pair ...
```

It copies the images in, writes `diff/<pair>.png` (changed pixels in red over a dimmed after), counts the changed pixels, and writes `report.html` (images embedded, one file, opens anywhere) and `manifest.json` (sha256 of every image, refs, sizes, changed %). Pillow gives the diff; without it the report still builds with no diff.

Where the folder goes:
- The project already keeps evidence somewhere (`docs/verification/`, `docs/evidence/`, `screenshots/`)? Follow that convention.
- Otherwise `.evidence/<YYYY-MM-DD>-<slug>/` in the repo, left out of git.
- Commit it only when the person asks.

## 6. Hand it over

1. `SendUserFile` the `report.html` (display `render`), and the most telling `after/` image.
2. Offer to publish the report as a private Artifact in one line, or publish it when the person said who will see it.
3. Reply, in this order:
   - The report path, as a link.
   - A table: pair · what changed · changed pixels.
   - **Verified:** what the images prove.
   - **Not verified:** what they don't (interaction, motion, other sizes, VoiceOver, real data). Screenshots of a synthetic fixture are not acceptance of the real flow. Say so.

<!-- fork: project evidence policy -->
## Native apps, spatial state and nonvisual proof

When the repository has a project evidence policy (`docs/agents/z-stack.md`), read it first: it names the capture command, fixtures and evidence locations.

Record in each pair's note, and in the reply, the conditions both sides share:

- the base and after commit SHAs (pass the after SHA to `--after`, and say when the working tree was dirty);
- the fixture and random seed;
- the window size and UI scale, theme, camera or viewport pose, overlays shown, and simulation step;
- the renderer, GPU and driver for native 3D.

For spatial work, capture the views that show the change: the 2D plan, the 3D view, and navigation or collision overlays. For motion (movement, camera transitions, animation), add a recording or frame sequence with a trace of the inputs. A headless or offscreen render shows the frame, and only a real window under a compositor shows input handling.

Report every check as passed, failed, interrupted or not run, with the last step reached and the reason if known. A run that was stopped from outside is interrupted, not failed. If a tool or the platform refused a check, report its exact message instead of working around it.

When one side can't be captured, report which side and why. Pair only images of the same app under the same conditions. For timings, run the two sides one after the other with nothing else building.

## Rules

- Before and after differ in one thing: the code. If the fixture, size, theme or data differ, the pair proves nothing. Recapture.
- A 0.00% pair where a change was expected is a finding, not a pass.
- Never edit an image. Crop only with the same box on both sides, and say so in the pair's note.
