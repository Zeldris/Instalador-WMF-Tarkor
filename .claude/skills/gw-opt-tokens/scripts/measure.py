#!/usr/bin/env python3
"""Where the tokens of a Claude Code session went (skill `gw-opt-tokens`). Python 3 standard library only.

Reads the session log (`~/.claude/projects/<folder>/<session>.jsonl`) and reports:
  - the real API usage (input, cache written, cache read, output) of the calls in the period;
  - per tool: calls, the tokens its results put into the context and the tokens **dragged along** (every result is
    sent again on every later call until the next compaction: a 5k-token result with 200 calls after it weighs 1M);
  - the heaviest results, images, errors, and repeats (same file read or same command run again);
  - per file: how many times each was read (Read, or Bash with cat/sed/head/grep... on its path) and what those
    reads dragged along: a big file that is re-read wants a pointer in a map or a tool;
  - per model, the main session and its subagents (`<session>/subagents/*.jsonl`): is mechanical work going to the
    expensive model, or design to a cheap one;
  - per subagent (description, type, model, calls, average context, input, output) and the session + subagents total.
    Output is the largest value among the lines of a response, not the first.

Session lookup: the project root comes from `git rev-parse --show-toplevel`. The log is searched in the folder of
the root and in the folders of its parent directories (a session opened in a folder that contains the repo stores
its log there), never in sibling repos; the newest log wins (with a period, the one with most calls in it). If it is not the root's own folder, a warning goes to
stderr: that session may belong to another project, and it did not load the repo's `.claude/settings.json`; in a
cloud session (`CLAUDE_CODE_REMOTE=true`) the start folder `-home-user` is the normal one and gives no warning. Last
resort: the log folder of the home directory's cloud start (`-home-user`). Pass `--session` to skip the search.

Short current session (B29): without `--session`, if the session found has fewer than `measure.minCalls` calls in the
period (default 5, config `measure.minCalls`, 0 = off; e.g. right after a `/clear`), the newest previous session of the
same git branch (log lines carry `gitBranch`) with calls in the period is measured instead, and the output says so.
With an explicit period, logs of another branch are never picked; when the current log has no `gitBranch` yet, the
repo's checked-out branch stands in for it (a detached HEAD: no branch filter).

Tokens of a result are estimated from its size (characters / contextGuard.charsPerToken, 3.5 by default; an image counts ~1,600). API usage is exact.
"""
import argparse
import collections
import datetime as dt
import glob
import json
import os
import re
import subprocess
import sys

IMAGE_TOKENS = 1600  # the defaults of measure.imageTokens, measure.mixedRatio and measure.minOutput; main() takes the project's
CHARS_PER_TOKEN = 3.5  # the default of contextGuard.charsPerToken; main() takes the project's value
MIXED_RATIO = 1.5  # peaks of closed stretches whose max/min exceeds this: the session mixes compaction windows
MIN_OUTPUT = 100  # output tokens per call below which a subagent log's output is not trustworthy


def git(*args, cwd=None):
    """stdout of a git command, or None if git is missing or the command fails."""
    try:
        r = subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True)
    except OSError:
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def project_root():
    """Repo root via git (never $CLAUDE_PROJECT_DIR or the cwd, which move when a tool does `cd`)."""
    return git('rev-parse', '--show-toplevel') or os.getcwd()


def since_moment(value):
    """`--since` takes a commit (its commit date) or an ISO-8601 date (no zone = UTC). Always returns UTC."""
    sha = git('rev-parse', '--verify', '--quiet', f'{value}^{{commit}}')
    if sha:
        stamp = dt.datetime.fromisoformat(git('show', '-s', '--format=%cI', sha))
    else:
        try:
            stamp = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            sys.exit(f'--since: "{value}" is neither a commit nor an ISO-8601 date')
    return (stamp if stamp.tzinfo else stamp.replace(tzinfo=dt.timezone.utc)).astimezone(dt.timezone.utc)


def folder_of(path):
    """Name Claude Code gives to the log folder of a working directory."""
    return re.sub(r'[^A-Za-z0-9]', '-', path)


def session_logs(root):
    """Every `.jsonl` session log of the root's log folder, of its parents' and of the cloud start folder."""
    folders, current = [], root
    while True:
        folders.append(folder_of(current))
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    folders.append('-home-user')  # cloud sessions start in /home/user whatever repo they work on
    return [p for f in dict.fromkeys(folders) for p in glob.glob(os.path.expanduser(f'~/.claude/projects/{f}/*.jsonl'))]


