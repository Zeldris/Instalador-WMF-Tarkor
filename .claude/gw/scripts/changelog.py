#!/usr/bin/env python3
# galivelop-workflow v0.10.2
"""Print only the CHANGELOG entries between two versions, in one language (E138).

  python3 changelog.py --from X.Y.Z --to X.Y.Z --lang es|en [--file PATH]

The entries after X up to and including Y, newest first: each `## [A.B.C] - date` heading followed by its `### ES` (or
`### EN`) section, plus the intro text between the heading and the first `###` (a bilingual note such as the 0.10.0
fixes-only one), and nothing else, so `gw-update` summarises a release range without reading the whole file (an
improvised `sed` over it cost ~81k tokens). `--file` defaults to the CHANGELOG.md of the repo this script lives in
(`<workflow>/scripts/changelog.py` reads `<workflow>/CHANGELOG.md`). The copy installed in a project
(`.claude/gw/scripts/changelog.py`) has no CHANGELOG.md beside it: run the workflow's own copy or pass `--file`.
Exit 0 ok; 1 refused, each message ends with what fixes it: a version with no entry, `--from` newer than `--to`, an
entry without the section of that language, an unreadable file. Python 3.8+, stdlib only.
"""
import argparse
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
HEADING = re.compile(r"^## \[(\d+)\.(\d+)\.(\d+)\][^\n]*$", re.M)
SECTION = re.compile(r"^### ([A-Za-z]{2})\s*$", re.M)


class ChangelogError(Exception):
    pass


def parse_version(text, flag):
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text.strip())
    if not m:
        raise ChangelogError(f"changelog: {flag} {text!r} is not a version X.Y.Z; pass it like {flag} 0.10.1")
    return tuple(int(n) for n in m.groups())


def entries(text):
    """[(version tuple, heading line, body)] in file order."""
    marks = list(HEADING.finditer(text))
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        out.append((tuple(int(n) for n in m.groups()), m.group(0), text[m.end():end]))
    return out


def language_section(body, lang):
    """The `### <LANG>` section of an entry (up to the next `###`), or None."""
    marks = list(SECTION.finditer(body))
    for i, m in enumerate(marks):
        if m.group(1).lower() == lang.lower():
            end = marks[i + 1].start() if i + 1 < len(marks) else len(body)
            return body[m.end():end].strip("\n")
    return None


def intro_of(body):
    """E147: the text between an entry's heading and its first `###` section (bilingual notes), stripped."""
    m = SECTION.search(body)
    return (body[:m.start()] if m else body).strip("\n")


def between(text, lo, hi, lang):
    found = entries(text)
    known = {v: (h, b) for v, h, b in found}
    dotted = lambda v: ".".join(map(str, v))
    for flag, v in (("--from", lo), ("--to", hi)):
        if v not in known:
            have = ", ".join(dotted(x) for x, _, _ in found[:5]) or "none"
            raise ChangelogError(f"changelog: no entry for {flag} {dotted(v)} in the CHANGELOG (newest entries: {have}); "
                                 f"pass a version that has a `## [X.Y.Z]` entry, or `git tag --list 'v*'` for the published ones")
    if lo > hi:
        raise ChangelogError(f"changelog: --from {dotted(lo)} is newer than --to {dotted(hi)}; swap them: "
                             f"python3 scripts/changelog.py --from {dotted(hi)} --to {dotted(lo)} --lang {lang}")
    parts = []
    for v, head, body in sorted(found, reverse=True):
        if not lo < v <= hi:
            continue
        section = language_section(body, lang)
        if section is None:
            raise ChangelogError(f"changelog: entry {dotted(v)} has no `### {lang.upper()}` section; add it to CHANGELOG.md "
                                 f"or pick the other language (--lang {'en' if lang == 'es' else 'es'})")
        intro = intro_of(body)
        parts.append(f"{head}\n\n" + (f"{intro}\n\n" if intro else "") + f"### {lang.upper()}\n{section}\n")
    return "\n".join(parts)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Print the CHANGELOG entries between two versions, in one language.")
    ap.add_argument("--from", dest="lo", required=True, help="the version the project is at (excluded)")
    ap.add_argument("--to", dest="hi", required=True, help="the version to update to (included)")
    ap.add_argument("--lang", required=True, choices=("es", "en"), help="the section to print")
    ap.add_argument("--file", default=None, help="the changelog (default: the CHANGELOG.md beside scripts/; an installed copy has none)")
    args = ap.parse_args(argv)
    args.explicit = args.file is not None
    args.file = args.file or str(ROOT / "CHANGELOG.md")
    try:
        lo, hi = parse_version(args.lo, "--from"), parse_version(args.hi, "--to")
        try:
            text = Path(args.file).read_text(encoding="utf-8")
        except OSError as e:
            note = "" if args.explicit else " (the copy installed in a project has no CHANGELOG.md beside it)"
            raise ChangelogError(f"changelog: cannot read {args.file} ({e.strerror}){note}; pass the workflow's: --file <workflow>/CHANGELOG.md")
        sys.stdout.write(between(text, lo, hi, args.lang))
    except ChangelogError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
