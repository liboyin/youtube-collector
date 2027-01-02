#! /bin/bash
# Install Claude Code, Codex and Antigravity CLI for the current user, with their official installers.
# A dev container's creation hook calls this script, and it works on a host too.
#
# Usage: scripts/install-agent-clis.sh
#
# It gives each CLI three attempts, and goes on to the next CLI after a failure, so one broken
# download never leaves the others missing. A CLI counts as installed only if its command in
# ~/.local/bin then runs, because an installer can exit 0 and leave a broken binary. The exit status
# is 0 if all three run, 1 if one does not, and 2 for an argument. The last line names each failure.
#
# It installs only. The container's configuration keeps the state of the CLIs, and it must set
# CODEX_HOME before this script runs, because Codex installs its releases there (.agents/dev-containers.md,
# "install-agent-clis.sh").
#
# This file is synced from agent-workflow-common. Change it there.
set -euo pipefail

if [ "$#" -gt 0 ]; then
    echo "install-agent-clis: expected no arguments, got '$1'" >&2
    exit 2
fi

work_dir="$(mktemp -d)"
trap 'rm -rf "$work_dir"' EXIT
# The installers warn about a PATH without this directory, and a creation hook's shell lacks it.
export PATH="$HOME/.local/bin:$PATH"
export CODEX_NON_INTERACTIVE=1
failed=""

# Download one installer whole, run it with the given shell, and check the command that it installed.
# The steps are chained, because `set -e` has no effect in a function whose status is tested.
install_once() {
    curl -fsSL -o "$work_dir/$1" "$3" &&
        "$2" "$work_dir/$1" </dev/null &&
        "$HOME/.local/bin/$1" --version </dev/null
}

# Give one CLI three attempts, and add it to `failed` if none succeeds. Always return 0.
install_cli() {
    local attempt
    for attempt in 1 2 3; do
        if install_once "$@"; then
            return 0
        fi
        echo "install-agent-clis: attempt $attempt of 3 to install $1 failed" >&2
        if [ "$attempt" -lt 3 ]; then
            sleep 5
        fi
    done
    failed="$failed $1"
}

install_cli claude bash https://claude.ai/install.sh
install_cli codex sh https://chatgpt.com/codex/install.sh
install_cli agy bash https://antigravity.google/cli/install.sh

if [ -n "$failed" ]; then
    echo "install-agent-clis: not installed:$failed" >&2
    exit 1
fi