def default_min_calls(root):
    """The schema default of `measure.minCalls` (one datum, one place): from the workflow's schema next to this
    script (the repo's `schema/` or an installed `.claude/gw/schema/`, also from the `.agents/skills/` copy) or the project's own; 0 (off) if none is found."""
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(here, '..', '..', '..', 'schema', 'gw.schema.json'),
                 os.path.join(here, '..', '..', '..', 'gw', 'schema', 'gw.schema.json'),
                 os.path.join(here, '..', '..', '..', '..', '.claude', 'gw', 'schema', 'gw.schema.json'),  # the .agents/skills copy
                 os.path.join(root, '.claude', 'gw', 'schema', 'gw.schema.json')):
        try:
            with open(path, encoding='utf-8') as f:
                return int(json.load(f)['properties']['measure']['properties']['minCalls']['default'])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return 0


def min_calls(root):
    """`measure.minCalls` from the project's config reader (installed copy first, then this repo's own); the schema
    default when there is no config, no reader, the config is malformed or the answer is not a non-negative integer."""
    default = default_min_calls(root)
    if not os.path.isfile(os.path.join(root, '.claude', 'gw.json')):
        return default
    for rel in ('.claude/gw/scripts/config.py', 'scripts/config.py'):
        reader = os.path.join(root, rel)
        if os.path.isfile(reader):
            try:
                r = subprocess.run([sys.executable, reader, '--root', root, 'get', 'measure.minCalls'],
                                   capture_output=True, text=True)
            except OSError:
                return default
            value = r.stdout.strip()
            return int(value) if r.returncode == 0 and value.isdigit() else default
    return default


def measure_value(root, name, default, integer):
    """`measure.<name>` from the project's config reader (installed copy first, then this repo's own); `default` when
    there is no config, no reader, the config is malformed or the answer is not a number of at least 1."""
    if not os.path.isfile(os.path.join(root, '.claude', 'gw.json')):
        return default
    for rel in ('.claude/gw/scripts/config.py', 'scripts/config.py'):
        reader = os.path.join(root, rel)
        if os.path.isfile(reader):
            try:
                r = subprocess.run([sys.executable, reader, '--root', root, 'get', 'measure.' + name],
                                   capture_output=True, text=True)
                value = (int(r.stdout.strip()) if integer else float(r.stdout.strip())) if r.returncode == 0 else 0
            except (OSError, ValueError):
                return default
            return value if 1 <= value < float('inf') else default
    return default


def chars_per_token(root):
    """`contextGuard.charsPerToken` from the project's config reader (installed copy first, then this repo's own); the
    built-in 3.5 when there is no config, no reader, the config is malformed or the answer is not a positive number."""
    if not os.path.isfile(os.path.join(root, '.claude', 'gw.json')):
        return CHARS_PER_TOKEN
    for rel in ('.claude/gw/scripts/config.py', 'scripts/config.py'):
        reader = os.path.join(root, rel)
        if os.path.isfile(reader):
            try:
                r = subprocess.run([sys.executable, reader, '--root', root, 'get', 'contextGuard.charsPerToken'],
                                   capture_output=True, text=True)
                value = float(r.stdout.strip()) if r.returncode == 0 else 0
            except (OSError, ValueError):
                return CHARS_PER_TOKEN
            return value if 0 < value < float('inf') else CHARS_PER_TOKEN
    return CHARS_PER_TOKEN


def fixed_startup(root, path):
    """E76: tokens of the fixed startup (system prompt, tools, MCP) of the last measured startup of `path`, from the
    workflow's own estimate (context_guard.py, installed copy first, then this repo's: one datum, one place). It is the
    startup minus the project's part (log, AGENTS.md/CLAUDE.md, skills, conversation carried over); the SessionStart
    hook output stays in it, since the session log does not keep it. Returns
    (tokens or None, reason when None); fails open: a copy that fails (an old install without `Measure`) gives way
    to the next one, and with none left the result is None."""
    failed = None
    for rel in ('.claude/gw/scripts', 'scripts'):
        guard = os.path.join(root, rel, 'context_guard.py')
        if not os.path.isfile(guard):
            continue
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location('gw_context_guard', guard)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            try:
                cfg = mod.config.load(root)
            except Exception:  # no or bad config: the estimate takes the defaults
                cfg = None
            parts = mod.Measure(root, cfg, path).culprits()
        except BaseException as exc:  # fails open (SystemExit too, from an import): try the next copy
            if isinstance(exc, KeyboardInterrupt):
                raise
            failed = f'{rel}/context_guard.py failed: {exc!r}'
            continue
        if not parts:
            return None, 'no measured startup in the session log'
        return next((t for label, t, _ in parts if label == mod.SYSTEM), None), 'no system part in the estimate'
    return None, failed or 'no context_guard.py of the workflow in .claude/gw/scripts/ or scripts/'


