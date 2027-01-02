# Conform to the release

This file owns what a project does to install a release, to update to one and to conform to it. It is synced from [agent-workflow-common](https://github.com/liboyin/agent-workflow-common) at the release that `agent-workflow.json` records, so do not edit it in a project. Before an update, read this file at the destination tag, at `https://github.com/liboyin/agent-workflow-common/blob/<tag>/.agents/conformance.md`.

## Install or update

1. On a work branch, with a clean working tree in the paths that the release manages, run `.agents/tools/sync.py . --ref <tag>`. A first install has no `sync.py` yet. It runs one from a disposable checkout of the tag, and names the project. The fetch names the tag's full reference, so a branch of the same name cannot stand in for it. The subshell stops at the first failure, because an empty `bootstrap` would make Git act on the project itself:

   ```sh
   (
       set -eu
       : "${TAG:?set TAG to the release tag}"
       bootstrap="$(mktemp -d)"
       git -C "$bootstrap" init --quiet
       git -C "$bootstrap" fetch --quiet --depth 1 https://github.com/liboyin/agent-workflow-common.git "refs/tags/$TAG:refs/tags/$TAG"
       git -C "$bootstrap" -c advice.detachedHead=false checkout --quiet "refs/tags/$TAG"
       "$bootstrap/.agents/tools/sync.py" . --ref "$TAG"
       rm -rf "$bootstrap"
   )
   ```
2. Run `.agents/tools/sync.py --check`. Fix each problem of a conformance rule that it reports.
3. Work through the [checklist](#the-checklist). An update after a long gap takes it whole. A short update MAY take only the items that the update steps of `CHANGELOG.md` cite.
4. Run `.agents/tools/check_docs.py` and `scripts/run-gates.sh`. Commit the change as one change, under the rules of [WORKFLOW.md](../WORKFLOW.md#validation-and-review).

## The conformance rules

`sync.py --check` runs the rules of `.agents/tools/conformance.py` on the project's own files, after it checks the synced files. Each rule checks the end state that the installed release requires, so its result does not depend on the version that the project held before.

- `gate-script`: `scripts/run-gates.sh` is a regular executable file. Its first command is `.agents/tools/sync.py --check`, on a line of its own, after only the preamble of the default script. That preamble is a Bash shebang without options, comments, blank lines, the required `set -euo pipefail` line and the default `cd` line. No other `set` line may come first, so a failed check always stops the script. A static reading cannot tell in general whether another line of a shell script runs, so a project with another form skips the rule with a reason.
- `todo-sections`: `tasks/TODO.md` has the headings `## Open tasks` and `## Deferred findings`, outside code.
- `agents-link`: AGENTS.md links to WORKFLOW.md, outside code.
- `retired-paths`: AGENTS.md, README.md, `.dockerignore`, `Dockerfile`, the workflows under `.github/workflows/` and the files directly in `.devcontainer/` name no path that a release retired, and clone no agent-workflow-common. In a project that lists `swift`, `check-coverage.sh` is no retired path, because it can be the project's own gate. Each problem names the line and the current path. The rule never opens an environment file there, such as `.env`, `.env.local` or `dev.env`.

Each problem names its rule and its fix. A project skips a rule only in `agent-workflow.json`, with its reason, as [Configuration](README.md#configuration) shows. The rules read only the files that they name, and run no Git command. A file that is a symlink, or lies below one, counts as missing.

## The checklist

These items need judgment, so no rule checks them. Each change to them adds a line to the update steps that cite the item by its number.

1. **AGENTS.md** keeps only the project's own sections, as the template of agent-workflow-common shows. They name the environment, the further documents, the public interfaces and the external services that no test reaches. Each section is a heading, as in the template, so a link to one, such as `AGENTS.md#safety`, resolves.
2. **AGENTS.md** also names the high-impact invariants, the user's acceptance of unsandboxed dispatch, the host data, and the actions that need the user's authorization. It names no main harness, because that is the [harness of the current conversation](../WORKFLOW.md#scope-and-decisions). Its Gates line names only what the project adds to the default script or changes in it.
3. **`.agents/review-profile.md`** names the review focus areas and the scratch-copy safety rules. It says that a scratch copy does not isolate settings, services or host data.
4. **`agent-workflow.json`** sets `languages`, `package` for a Python project, and the reviewer's `dispatch` model and effort. It holds no key that [Configuration](README.md#configuration) does not list. A project with older records sets `check_docs` too, as [Configuration](README.md#configuration) describes.
5. **Each language** that the project lists is set up as the Setup section of its [guide](README.md#language-guides) says, and its coverage gate follows the Coverage section. AGENTS.md records each override of the 90% threshold, with its reason.
6. **A first install over old copies** replaces each old copy at a published path. Read the diff of each replaced copy with `git diff HEAD`, and move the project's own rules into its local files first. The user still reviews the lines removed from the old copies under [Governance Files](../WORKFLOW.md#governance-files).
7. **A first install over old copies** leaves the old copies that the release no longer publishes. Delete each one after you confirm that it copies a file of agent-workflow-common. Never delete a project's own file or an ignored file. Remove a step that clones agent-workflow-common, such as in a dev container's creation hook, because the synced release replaces the clone. Remove only the tests of the clone, and keep the checks of the hook's other behavior, such as its mounts.
8. **A first install over old copies** leaves the project's tests of the shared tools. Before you delete them, run `scripts/audit_tests.py` on them from a checkout of agent-workflow-common at the release, which maps each test to a test of the release or to a rename or retirement in `tests/lineage.json`. Check each `SAME` row's tool, and find the test for each `AMBIGUOUS` row. Probe the release for the guard of each unmatched test, and record the probe in the completion record. A gap that the probe confirms, or that a lineage note names, is reported as a task in agent-workflow-common. Land the switch-over only on a release that fixes it, unless the user accepts the gap as a deferred finding. Until the fix, keep the old test if it still runs against the synced tool, and otherwise name it and the gap in the record.
9. **Every install** can leave references to a file that a release moved, and links to a heading that it renamed or removed. A first install over old copies leaves the links to the headings that the reduced AGENTS.md lost, and `v5.4.0` removed `.agents/README.md#update-to-a-release`. Search every file of the project for the callers of a moved script, such as a Makefile target, because the rule of retired paths reads only the files that it names. `check_docs.py` lists the broken links, and [relink.py](README.md#relinkpy) repoints each one, such as `relink.py AGENTS.md#tests WORKFLOW.md#tests`.
10. **Before the first review**, check that `codex exec --help` lists `--effort`, and update the Codex CLI if it does not. Then check the reviewer's prompt with `dispatch.py --dry-run` on a prepared reviewer worktree.
