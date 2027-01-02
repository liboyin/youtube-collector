#! /bin/bash
set -euo pipefail
# The image's dev target already installed the locked runtime and dev dependencies through
# PYPI_PROXY, so no Python dependencies are installed here. Confirm that uv.lock still matches
# pyproject.toml: --offline keeps this check off the network, and nothing here rewrites the
# lock, because refreshing it is a deliberate scripts/update-dependencies.sh. An up-to-date lock is
# confirmed from the files alone; a stale one fails, with uv's message about being unable to
# fetch the git dependency offline.
if ! uv lock --check --offline; then
    echo "postCreateCommand: uv.lock does not match pyproject.toml; run 'uv lock' and then 'uv sync --locked'" >&2
    exit 1
fi
# Directories on the dev_persist volume, which outlive the container; the Compose override sets
# these variables. They must exist before install-agent-clis.sh writes Claude Code and Codex state,
# and before gh first writes its own. Antigravity CLI has no such variable: its ~/.gemini is a volume,
# whose mount point the Dockerfile creates.
for state_dir in "${CLAUDE_CONFIG_DIR:?}" "${CODEX_HOME:?}" "${GH_CONFIG_DIR:?}"; do
    install -d -m 700 "$state_dir"
done
bash .devcontainer/setup-github-ssh.sh
# /workspaces can belong to root on a new container. Change only its own ownership, not the
# mounted project or any other checkout, so that a sibling checkout can be made by hand. The hook
# clones nothing: the shared workflow is committed in .agents/ (README.md, "Shared workflow").
sudo chown ubuntu:ubuntu /workspaces
# Install Claude Code, Codex and Antigravity CLI. This is the last step, so a failed download hides no
# other step. The script tries each CLI three times, and then names each one that is missing.
scripts/install-agent-clis.sh
