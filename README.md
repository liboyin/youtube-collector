# youtube-collector

Download YouTube videos, playlists and captions into a staging area, as a LAN-only HTTP service.

- [DESIGN.md](DESIGN.md) owns the requirements and the design.
- [tasks/TODO.md](tasks/TODO.md) owns the outstanding work.
- [AGENTS.md](AGENTS.md) owns the working standards.

**Status:**

- The service is implemented and tested against fakes. The HTTP API and the YouTube worker thread run in one process ([DESIGN section 14](DESIGN.md#14-architecture)).
- Against real YouTube, it has run only from the dev container and without cookies. Those runs covered media, manual captions and generated captions.
- Publication of a small file works on the real staging share ([T78](tasks/closed/T78.md)). One playlist job has run against it, and YouTube blocked one of its three videos (task [T25](tasks/open/T25.md)).
- Task [T10](tasks/open/T10.md) lists the container-level checks.

## Security / trust model

The service is unauthenticated and intended for a trusted LAN only. Do not expose it to the public internet. [DESIGN section 7](DESIGN.md#7-deployment-and-operation) describes the deployment.

## Dev Container (recommended)

Open the repository in VS Code and reopen it in the Dev Container (`.devcontainer/`).

**The image.**

- The container's `app` service builds the Dockerfile's `dev` target (`.devcontainer/docker-compose.devcontainer.yaml`).
- That target installs the locked runtime dependencies, the `dev` dependencies and the editable project into the venv at `/opt/venv`. The venv is first on `PATH`.
- If `PYPI_PROXY` is set, every PyPI package is fetched through it.
- The image is Ubuntu 26.04 with its distro Python 3.14. It also contains ffmpeg, Deno (yt-dlp's JavaScript runtime), uv, git, curl and the GitHub CLI (`gh`, from GitHub's apt repository).
- The service's `runtime` target keeps only ffmpeg, Deno, Python and the venv. There, the project is installed as a regular package.
- The build fails if `uv.lock` no longer matches `pyproject.toml`.

**The creation hook.** The hook installs no Python packages. It does these steps:

1. It checks offline that `uv.lock` still matches `pyproject.toml`, and it fails if they differ. It never rewrites the lock.
2. It fetches GitHub's SSH host keys over HTTPS from `api.github.com/meta` and writes them to `~/.ssh/known_hosts`.
3. It gives `/workspaces` itself, not its contents, to the `ubuntu` user, so that a sibling checkout can be made by hand. It clones nothing.
4. It runs `scripts/install-agent-clis.sh`, which installs Claude Code, Codex, and Antigravity CLI with their official installers. If one is still missing after three attempts, the hook fails, and its last line names the CLI. Run the script again to retry.

Sign in with `codex login` before you use the direct CLI review, and with `gh auth login --git-protocol ssh --skip-ssh-key` before an agent opens a pull request. GitHub's API takes no SSH key, so `gh` needs this sign-in of its own. Both sign-ins live on the `dev_persist` volume, so they survive a rebuild. With these options, Git keeps using the forwarded agent, and `gh` sets no credential helper and creates no SSH key. Antigravity CLI (`agy`) asks for its sign-in at its first start, and keeps it on the `dev_gemini` volume. [.agents/dev-containers.md](.agents/dev-containers.md) describes how the container keeps the state of each CLI. [The review skill](.agents/skills/adversarial-review/SKILL.md#reviewer-session) owns the dispatch.

**Git over SSH.**

- The container mounts your `~/.gitconfig` read-only. It mounts no SSH keys.
- Git over SSH uses the SSH agent that VS Code forwards from the host.
- Load your key into the host's agent, for example with `ssh-add`, before you open the container. Then check with `ssh-add -l` inside it.

**The default configuration.**

- It needs no `.env` file.
- It never mounts the real staging share, the browser profile or the production database. It does bind-mount the workspace and your `~/.gitconfig`.
- Whatever `.env` sets, it gets a throwaway `dev_staging` volume as its staging area, its own `dev_db` database volume and no browser profile.

**The REAL DATA configuration.** The second configuration, **youtube-collector (REAL DATA)** (`.devcontainer/real-data/`), is for sessions that deliberately need the real staging share and cookies. VS Code offers it when you reopen in the container.

- It mounts `ASSETS_DIR` as the staging area and `FIREFOX_PROFILE_DIR` read-only. It refuses to start unless both are set.
- It sets `COLLECTOR_REAL_DATA=1`.
- It keeps the development database.
- Opening it authorizes nothing. Tests must still use only test-owned storage, and each run against real YouTube needs separate authorization ([AGENTS.md](AGENTS.md#safety)).

<a id="save-antigravity-state"></a>**Before you rebuild an older container.** A container created before the `dev_gemini` volume existed keeps Antigravity CLI's sessions and sign-in in its own layer, and a rebuild deletes them. If `grep ' /home/ubuntu/.gemini ' /proc/mounts` prints nothing in the container, and `~/.gemini` exists, carry it over on `dev_persist`:

1. Close every Antigravity CLI session in the container.
2. Copy the directory into a private one, and check that the copy lists your conversations:

   ```sh
   install -d -m 700 ~/persist/gemini-backup && cp -a ~/.gemini ~/persist/gemini-backup/
   ls ~/persist/gemini-backup/.gemini/antigravity-cli/conversations
   ```

3. Rebuild the container. Before you start `agy`, restore the copy. The `chmod` is needed because `cp -a` also copies the old directory's mode:

   ```sh
   cp -a ~/persist/gemini-backup/.gemini/. ~/.gemini/ && chmod 700 ~/.gemini
   ```

4. Check that `agy` lists your conversations, also after a second rebuild. Then delete `~/persist/gemini-backup`, because it holds a sign-in.

Both configurations are the same Compose service, so a plain **Reopen in Container** reuses the existing container and its old mounts. To switch, first reopen the folder outside the container. Then run **Dev Containers: Rebuild and Reopen in Container**, and choose the configuration.

## Configuration

Compose reads these **interpolation** variables from your shell or from an optional, git-ignored `.env` file in the repository root.

| Variable | Default | Purpose |
| --- | --- | --- |
| `ASSETS_DIR` | `./assets` | Host directory bind-mounted as the staging area at `/workspaces/youtube-collector/assets`, by the service and the real-data dev container only. |
| `FIREFOX_PROFILE_DIR` | `firefox_profile` (named volume) | Host Firefox profile for yt-dlp cookies. See the notes below. |
| `APT_PROXY` | empty (none) | Optional apt caching proxy used during the image build. |
| `PYPI_PROXY` | empty (none) | Optional PyPI proxy for every PyPI package the image installs, including the dev container's dev tools. `scripts/update-dependencies.sh` still resolves against PyPI. |
| `BUILD_COMMON_CONTEXT` | pinned Git URL (`docker-build-common.git#v1.3.0`) | Shared build-helper source. See the notes below. |
| `COLLECTOR_PORT` | `8000` | Host port the service publishes on; the container listens on 8000. The service is unauthenticated, so publish it only on a trusted LAN. The dev containers publish no port. |

**`FIREFOX_PROFILE_DIR`.**

- Only the service and the real-data dev container mount the profile, and they mount it read-only.
- Set the variable to download private or age-gated videos.
- The cookies apply to media only. Captions are always fetched without them ([T39](tasks/open/T39.md)).

**`BUILD_COMMON_CONTEXT`.**

- A local clone avoids the fetch of that context.
- The build uses whatever the clone has checked out. Keep the clone at the tag that `docker-compose.yaml` pins.
- An older checkout can lack helpers that the Dockerfile calls. A newer checkout builds with untested helpers.
- Check the tag with `git -C <clone> describe --tags`.

**Volumes.**

- The `collector_db` named volume holds the service's SQLite database (`collector.sqlite3`). It is mounted at `/var/lib/youtube-collector`.
- `collector_db` lives in local Docker storage, not on the staging share. It survives container recreation, and `docker compose down -v` deletes it.
- The dev containers use `dev_db` instead and never mount `collector_db`.
- The dev containers also mount a `dev_persist` volume at `/home/ubuntu/persist`. It survives sessions and container rebuilds, and `docker compose down -v` deletes it too.
- `dev_persist` holds Claude Code's settings, history, memory and sign-in (`CLAUDE_CONFIG_DIR`, which also moves `~/.claude.json`). It also holds Codex's sessions and sign-in (`CODEX_HOME`), and the GitHub CLI's configuration and sign-in (`GH_CONFIG_DIR`).
- The dev containers also mount a `dev_gemini` volume at `/home/ubuntu/.gemini`. It holds Antigravity CLI's sessions, settings, and sign-in, because that CLI has no setting for the path. It lives as long as `dev_persist`.
- Both volumes hold sign-ins, so treat them like your home directory.
- Both volumes stay on one machine. Only the Git repository carries work between machines.

**Compose project names.**

- The Compose service sets no fixed container name.
- The service has the project name `youtube-collector-service`, from the `docker-compose.yaml` in the repository root.
- Both dev container configurations have the project name `youtube-collector`, from their override.
- Therefore a `docker compose up` or `down` in the repository root leaves the dev container alone.
- Leave `COMPOSE_PROJECT_NAME` unset. A value in your shell or in `.env` would override both names.

The service reads its **runtime settings** from the environment.

- `docker-compose.yaml` sets the paths, and passes the pacing variables and the retention variable through from `.env`.
- An empty or unset variable takes its default.
- An invalid value stops the service at startup, with a message that names the variable.

| Variable | Default | Purpose |
| --- | --- | --- |
| `COLLECTOR_STAGING_DIR` | required; Compose sets `/workspaces/youtube-collector/assets` | The staging area inside the container. It must contain the marker file `.youtube-collector-root`, which you create once at the root of the share; without it all work pauses (DESIGN 5.13). |
| `COLLECTOR_DATABASE` | `/var/lib/youtube-collector/collector.sqlite3` | The SQLite file, on the `collector_db` volume. |
| `COLLECTOR_SCRATCH_DIR` | `/var/cache/youtube-collector` | Container-local space on the `collector_scratch` volume, where media is downloaded and merged before its copy to the share. It needs room for the largest video. The service empties it at every start, and refuses to start if it is, contains or lies inside the staging directory, or holds the database. |
| `COLLECTOR_SLEEP_REQUESTS` | `0` | Seconds yt-dlp sleeps between requests during extraction. |
| `COLLECTOR_SLEEP_DOWNLOAD` | `0` | Seconds yt-dlp sleeps before each download, or the lower bound of a random range. |
| `COLLECTOR_MAX_SLEEP_DOWNLOAD` | unset | The upper bound of that range. |
| `COLLECTOR_JOB_RETENTION_DAYS` | `7` | Days a finished job stays readable. Expired jobs are deleted when the next job is submitted. |
| `COLLECTOR_HOST`, `COLLECTOR_PORT` | `0.0.0.0`, `8000` | Where the server listens inside the container; Compose does not pass these through. |
| `COLLECTOR_SHUTDOWN_GRACE` | `30` | Seconds that shutdown waits for the current download before it abandons the download. See the notes below. |

**`COLLECTOR_SHUTDOWN_GRACE`.**

- The wait does not stop the download. The download ends with the process, and restart recovery requeues it.
- Compose does not pass this variable through.
- Keep the service's `stop_grace_period` (45 s) above this value plus 5 s, so that normal shutdowns finish first.
- Change both values together in `docker-compose.yaml`.

## Running the service

1. Create the staging marker once: `touch <share>/.youtube-collector-root`.
2. Build and start the service from the repository root on the host. The dev container has no Docker.

```sh
docker compose build
docker compose up -d
curl http://localhost:8000/health   # 200 when the database, staging marker and worker are healthy, 503 otherwise
```

**Use.**

- The interactive API documentation is at `http://<host>:8000/docs`.
- Submit work with `POST /jobs/videos`, `/jobs/captions` or `/jobs/videos-with-captions`.
- Live streams that are still running are not supported. A `/live/<id>` URL is rejected, and any other URL of a running stream gives an `unavailable` failure. After the stream has ended, submit its watch URL.
- Follow a job by polling `GET /jobs/{id}`.
- Check errored tasks with `GET /failures`.
- `GET /health` reports the worker's current step in `activity`. A long download does not make the service unhealthy, but a copy to the share that stalls for 2 minutes does ([DESIGN 5.14](DESIGN.md#514-health)).
- [DESIGN section 6](DESIGN.md#6-http-api-summary) lists every endpoint.
- A running service downloads from YouTube with your cookies, so the decision to start it is yours. Agents need your authorization for each run ([AGENTS.md](AGENTS.md#safety)).

**Shutdown.**

- `docker compose stop` gives open requests up to 5 seconds. It then lets the current download finish for up to 30 seconds.
- An abandoned download restarts from scratch on the next start.
- This shutdown is graceful for normal operation, but it is not a guarantee. An exceptional stall, such as a blocked database operation, can keep the process alive until Docker kills it after the 45-second stop grace.
- Restart recovery applies in both cases.
- A download that has not finished when the process ends leaves its partial files in the scratch directory, which the next start empties. This holds for an abandoned download and for a killed process.
- The share receives a file only during its final copy. A process that ends during that copy leaves a hidden `.staging-*` directory on the share, with a partial copy.
- A restart does not remove such a directory, because other tools create them too. Delete them by hand while the service is stopped ([DESIGN 5.12](DESIGN.md#512-restart-recovery)).

**When the worker fails.**

- An error that the worker cannot handle, such as a database failure while it saves a result, makes the process exit with status 1 after 60 seconds. The log names the error.
- During those 60 seconds the API still answers, and `/health` answers 503 with `threads.worker` false.
- Docker then restarts the service. Restart recovery requeues the interrupted work, and a file that is already published counts as `existing`.
- An item or a playlist expansion that has been interrupted three times fails with an `internal` failure instead. Restarts with `docker compose restart` count too. Resubmit the job when the cause is fixed.
- A database that stays broken gives one restart about every minute. The log of each turn shows the cause ([DESIGN 5.12](DESIGN.md#512-restart-recovery)).

## Updating dependencies

- `pyproject.toml` declares the dependencies: runtime dependencies under `[project]`, and dev tools in the `dev` dependency group.
- `uv.lock` pins the full resolution. This includes the artifact hashes and the `pathlib-extensions` commit.
- The lock changes only through deliberate commands: `uv lock`, the update script below, or `uv add`. A rebuild of the container never changes it.

Refresh the lock from the dev container with the update script. The script locks, and then applies the new lock to the container's venv with `uv sync --locked`.

```sh
scripts/update-dependencies.sh                          # move every package to the newest version pyproject.toml allows
scripts/update-dependencies.sh yt-dlp                   # move only the named packages
scripts/update-dependencies.sh pathlib-extensions       # bump the git dependency to its latest commit
```

- yt-dlp breaks whenever YouTube changes, and it ships fixes often. `scripts/update-dependencies.sh yt-dlp` is the routine way to update it alone.
- To add a runtime dependency, use `uv add <package>`. To add a dev tool, use `uv add --group dev <package>`. Both update `pyproject.toml`, `uv.lock` and the venv together.
- The script selects no index, and the dev container configures none for uv, so the lock resolves against PyPI. A lock resolved through the mirror would record the mirror's URLs. A rebuild of the dev container then installs the new lock through the mirror.

After an update:

1. Review the `uv.lock` diff.
2. Run the gates under [Testing](#testing).
3. Commit `pyproject.toml` and `uv.lock` together.
4. Rebuild the image to deploy the new lock. The image installs only what the lock records.

## Testing

[WORKFLOW.md](WORKFLOW.md#validation-and-review) owns when the gates are required. [tests/README.md](tests/README.md) owns how tests are written. Run every gate with one command from the repository root:

```sh
scripts/run-gates.sh
```

It runs the gates in the order of [the script](scripts/run-gates.sh), the default script of [agent-workflow-common](.agents/README.md#run-gatessh) with the gates of its [Python guide](.agents/languages/python.md#gates), and stops at the first failure.

- `.agents/tools/sync.py --check` fails if a synced file differs from its release.
- `ruff check .` leaves out the synced files under `.agents/`.

The script takes no arguments. To pass pytest options, such as `-x` or `-q`, run the coverage gate on its own.

**The coverage gate.** The [Python guide](.agents/languages/python.md#check_coveragepy) describes it.

- It runs pytest. It requires at least 90% statement coverage and branch coverage, for every measured file and for the project.
- It refuses to run unless `youtube_collector` resolves to this tree's package, and unless its Python matches the version that `.python-version` pins. A pin of `3.14` accepts any 3.14.x.
- Without the version check, a dev container built before a Python upgrade would pass the suite on its old interpreter. Rebuild the container when the check fails.
- `COVERAGE_THRESHOLD` overrides the threshold with a number from 0 to 100 inclusive. An empty value keeps 90.
- pytest also keeps its configured aggregate floor of 80% (`--cov-fail-under` in `pyproject.toml`). A `COVERAGE_THRESHOLD` below 80 needs that floor lowered too.
- Pass only whole-suite options to the gate. Selected test paths cannot certify per-file coverage.
- Coverage measures the application package only. `agent-workflow-common` tests the synced tools.

**During development.**

- Tests run in random order through `pytest-randomly`. Reproduce an ordering failure with the printed `--randomly-seed=<seed>`.
- Use focused checks: `pytest --no-cov <paths>`. The option avoids the aggregate coverage failure that a partial selection causes.
- Inspect the per-file coverage and the warnings in the final run.

**A separate worktree.**

- Run the gates in the tree that is validated.
- In a separate git worktree, set `PYTHONPATH` to the worktree's root. A worktree that holds a frozen candidate for review is an example.
- Without that setting, the dev container's editable install supplies the main tree's package. The coverage gate then refuses to run, because it would measure the wrong files.

**Checks that need Docker.**

- The dev container has no Docker daemon. Image builds, container creation and runs of the service are therefore host checks.
- Record host checks in the host-check task, [T10](tasks/open/T10.md).
- `docker compose config` needs no daemon. To validate Compose changes in the dev container, do these steps:
  1. Download the standalone Compose binary for the session from the Compose GitHub release.
  2. Check the binary against the SHA-256 that the release publishes.
  3. Run it in a scratch copy of the repository without `.env`, with `COMPOSE_PROJECT_NAME` unset.

**The documentation check.** [WORKFLOW.md](WORKFLOW.md#validation-and-review) requires it for every change that touches a Markdown file, and `scripts/run-gates.sh` runs it too.

- Run `.agents/tools/check_docs.py` from the repository. It takes less than a second. [.agents/README.md](.agents/README.md#check_docspy) describes its checks.
- It checks every Markdown file in the working tree, untracked ones included.
- In `DESIGN.md`, `project-reviews.md` and the task files, it checks the style of changed lines only, as `agent-workflow.json` sets.
- A pass means that the local documentation references resolve. It does not mean that the documents agree with each other.

**The reference report.** It is optional. Use it before you rename or move a file or a heading.

- Run `.agents/tools/check_docs.py --references AGENTS.md` to list each line that links to that file or to one of its headings.
- Run `.agents/tools/check_docs.py --references 'WORKFLOW.md#safety'` to list only the links to that heading.
- Write the path from the root of the repository.
- The report runs no check. It lists Markdown links only, not paths in code or in plain text.

**Tool configuration.** `pyproject.toml` configures the tools.

- pytest rejects unregistered markers and unexpected passes of `xfail` tests.
- pytest turns every warning into a test failure. Assert an expected warning with `pytest.warns`.
- Ruff enforces pycodestyle (120-character lines), Pyflakes, import order, bugbear, pyupgrade and Google-style docstrings.
- mypy reports missing imports as errors.
- `pathlib_extensions` and `yt_dlp` ship no type information, so `pyproject.toml` gives them an `ignore_missing_imports` override.
- Tests are intentionally outside the mypy gate.

## Shared workflow

This repository holds a copy of a tagged release of [agent-workflow-common](https://github.com/liboyin/agent-workflow-common). The copy holds WORKFLOW.md, STYLE.md, the task rules, the skills under `.agents/skills/`, the language guides under `.agents/languages/`, the tools under `.agents/tools/`, `scripts/install-agent-clis.sh`, and `scripts/update-dependencies.sh`. [.agents/README.md](.agents/README.md) lists them and describes each tool. This project follows the [Python guide](.agents/languages/python.md) only.

- The `sync` object of `agent-workflow.json` records the release and a digest of each synced file. `.agents/tools/sync.py --check` compares the files with it, offline.
- Never edit a synced file, because the gates then fail. A change to one is made in `agent-workflow-common` and arrives with a new tag.
- The local files are AGENTS.md, the [review profile](.agents/review-profile.md), `tests/README.md`, DESIGN.md, the tasks, `scripts/run-gates.sh` and the other keys of `agent-workflow.json`.
- The creation hook clones nothing. No checkout of `agent-workflow-common` is needed, except to install a release from a local checkout.

**Update to a later tag.**

Follow the [update steps](.agents/conformance.md), which read each release's update steps in agent-workflow-common's `CHANGELOG.md`.

- `.agents/tools/sync.py . --ref <tag>` fetches the tag from GitHub, which needs network access.
- Pass the [review procedure](.agents/skills/adversarial-review/SKILL.md#procedure) on the branch before it lands.

**The reviewer.** `.agents/tools/dispatch.py` runs the Codex CLI. Sign in with `codex login` first.

- The [review skill](.agents/skills/adversarial-review/SKILL.md#reviewer-session) owns the dispatch. `agent-workflow.json` sets the reviewer's default model and effort, and a safety rule that the prompt states. `--model` and `--effort` replace the defaults for one run.
- To check the prompt without starting the reviewer, commit on a work branch, then run:

  ```sh
  python3 .agents/skills/adversarial-review/references/worktree_gates.py prepare ../review-check
  .agents/tools/dispatch.py --target ../review-check --record /tmp/review-check.md \
      --boundary tasks/closed/<ID>.md --purpose 'Check the configuration.' --dry-run
  python3 .agents/skills/adversarial-review/references/worktree_gates.py remove ../review-check
  ```

- `prepare` runs `scripts/run-gates.sh` on the branch's tip before it creates the worktree. The dry run prints the prompt and runs no command of the Codex CLI, so it leaves the login unchecked.
