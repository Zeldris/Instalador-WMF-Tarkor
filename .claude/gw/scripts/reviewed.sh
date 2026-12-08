#!/usr/bin/env bash
# galivelop-workflow v0.10.2
# After /code-review of the diff against the protected branch, with its fixes pushed: records HEAD's sha in the
# config's `reviewMark` and commits it ("Revisado: <sha>" / "Reviewed: <sha>" by `languages.docs.primary`). The mark travels with
# the repo, so other accounts and scheduled tasks see it; .githooks/pre-push and the PR hook accept code up to it.
# With `requireRetro`, the branch must add a retro-*.md whose **Estado:**/**Status:** paragraph (from that line to the
# next blank line) records a decision: a whole word among aplicad*, rechazad*, aplazad*, decidid*, aprobad* (applied,
# rejected, deferred, decided, approved) and none of pendiente/pending/undecided/sin decidir/aún no/not yet.
# A sweep proposal in that retro (a heading matching retro.sweepHeading) must list its minors (E116).
# Before marking, it warns (never blocks) which code files (is-code.sh) changed between the previous mark and HEAD, or
# since the fork from the protected branch if there is no usable previous mark, so fixes made after the review do not
# reach the protected branch unreviewed.
# Files not tracked by git do not count as changes (drafts stay where they are); tracked edits do.
#   bash reviewed.sh                      # then: git push
#   bash reviewed.sh --footer "Siguiente: <next step>"   # last line of the mark commit, for a commit-msg hook that wants it
# With `commitNext: true` and no --footer, the mark commit ends in "Siguiente: crear el PR" ("Next: open the PR" for
# language en), so the commit-msg hook accepts it; an explicit --footer always wins.
# Bash 3.2 compatible. Root from this script's path, never from the current directory.
set -uo pipefail
footer=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --footer)
      if [ "$#" -lt 2 ] || [ -z "$2" ]; then
        echo "reviewed: --footer needs a line; run: bash $0 --footer \"Siguiente: <next step>\"" >&2; exit 1
      fi
      footer="$2"; shift 2 ;;
    *) echo "reviewed: unknown argument '$1'; usage: bash $0 [--footer \"<last line of the mark commit>\"]" >&2; exit 1 ;;
  esac
done
here="$(cd "$(dirname "$0")" && pwd)"
# Git exports GIT_DIR (and friends) to hooks, also in a linked worktree; with GIT_DIR set `rev-parse --show-toplevel`
# answers $here, not the repo root.
root="$(unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE; git -C "$here" rev-parse --show-toplevel 2>/dev/null)" || {
  echo "reviewed: $here is not inside a git repository; reinstall the workflow: /gw-update" >&2; exit 1; }
cd "$root" || exit 1
config="$here/config.py"
cfg() {
  python3 "$config" --root "$root" get "$1" || {
    echo "reviewed: cannot read '$1' from the config; fix it: python3 $config --root $root validate" >&2; return 1; }
}
protected="$(cfg protectedBranch)" || exit 1
case "$protected" in  # E28 (A1): git would read it as an option (--upload-pack=...); the schema refuses it too
  -*) echo "reviewed: protectedBranch '$protected' starts with '-', which git reads as an option; set a branch name in .claude/gw.json and check it: python3 $config --root $root validate" >&2; exit 1 ;;
esac
mark="$(cfg reviewMark)" || exit 1
language="$(cfg languages.docs.primary)" || exit 1
retro="$(cfg requireRetro)" || exit 1
commit_next="$(cfg commitNext)" || exit 1
retro_file_re="$(cfg retro.filePattern)" || exit 1
retro_marker="$(cfg retro.statusMarker)" || exit 1
retro_decided="$(cfg retro.decidedWords)" || exit 1
retro_pending="$(cfg retro.pendingWords)" || exit 1
retro_sweep_heading="$(cfg retro.sweepHeading)" || exit 1
retro_sweep_none="$(cfg retro.sweepNone)" || exit 1
retro_sweep_min="$(cfg retro.sweepMinItems)" || exit 1

branch="$(git rev-parse --abbrev-ref HEAD)"
if [ "$branch" = "HEAD" ]; then
  echo "reviewed: detached HEAD; switch to your working branch first: git switch <branch>" >&2; exit 1
fi
# E150: a tree whose only change is a file hooks write on their own (checkCacheIgnore: the token ledger) is clean here.
ignore_list="$(python3 "$config" --root "$root" get checkCacheIgnore 2>/dev/null)" || ignore_list=""
dirty=""
while IFS= read -r changed; do
  [ -n "$changed" ] || continue
  case "
$ignore_list
" in *"
$changed
"*) continue ;; esac
  dirty="$dirty$changed
"
done <<EOF2
$(git update-index -q --refresh 2>/dev/null; git diff-index --name-only HEAD -- 2>/dev/null)
EOF2
if [ -n "$dirty" ]; then
  git status --short --untracked-files=no >&2
  echo "reviewed: the tree has uncommitted changes to tracked files; commit and push them, review again, then: git add -u && git commit && git push" >&2
  exit 1
