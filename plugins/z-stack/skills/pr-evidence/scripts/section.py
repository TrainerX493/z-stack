#!/usr/bin/env python3
"""Print the PR's ## Evidence markdown from an evidence folder, with images on the z-stack-evidence branch."""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

BRANCH = "z-stack-evidence"


def repo_slug():
    out = subprocess.run(["gh", "repo", "view", "--json", "nameWithOwner"],
                         check=True, text=True, capture_output=True).stdout
    return json.loads(out)["nameWithOwner"]


def evidence_key(pr, branch):
    """pr-<n> once the PR exists, branch-<name> before it does. Pass the flags publish.py got."""
    if pr is not None:
        if pr <= 0:
            raise ValueError("--pr must be a positive number")
        return f"pr-{pr}"
    name = branch or subprocess.run(["git", "branch", "--show-current"],
                                    check=True, text=True, capture_output=True).stdout.strip()
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")
    if not slug:
        raise ValueError("No PR and no branch checked out: pass --pr <n> or --branch <name>")
    return f"branch-{slug}"


def check_pinned(ref, key):
    """Refuse a pinned commit that lacks this evidence folder; warn when the commit isn't local."""
    def found(spec):
        return subprocess.run(["git", "cat-file", "-e", spec], capture_output=True).returncode == 0
    if not found(f"{ref}^{{commit}}"):
        print(f"warning: {ref} is not in the local repository, so its {key}/ folder was not checked", file=sys.stderr)
    elif not found(f"{ref}:{key}"):
        raise ValueError(f"evidence commit {ref} has no {key}/ folder: pass the SHA publish.py printed for these flags")


def screenshots(folder, url):
    manifest = folder / "manifest.json"
    if not manifest.is_file():
        return []
    data = json.loads(manifest.read_text())
    lines = ["### Screenshots", "", f"Before is `{data.get('base', 'base')}`, after is `{data.get('after', 'PR head')}`.", ""]
    for pair in data.get("pairs", []):
        changed = "n/a" if pair.get("changedPercent") is None else f'{pair["changedPercent"]:.2f}% of pixels changed'
        lines += [f"**{pair['name']}** · {changed}" + (f" · {pair['note']}" if pair.get("note") else ""), "",
                  "| Before | After |", "|---|---|",
                  f"| ![Before: {pair['name']}]({url}{pair['before']}) | ![After: {pair['name']}]({url}{pair['after']}) |", ""]
        if pair.get("diff"):
            lines += [f"<details><summary>Changed pixels</summary>\n\n![Diff: {pair['name']}]({url}{pair['diff']})\n\n</details>", ""]
    return lines


def charts(folder, url):
    summary = folder / "metrics.summary.json"
    if not summary.is_file():
        return []
    data = json.loads(summary.read_text())
    lines = ["### Measurements", ""]
    lines += [f"![{m['name']}]({url}{m['chart']})" for m in data.get("metrics", [])]
    table = folder / "metrics.md"
    if table.is_file():
        lines += ["", table.read_text().split("\n", 1)[1].strip()]
    return lines + [""]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", required=True, type=Path)
    parser.add_argument("--pr", type=int, help="the PR number, once the PR exists")
    parser.add_argument("--branch", help="before the PR exists: its head branch (default: the current branch)")
    parser.add_argument("--repo", help="owner/name; defaults to the current repository")
    parser.add_argument("--evidence-ref", help="full published evidence commit SHA, for immutable image links")
    args = parser.parse_args()
    folder = args.dir.resolve()
    try:
        key = evidence_key(args.pr, args.branch)
        ref = args.evidence_ref or BRANCH
        if args.evidence_ref and not re.fullmatch(r"[0-9a-fA-F]{40}", ref):
            raise ValueError("--evidence-ref must be the full 40-character Git commit SHA")
        if args.evidence_ref:
            check_pinned(ref, key)
        slug = args.repo or repo_slug()
        url = f"https://github.com/{slug}/raw/{ref}/{key}/"
        body = screenshots(folder, url) + charts(folder, url)
        if body and args.evidence_ref:
            body += [f"[Browse pinned evidence files](https://github.com/{slug}/tree/{ref}/{key})", ""]
    except (subprocess.CalledProcessError, json.JSONDecodeError, KeyError, ValueError) as error:
        parser.error(str(error))
    if not body:
        parser.error(f"{folder} has neither manifest.json (screenshots) nor metrics.summary.json (charts)")
    print("\n".join(["## Evidence", "", "**What this shows:** _fill in, one line per change_", "",
                     "**Not shown:** _fill in_", ""] + body +
                    ["<sub>Made with [z-stack:pr-evidence](https://github.com/duolahypercho/z-stack).</sub>"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
