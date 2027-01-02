# The shared workflow

This file describes the shared tools, the shared scripts and their configuration. It is synced from [agent-workflow-common](https://github.com/liboyin/agent-workflow-common) at the release that `agent-workflow.json` records, so do not edit it in a project. [WORKFLOW.md](../WORKFLOW.md) owns the rules that use these tools.

- For installing, updating, and conforming to a release, read [conformance.md](conformance.md).
- For dev-container GitHub CLI login persistence (default) and optional agent CLI installation, read [dev-containers.md](dev-containers.md).
- For each tool's full options and exit statuses, run `<tool> --help`.

## Synced files

`.agents/tools/sync.py` installs these files from a release, and the `sync` object of `agent-workflow.json` records each one:

- `WORKFLOW.md`, `STYLE.md` and `tasks/README.md`.
- The three skills under `.agents/skills/`: `adversarial-review` (with its references, `mutate.py` and `worktree_gates.py`), `grouped-task-execution` and `project-review`.
- The [language guides](#language-guides) under `.agents/languages/`: `python.md`, `swift.md` and `typescript.md`.
- This file, [conformance.md](conformance.md), [dev-containers.md](dev-containers.md), and the tools under `.agents/tools/`: `common.py`, `conformance.py`, `sync.py`, `check_docs.py`, `close_task.py`, `relink.py`, `dispatch.py`, and `check_coverage.py`.
- `scripts/install-agent-clis.sh` and `scripts/update-dependencies.sh`.

A project keeps its own rules in files that a sync never touches: AGENTS.md, `.agents/review-profile.md`, `tests/README.md`, DESIGN.md, the tasks, `scripts/run-gates.sh`, and its own objects in `agent-workflow.json`.

## Python versions

All tools and scripts target Linux and macOS on a filesystem that preserves POSIX execute bits, such as ext4, Btrfs, APFS or the OverlayFS of a Docker container. Windows and mounts without POSIX execute-bit support are not supported.

| File | Minimum Python | Runs on |
|---|---|---|
| `.agents/tools/common.py`, `conformance.py`, `sync.py`, `check_docs.py`, `close_task.py`, `relink.py`, `dispatch.py` | 3.9, standard library only | Any Python, including the one that Xcode provides on macOS |
| `worktree_gates.py` | 3.9, standard library only | Any Python |
| `.agents/tools/check_coverage.py` | 3.11, with pytest and pytest-cov | The project's Python |
| `mutate.py` | 3.11, with pytest, pytest-cov and pytest-randomly | The project's Python |

Python 3.9 stays supported for host tools because Xcode provides it on macOS, where `/usr/bin/python3` runs it.

## Language guides

The `languages` list of `agent-workflow.json` names the languages of the project. Each one has a guide, which holds its setup, its gate commands, its coverage metrics and its mutation testing:

- `python`: [languages/python.md](languages/python.md).
- `swift`: [languages/swift.md](languages/swift.md).
- `typescript`: [languages/typescript.md](languages/typescript.md), which covers JavaScript too.

Every release installs every guide, and an agent reads only the guides of the listed languages. A project in several languages follows each of their guides, such as a Python backend with a JavaScript frontend. List a language if the project's gates measure its code. A helper script in another language needs no entry.

## Configuration

A project configures the tools in `agent-workflow.json`, at the root of its repository. Each tool reads only its own part. Every key is optional, except the reviewer's model and effort and, for a Python project, the package.

```json
{
  "languages": ["python"],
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
  },
  "conformance": {
    "skip": {"todo-sections": "This project keeps its tasks in an issue tracker."}
  }
}
```

- `languages` lists the project's languages: `python`, `swift` and `typescript`, each at most once. The default is `["python"]`. An unknown language or an empty list fails `sync.py --check`.
- `package` names the application package of a Python project. It equals the `pyproject.toml` project name with dashes replaced by underscores, and `check_coverage.py` refuses a key that differs.
- `check_docs.changed_lines_only` lists path prefixes of the files whose style is checked on changed lines only. The default is none.
- A line whose only change is a link destination (or a filename label changed by `relink.py`) does not count as changed.
- `check_docs.tasks.id` is a regular expression matching a whole task ID. The default is `T\d+`.
- `check_docs.tasks.title_separators` lists each text that may follow the ID in a task title. The default is `:`.
- `check_docs.tasks.exempt` lists the task files that the task rules skip. The default is none.
- `dispatch.model` and `dispatch.effort` name the reviewer's model and reasoning effort. Both are required and must not be blank.
- `dispatch.skill` is the review skill path relative to the root (default shown).
- `dispatch.safety` is a project rule that the first prompt states. The default is none.
- `worktree_gates.local_only` lists root-relative paths (and directories, with or without a trailing slash) whose local edits `prepare` allows. The default is none.
- `conformance.skip` maps each [conformance rule](conformance.md#the-conformance-rules) that the project skips to a non-blank reason. The default is none.
- `sync` is the manifest that `sync.py` writes. Never edit it by hand.
- Any other top-level key, such as a misspelled one, fails `sync.py --check`.

## common.py

`.agents/tools/common.py` is a standard-library helper module shared by the other tools. It provides Git execution with hook isolation, JSON configuration loading, parent-symlink checks, coverage arithmetic, checkout permissions, and atomic file replacement. It has no CLI.

## sync.py

`sync.py` installs a release into a project, checks synced files against the manifest offline, and runs the [conformance rules](conformance.md#the-conformance-rules). Run `.agents/tools/sync.py --help` for full details.

```sh
.agents/tools/sync.py --check                 # the gate: run from the project's root
.agents/tools/sync.py PROJECT --ref v1.2.3    # install a release from GitHub
.agents/tools/sync.py PROJECT --source ../agent-workflow-common --ref v1.2.3  # install a tag from that checkout
```

- The [shared workflow release policy](../WORKFLOW.md#shared-workflow-releases) covers project installs.
- Pass `--source <checkout>` without `--ref` only in a disposable checkout to test an unreleased `HEAD`.
- `--check` reads only the working tree's files and `agent-workflow.json` offline, with no Git calls.
- An install checks all managed paths before writing, refuses uncommitted, untracked, ignored, or redirected paths, and replaces tracked unchanged files.
- It sees only changes that `git status` reports, so clear any `--assume-unchanged` or `--skip-worktree` flags (`git ls-files -v`) before syncing.
- After an install, it lists tracked files that still name any removed file and prints the `CHANGELOG.md` sections since the previous release.

## check_docs.py

`.agents/tools/check_docs.py` checks relative links (including exact case for Linux compatibility), heading and HTML anchors, `tasks/` against `tasks/TODO.md`, and the mechanical style rules of `STYLE.md`. Run `.agents/tools/check_docs.py --help` for options.

- For `changed_lines_only` files, `--base COMMIT` (default `$CHECK_DOCS_BASE` if set, else `HEAD`) keeps committed branch edits in scope.
- `worktree_gates.py prepare` sets `CHECK_DOCS_BASE` automatically, and CI jobs for projects with `changed_lines_only` should set it to the pull request base.
- `--references TARGET` runs no check and lists each line linking to a root-relative file, directory, or `FILE#heading`.

## close_task.py

`.agents/tools/close_task.py <ID>` performs the mechanical steps of [closing a task](../tasks/README.md#close-a-task). Run `.agents/tools/close_task.py --help` for refusal conditions.

- It moves `tasks/open/<ID>.md` to `tasks/closed/<ID>.md`, removes its index line from `tasks/TODO.md`, and rewrites affected links outside code.
- It stages nothing, so stage both move paths and every edited file it prints before running `check_docs.py`.

## relink.py

`.agents/tools/relink.py OLD NEW` repoints every relative Markdown link targeting `OLD` to `NEW` (each a root-relative `PATH` or `PATH#fragment`). Run `.agents/tools/relink.py --help` for details.

- A label that is exactly the old file's name updates to the new file's name.
- `check_docs.py` ignores those destination and filename-label rewrites on `changed_lines_only` lines.
- It writes atomically and keeps each file's permissions.

## dispatch.py

`.agents/tools/dispatch.py` writes the reviewer prompt from a prepared worktree, runs `worktree_gates.py start`, invokes the Codex CLI, verifies the worktree again afterwards, and prints `REVIEWER`, `SESSION`, the report, and a `FINISH` command. Run `.agents/tools/dispatch.py --help` for mode flags and exit statuses.

- It runs the Codex CLI with `--dangerously-bypass-approvals-and-sandbox` and closed stdin. Use it only where the user accepts that.
- Never run `finish` on a `Review blocked` verdict.
- `--model` and `--effort` override `agent-workflow.json` for one run. Repeat them on follow-ups.
- `--dry-run` verifies an unfinished worktree and prints the prompt without calling `start` or `codex`.

## The review tools

The [review skill](skills/adversarial-review/SKILL.md) says when to use each tool, and `--help` documents its arguments.

- [mutate.py](skills/adversarial-review/references/mutate.py) runs focused tests (`--tests`, optional `--workers N`) or mutant batches (`--jobs`, `-x` per mutant) in isolated scratch copies.
  - It checks application import provenance while ignoring the active virtual environment.
  - It warns without refusing on uncommitted tracked edits and on `TypeError` or `AttributeError` starting in the mutated file.
  - Non-unique mutants read `STALE` while the rest run, and each run's process group is killed on exit, timeout, or runner death.
- [worktree_gates.py](skills/adversarial-review/references/worktree_gates.py) manages committed-candidate reviews across `prepare`, `verify`, `start`, `finish`, `land`, and `remove`.
  - `prepare` gates the tip in a temporary worktree with `CHECK_DOCS_BASE` and creates the reviewer worktree.
  - `land` checks sole-parent append-only evidence records, runs the evidence commit's `check_docs.py`, fast-forwards the target branch, and optionally `--remove`s a clean reviewer worktree.

## Project scripts

A project keeps its scripts in `scripts/`. Each repository script changes into the repository root first with `CDPATH` cleared, so it runs from any working directory.

- `scripts/run-gates.sh` is the project's own gate command, described in [run-gates.sh](#run-gatessh).
- `scripts/update-dependencies.sh` is synced, and the [Python guide](languages/python.md#updating-dependencies) describes it. A project without Python leaves it unused.
- `scripts/install-agent-clis.sh` is synced and opt-in at the user's request, as [dev-containers.md](dev-containers.md#install-agent-clissh) describes. It uses no file of the repository, so it changes no directory.
- A project MAY add its own scripts there.

## run-gates.sh

`scripts/run-gates.sh` is the project's one gate command, under the rules in [WORKFLOW.md](../WORKFLOW.md#validation-and-review). The project owns it, and a sync never touches it. Every project's script starts like this:

```sh
#! /bin/bash
# The gates: CI, the main agent and the review procedure run this script and nothing else.
set -euo pipefail
CDPATH= cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
.agents/tools/sync.py --check
.agents/tools/check_docs.py
```

- Then add the commands of the Gates section of each [language guide](#language-guides) that the project lists.
- A project MAY add gates. It MUST keep `sync.py --check` as the first gate. AGENTS.md names only what the project adds to this script or changes in it.

### Check GitHub CI

On projects using GitHub Actions, agents can use `gh pr checks <PR>` to see the latest checks for a pull request. To find the latest run of a workflow for a specific pushed commit, use its full SHA and workflow filename:

```sh
gh run list --workflow <workflow-file> --commit <sha> --limit 1 --json databaseId,headSha,status,conclusion,url
gh run view <run-id> --json jobs,url
```

If the run succeeded for the revision and jobs you need, cite its URL instead of repeating those checks just to learn their status. A pending run can be checked again. A missing run gives no evidence for that commit.