fi
# A project that adopts the flow before it has its protected branch (D109): origin has no such branch, so the review
# base is the empty tree (the whole history is what the push creating it brings, as the pre-push judges it with an empty
# base). Only a definite "no such ref" (ls-remote exit 2) counts; any other failure (network, auth) still fails closed.
has_protected=true
# The full ref name: a bare "main" would also match refs/heads/backup/main (ls-remote compares by the tail).
lsr_err="$(git ls-remote --exit-code origin "refs/heads/$protected" 2>&1 >/dev/null)"; lsr_rc=$?
case "$lsr_rc" in
  0) ;;
  2) has_protected=false ;;
  *) echo "reviewed: cannot reach origin to look for $protected (git ls-remote exit $lsr_rc): $lsr_err" >&2
     echo "reviewed: fix the network, the credentials or the remote and retry: git ls-remote --heads origin $protected" >&2; exit 1 ;;
esac
push_cmd="$(printf 'bash %q %q' "$here/push.sh" "$branch")"  # quoted: the root may have spaces (D94)
if [ "$has_protected" = "true" ]; then
  # Explicit refspecs after `--`: a value is never an option, and origin/<b> is updated in any clone (E28).
  git fetch -q -- origin "+refs/heads/$protected:refs/remotes/origin/$protected" "+refs/heads/$branch:refs/remotes/origin/$branch" || {
    echo "reviewed: cannot fetch origin/$protected and origin/$branch; push the branch first: $push_cmd" >&2; exit 1; }
else
  if [ "$branch" = "$protected" ]; then
    # Branch first, then push.sh with it: push.sh takes a branch, not a refspec (D94), so no `git push HEAD:<branch>`.
    printf 'reviewed: origin has no %s yet and you are on %s itself; move the work to another branch, push it and mark from there: git switch -c <work-branch> && bash %q <work-branch> && bash %q\n' \
      "$protected" "$protected" "$here/push.sh" "$here/reviewed.sh" >&2; exit 1
  fi
  echo "reviewed: origin has no $protected yet; reviewing the whole history of $branch (empty base)" >&2
  git fetch -q -- origin "+refs/heads/$branch:refs/remotes/origin/$branch" || {
    echo "reviewed: cannot fetch origin/$branch; push the branch first: $push_cmd" >&2; exit 1; }
fi
head="$(git rev-parse HEAD)"
if [ "$head" != "$(git rev-parse -q --verify "refs/remotes/origin/$branch")" ]; then
  echo "reviewed: HEAD is not what origin/$branch has; push the fixes before marking: $push_cmd" >&2; exit 1
fi
if [ "$has_protected" = "true" ] && ! git merge-base --is-ancestor "refs/remotes/origin/$protected" HEAD; then
  echo "reviewed: the branch does not include the latest origin/$protected; merge it, review again and mark: git merge origin/$protected" >&2
  exit 1
fi

if [ "$retro" = "true" ]; then
  if [ "$has_protected" = "true" ]; then
    base="$(git merge-base HEAD "refs/remotes/origin/$protected")" || {
      echo "reviewed: no common history with origin/$protected; fetch more: git fetch --deepen=200 origin $protected" >&2; exit 1; }
  else
    base="$(git hash-object -t tree /dev/null)"  # the empty tree: every file of the branch is "added"
  fi
  decided=""
  added="$(git diff --no-renames --name-only --diff-filter=A "$base" HEAD | grep -E -- "$retro_file_re" || true)"
  while IFS= read -r file; do
    [ -n "$file" ] || continue
    # The whole paragraph of the Estado/Status line (up to the next blank line), not only its first line.
    status="$(git show "HEAD:$file" | RETRO_MARKER="$retro_marker" awk '$0 ~ "^\\*\\*" ENVIRON["RETRO_MARKER"] { on = 1 } on && /^[[:space:]]*$/ { exit } on { print }' || true)"
    # Whole words only ("undecided" is not "decided"; "spending" or "dependiente" is not "pending"), and a paragraph
    # that also says it is still pending is not a decision.
    if printf '%s\n' "$status" | grep -qiwE -- "($retro_decided)" \
      && ! printf '%s\n' "$status" | grep -qiE -- "(^|[^[:alpha:]])($retro_pending)([^[:alpha:]]|\$)"; then
      decided="$file"
    fi
  done <<<"$added"
  if [ -z "$decided" ]; then
    echo "reviewed: requireRetro is on and the branch adds no retro-*.md whose **Estado:**/**Status:** paragraph records" >&2
    echo "the user's decision. Valid whole words: aplicad*, rechazad*, aplazad*, decidid*, aprobad* (applied, rejected," >&2
    echo "deferred, decided, approved); 'done' alone is not enough, and pendiente/pending/undecided/sin decidir/aún no/" >&2
    echo "not yet as whole words anywhere in that paragraph (up to the next blank line) cancels it." >&2
    echo "(Those are the defaults of retro.decidedWords / retro.pendingWords in .claude/gw.json; retro.filePattern and retro.statusMarker say where.)" >&2
    echo "Run /retro, present it, apply what the user approves, record it in the Status line, push and mark again: bash $0" >&2
    exit 1
  fi
  # E116: a sweep proposal (a heading matching retro.sweepHeading) lists the minors it clears (at least
  # retro.sweepMinItems list items up to the next heading) or says that no script has enough (retro.sweepNone).
  sweep="$(git show "HEAD:$decided" | SWEEP_HEADING="$retro_sweep_heading" awk '
    on && /^#/ { on = 0 }
    $0 ~ ENVIRON["SWEEP_HEADING"] { on = 1; found = 1; next }
    on { print }
    END { if (!found) exit 3 }')"
  sweep_rc=$?
  if [ "$sweep_rc" -ne 3 ]; then
    items="$(printf '%s\n' "$sweep" | grep -cE -- '^[[:space:]]*([-*]|[0-9]+[.)])[[:space:]]' || true)"
    if [ "${items:-0}" -lt "$retro_sweep_min" ] && ! printf '%s\n' "$sweep" | grep -qiE -- "$retro_sweep_none"; then
      echo "reviewed: $decided proposes a sweep (a heading matching retro.sweepHeading) without listing the minors it clears." >&2
      echo "List at least $retro_sweep_min of them as list items under that heading (one line each: the minor and the script it touches)," >&2
      echo "or say that no script has two or more open minors (a line matching retro.sweepNone, default 'ningún script|no script')." >&2
      echo "Then push and mark again: bash $0" >&2
      exit 1
    fi
  fi
