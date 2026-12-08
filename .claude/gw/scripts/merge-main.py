#!/usr/bin/env python3
# galivelop-workflow v0.10.2
"""Bring the protected branch into the working branch without losing the metrics ledger (E65).

  python3 merge-main.py [--root PATH] [--refs ID[,ID]]

The hooks write the metrics ledger (`metrics.ledger` in .claude/gw.json) all the time, so the tree is nearly always
dirty with it, and a plain `git merge` then refuses or, after a `stash`, can lose its lines. Steps:

  1. `git fetch -- origin +refs/heads/<protectedBranch>:refs/remotes/origin/<protectedBranch>` (a failure: exit 1 with
     git's reason; a protectedBranch starting with `-`: exit 2, git would read it as an option, E28).
  2. Uncommitted changes (tracked or untracked): none -> go on; only the ledger -> commit it first
     (`chore(<id>): ...`, trailers `Refs: <id>` and the next-step trailer of the project's `languages.docs.primary`, so the
     commit-msg hook accepts it); anything else -> exit 1 naming those paths and the command that fixes it
     (commit them, `git stash` or `git checkout -- <path>`). Nothing is committed or merged then.
     `<id>` is `--refs`, else the newest `Refs:` of the branch's own commits (`git log --first-parent --no-merges`);
     with neither, exit 1, unless `commitRefs` is false (E137): then the commit just has no scope and no `Refs:`.
     On a spike branch (`spikeBranch`) the commit has no scope and no `Refs:` either.
     With `metrics.commitLedger` false the ledger counts as any other dirty file, and nothing is committed when
     `origin/<protectedBranch>` brings nothing new.
  3. `git merge --no-edit origin/<protectedBranch>` (never a rebase); its exit status is this script's. After a
     conflict the ledger commit stays and git's own instructions apply. When git aborts before merging anything (no
     MERGE_HEAD: ignored or tracked files it would overwrite, unrelated histories...), the script says on stderr that
     NOTHING was merged, names the files that block it and the command that fixes it (E137).
     E153: when the only conflicted file is the log (`log` in .claude/gw.json) and its only conflict is the first-line
     version mark (`<!-- galivelop-workflow vX.Y.Z -->`), both branches having raised it, the script keeps the higher
     version, stages the file and finishes the merge; any other conflict leaves git's own state untouched.

Fails closed: a missing or invalid .claude/gw.json, not a git repository or no ledger setting -> exit 2 with the
command that fixes it. Project root: --root, else config.find_root (never the current directory alone).
Python 3.8+ standard library only.
"""
import argparse
import os
import posixpath
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # no __pycache__ in the project's .claude/gw/scripts
sys.path.insert(0, str(HERE))
import config  # noqa: E402

PROG = "merge-main"
NEXT = {"es": "Siguiente", "en": "Next"}  # the trailer commit-message.py asks for (NEXT_TRAILERS)
TEXT = {"es": ("commitea el ledger de métricas antes de fusionar {branch}", "Fusionar origin/{branch}"),
        "en": ("commit the metrics ledger before merging {branch}", "Merge origin/{branch}")}


def say(msg):
    print(f"{PROG}: {msg}", file=sys.stderr)


def git(root, *args, capture=True):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    return subprocess.run(["git", "-C", str(root), *args], capture_output=capture, text=True, env=env)


def dirty_paths(root, worktrees=()):
    """Repo-relative paths with uncommitted changes (staged, unstaged or untracked), or None when git fails."""
    res = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    if res.returncode != 0:
        return None
    paths = []
    parts = res.stdout.split("\0")
    i = 0
    while i < len(parts):
        entry = parts[i]
        i += 1
        if len(entry) < 4:
            continue
        if not (entry.startswith("?? ") and posixpath.normpath(entry[3:]).startswith(worktrees)):  # E150: agents' worktrees are not changes
            paths.append(entry[3:])
        if entry[0] in "RC":  # a rename lists the old path next
            i += 1
    return paths


def head_refs(root):
    """The ids of the newest `Refs:` trailer on the branch's own first-parent line (merge commits, which carry none,
    and the commits a merge brought in are skipped)."""
    res = git(root, "log", "--first-parent", "--no-merges", "--format=%(trailers:key=Refs,valueonly)%x00")
    if res.returncode != 0:
        return []
    for chunk in res.stdout.split("\0"):
        ids = [x.strip() for line in chunk.splitlines() for x in line.split(",") if x.strip()]
        if ids:
            return ids
    return []


