#!/usr/bin/env python3
# galivelop-workflow v0.10.2
"""Optional GVSDealer integration (E166), off unless `gvsd.enabled` is true in .claude/gw.json.

  python3 gvsd.py inbox           # SessionStart: `gvsd inbox --json`, one line per item, then `--ack` once printed; never fails
  python3 gvsd.py skills-install  # gw-init / gw-update: `gvsd skills install --json`; a `conflict` is a warning

Without the key, or with enabled false, both print nothing and exit 0. Lines go to stdout (they enter the agent's
context); each warning ends with the command that fixes it. `inbox` always exits 0: any exception is one line.
Python 3.8+ standard library only.
"""
import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))


def settings(root):
    import config
    return config.gvsd(config.load(config.find_root(root)))


def hint(ref):
    # installRef default "version/0.1.0": the branch P-xva4sd (2026-12-06) named while galivelop-shared-dealer has no
    # release tag; once it publishes a tag (v0.1.0 or later), switch the schema default and docs to that tag (E166).
    return 'pip install "git+https://github.com/Zeldris/galivelop-shared-dealer@%s"' % ref


def _kill_group(p):
    """Kill gvsd and whatever it started: with a new session its process group is its own (POSIX); else gvsd only."""
    try:
        if os.name == "posix":
            os.killpg(p.pid, signal.SIGKILL)
        else:
            p.kill()
    except (OSError, ProcessLookupError):
        pass


def run_gvsd(args, limit):
    """(document or None, problem text or None). The JSON on stdout wins over the exit code (errors are JSON too).
    The limit covers the whole call: on expiry the process group dies, so a grandchild holding the pipe cannot block."""
    try:
        p = subprocess.Popen(["gvsd"] + args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             start_new_session=(os.name == "posix"))
    except OSError as e:
        return None, "cannot run gvsd: %s" % e
    try:
        out, err = p.communicate(timeout=limit)
    except subprocess.TimeoutExpired:
        _kill_group(p)
        try:
            p.communicate(timeout=2)
        except Exception:  # a holder outside the group: give up on the pipes, the limit has passed
            for f in (p.stdout, p.stderr):
                try:
                    f.close()
                except Exception:
                    pass
        return None, "timed out after %ss" % limit
    try:
        out, err = out.decode("utf-8"), err.decode("utf-8", "replace")
    except UnicodeDecodeError:
        return None, "unreadable output (not UTF-8)"
    try:
        doc = json.loads(out)
    except ValueError:
        tail = (err or out).strip().splitlines()
        return None, "exit %s: %s" % (p.returncode, tail[-1] if tail else "no output")
    if isinstance(doc, dict) and isinstance(doc.get("error"), dict):
        return None, str(doc["error"].get("code") or "error")
    return doc, None


def clean(value, limit):
    """A field from outside, safe for the agent's context: control characters (newlines too) become spaces, cut at `limit`."""
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") else c for c in str(value))
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:max(limit - 1, 0)] + "\u2026"


def inbox_lines(cfg):
    if shutil.which("gvsd") is None:
        return ["gw gvsd: `gvsd` is not on the PATH, so the Inbox is not read; install it: %s" % hint(cfg["installRef"])]
    # Read first, ack after the lines are printed (see ack_inbox): a failure in between must not lose items.
    doc, problem = run_gvsd(["inbox", "--json"], cfg["timeoutSeconds"])
    if problem:
        return ["gw gvsd: Inbox not read (%s); check it by hand: gvsd inbox --json" % problem]
    items = doc.get("items") if isinstance(doc, dict) else None
    if not isinstance(items, list):
        return ["gw gvsd: Inbox not read (unexpected output); check it by hand: gvsd inbox --json"]
    n = cfg["fieldMaxChars"]
    return ["gvsd inbox: %s | channel %s | from %s | %s | %s" % tuple(
        clean(i.get(k) or "", n) for k in ("short", "channel", "from", "title", "status")) for i in items if isinstance(i, dict)]


def ack_inbox(cfg):
    """Mark the Inbox read, only after its lines were printed. Per-id ack is not in the contract docs we have, so this
    uses the narrowest known form, `gvsd inbox --ack --json` (acks everything pending, so an item that arrived between
    the read and this call is acked unseen; a rare race, accepted). Failures are ignored: the items stay unread and
    show again next session. NOTE: only tested against a fake gvsd, never a real data repo (pending.md item 574)."""
    run_gvsd(["inbox", "--ack", "--json"], max(cfg["timeoutSeconds"], 1))


def skills_lines(cfg):
    if shutil.which("gvsd") is None:
        return ["gw gvsd: `gvsd` is not on the PATH, so its skills are not installed; install it: %s" % hint(cfg["installRef"])]
    doc, problem = run_gvsd(["skills", "install", "--json"], max(cfg["timeoutSeconds"], 1))
    if problem:
        if problem == "conflict":
            return ["gw gvsd: a skill folder exists without the gvsd mark and was left untouched; move or remove it, then: gvsd skills install --json"]
        return ["gw gvsd: skills not installed (%s); retry by hand: gvsd skills install --json" % problem]
    out = []
    for s in doc.get("skills", []) if isinstance(doc, dict) else []:
        if isinstance(s, dict):
            line = "gvsd skill %s: %s" % (s.get("name"), s.get("result"))
            if s.get("result") == "conflict":
                line = "gw gvsd: skill %s is in conflict (not written by gvsd), left untouched; move or remove it, then: gvsd skills install --json" % s.get("name")
            out.append(line)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=None)
    ap.add_argument("command", choices=("inbox", "skills-install"))
    a = ap.parse_args(argv)
    acked = False
    try:
        cfg = settings(a.root)
        if not cfg["enabled"]:
            return 0
        lines = inbox_lines(cfg) if a.command == "inbox" else skills_lines(cfg)
        acked = a.command == "inbox" and bool(lines) and lines[0].startswith("gvsd inbox:")
    except Exception as e:  # never blocks the start
        lines = ["gw gvsd: integration failed (%s: %s); check the config: python3 %s --root <repo> get gvsd" % (
            type(e).__name__, " ".join(str(e).split()), HERE / "config.py")]
    for line in lines:
        print(line)
    try:
        sys.stdout.flush()
        if a.command == "inbox" and cfg["enabled"] and acked:
            ack_inbox(cfg)
    except Exception:  # a failed print or ack leaves the items unread: they show again next session
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