fi

# Warn about code the branch changed since the previous mark (the sha the mark file holds at HEAD); informational only.
# Only what the branch itself changed counts: what came in by merging origin/<protected> was reviewed on its own branch.
prev="$(git show "HEAD:$mark" 2>/dev/null | head -n 1 | tr -d '[:space:]')"
if [ -n "$prev" ] && git cat-file -e "$prev^{commit}" 2>/dev/null && git merge-base --is-ancestor "$prev" HEAD 2>/dev/null; then
  since="$prev"
  if git merge-base --is-ancestor "$prev" "refs/remotes/origin/$protected" 2>/dev/null; then
    since_what="the review mark $prev inherited from origin/$protected (this branch has no mark of its own)"
  else
    since_what="the previous review mark $prev"
  fi
elif [ "$has_protected" = "true" ]; then
  since="$(git merge-base HEAD "refs/remotes/origin/$protected" 2>/dev/null || true)"; since_what="the fork from origin/$protected (no usable previous mark)"
else
  since="EMPTY"; since_what="the start of the history (origin has no $protected yet)"
fi
if [ -n "$since" ]; then
  if [ "$since" = "EMPTY" ]; then
    is_code_since=""; log_range=(HEAD)
  elif [ "$has_protected" = "true" ]; then
    is_code_since="$since"; log_range=("$since..HEAD" "^refs/remotes/origin/$protected")
  else
    is_code_since="$since"; log_range=("$since..HEAD")
  fi
  if unreviewed="$(bash "$here/is-code.sh" "$is_code_since" HEAD 2>/dev/null)" \
    && own="$(git -c core.quotePath=false log --format= --name-only "${log_range[@]}" 2>/dev/null)"; then
    # The code files (tree diff) that the branch's own commits touched; whole lines, so paths with spaces stay whole.
    if [ -n "$unreviewed" ] && [ -n "$own" ]; then
      unreviewed="$(printf '%s\n' "$unreviewed" | grep -Fxf <(printf '%s\n' "$own") || true)"
    else
      unreviewed=""
    fi
    if [ -n "$unreviewed" ]; then
      echo "reviewed: warning: code changed since $since_what; make sure /code-review covered these files:" >&2
      while IFS= read -r file; do printf '  %s\n' "$file" >&2; done <<<"$unreviewed"
    fi
  else
    echo "reviewed: warning: could not list the code changed since $since_what; check by hand: bash $here/is-code.sh '$is_code_since' HEAD" >&2
  fi
fi

mkdir -p "$(dirname "$mark")"
printf '%s\n' "$head" > "$mark"
if [ "$language" = "es" ]; then subject="Revisado: $head"; else subject="Reviewed: $head"; fi
if [ -z "$footer" ] && [ "$commit_next" = "true" ]; then
  if [ "$language" = "es" ]; then footer="Siguiente: crear el PR"; else footer="Next: open the PR"; fi
fi
if [ -n "$footer" ]; then message="$subject"$'\n\n'"$footer"; else message="$subject"; fi
{ git add -- "$mark" && git commit -q -m "$message" -- "$mark"; } || {
  echo "reviewed: could not commit $mark; see the error above. If the commit-msg hook wants a next-step line, retry: bash $0 --footer \"Siguiente: <next step>\"; otherwise fix the cause and retry: bash $0" >&2; exit 1; }
echo "$subject. Push it: git push"
