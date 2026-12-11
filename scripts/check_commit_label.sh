#!/usr/bin/env bash
# Validate a commit message against the label convention (docs/WORKFLOW.md).
#
# Usage:
#   scripts/check_commit_label.sh .git/COMMIT_EDITMSG   # commit-msg hook
#   scripts/check_commit_label.sh -m "feature: add x"   # manual check
#
# Bash builtins only: the commit-msg hook runs outside `nix-shell`, so the check
# must not depend on grep/sed/head being on PATH (NixOS). Exit status:
# 0 accepted, 1 rejected, 2 usage error.
set -euo pipefail

labels=(feature fix tests docs release)
labelled='^(feature|fix|tests|docs|release)(\([a-z0-9._/-]+\))?: [a-z0-9]'
generated='^(Merge|Revert|fixup!|squash!)'

labels_list=""
for label in "${labels[@]}"; do
    labels_list="${labels_list:+${labels_list}, }${label}"
done

usage() {
    printf 'usage: %s <commit-message-file> | %s -m <message>\n' "${0##*/}" "${0##*/}" >&2
    exit 2
}

(( $# >= 1 )) || usage

if [[ $1 == "-m" ]]; then
    (( $# == 2 )) || usage
    message=$2
else
    [[ -f $1 ]] || {
        printf 'error: no such commit message file: %s\n' "$1" >&2
        exit 2
    }
    message=$(<"$1")
fi

# The subject is the first non-comment, non-blank line.
subject=""
while IFS= read -r line; do
    [[ $line == "#"* ]] && continue
    [[ $line =~ ^[[:space:]]*$ ]] && continue
    subject=$line
    break
done <<<"$message"

if [[ -z $subject ]]; then
    printf 'error: the commit message is empty; expected "<label>: <summary>".\n' >&2
    printf 'hint: allowed labels are %s (docs/WORKFLOW.md).\n' "$labels_list" >&2
    exit 1
fi

if [[ $subject =~ $labelled ]] || [[ $subject =~ $generated ]]; then
    exit 0
fi

printf "error: '%s' does not follow the commit label convention.\n" "$subject" >&2
printf 'hint: allowed labels are %s.\n' "$labels_list" >&2
printf 'hint: format is "<label>(<scope>): <lowercase summary>", e.g.\n' >&2
printf 'hint:   feature(llm): add the deepseek adapter\n' >&2
printf 'hint: see docs/WORKFLOW.md.\n' >&2
exit 1