def blocking_files(text):
    """The paths git lists, tab-indented, after its "would be overwritten by merge" or "would be removed by merge"
    (untracked files, E147) headers, in order and without repeats."""
    files, listing = [], False
    for line in text.splitlines():
        if line.startswith("\t") and listing:
            if line.strip() not in files:
                files.append(line.strip())
        else:
            listing = "would be overwritten by merge" in line or "would be removed by merge" in line
    return files


def resolve_log_mark(root, log):
    """E153: when the only unmerged file is `log` and its only conflict is the version-mark line (both sides one line
    naming a version), keep the higher one, `git add` it and commit the merge. True when it did, False otherwise
    (nothing is touched then)."""
    try:
        import apply  # lazy: version_key and HEADER live there, one definition
    except ImportError:  # apply.py is not copied to .claude/gw/scripts: leave git's own conflict state untouched
        say(f"cannot auto-resolve the version mark of {log}: apply.py is not next to this script; resolve it by hand "
            f"(keep the higher version), then: git add -- {log} && git commit --no-edit")
        return False
    res = git(root, "diff", "--name-only", "--diff-filter=U", "-z")
    if res.returncode != 0 or [x for x in res.stdout.split("\0") if x] != [log]:
        return False
    path = Path(root) / log
    try:
        raw = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    lines = raw.splitlines(keepends=True)
    if len(lines) < 5 or not lines[0].startswith("<<<<<<<"):
        return False
    try:
        mid = next(i for i, l in enumerate(lines) if l.startswith("=======") and i > 0)
        end = next(i for i, l in enumerate(lines) if l.startswith(">>>>>>>") and i > mid)
    except StopIteration:
        return False
    ours, theirs = lines[1:mid], lines[mid + 1:end]
    if len(ours) != 1 or len(theirs) != 1:  # a diff3 base line (`|||||||`) or longer sides: not just the mark
        return False
    versions = [apply.header_version(x.encode("utf-8")) for x in (ours[0], theirs[0])]
    if None in versions or any(l.startswith(("<<<<<<<", ">>>>>>>")) for l in lines[end + 1:]):
        return False
    keep = ours[0] if apply.version_key(versions[0]) >= apply.version_key(versions[1]) else theirs[0]
    path.write_bytes((keep + "".join(lines[end + 1:])).encode("utf-8"))
    for cmd in (["add", "--", log], ["commit", "--no-edit"]):
        done = git(root, *cmd)
        if done.returncode != 0:
            kept = "" if cmd[0] == "add" else f" {log} was rewritten with the higher version and staged;"
            say(f"git {cmd[0]} failed while finishing the merge:{kept} git said: {(done.stderr or done.stdout).strip()}; "
                f"fix that, then finish with: git -C {root} commit --no-edit")
            return False
    say(f"E153: {log} conflicted only on its version mark; kept {max(versions, key=apply.version_key)}")
    return True


def aborted_merge(root, branch, text):
    """E137: git stopped before merging anything (no MERGE_HEAD): say so, name what blocks it and how to go on."""
    files = blocking_files(text)
    again = f"python3 {Path(__file__).resolve()}"
    msg = f"git merge origin/{branch} aborted: NOTHING was merged (HEAD is unchanged and has no part of origin/{branch})."
    if files:
        msg += (f" These files block it: {', '.join(files)}. Commit them or put them away with `git stash` (an untracked "
                f"or ignored one: move it elsewhere or delete it), then run it again: {again}")
    else:
        msg += (f" git said: {text.strip() or 'nothing'}. Fix that, then run it again: {again}; "
                f"or inspect the state with: git -C {root} status")
    say(msg)