def branch_of(path):
    """The LAST `gitBranch` a log has (a session may switch branch: its branch is the one it ends on), or None."""
    branch = None
    try:
        with open(path, encoding='utf-8') as log:
            for line in log:
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(d, dict) and d.get('gitBranch'):
                    branch = d['gitBranch']
    except OSError:
        pass
    return branch


def newest_session(root):
    """The current session: the newest log (mtime, then name) of the project, whatever the period; None if none."""
    logs = session_logs(os.path.abspath(root))
    return max(logs, key=lambda p: (os.path.getmtime(p), p)) if logs else None


def previous_session(path, root, since, cut=False):
    """The newest other log of the project whose branch is the one of `path` and that has calls in the period
    (ties in mtime: the greater file name); (that log or None, the branch or None)."""
    branch = branch_of(path)
    if not branch:
        return None, None
    others = sorted((p for p in session_logs(os.path.abspath(root)) if os.path.abspath(p) != os.path.abspath(path)),
                    key=lambda p: (os.path.getmtime(p), p), reverse=True)
    for p in others:
        if branch_of(p) == branch and responses_of(p, cut_since(p, since, cut)):
            return p, branch
    return None, branch


def default_session(root, since=None, cut=False):
    """The session in progress: the newest `.jsonl` of the root's log folder, of a parent folder's or of the cloud
    start folder (D144; on a tie in mtime the repo's own folder wins, D139); exits if there is none.
    With the default period (`cut`) that session whatever its calls; with an explicit period the one with most responses from that moment on (the newest file may be a later session that
    does not cover the period); the newest if none has any."""
    root = os.path.abspath(root)
    candidates = session_logs(root)
    if not candidates:
        sys.exit(f'No sessions in ~/.claude/projects/{folder_of(root)}/ or its parent folders (use --session)')
    own_folder = folder_of(root)
    path = max(candidates, key=lambda p: (os.path.getmtime(p), os.path.basename(os.path.dirname(p)) == own_folder))
    if since and not cut:  # explicit period: the log covering it, D139's folder preference, never another branch's (D151)
        # the log's own branch; a session without `gitBranch` (just started) falls back to the repo's current branch
        branch = branch_of(path) or git('symbolic-ref', '--short', '-q', 'HEAD', cwd=root)
        if branch:  # a log of another branch is out; one without `gitBranch` is not discarded
            candidates = [p for p in candidates if p == path or branch_of(p) in (None, branch)]
        covered = {p: len(responses_of(p, cut_since(p, since, cut))) for p in candidates}
        # D139: the repo's own log folder first; a parent folder's (a session opened above the repo) only when
        # none of the repo's logs has calls in the period.
        own = [p for p in candidates if os.path.basename(os.path.dirname(p)) == own_folder and covered[p] > 0]
        if own:
            candidates = own
        if max(covered[p] for p in candidates) > 0:
            path = max(candidates, key=lambda p: (covered[p], os.path.getmtime(p)))
    folder = os.path.basename(os.path.dirname(path))
    cloud_start = os.environ.get('CLAUDE_CODE_REMOTE') == 'true' and folder == '-home-user'  # where the cloud starts
    if folder != folder_of(root) and not cloud_start:
        print(f'(warning: log from a session opened outside the repo, in folder {folder}; '
              f'if it is not this session, pass --session)', file=sys.stderr)
    return path


# D138: a /clear is a user line made of command tags (`<command-name>`/`<command-message>`, in either order): the
# line starts with a command tag and has the `/clear` name tag anywhere; a mention inside prose is not one.
CLEAR_TAG = re.compile(r'<command-name>\s*/clear\s*</command-name>')


def cut_since(path, since, cut):
    """D138: the start of the stretch reported for a log: just after its last /clear or compaction when `cut`
    (neither --since nor --hours), else `since`. The minCalls fallback and the session choice use it too."""
    brk = last_break(path) if cut else None
    return brk[0] + dt.timedelta(microseconds=1) if brk else since  # the marker itself is not a call


