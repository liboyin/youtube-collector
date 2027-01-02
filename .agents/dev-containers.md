# Dev containers

This file owns how a project's dev container keeps its GitHub CLI login by default, and how it installs the three agent CLIs when the user requests them. It is synced from [agent-workflow-common](https://github.com/liboyin/agent-workflow-common) at the release that `agent-workflow.json` records, so do not edit it in a project. A project without a dev container leaves this file and `scripts/install-agent-clis.sh` unused.

## Keep the login of the GitHub CLI

Projects with a dev container install the GitHub CLI, `gh`, in their container image by default (for example through `docker-build-common`), and keep its login across rebuilds on a per-project volume via `GH_CONFIG_DIR`.

- The GitHub CLI reads pull requests and CI runs through GitHub's API, which needs a token. An SSH key authenticates only Git, so `gh` needs a login of its own.
- Set `GH_CONFIG_DIR` in the container's configuration (such as `~/persist/gh` on the project's `dev_persist` volume), and create the directory with mode 700 before use.
- Sign in once in the container of each project:

```sh
gh auth login --git-protocol ssh --skip-ssh-key
```

- With these options, Git stays on SSH. `gh` sets no credential helper for Git, and it does not offer to create or upload an SSH key.
- The project gives the container its SSH access, and the shared workflow does not configure it. Prefer a forwarded SSH agent, which keeps the key files out of the container, to a mount of `~/.ssh`.
- The container has no keyring, so `gh` keeps the login as plain text in `GH_CONFIG_DIR`. Every process of the container's user can use it, and it reaches more than the project's repository.
- Do not copy the directory, and do not share it with another container or machine. By default, `gh` 2.108 and later replaces its credentials at each refresh, which breaks a copy.

## install-agent-clis.sh

The three agent CLI harnesses (Claude Code, Codex, and Antigravity CLI) are optional and installed in a dev container only at the user's request. When requested, the dev container's creation hook calls `scripts/install-agent-clis.sh`, which installs all three for the current user with their official installers.

- It gives each CLI three attempts, and goes on to the next one after a failure. It exits 1 if a CLI is missing at the end, and its last line names each one.
- It installs the newest release of each CLI. It takes no arguments, and it does not install `gh`.
- It keeps no state. The container's configuration does that, with named volumes that only this project uses:

| CLI | Scope | State that survives a rebuild | Setting |
|---|---|---|---|
| GitHub CLI (`gh`) | Default in dev containers (installed by image) | A directory on a volume | `GH_CONFIG_DIR` names it. `scripts/install-agent-clis.sh` does not install `gh`. |
| Claude Code | Opt-in at user's request | A directory on a volume | `CLAUDE_CONFIG_DIR` names it. It also moves `~/.claude.json`, which a volume at `~/.claude` alone would lose. |
| Codex | Opt-in at user's request | A directory on a volume | `CODEX_HOME` names it. Set it and create the directory before the script runs, because Codex installs into it. |
| Antigravity CLI | Opt-in at user's request | A volume mounted at `~/.gemini` | None, because the CLI has no setting for the path. |

- Set the variables in the container's configuration, not in the hook, so that the editor's extensions see them too. Create their directories with mode 700 before the hook runs the script.
- A new volume belongs to root, unless the image already holds its mount point. Create each mount point in the Dockerfile as the runtime user. Without such a Dockerfile, change the owner of the mount points in `onCreateCommand`, which ends before the editor connects.
- The volumes stay on one machine, and `docker compose down -v` deletes them.