def branch_as_option(branch):
    """E28 (A1): True (and say why) when git would read `branch` as an option (--upload-pack=...); the schema refuses
    it too, this guards a config that skipped validation."""
    if not branch.startswith("-"):
        return False
    say(f"protectedBranch {branch!r} starts with '-', which git reads as an option; set a branch name in "
        f".claude/gw.json and check it: python3 {HERE / 'config.py'} validate")
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(prog=PROG, description="Merge origin/<protectedBranch>, committing the ledger first.")
    ap.add_argument("--root", help="project root (default: found from this script or the repo)")
    ap.add_argument("--refs", help="task id(s), comma separated, for the ledger commit (default: HEAD's Refs:)")
    args = ap.parse_args(argv)
    try:
        cfg = config.load(config.find_root(args.root))
        root = cfg["_root"]
        branch = cfg.get("protectedBranch")
        metrics = config.metrics(cfg)
        ledger = metrics.get("ledger")
        commit_ledger = bool(metrics.get("commitLedger", True))
        commit_refs = bool(cfg.get("commitRefs", False))  # E137: false -> the ledger commit needs no task id
        spike_prefix = config.spike_prefix(cfg)
        worktrees = tuple(w.rstrip("/") + "/" for w in config.modes(cfg)["carefulWorktrees"] if w.rstrip("/"))
    except config.ConfigError as exc:
        say(f"cannot read the config: {exc}; fix it: python3 {HERE / 'config.py'} validate")
        return 2
    if not branch or not ledger:
        say("protectedBranch or metrics.ledger is not set in .claude/gw.json; set them (docs/en/config.md)")
        return 2
    if branch_as_option(branch):
        return 2
    ledger = posixpath.normpath(ledger)
    lang = config.languages(cfg)["docs"]["primary"]
    lang = lang if lang in NEXT else "en"

    name = git(root, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
    upstream = git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}").stdout.strip() if name else ""
    if name and name != branch and upstream == f"origin/{branch}":  # E152: a bare `git push` would aim at the protected branch
        say(f"warning: branch {name} tracks origin/{branch}, so a bare `git push` would aim at it; stop tracking it: "
            f"git branch --unset-upstream (create branches with git switch -c <branch> --no-track origin/{branch})")

    # An explicit refspec after `--`: the value is never an option, and origin/<branch> is updated in any clone.
    res = git(root, "fetch", "--", "origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}")
    if res.returncode != 0:
        say(f"git fetch origin {branch} failed: {(res.stderr or res.stdout).strip()}; check the remote and the "
            f"network, then run it again: python3 {Path(__file__).resolve()}")
        return 1

    paths = dirty_paths(root, worktrees)
    if paths is None:
        say(f"git status failed in {root}; is it a git repository? run: git -C {root} status")
        return 2
    others = [p for p in paths if p != ledger or not commit_ledger]
    if others:
        say(f"uncommitted changes besides the ledger: {', '.join(others)}; commit them, or put them away with "
            f"`git stash` (or `git checkout -- <path>`), then run it again: python3 {Path(__file__).resolve()}")
        return 1
    new = git(root, "rev-list", "--count", f"HEAD..origin/{branch}")
    brings = new.returncode != 0 or new.stdout.strip() != "0"  # when unsure, commit and let the merge say
    if paths and brings:  # only the ledger, and a merge is coming
        name = git(root, "symbolic-ref", "--short", "-q", "HEAD").stdout.strip()
        spike = bool(name) and config.is_spike_branch(name, spike_prefix)
        ids = [] if spike else ([x.strip() for x in (args.refs or "").split(",") if x.strip()] or head_refs(root))
        if not ids and not spike and commit_refs:
            say(f"the ledger ({ledger}) needs a commit but there is no task id for its Refs: trailer; pass one: "
                f"python3 {Path(__file__).resolve()} --refs <id>")
            return 1
        subject, nxt = TEXT[lang]
        scope = f"({ids[0]})" if ids else ""
        refs = f"Refs: {', '.join(ids)}\n" if ids else ""
        message = (f"chore{scope}: {subject.format(branch=branch)}\n\n{refs}"
                   f"{NEXT[lang]}: {nxt.format(branch=branch)}\n")
        for cmd in (["add", "--", ledger], ["commit", "-m", message, "--", ledger]):
            res = git(root, *cmd)
            if res.returncode != 0:
                say(f"git {cmd[0]} of the ledger failed: {(res.stderr or res.stdout).strip()}; fix it and run it again")
                return 1
        print(f"{PROG}: committed {ledger}")

    res = git(root, "merge", "--no-edit", f"origin/{branch}")
    sys.stdout.write(res.stdout)
    sys.stderr.write(res.stderr)
    if res.returncode != 0 and git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode != 0:
        aborted_merge(root, branch, res.stderr + res.stdout)  # a conflict leaves MERGE_HEAD: git's own text applies
    elif res.returncode != 0 and cfg.get("log") and resolve_log_mark(root, posixpath.normpath(cfg["log"])):
        return 0
    return res.returncode


if __name__ == "__main__":
    sys.exit(main())