def last_break(path):
    """D138: moment of the last `/clear` (a user line with `<command-name>/clear</command-name>`) or compaction
    (`compact_boundary`) of a log; (UTC datetime, 'clear' | 'compaction') or None."""
    found = None
    try:
        with open(path, encoding='utf-8') as log:
            for line in log:
                if '/clear</command-name>' not in line and 'command-message>clear<' not in line and 'compact_boundary' not in line:
                    continue  # cheap filter before parsing
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(d, dict) or d.get('isSidechain') or not d.get('timestamp'):
                    continue
                content = (d.get('message') or {}).get('content')
                if isinstance(content, list):
                    content = ' '.join(b.get('text') or '' for b in content if isinstance(b, dict))
                if d.get('type') == 'system' and d.get('subtype') == 'compact_boundary':
                    kind = 'compaction'
                elif d.get('type') == 'user' and isinstance(content, str) and \
                        content.lstrip().startswith('<command-') and CLEAR_TAG.search(content):
                    kind = 'clear'
                else:
                    continue
                try:
                    found = (parse_time(d['timestamp']), kind)
                except ValueError:
                    continue
    except OSError:
        pass
    return found


def tokens_of(content):
    """Estimated tokens and image count of a `tool_result`."""
    if isinstance(content, str):
        return len(content) / CHARS_PER_TOKEN, 0
    total, images = 0.0, 0
    for block in content or []:
        if block.get('type') == 'image':
            images += 1
            total += IMAGE_TOKENS
        else:
            total += len(block.get('text', '') or '') / CHARS_PER_TOKEN
    return total, images


def input_summary(entry, name=None):
    if name == 'Artifact':  # `quickstart`, `publish`, `read`...: the action says which call weighs
        action = entry.get('action') or 'publish'  # no action = publish
        return f'action={action} ' + input_summary({k: v for k, v in entry.items() if k != 'action'})
    for key in ('command', 'file_path', 'pattern', 'url', 'query', 'skill', 'description'):
        if key in entry:
            return f'{key}={str(entry[key])[:110]}'
    return json.dumps(entry, ensure_ascii=False)[:110]


FILE_RE = re.compile(r'(?<![\w/.-])((?:[\w.-]+/)*[\w.-]+\.(?:[a-z]{1,5}))(?![\w/])')
# `git config user.email <address>` names keys and values, not files (retro of the 0.7.0, T3).
GIT_CONFIG = re.compile(r'\bgit\s+config\s[^;&|\n"\']*')
READS = re.compile(r'(?:^|[|;&(]\s*|\s)(?:cat|sed|head|tail|grep|rg|awk|wc|less|nl|cut)\s')
CD = re.compile(r'^\s*cd\s+(\S+)\s*&&')
# What comes right after an interpreter (or `./`) is executed, not read: `bash scripts/run.sh grep ...`.
EXECUTES = re.compile(r'(?:^|[|;&(]\s*|\s)(?:(?:bash|sh|python3?|node)\s+(?:-\S+\s+)*|(?=\./))(\S+)')


def files_read(name, entry, root):
    """Files a call reads, as paths from the repo root. Read: its `file_path`; Bash: the paths of the command if it
    has a read command (relative to `<dir>` after a leading `cd <dir> &&`), except the scripts it executes."""
    if name == 'Read' and entry.get('file_path'):
        paths = [entry['file_path']]
    elif name == 'Bash' and READS.search(entry.get('command') or ''):
        command = entry['command']
        cd = CD.match(command)
        base = cd.group(1) if cd else ''
        executed = {os.path.normpath(e) for e in EXECUTES.findall(command)}
        paths = [p if p.startswith('/') or not base else os.path.join(base, p)
                 for p in FILE_RE.findall(GIT_CONFIG.sub(' ', command)) if os.path.normpath(p) not in executed]
    else:
        return []
    prefix = root.rstrip('/') + '/'
    return sorted({repo_path(os.path.normpath(p[len(prefix):] if p.startswith(prefix) else p), root) for p in paths})


def outside_root(path):
    """Whether a path from `files_read` lies outside the repo root: it stays absolute or climbs with `..`."""
    return path.startswith('/') or path == '..' or path.startswith('../')


def repo_path(path, root, cache={}):
    """A path relative to another working directory (`src/x.ts` from `backend/`) is resolved to the only tracked
    file that ends the same way; if there are several or none, it stays as it is."""
    if root not in cache:
        cache[root] = (git('ls-files', cwd=root) or '').split()
    if path in cache[root] or path.startswith('/'):
        return path
    same = [f for f in cache[root] if f.endswith('/' + path)]
    return same[0] if len(same) == 1 else path


def parse_time(stamp):
    return dt.datetime.fromisoformat(stamp.replace('Z', '+00:00'))


