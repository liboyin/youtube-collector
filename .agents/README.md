# The shared workflow

This file describes the shared tools, the shared scripts and their configuration. It is synced from [agent-workflow-common](https://github.com/liboyin/agent-workflow-common) at the release that `agent-workflow.json` records, so do not edit it in a project. [WORKFLOW.md](../WORKFLOW.md) owns the rules that use these tools.

## Synced files

`.agents/tools/sync.py` installs these files from a release, and the `sync` object of `agent-workflow.json` records each one:

- `WORKFLOW.md`, `STYLE.md` and `tasks/README.md`.
- The three skills under `.agents/skills/`: `adversarial-review` (with its references, `mutate.py` and `worktree_gates.py`), `grouped-task-execution` and `project-review`.
- This file and the tools under `.agents/tools/`: `common.py`, `sync.py`, `check_docs.py`, `close_task.py`, `dispatch.py` and `check_coverage.py`.
- `scripts/update-dependencies.sh`.

A project keeps its own rules in files that a sync never touches: AGENTS.md, `.agents/review-profile.md`, `tests/README.md`, DESIGN.md, the tasks, `scripts/run-gates.sh`, and its own objects in `agent-workflow.json`.

## Python versions

All tools and scripts target Linux and macOS on a filesystem that preserves POSIX execute bits, such as ext4, Btrfs, APFS or the OverlayFS of a Docker container. Windows and mounts without POSIX execute-bit support are not supported.

| File | Minimum Python | Runs on |
|---|---|---|
| `.agents/tools/common.py`, `sync.py`, `check_docs.py`, `close_task.py`, `dispatch.py` | 3.9, standard library only | Any Python, including the one that macOS 27 Golden Gate provides |
| `worktree_gates.py` | 3.9, standard library only | Any Python |
| `.agents/tools/check_coverage.py` | 3.11, with pytest and pytest-cov | The project's Python |
| `mutate.py` | 3.11, with pytest, pytest-cov and pytest-randomly | The project's Python |

Python 3.9 stays supported for host tools because macOS 27 Golden Gate provides it.

## Configuration

A project configures the tools in `agent-workflow.json`, at the root of its repository. Each tool reads only its own part. Every key is optional, except the reviewer's model and effort and, for the review tools, the package.

```json
{
  "package": "my_app",
  "check_docs": {
    "changed_lines_only": ["DESIGN.md", "tasks/closed/"],
    "tasks": {
      "id": "(?:T|NB)\\d+",
      "title_separators": [":", " —"],
      "exempt": ["tasks/closed/an-old-record.md"]
    }
  },
  "dispatch": {
    "model": "gpt-6.2-sol",
    "effort": "high",
    "skill": ".agents/skills/adversarial-review/SKILL.md",
    "safety": "Never contact the live service, and never read .env."
  },
  "worktree_gates": {
    "local_only": [".devcontainer/docker-compose.devcontainer.yaml"]
  }
}
```

- `package` names the application package. `mutate.py` checks that its modules come from the scratch copy. It equals the `pyproject.toml` project name with dashes replaced by underscores, and `check_coverage.py` refuses a key that differs.
- `check_docs.changed_lines_only` lists path prefixes of the files whose style is checked on changed lines only. The default is none.
- A line whose only change is a link destination does not count as changed. Repointing the links to a moved file then brings no old text into scope.
- `check_docs.tasks.id` is a regular expression that matches a whole task ID. The default is `T\d+`.
- `check_docs.tasks.title_separators` lists each text that may follow the ID in the title of a task file. The default is a colon.
- `check_docs.tasks.exempt` lists the task files that the task rules skip. The default is none.
- `dispatch.model` and `dispatch.effort` name the reviewer's model and reasoning effort. Both are required and must not be blank, because no tool or skill names a model.
- `dispatch.skill` is the review skill that the reviewer reads, relative to the root. The example shows the default.
- `dispatch.safety` is a project rule that the first prompt states. The default is none.
- `worktree_gates.local_only` lists the paths whose local changes the review's preparation accepts, such as a file that must never be committed. An entry also covers the paths below it, with or without a trailing slash. The default is none. Where it can, a project moves such content into an ignored file instead.
- `sync` is the manifest that `sync.py` writes. Never edit it by hand.

## common.py

`.agents/tools/common.py` is a standard-library helper module shared by the other tools. It provides Git execution with hook isolation, JSON configuration loading, parent-symlink checks, checkout permission calculation and atomic file replacement. It has no CLI.

## sync.py

`sync.py` installs a release into a project, and checks that a project's synced files match their release.

```sh
.agents/tools/sync.py --check                 # the gate: run from the project's root
.agents/tools/sync.py PROJECT --ref v5.3.0    # install a release from GitHub
.agents/tools/sync.py PROJECT --source ../agent-workflow-common --ref v5.3.0  # install a tag from that checkout
```

The [shared workflow release policy](../WORKFLOW.md#shared-workflow-releases) covers project installs. To test an unreleased candidate in a disposable checkout, pass `--source ../agent-workflow-common` without `--ref`. The installer uses the source checkout's committed `HEAD` and reports that choice.

- `--check` compares the working files with the manifest in the working tree's `agent-workflow.json`. It needs no network and no checkout of `agent-workflow-common`.
- It does not ask Git whether the manifest or the synced files are committed. CI and `worktree_gates.py prepare` run it on a checkout of a commit, which settles that.
- It fails if a synced file was edited, removed or replaced, if its mode changed, or if the manifest no longer matches its version.
- An install fetches the release into a temporary bare repository with no Git template. Git reads none of the caller's system or global configuration there, so no hook runs. The fetch takes a proxy or a CA certificate only from the environment, such as `https_proxy` or `GIT_SSL_CAINFO`.
- An install reads each file from the release's Git objects, so the bytes are exactly the release's. Like a Git checkout, it applies the umask to each file's mode.
- It removes each file that the previous release synced and the new one dropped. It refuses a previous manifest that no longer matches its digest, because that manifest decides the removals.
- It never touches a file outside the release and the previous manifest.
- Every safety check runs before the first write.
  - It refuses uncommitted changes in managed paths or `agent-workflow.json`, and an untracked or ignored file at a path that the release manages.
  - It refuses a symlink or non-regular file at a managed path, a symlink or non-directory parent, and a parent that is another Git repository, such as a submodule.
  - It sees only the changes that `git status` reports. It replaces an edit that Git hides, and Git then holds no copy of that edit.
- Before an install, find hidden edits at managed paths. `git ls-files -v` marks a path under `git update-index --assume-unchanged` with a lowercase letter, and one under `--skip-worktree` with `S`. Clear the flag, then commit or discard the edit.
- It replaces a tracked, unchanged file at a path that the release newly manages, such as a project's old copy at the first sync.
- `agent-workflow.json` must be a regular file, not a symlink. An install keeps its permissions.
- A relative `--source` path is resolved from the current directory.
- It prints what it added, replaced and removed. Review the diff, run the gates, and commit the files with `agent-workflow.json`.
- For each file that it removed, it lists the tracked files that still contain the removed file's name. The synced files and `agent-workflow.json` are left out. The list can name a moved script in a build or CI file.
- It then prints each section of the release's `CHANGELOG.md` after the previously installed version, up to the new one. A first install prints none. These reports only read, and a failed search does not change the exit status.
- The exit status is 0 on success, 1 when `--check` finds a difference, and 2 when the command cannot run.

## Update to a release

This file describes the release that the project has installed, not the one that it moves to. Follow the instructions of the destination tag, at `https://github.com/liboyin/agent-workflow-common/blob/<tag>/.agents/README.md`.

1. Read the update steps of each release after the installed one, in `CHANGELOG.md` at the destination tag. Note each local file and each key of `agent-workflow.json` that they name.
2. On a work branch, with a clean working tree in the paths that the release manages, run `.agents/tools/sync.py . --ref <tag>`.
3. Review the diff, and make the local changes that the update steps name.
4. Update each reference to a moved or removed file, including those that `sync.py` lists. Search the project for each path that the update steps move, such as in `.dockerignore`, CI and container files.
5. Run `.agents/tools/check_docs.py` and `scripts/run-gates.sh`. Commit the update as one change, under the rules of [WORKFLOW.md](../WORKFLOW.md#validation-and-review).

## check_docs.py

Run `.agents/tools/check_docs.py` from a repository.

- It checks that each relative link resolves inside the repository. Each anchor must be a heading or an HTML anchor tag, such as `<a id="d54"></a>`, in its target.
- It checks the task files under `tasks/open/` and `tasks/closed/` against the index in `tasks/TODO.md`.
- It checks the style rules that need no judgment: sentence length, paragraph length, semicolons, alternatives joined by a slash, and one source line for each paragraph.
- Pass `--base COMMIT` to diff `changed_lines_only` files against `COMMIT` instead of `HEAD`, so committed edits in a branch stay in scope.
- Without `--base`, the base is `CHECK_DOCS_BASE` if it is set and not empty, and otherwise `HEAD`. `worktree_gates.py prepare` sets it to the candidate's base when it runs `scripts/run-gates.sh`, so the gates check every committed line of the range.
- A project with `changed_lines_only` sets `CHECK_DOCS_BASE` in its CI job too, such as to the base commit of a pull request, in a checkout whose history holds that commit. Without it, CI checks only a clean checkout against `HEAD`, which leaves its committed lines out of the style check.
- It prints each problem as `path:line: rule: message`.
- When a style rule flags a file under `changed_lines_only`, it also prints, on standard error, how to fix it: a touched line is checked whole, so split or rewrite its paragraph in the same change.
- The exit status is 0 without problems, 1 with problems, and 2 if the check cannot run.

`check_docs.py --references TARGET` runs no check. It lists each line that links to a file, a directory or a `FILE#heading`.

## close_task.py

`.agents/tools/close_task.py <ID>` does the mechanical steps of [closing a task](../tasks/README.md#close-a-task).

- It moves `tasks/open/<ID>.md` to `tasks/closed/<ID>.md` with `git mv` first, so a failed move edits nothing. It then removes the task's line from the index of `tasks/TODO.md`.
- It rewrites each relative link that the move changed: in the record, and in every other Markdown file that links to it. A link in code keeps its text, and a link keeps its fragment. It skips a file below a symlink.
- It refuses an ID that is not a task ID, a task with no open file, a task that is already closed, and an index that is a symlink or lies below one. A refusal changes nothing.
- It prints each file that it changed, and what is left: the Outcome line, the record's sections and the documents that the task made stale.
- The exit status is 0 when the file moved, and 2 when a check refused or Git failed.

## dispatch.py

`.agents/tools/dispatch.py` writes the reviewer's prompt, runs the Codex CLI with closed standard input, and prints the session ID and the report.

- `--target` names the reviewer worktree that `worktree_gates.py prepare` made. The tool runs `worktree_gates.py verify` on it first. The configuration, the prompt and the reviewer's working directory use the root that it prints.
- The prompt names the base and the tip of the worktree's record. It also tells the reviewer not to rerun passing gates or hash-matched mutation evidence without a specific failure hypothesis.
- A first assessment needs `--record`, `--log`, `--boundary` and `--purpose`.
- A task group passes `--boundary` once for each task, and the prompt names every boundary.
- A follow-up needs `--record`, `--log`, `--resume SESSION` and `--delta`, and a worktree that `prepare --previous` made. The prompt names the delta as the diff from the previous tip of the record to the new tip.
- The tool runs `worktree_gates.py start` immediately before the CLI. After a report, it runs `verify` again, and refuses a root, a base or a tip that differs from the prompt's.
- The tool never reads the verdict and never runs `finish`. It prints the `finish` command for the worktree on a `FINISH` line.
- The main agent runs that command only after a verdict that assesses the candidate. After `Review blocked`, the worktree stays unmarked, so no follow-up starts from it.
- The exit status is the CLI's status. It is 1 for a run without a report, and for a worktree that changed during the review.
- It is 2 for an invalid, changed or finished reviewer worktree, a follow-up without a previous tip, a missing CLI, a missing login or an invalid configuration.
- The tool runs the CLI with `--dangerously-bypass-approvals-and-sandbox`. Use it only where the user accepts that.
- `--dry-run` prints the prompt of a first assessment or a follow-up, and exits 0. It runs `verify --unfinished` and reads the configuration, so it also refuses a finished worktree, but it never runs `start` or any command of the Codex CLI.
- Conflicting mode flags, such as `--resume` with `--boundary`, `--purpose` or `--scope`, or `--delta` without `--resume`, stop with exit 2.
- A dry run marks nothing and needs no `--log`. It leaves the login unchecked, so a real dispatch can still stop at the login check.

## The review tools

The [review skill](skills/adversarial-review/SKILL.md) says when to use them. Each one's `--help` text describes its arguments.

- [mutate.py](skills/adversarial-review/references/mutate.py) runs tests and mutants in isolated scratch copies, and checks that application modules came from the copy. It ignores third-party dependencies in the active virtual environment so an in-repo `.venv` works. Mutant batches run up to `--jobs` workers in parallel (default up to 4) and stop pytest on the first failure (`-x`), while focused `--tests` runs accept `--workers N` (such as `auto`) for pytest-xdist. Each run clones the candidate with copy-on-write reflinks when supported, and evidence stays in mutant order. Each pytest process runs in a process group of its own, which the tool kills when the run ends or times out. A watcher process in that group kills it when the tool itself dies, such as when a harness kills the tool's group. A process that starts its own session or process group escapes this.
  - A mutant whose old text no longer occurs exactly once reads `STALE` in `mutate.py`'s evidence and does not run. The other mutants still run, and the batch fails.
- [worktree_gates.py](skills/adversarial-review/references/worktree_gates.py) prepares a committed candidate for review and lands it.
  - `prepare PATH [--base COMMIT] [--previous EARLIER_PATH]` refuses uncommitted work outside `worktree_gates.local_only`. It runs `scripts/run-gates.sh` on the tip in a temporary worktree, with `CHECK_DOCS_BASE` set to the base, and then creates the reviewer worktree at `PATH`. The base defaults to the merge base with the branch `main`.
  - For a follow-up, `--previous` names the reviewer worktree of the previous assessment. Its review must be finished, and its tip must be a strict ancestor of the new tip. Both preparations must have the same base. A changed base needs a full assessment.
  - `verify PATH [--unfinished]` checks that the reviewer worktree is still a clean checkout of the gated tip at its recorded root. A change of a file's executable mode counts, even where Git configures `core.filemode` off, assuming a POSIX filesystem that preserves execute bits. With `--unfinished`, it also refuses a finished worktree. It prints the root, the base, the tip and, for a follow-up, the previous tip.
  - `start PATH` refuses a finished reviewer worktree. For a new assessment, prepare a fresh worktree. It verifies the worktree immediately before the reviewer starts, and marks it as started.
  - `finish PATH --root ROOT --base BASE --tip TIP` verifies a started worktree against the values that `start` printed, and marks it as reviewed.
  - `land PATH COMMIT --record RECORD... [--remove]` takes the base and the tip from the final reviewer worktree, which `finish` marked. The commit's sole parent must be that tip, and it may only append evidence to each record, a `tasks/closed/<ID>.md`. With `--remove`, it also removes that worktree after verifying it holds no ignored files.
  - `land` fast-forwards the destination from the exact reviewed base. It refuses a branch that a worktree has checked out, and names that worktree. Switch it to another branch, such as the work branch, first. Git also refuses a branch during a rebase. A retry at the same evidence commit succeeds because the branch already points there.
  - `remove PATH` removes a reviewer worktree that passes `verify`. It refuses one with an ignored file, which could be someone's only copy.

## Project scripts

A project keeps its scripts in `scripts/`. Each one changes into the root of the repository first, so it runs from any working directory. It clears `CDPATH` for that `cd`, because an exported `CDPATH` would resolve the relative `scripts/..` elsewhere.

- `scripts/run-gates.sh` is the project's own gate command, which the next section describes.
- `scripts/update-dependencies.sh` is synced, and [Updating dependencies](#updating-dependencies) describes it.
- A project MAY add its own scripts there.

## run-gates.sh

`scripts/run-gates.sh` is the project's one gate command, under the rules in [WORKFLOW.md](../WORKFLOW.md#validation-and-review). The project owns it, and a sync never touches it. This is the default script of a Python project:

```sh
#! /bin/bash
# The gates: CI, the main agent and the review procedure run this script and nothing else.
set -euo pipefail
CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
.agents/tools/sync.py --check
.agents/tools/check_docs.py
ruff check .
mypy <package>
.agents/tools/check_coverage.py
```

- Replace `<package>` with the `package` key of `agent-workflow.json`.
- A project MAY add gates. It MUST keep `sync.py --check`, and AGENTS.md says what the script runs.

### Check GitHub CI

On projects using GitHub Actions, agents can use `gh pr checks <PR>` to see the latest checks for a pull request. To find the latest run of a workflow for a specific pushed commit, use its full SHA and workflow filename:

```sh
gh run list --workflow <workflow-file> --commit <sha> --limit 1 --json databaseId,headSha,status,conclusion,url
gh run view <run-id> --json jobs,url
```

If the run succeeded for the revision and jobs you need, cite its URL instead of repeating those checks just to learn their status. A pending run can be checked again. A missing run gives no evidence for that commit.

## check_coverage.py

`.agents/tools/check_coverage.py [pytest options...]` runs `sys.executable -m pytest` from the project's root and enforces the coverage policy.

- Statement coverage and branch coverage must each reach the threshold, for every measured file and for the project. The default is 90.
- `COVERAGE_THRESHOLD` sets another threshold, from 0 to 100, for a project whose existing coverage is lower. pytest's own `--cov-fail-under`, where a project sets it, still floors the total, so lower both together.
- It refuses a running Python interpreter that does not match `.python-version`.
- It derives the package from the `pyproject.toml` project name, with dashes replaced by underscores. It refuses a package that resolves outside the working directory.
- If `agent-workflow.json` has a `package` key, the key must name the same package. The gate refuses a different key, a symlink and a file that is not a JSON object, before pytest runs.
- It refuses a report without branch data. Set `branch = true` under `[tool.coverage.run]`.
- It always measures the package: it passes `--cov=<package>` to pytest, and the sources that the project's own options name stay measured too.
- It fails when the report lacks a module of the package. A bare `--cov`, an `omit` pattern or `--cov-reset` can drop one, and so can a directory of the package without `__init__.py`.
- It refuses a symlinked directory in the package, a symlink whose target it cannot inspect, and a directory of the package that it cannot list. A module there could go unmeasured.
- Pass pytest options, not test paths. A selection of tests makes the per-file check meaningless.

## Updating dependencies

`pyproject.toml` declares the dependencies, and `uv.lock` pins the full resolution. The lock changes only through deliberate commands: `uv lock`, `scripts/update-dependencies.sh` or `uv add`.

```sh
scripts/update-dependencies.sh             # move every package to the newest version pyproject.toml allows
scripts/update-dependencies.sh requests    # move only the named packages
```

- The script locks, and then applies the new lock to the venv with `uv sync --locked`.
- It selects no index. uv's own settings, such as `UV_DEFAULT_INDEX`, `uv.toml` and `[tool.uv]` in `pyproject.toml`, choose where the lock resolves.
- A lock resolved through a mirror records the mirror's URLs. A project that needs a direct connection to PyPI keeps the mirror out of uv's settings when it runs the script.
- After an update, review the `uv.lock` diff, run the gates, and commit `pyproject.toml` and `uv.lock` together.
