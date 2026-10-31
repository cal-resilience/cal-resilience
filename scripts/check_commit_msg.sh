#!/usr/bin/env bash
# Reject commit messages that reference automated coding assistants.
#
# Run automatically by pre-commit at the commit-msg stage. To install:
#     pre-commit install --hook-type commit-msg
#
# Patterns matched (case-insensitive):
#   - "claude code"
#   - "claude-code"
#   - "claude.ai"
#   - "anthropic"
#   - "Co-Authored-By: Claude"
#   - "noreply@anthropic.com"

set -euo pipefail

msg_file="${1:-}"
if [[ -z "${msg_file}" || ! -f "${msg_file}" ]]; then
    echo "check_commit_msg.sh: expected commit-message file path as first argument" >&2
    exit 2
fi

# Strip lines that are pure comments (git appends instructions).
content="$(grep -v '^#' "${msg_file}" || true)"

pattern='claude code|claude-code|claude\.ai|anthropic|noreply@anthropic\.com|Co-Authored-By:[[:space:]]*Claude'

if echo "${content}" | grep -i -E -q "${pattern}"; then
    echo "commit-msg rejected: message references an automated coding assistant" >&2
    echo "" >&2
    echo "Offending lines:" >&2
    echo "${content}" | grep -i -n -E "${pattern}" | sed 's/^/  /' >&2
    echo "" >&2
    echo "Rewrite the message without these references and try again." >&2
    exit 1
fi

exit 0
