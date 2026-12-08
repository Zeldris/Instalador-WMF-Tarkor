#!/usr/bin/env python3
# galivelop-workflow v0.10.2
"""Nothing private reaches the public repo (plan §10, E2): key formats, e-mail addresses and private names.

  python3 private-check.py --range A..B   # what the commits of A..B add, one commit at a time
  python3 private-check.py --commits -    # the same for the commit shas on stdin, one per line (the pre-push hook
                                          # passes the commits each ref pushes)
  python3 private-check.py --text -       # the text on stdin, line by line, reported as `<label>:<line>` (--label NAME,
                                          # default `text`): the pre-push checks a tag's message and the pushed ref names
  python3 private-check.py --all          # every tracked file as it is in the working tree (paths and content)
  python3 private-check.py --names-required --dest BRANCH  # only whether the push to BRANCH needs the local list and
                                          # it is missing (exit 1, with both fixes); the pre-push runs it on the
                                          # destination of every pushed ref, even one that brings no new commit
  python3 private-check.py --init-local   # write .claude/gw.local.json with the names that look private (git user name,
                                          # e-mail local part, owner and repo of origin) minus those a tracked file
                                          # already shows; never overwrites, needs the file git-ignored (E114)
  options: --no-names (skip the private names), --root PATH, --rev REV (read .claude/gw.json as commit REV has it),
           --base SHA / --remote NAME / --ref BRANCH (the pre-push passes them: the remote tip already pushed, the
           remote and the branch pushed, so a failure names the exact command that fixes only the unpushed commits),
           --dest BRANCH (the branch the push goes to: what privateCheck.requireNames compares with protectedBranch;
           default --ref, so a manual run with --ref main is judged as a push to main)

What a commit adds: its added lines (against its parent; a merge, only the lines that are in none of its parents),
the paths of the files it adds (renames included: --no-renames) and its message. So a value added in one commit and
removed in the next is still found: the history is published too.

Checks:
  - key/token formats: the KEY_FORMATS regex of the pre-commit hook (.githooks/pre-commit, else
    templates/githooks/pre-commit), read at run time so it lives in one place; not found -> exit 2.
  - e-mail addresses, unless privateCheck.emails is false. Allowed: example.com/.org/.net (and subdomains), any
    *.example domain, *@users.noreply.github.com, local part noreply/no-reply, git@<host> only in the remote forms
    git@<host>:<path> and <scheme>://git@<host>/<path> (ssh://, https://...: a remote, not a person's address), privateCheck.allowEmails of
    .claude/gw.json (public) and allowEmails of .claude/gw.local.json (private).
  - privateNames of the local list (never committed), plus the names of its `anonymize` (config.py adds them):
    case-insensitive, with `-`, `_` and space taken as the same. The list is the file .claude/gw.local.json or, when
    it is absent (cloud containers), the same JSON object in the environment variable privateCheck.localEnv (default
    GW_LOCAL_JSON); the file wins. No list: with privateCheck.requireNames "protected" (default) a push to the
    protectedBranch (--ref) exits 2 naming both fixes, "always" exits 2 on any run, "never" and any other push only
    print a notice (--no-names skips the names whatever it says); a malformed list: exit 2.
  - privateCheck.patterns ({"name", "regex"} each; default: Claude session links, personal home paths /home/<name>
    and /Users/<name>, private IPv4 10/8, 172.16/12, 192.168/16); a match that a regex of privateCheck.allowPatterns
    finds is let through (default: generic placeholders such as /home/user, /Users/you); the allowPatterns of the
    local list are added to them, so a private value is exempted without publishing it. Printed masked. When
    agentSignatures is not false, the `session link` pattern skips commit messages (Claude Code adds a
    Claude-Session trailer there); file content and paths are still checked.
A file line with gw-allow-private is skipped (a checked false positive); the mark does nothing in paths, commit
messages or --text (--all counts the marked lines and prints the count). One with gw-allow-secret skips the key check
only, as in the pre-commit hook. privateCheck: false in .claude/gw.json turns everything off.
Exit 0 clean, 1 something found (at most 10 hits, `path:line: <kind> <match>`), 2 cannot check (fails closed).
The config is read by config.py, the only reader of .claude/gw.json and .claude/gw.local.json. Python 3.8+.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True
try:
    import config  # noqa: E402
except Exception:  # noqa: BLE001 - a broken or missing config.py must exit 2 (see run()), never Python's own 1 = "found something"
    import traceback
    IMPORT_ERROR = traceback.format_exc()
    config = None
else:
    IMPORT_ERROR = ""

PROG = "private-check"
ALLOW_MARK = "gw-allow-private"
SECRET_MARK = "gw-allow-secret"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(?![A-Za-z0-9-])")


class CheckError(Exception):
    pass


def git(root, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    r = subprocess.run(["git", "-C", str(root), "-c", "core.quotePath=false", *args], capture_output=True, env=env)
    if r.returncode != 0:
        raise CheckError(f"git {' '.join(args)} failed: {r.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return r.stdout.decode("utf-8", "replace")


def key_formats(root):
    """The KEY_FORMATS regex of the pre-commit hook, compiled. Raises CheckError when no hook holds it."""
    for rel in (".githooks/pre-commit", "templates/githooks/pre-commit"):
        hook = Path(root) / rel
        if not hook.is_file():
            continue
        for line in hook.read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.match(r"KEY_FORMATS='(.+)'\s*$", line)
            if m:
                try:
                    return re.compile(m.group(1))
                except re.error as exc:
                    raise CheckError(f"the KEY_FORMATS regex of {hook} does not compile ({exc}); reinstall the "
                                     f"hooks: /gw-update")
        raise CheckError(f"{hook} has no KEY_FORMATS line; reinstall the hooks: /gw-update")
    raise CheckError(f"no pre-commit hook with KEY_FORMATS in {root} (.githooks/pre-commit); reinstall the hooks: "
                     f"/gw-update")


def email_allowed(address, allowed, ssh=False, domains=()):
    """`ssh`: the address is followed by `:` or comes right after a `://` (ssh://, https://...) in the text, so git@<host> is an SSH remote (git@github.com:owner/repo),
    not a person's address; a plain git@<domain> is checked like any other."""
    address = address.lower()
    local, _, domain = address.rpartition("@")
    if address in allowed or local in ("noreply", "no-reply") or domain == "users.noreply.github.com":
        return True
    if local == "git" and ssh:
        return True
    if domain == "example" or domain.endswith(".example"):
        return True
    return any(domain == d.lower() or domain.endswith("." + d.lower()) for d in domains)  # privateCheck.allowDomains


def name_regex(names):
    """One case-insensitive regex for all private names; `-`, `_` and whitespace inside a name match each other."""
    parts = []
    for name in names:
        words = [re.escape(w) for w in re.split(r"[-_\s]+", name.strip()) if w]
        if words:
            parts.append(r"[-_\s]".join(words))
    return re.compile("|".join(sorted(parts, key=len, reverse=True)), re.IGNORECASE) if parts else None


def mask(value):
    """At most 8 characters and never more than half of the value, then `…`: never a full id, path or address."""
    return value[:min(8, len(value) // 2)] + "…"


class Scanner:
    def __init__(self, keys, emails, allowed, names, max_hits, patterns=(), allow_patterns=(), message_skip=(),
                 allow_domains=()):
        self.message_skip = set(message_skip)  # names of patterns not applied to commit-message lines
        self.patterns = [(p["name"], re.compile(p["regex"])) for p in patterns]
        self.allow_patterns = [re.compile(a) for a in allow_patterns]
        self.marks = 0  # file lines skipped by ALLOW_MARK
        self.allow_domains = tuple(allow_domains)  # privateCheck.allowDomains (E30)
        self.max_hits = max_hits  # privateCheck.maxHits: findings printed before "... and N more"
        self.keys, self.emails, self.allowed, self.names = keys, emails, {a.lower() for a in allowed}, names
        self.hits = []
        self.total = 0
        self.current = None  # the commit being scanned
        self.bad = []  # shas of the commits with a finding, in scan order

    def line(self, where, text, content=True, message=False):
        """`content`: a line of a file, the only place where ALLOW_MARK counts (not a path nor a message).
        `message`: a commit-message line, where the patterns of message_skip do not apply."""
        if content and ALLOW_MARK in text:
            self.marks += 1
            return
        found = []
        if SECRET_MARK not in text:
            for m in self.keys.finditer(text):
                value = re.sub(r"^(\\[nrt]|%[0-9A-Fa-f]{2}|[^A-Za-z0-9-])", "", m.group(0))
                found.append(("key", value[:8] + "…"))
        if self.emails:
            found += [("e-mail", m.group(0)) for m in EMAIL.finditer(text)
                      if not email_allowed(m.group(0), self.allowed, text[m.end():m.end() + 1] == ":"
                                         or text[:m.start()].endswith("://"), self.allow_domains)]
        for name, regex in self.patterns:
            if message and name in self.message_skip:
                continue
            for m in regex.finditer(text):
                if m.group(0) and not any(a.search(m.group(0)) for a in self.allow_patterns):
                    found.append((name, mask(m.group(0))))
        if self.names is not None:
            found += [("private name", m.group(0)) for m in self.names.finditer(text)]
        if found and self.current and self.current not in self.bad:
            self.bad.append(self.current)
        for kind, value in found:
            self.total += 1
            if len(self.hits) < self.max_hits:
                self.hits.append(f"{where}: {kind} {value}")


def parse_hunks(diff, scan, suffix):
    """Feed every added line of a `git diff-tree -p` (plain or --cc) to scan(where, text)."""
    path, lineno, width = None, 0, 1
    for raw in diff.splitlines():
        if raw.startswith(("diff --git ", "diff --cc ", "diff --combined ")):
            path, width = None, 1
            continue
        if raw.startswith("+++ "):
            target = raw[4:]
            if target.startswith('"') and target.endswith('"'):
                target = target[1:-1]
            path = None if target == "/dev/null" else target[2:] if target.startswith("b/") else target
            continue
        m = re.match(r"(@+) .*?\+(\d+)(?:,\d+)? @+", raw)
        if m:
            width, lineno = len(m.group(1)) - 1, int(m.group(2))
            continue
        if path is None or len(raw) < width:
            continue
        prefix, text = raw[:width], raw[width:]
        if "-" in prefix or not set(prefix) <= {" ", "+"}:
            continue  # removed from the result (or "\ No newline at end of file")
        if prefix == "+" * width:
            scan(f"{path}:{lineno}{suffix}", text)
        lineno += 1


def scan_commit(root, sha, scanner):
    short = sha[:7]
    suffix = f" (commit {short})"
    scanner.current = sha
    parents = git(root, "rev-list", "--parents", "-n", "1", sha).split()[1:]
    if len(parents) > 1:
        status = git(root, "diff-tree", "-r", "-c", "--no-renames", "--no-commit-id", "--name-status", "-z", sha)
        fields = status.split("\0")
        added = [fields[i + 1] for i in range(0, len(fields) - 1, 2) if set(fields[i]) == {"A"}]
        diff = git(root, "diff-tree", "-p", "--cc", "--no-renames", "--no-commit-id", sha)
    else:
        added = [p for p in git(root, "diff-tree", "-r", "--root", "--no-renames", "--no-commit-id",
                                "--diff-filter=A", "--name-only", "-z", sha).split("\0") if p]
        diff = git(root, "diff-tree", "-p", "-U0", "--root", "--no-renames", "--no-commit-id", sha)
    for path in added:
        scanner.line(f"{path}{suffix} (path)", path, content=False)
    parse_hunks(diff, scanner.line, suffix)
    for text in git(root, "log", "-1", "--format=%B", sha).splitlines():
        scanner.line(f"commit {short} (message)", text, content=False, message=True)


def scan_tree(root, scanner):
    listing = git(root, "ls-files", "-z", "-s")
    for entry in listing.split("\0"):
        if not entry:
            continue
        meta, _, path = entry.partition("\t")
        scanner.line(f"{path} (path)", path, content=False)
        if meta.split()[0] not in ("100644", "100755"):
            continue  # symlink or submodule
        try:
            data = (Path(root) / path).read_bytes()
        except OSError:
            continue  # deleted in the working tree: nothing there to publish
        if b"\0" in data[:8000]:
            continue  # binary
        for n, text in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
            scanner.line(f"{path}:{n}", text)


def is_branch(ref):
    """False for HEAD and for a full ref (the pre-push passes a pushed branch without its `refs/heads/`, so what still
    starts with `refs/`, e.g. `refs/tags/v1`, is a tag or another ref); true for a branch name."""
    return ref != "HEAD" and not ref.startswith("refs/")


def amend_advice(root, args, shas, bad):
    """The lines that say the offending commits are NOT pushed yet and how to fix only them (D47). Only for the
    pre-push (--commits with --remote); a manual --range cannot tell what is published. `git commit --amend` when only
    the checked-out last commit is at fault; else `git rebase -i <parent of the first offending commit>` (a commit the
    remote has, or the first one of the push), with --rebase-merges when the push has merges, so a merge of main
    after the fault is kept and main's commits are not copied."""
    if args.range or args.remote is None:
        return []
    tip = shas[-1]
    head = git(root, "rev-parse", "HEAD").strip()
    where = f" ({args.ref})" if args.ref else ""
    listed = ", ".join(s[:7] for s in bad)
    out = [f"{PROG}: the commit(s) with the finding ({listed}) are NOT pushed yet, so they can be fixed safely; "
           f"never rewrite what is already on the remote"]
    if bad == [tip] and tip == head:
        out.append(f"{PROG}: it is only the last commit; fix the files, stage them (git add <the fixed files>) and run: git commit --amend")
        return out
    merges = any(len(git(root, "rev-list", "--parents", "-n", "1", sha).split()) > 2 for sha in shas)
    opts = " --rebase-merges" if merges else ""
    # A tag or HEAD is not a branch: `git rebase -i <base> <tag>` would detach HEAD and leave the tag where it was.
    branch = f" {args.ref}" if args.ref and tip != head and is_branch(args.ref) else ""

    def parent(sha):
        parents = git(root, "rev-list", "--parents", "-n", "1", sha).split()[1:]
        return git(root, "rev-parse", parents[0]).strip() if parents else None

    first_parent = parent(shas[0])
    remote_has = bool(args.base) or (first_parent is not None and git(root, "branch", "-r", "--contains", first_parent).strip())
    if remote_has:
        base = parent(bad[0])
        cmd = f"git rebase -i{opts} {base[:12]}{branch}" if base else f"git rebase -i{opts} --root{branch}"
        out.append(f"{PROG}: rewrite only the unpushed commits, from the one before the first with the finding: "
                   f"{cmd}  (mark {listed} as `edit`, fix each, amend it, git rebase --continue)")
    else:
        cmd = f"git rebase -i{opts} {first_parent[:12]}{branch}" if first_parent else f"git rebase -i{opts} --root{branch}"
        out.append(f"{PROG}: no remote base found for{where or ' this push'} (nothing of it is on the remote); fix "
                   f"the commits of the push with: {cmd}  (mark {listed} as `edit`)")
    return out


def commits_of(root, args):
    if args.range:
        if ".." not in args.range or "..." in args.range:
            raise CheckError(f"--range needs A..B, got {args.range!r}; e.g. --range origin/main..HEAD")
        base = args.range.split("..", 1)[0]
        try:
            git(root, "rev-parse", "-q", "--verify", f"{base}^{{commit}}")
        except CheckError:
            raise CheckError(f"the base of {args.range} is not in this clone; fetch it: git fetch --deepen=200 origin")
        return [s for s in git(root, "rev-list", "--reverse", args.range).split() if s]
    source = sys.stdin if args.commits == "-" else open(args.commits, encoding="utf-8")
    with source:
        shas = [s.strip() for s in source if s.strip()]
    for sha in shas:
        try:
            git(root, "cat-file", "-e", f"{sha}^{{commit}}")
        except CheckError:
            raise CheckError(f"commit {sha[:12]} is not in this clone; fetch it and retry: git fetch origin")
    return shas


def names_demanded(cfg, settings, ref):
    """Whether privateCheck.requireNames asks for the local list on a run for `ref` (the destination branch)."""
    mode = settings["requireNames"]
    return mode == "always" or (mode == "protected" and bool(ref) and ref == cfg["protectedBranch"])


def destination(args):
    """The branch the push goes to: --dest, else --ref (a `git push origin x:main` pushes the local x to main)."""
    return args.dest if args.dest is not None else args.ref


def no_list_message(settings):
    return (f"no local list of private names ({config.LOCAL_REL.as_posix()} absent and "
            f"${settings['localEnv']} unset or empty), and privateCheck.requireNames is \"{settings['requireNames']}\"; "
            f"create the file or set the environment variable (cloud: in the environment settings) to "
            f'{{"privateNames": ["..."]}}, then push again')


def init_local(root, settings):
    """--init-local (E114): create the local list from names that look private and are not already public (a name a
    tracked file shows is public: git grep). 0 written, 1 refused (the file exists, or is not git-ignored)."""
    path = root / config.LOCAL_REL
    rel = config.LOCAL_REL.as_posix()
    if path.exists():
        print(f"{PROG}: {rel} already exists; edit it by hand (it is never overwritten)", file=sys.stderr)
        return 1
    try:
        git(root, "check-ignore", "-q", rel)
    except CheckError:
        print(f"{PROG}: {rel} is not git-ignored, so it could be committed; add it to .gitignore first "
              f"(python3 {HERE / 'apply.py'} {root} does it), then run this again", file=sys.stderr)
        return 1

    def conf(key):
        try:
            return git(root, "config", key).strip()
        except CheckError:
            return ""
    found = []
    url = conf("remote.origin.url")
    m = re.search(r"[:/]([^/:]+)/([^/]+?)(?:\.git)?/?$", url)
    email = conf("user.email")
    for cand in (conf("user.name"), email.split("@")[0] if "@" in email else "", m.group(1) if m else "",
                 m.group(2) if m else ""):
        if len(cand) >= 3 and cand.lower() not in [c.lower() for c in found]:
            found.append(cand)
    names, public = [], []
    for cand in found:
        try:
            shown = bool(git(root, "grep", "-l", "-i", "-F", "-e", cand, "HEAD", "--").strip())
        except CheckError:  # exit 1 of git grep: not found
            shown = False
        (public if shown else names).append(cand)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"privateNames": names}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{PROG}: wrote {rel} with {len(names)} name(s): {', '.join(names) or '(none)'}")
    if public:
        print(f"{PROG}: left out (already public in a tracked file): {', '.join(public)}")
    print(f"{PROG}: add the project names, clients and people you want kept private, then check: "
          f"python3 {HERE / 'config.py'} --root {root} local; in a cloud container, put the same JSON "
          f"object (not a path) in ${settings['localEnv']}")
    return 0


def names_required(root, cfg, settings, args):
    """--names-required: 1 when the push to --ref needs the list and there is none, 0 otherwise (a malformed list
    still raises: exit 2). Asked apart from the scans so a push that brings no new commit is not let through."""
    if args.no_names or not names_demanded(cfg, settings, destination(args)):
        return 0
    if config.load_local(root, settings["localEnv"]) is not None:
        return 0
    print(f"{PROG}: {no_list_message(settings)}", file=sys.stderr)
    return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--range", metavar="A..B", help="scan what the commits of A..B add")
    what.add_argument("--commits", metavar="FILE", help="scan the commits listed in FILE (- for stdin)")
    what.add_argument("--all", action="store_true", help="scan every tracked file of the working tree")
    what.add_argument("--text", metavar="FILE", help="scan the text of FILE (- for stdin), line by line, with the same rules")
    what.add_argument("--names-required", action="store_true",
                      help="scan nothing: exit 1 if privateCheck.requireNames asks for the local list for --dest "
                           "(else --ref) and there is none, else 0")
    what.add_argument("--init-local", action="store_true",
                      help="create .claude/gw.local.json from names that look private and are not already public")
    parser.add_argument("--label", default="text", help="what --text is called in the findings (default: text)")
    parser.add_argument("--no-names", action="store_true", help="skip the private names of .claude/gw.local.json")
    parser.add_argument("--root", help="project path (default: as config.py finds it)")
    parser.add_argument("--rev", help="read .claude/gw.json as this commit has it (the pushed one)")
    parser.add_argument("--base", help="sha of the remote tip already pushed (names the fix command on failure)")
    parser.add_argument("--remote", help="remote name; its protected branch is the fallback base of the fix command")
    parser.add_argument("--ref", help="branch being pushed (named in the fix command)")
    parser.add_argument("--dest", help="branch the push goes to, compared with protectedBranch for "
                                       "privateCheck.requireNames (default: --ref)")
    args = parser.parse_args(argv)
    try:
        cfg = config.load(args.root, args.rev)
        root = cfg["_root"]
        settings = config.private_check(cfg)
        if settings is None:
            print(f"{PROG}: off (privateCheck is false in .claude/gw.json)", file=sys.stderr)
            return 0
        names = None
        if args.init_local:
            return init_local(root, settings)
        if args.names_required:
            return names_required(root, cfg, settings, args)
        if not args.no_names:
            local = config.load_local(root, settings["localEnv"])
            if local is None:
                if names_demanded(cfg, settings, destination(args)):
                    raise CheckError(no_list_message(settings))
                print(f"{PROG}: no {config.LOCAL_REL.as_posix()}, so private names are not checked "
                      f"(nor is ${settings['localEnv']} set); list them there or in it: "
                      f'{{"privateNames": ["..."]}}', file=sys.stderr)
            else:
                names = name_regex(local["privateNames"])
        local = config.load_local(root, settings["localEnv"]) or {}
        skip = () if cfg.get("agentSignatures", True) is False else ("session link",)
        shas = []
        scanner = Scanner(key_formats(root), settings["emails"], settings["allowEmails"] + local.get("allowEmails", []),
                          names, settings["maxHits"], settings["patterns"],
                          settings["allowPatterns"] + local.get("allowPatterns", []), skip,
                          settings["allowDomains"])
        if args.all:
            scan_tree(root, scanner)
        elif args.text:
            data = sys.stdin.buffer.read() if args.text == "-" else Path(args.text).read_bytes()
            for n, text in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
                scanner.line(f"{args.label}:{n}", text, content=False)
        else:
            shas = commits_of(root, args)
            for sha in shas:
                scan_commit(root, sha, scanner)
    except (config.ConfigError, CheckError, OSError) as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 2
    if args.all and scanner.marks:
        print(f"{PROG}: {scanner.marks} line(s) skipped by {ALLOW_MARK}", file=sys.stderr)
    if not scanner.total:
        return 0
    print(f"{PROG}: found something that must not be public:", file=sys.stderr)
    for hit in scanner.hits:
        print(f"  {hit}", file=sys.stderr)
    if scanner.total > len(scanner.hits):
        print(f"  … and {scanner.total - len(scanner.hits)} more", file=sys.stderr)
    allow = (f"a public address goes in privateCheck.allowEmails of .claude/gw.json, a private one in allowEmails of "
             f"{config.LOCAL_REL.as_posix()}, a public example of privateCheck.patterns in privateCheck.allowPatterns, a private one in allowPatterns of "
             f"{config.LOCAL_REL.as_posix()} (also for messages, paths and tags); a checked "
             f"false positive in a file can carry {ALLOW_MARK} on its line")
    if args.text:
        print(f"{PROG}: remove it from the {args.label} ({allow}), then push again", file=sys.stderr)
    elif args.all:
        print(f"{PROG}: remove it from the files ({allow}), then commit: git commit -a", file=sys.stderr)
    else:
        print(f"{PROG}: remove it from the commits that add it, not in a new one ({allow})", file=sys.stderr)
        try:
            lines = amend_advice(root, args, shas, scanner.bad) if shas and scanner.bad else []
        except CheckError:
            lines = []
        if not lines:
            lines = [f"{PROG}: rewrite only the unpushed commits: git rebase -i <the remote branch>"]
        for line in lines:
            print(line, file=sys.stderr)
    return 1


def run(argv=None):
    """main(), but a crash exits 2 with its trace: Python's own exit 1 for an exception means "found something"."""
    if config is None:
        print(IMPORT_ERROR, file=sys.stderr)
        print(f"{PROG}: cannot load config.py (above), not a finding; reinstall the scripts: python3 scripts/apply.py .", file=sys.stderr)
        return 2
    try:
        return main(argv)
    except Exception:  # noqa: BLE001 - any bug must not read as a finding
        import traceback
        traceback.print_exc()
        print(f"{PROG}: internal error (above), not a finding; reproduce with: python3 scripts/private-check.py --all", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(run())