def responses_of(path, since):
    """API responses of a log, one per message id: list of (model, context, output).
    Claude Code writes one line per block with the same `usage`, but `output_tokens` grows from one line to the
    next (the first holds a provisional value): the real output is the maximum over the lines of one id."""
    by_id = {}
    with open(path, encoding='utf-8') as log:
        for line in log:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            m = d.get('message') or {}
            if d.get('type') != 'assistant' or not m.get('usage') or (m.get('model') or '').startswith('<'):
                continue
            stamp = d.get('timestamp')
            if since and stamp and parse_time(stamp) < since:
                continue
            u = m['usage']
            ctx = sum(u.get(k) or 0 for k in ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens'))
            key = m.get('id') or d.get('requestId') or d.get('uuid')
            before = by_id.get(key)
            by_id[key] = (m.get('model') or '?', ctx, max(u.get('output_tokens') or 0, before[2] if before else 0))
    return list(by_id.values())


def is_subagent_log(path):
    """True if every line of the log that carries `isSidechain` has it set: a subagent's own log
    (`<session>/subagents/agent-*.jsonl`). A main session log has lines without it, so it stays False."""
    seen = False
    with open(path, encoding='utf-8') as log:
        for line in log:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(d, dict) or 'isSidechain' not in d:
                continue
            if not d['isSidechain']:
                return False
            seen = True
    return seen


def add_model_usage(path, since, per_model, who):
    """Add a subagent log's calls, input and output to `per_model[(who, model)]`; return its responses."""
    responses = responses_of(path, since)
    for model, ctx, out in responses:
        p = per_model[(who, model)]
        p[0] += 1
        p[1] += ctx
        p[2] += out
    return responses


def main():
    ap = argparse.ArgumentParser(
        description='Where the tokens of a Claude Code session went: API usage, context curve, heavy results, '
                    'repeats, per-file reads, per-model and per-subagent split. Standard library only.')
    ap.add_argument('--session', metavar='PATH.jsonl',
                    help='session log to read (default: the newest, the session in progress, of the repo folder, its parent folders and the cloud start folder)')
    ap.add_argument('--hours', type=float, default=None,
                    help='period in hours, 0 = the whole session (default: from the last /clear or compaction of the '
                         'session log, else 24)')
    ap.add_argument('--since', metavar='ISO|SHA',
                    help='only from that moment (commit: its date; ISO-8601 date, no zone = UTC); replaces --hours')
    ap.add_argument('--top', type=int, default=12, help='rows per list (default 12)')
    a = ap.parse_args()
    root = project_root()
    global CHARS_PER_TOKEN, IMAGE_TOKENS, MIXED_RATIO, MIN_OUTPUT
    CHARS_PER_TOKEN = chars_per_token(root)
    IMAGE_TOKENS = measure_value(root, 'imageTokens', IMAGE_TOKENS, True)
    MIXED_RATIO = measure_value(root, 'mixedRatio', MIXED_RATIO, False)
    MIN_OUTPUT = measure_value(root, 'minOutput', MIN_OUTPUT, True)
    since = None
    if a.since:
        since = since_moment(a.since)
    elif a.hours is None or a.hours > 0:
        since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24 if a.hours is None else a.hours)
    cut = a.since is None and a.hours is None  # D138: stretch since the last /clear or compaction
    path = a.session or default_session(root, since, cut)
    note = None
    threshold = 0 if a.session else min_calls(root)
    current = newest_session(root) if threshold else None  # the session in progress, not the one with most calls
    if current:
        have = len(responses_of(current, cut_since(current, since, cut)))
        if have < threshold:
            before, branch = previous_session(current, root, since, cut)
            if before:
                note = (f'Note: the current session has {have} calls (under measure.minCalls = {threshold}); '
                        f'measuring the previous session of branch {branch}: {os.path.basename(before)}')
                path = before
            else:
                path = current if have and branch else path  # no branch to compare: keep the usual choice
                note = (f'Note: the current session has {have} calls (under measure.minCalls = {threshold}) and '
                        f'there is no previous session of {"branch " + branch if branch else "its branch"}: '
                        f'measuring {os.path.basename(path)}')

    start = last_break(path) if cut else None
    since = cut_since(path, since, cut)

    usage = collections.Counter()
    api_calls = 0
    contexts = []  # context of each call, for the curve between compactions
    tool_uses = {}  # id -> (name, summary, full input)
    tool_files = {}  # id -> files it reads
    results = []  # (call_index, id, tokens, images, is_error)
    cuts = []  # call index at which a compaction happened
    seen = {}  # message id -> index of its call (to keep the largest output)
    outputs = []  # output of each call
    call_models = []  # model of each call (or None)
    per_model = collections.defaultdict(lambda: [0, 0, 0])  # (who, model) -> calls, input, output
    clipped = False  # with --hours/--since: the session started before the period
    own_log = is_subagent_log(path)  # a subagent's log is measured like a main one: its lines are all sidechain
    with open(path, encoding='utf-8') as log:
        for line in log:
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                continue
            stamp = d.get('timestamp')
            if since and stamp and parse_time(stamp) < since:
                clipped = True
                continue
            if d.get('isSidechain') and not own_log:
                continue
            if d.get('type') == 'system' and d.get('subtype') == 'compact_boundary':
                cuts.append(api_calls)
                continue
            m = d.get('message') or {}
            if d.get('type') == 'assistant':
                u = m.get('usage')
                # One line per block (reasoning, text, tool) of the same response, all repeating its `usage`:
                # count once per message id.
                key = m.get('id') or d.get('requestId') or d.get('uuid')
                if u and key in seen:
                    outputs[seen[key]] = max(outputs[seen[key]], u.get('output_tokens') or 0)
                elif u:
                    seen[key] = len(outputs)
                    api_calls += 1
                    for k in ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens'):
                        usage[k] += u.get(k) or 0
                    contexts.append(sum(u.get(k) or 0 for k in
                                        ('input_tokens', 'cache_creation_input_tokens', 'cache_read_input_tokens')))
                    outputs.append(u.get('output_tokens') or 0)
                    call_models.append(m['model'] if not (m.get('model') or '<').startswith('<') else None)
                for b in m.get('content') or []:
                    if isinstance(b, dict) and b.get('type') == 'tool_use':
                        entry = b.get('input') or {}
                        tool_uses[b['id']] = (b.get('name', '?'), input_summary(entry, b.get('name')), json.dumps(entry, sort_keys=True))
                        tool_files[b['id']] = files_read(b.get('name'), entry, root)
            elif d.get('type') == 'user':
                for b in m.get('content') or [] if isinstance(m.get('content'), list) else []:
                    if isinstance(b, dict) and b.get('type') == 'tool_result':
                        t, img = tokens_of(b.get('content'))
                        results.append((api_calls, b.get('tool_use_id'), t, img, bool(b.get('is_error'))))

    if api_calls == 0:
        sys.exit('No calls in that period (try --hours 0)')
    usage['output_tokens'] = sum(outputs)
    for model, ctx, out in zip(call_models, contexts, outputs):
        if model:
            p = per_model[('main', model)]
            p[0] += 1
            p[1] += ctx
            p[2] += out

    def drag(idx):
        # Later calls until the next compaction: each one reads the result again.
        end = next((c for c in cuts if c > idx), api_calls)
        return max(end - idx, 1)

    per_tool = collections.defaultdict(lambda: [0, 0.0, 0.0, 0, 0])  # calls, tokens, dragged, images, errors
    rows = []
    repeated = collections.Counter()
    per_file = collections.defaultdict(lambda: [0, 0.0, 0.0])  # reads, tokens, dragged
    for idx, tid, t, img, err in results:
        read = tool_files.get(tid) or []
        for r in read:  # a command that reads several files splits its result among them
            q = per_file[r]
            q[0] += 1
            q[1] += t / len(read)
            q[2] += t * drag(idx) / len(read)
        name, summary, full = tool_uses.get(tid, ('?', '', ''))
        dragged = t * drag(idx)
        p = per_tool[name]
        p[0] += 1
        p[1] += t
        p[2] += dragged
        p[3] += img
        p[4] += err
        rows.append((dragged, t, name, summary, img, err))
        if name in ('Read', 'Bash', 'Grep', 'Glob', 'WebFetch'):
            repeated[(name, full, summary)] += 1

    total_in = usage['input_tokens'] + usage['cache_creation_input_tokens'] + usage['cache_read_input_tokens']
    period = ('whole session' if not since else f'since {since:%Y-%m-%d %H:%M} UTC' if a.since
              else f'since the last {"/clear" if start[1] == "clear" else "compaction"} ({since:%Y-%m-%d %H:%M} UTC)'
              if start else f'last {24 if a.hours is None else a.hours:g} h')
    print(f'Session: {os.path.basename(path)}  |  period: {period}')
    if note:
        print(note)
    print(f'API calls: {api_calls}  |  compactions: {len(cuts)}')
    print(f'Input {total_in:,.0f} tokens (cache read {usage["cache_read_input_tokens"]:,.0f} = '
          f'{100 * usage["cache_read_input_tokens"] / max(total_in, 1):.0f} %, written '
          f'{usage["cache_creation_input_tokens"]:,.0f}, uncached {usage["input_tokens"]:,.0f})  |  '
          f'output {usage["output_tokens"]:,.0f}')
    print(f'Average context per call: {total_in / api_calls:,.0f} tokens  ->  every extra call costs that '
          f'(at cache price, ~{total_in / api_calls / 10:,.0f} tokens of normal input)')
    print(f'Average output per call: {usage["output_tokens"] / api_calls:,.0f} tokens (includes reasoning)')
    # E76: the fixed startup (system prompt, tools, MCP) rides on every call and hides what the project can cut.
    # A subagent's log has only sidechain lines, which context_guard skips: its startup is not measured there.
    system, why = (None, 'the split does not apply to a subagent log') if own_log else fixed_startup(root, path)
    if system is None:
        print(f'Fixed startup: unknown ({why})')
    else:
        # Only real calls carry it: the synthetic messages (API errors, "No response requested") have no model.
        real_calls = sum(1 for model, ctx in zip(call_models, contexts) if model and ctx)
        fixed = min(system * real_calls, total_in)
        print(f'Fixed startup (system prompt, tools, MCP; per call, neither /clear nor the project shrinks it, so the '
              f'total falls only with fewer calls or fewer MCP servers and connectors; it also holds the SessionStart '
              f'hook output, which the log does not keep): ~{system:,} tokens per call x {real_calls} calls = '
              f'{fixed:,} input ({100 * fixed / max(total_in, 1):.0f} %)')
        print(f'Project cost (the rest: instructions, log, skills, conversation, results): '
              f'{total_in - fixed:,} input ({100 * (total_in - fixed) / max(total_in, 1):.0f} %)')
    # Curve between compactions: the floor is the fixed context (instructions, tools, summary) and the ceiling is
    # how far it grows before compacting. A ceiling far above the floor says compaction comes too late.
    stretches, closed, start = [], [], 0  # closed: the stretch ended in a compaction (it peaked where compaction fires)
    for c in cuts + [api_calls]:
        if c > start:
            stretches.append(contexts[start:c])
            closed.append(c in cuts)
        start = c
    # With a clipped period the first stretch starts midway (no compaction opened it): its first call is no floor.
    partial = clipped and (not cuts or cuts[0] > 0) and len(stretches) > 1
    if partial:
        stretches, closed = stretches[1:], closed[1:]
    if stretches:
        floors = [s[0] for s in stretches]
        ceilings = [max(s) for s in stretches]
        print(f'Stretches between compactions: {len(stretches)}  |  average floor {sum(floors) / len(floors):,.0f}  |  '
              f'average ceiling {sum(ceilings) / len(ceilings):,.0f}  |  '
              f'{sum(map(len, stretches)) / len(stretches):,.0f} calls per stretch'
              + ('  (without the first, which began before the period)' if partial else ''))
        # The overall average mixes stretches with different compaction ceilings (if the limit changed in the period
        # it will not match the ceiling). Each stretch on its own, the last 8, shows the current regime.
        print('Per stretch, oldest to latest (average/ceiling, thousands): ' + '  '.join(
            f'{sum(s) / len(s) / 1000:,.0f}/{max(s) / 1000:,.0f}' for s in stretches[-8:]))
        # Stretches that ended in a compaction peak where the window fires. Peaks far apart mean the window changed
        # (or a compaction was manual) inside the period: every average above mixes regimes.
        peaks = [max(s) for s, c in zip(stretches, closed) if c]
        if len(peaks) > 1 and max(peaks) > MIXED_RATIO * min(peaks):
            print(f'WARNING: this session mixes compaction windows (stretches ended in a compaction at '
                  f'{min(peaks) / 1000:,.0f}k to {max(peaks) / 1000:,.0f}k): the averages above mix regimes; '
                  f'measure the current one with --since <date or commit of the change>')
        if partial:
            rest = [c for s in stretches for c in s]
            print(f'Average context without the first stretch: {sum(rest) / len(rest):,.0f} tokens')
    print()
    print('BY TOOL (tokens put into the context | dragged along on later calls)')
    for name, (n, t, dragged, img, err) in sorted(per_tool.items(), key=lambda x: -x[1][2])[: a.top]:
        extra = (f' | {img} images' if img else '') + (f' | {err} errors' if err else '')
        print(f'  {name:<28} {n:>5} calls  {t:>9,.0f} tok  {dragged:>13,.0f} dragged{extra}')
    print()
    print('HEAVIEST RESULTS (dragged)')
    for dragged, t, name, summary, img, err in sorted(rows, reverse=True)[: a.top]:
        print(f'  {dragged:>12,.0f}  ({t:>7,.0f} tok) {name}: {summary}{" [image]" if img else ""}{" [error]" if err else ""}')
    if per_file:
        print()
        print('BY FILE (reads with Read or Bash | tokens | dragged; a command with several files splits its result)')
        for r, (n, t, dragged) in sorted(per_file.items(), key=lambda x: -x[1][2])[: a.top]:
            print(f'  {r[-60:]:<60} {n:>4}x  {t:>9,.0f} tok  {dragged:>13,.0f} dragged'
                  f'{"  [outside repo]" if outside_root(r) else ""}')
        if any(outside_root(r) for r in per_file):
            print('  [outside repo]: the path is not under the repo root, so no repo pointer or map can shorten it; '
                  'check whether the session read another project or a system file')
    rep = [(n, k) for k, n in repeated.items() if n > 1]
    if rep:
        print()
        print('REPEATED (the same read or command, identical, more than once)')
        for n, (name, _, summary) in sorted(rep, reverse=True)[: a.top]:
            print(f'  {n:>3}x {name}: {summary}')
    # Which model did what. Mechanical work (code with a closed plan, searching, manual batches) can go to a
    # subagent with a cheaper model; design and review to the large one.
    kinds = collections.Counter()
    subs = []  # (description, type, model, responses)
    for sub in sorted(glob.glob(os.path.join(os.path.splitext(path)[0], 'subagents', '*.jsonl'))):
        try:
            with open(sub[:-len('.jsonl')] + '.meta.json', encoding='utf-8') as f:
                meta = json.load(f)
        except (OSError, json.JSONDecodeError):
            meta = {}
        kind = meta.get('agentType') or '?'
        resp = add_model_usage(sub, since, per_model, 'subagents')
        if resp:
            model = resp[-1][0]
            kinds[(kind, model)] += 1
            subs.append((meta.get('description') or os.path.basename(sub)[:-len('.jsonl')], kind, model, resp))
    # One row per subagent, with its average context (what each of its calls costs) and its output. The totals above
    # are the main session only; here come the subagents' and the sum of everything. "startup" is the context of
    # its first call: the fixed price each subagent pays before doing anything.
    if subs:
        print()
        print('BY SUBAGENT (one row per log in <session>/subagents/)')
        # Some subagent logs only keep the `usage` of a half-written block: below MIN_OUTPUT per call the output is
        # not believed and shows as "-".
        no_output = False
        for desc, kind, model, resp in sorted(subs, key=lambda x: -sum(r[1] for r in x[3]))[: a.top]:
            ent = sum(r[1] for r in resp)
            out = sum(r[2] for r in resp)
            out_txt = f'{out:>9,}' if out >= MIN_OUTPUT * len(resp) else f'{"-":>9}'
            no_output |= out < MIN_OUTPUT * len(resp)
            print(f'  {desc[:34]:<34} {kind[:15]:<15} {model:<20} {len(resp):>4} calls  {ent / len(resp):>8,.0f} avg ctx  '
                  f'{resp[0][1]:>7,} startup  {ent:>12,} input  {out_txt} output')
        if no_output:
            print(f'  "-": the subagent log does not keep its final output (under {MIN_OUTPUT} per call); '
                  f'the output in the totals falls short')
        if len(subs) > a.top:
            print(f'  ... and {len(subs) - a.top} more (--top {len(subs)})')
        n_sub = sum(len(x[3]) for x in subs)
        in_sub = sum(r[1] for x in subs for r in x[3])
        out_sub = sum(r[2] for x in subs for r in x[3])
        print(f'  Subagents in total: {len(subs)} logs | {n_sub:,} calls | {in_sub:,} input | {out_sub:,} output')
        print(f'  Average startup: {sum(x[3][0][1] for x in subs) / len(subs):,.0f} tokens (what each subagent pays before '
              f'doing anything: a fix of a few calls that the main session already has in context is cheaper there)')
        print(f'  Session + subagents: {api_calls + n_sub:,} calls | {total_in + in_sub:,} input | '
              f'{usage["output_tokens"] + out_sub:,} output')
    print()
    print('BY MODEL (API input and output)')
    for (who, model), (n, ent, out) in sorted(per_model.items(), key=lambda x: (x[0][0] != 'main', -x[1][1])):
        print(f'  {who:<10} {model:<28} {n:>5} calls  {ent:>13,} input  {out:>10,} output')
    if kinds:
        print('  Subagents: ' + ' | '.join(f'{n} {t} ({m})' for (t, m), n in kinds.most_common()))


if __name__ == '__main__':
    main()
