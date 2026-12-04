# TODO — Open work

This file holds the recommended order, the constraints that several tasks share, the index of open tasks and the index of deferred findings. [README.md](README.md) owns how tasks are recorded, bounded and closed.

- Read [WORKFLOW.md](../WORKFLOW.md), [AGENTS.md](../AGENTS.md), [DESIGN.md](../DESIGN.md) and the relevant operating instructions in the [project README](../README.md) before you accept an implementation task.
- A recorded task is not permission to combine unrelated changes or to redesign the service.
- For a group of related tasks, use the [grouped task execution skill](../.agents/skills/grouped-task-execution/SKILL.md).

## Recommended order

The decisions of the 2026-11-14 review (DESIGN C53 to C60) produced the tasks T40 to T52, and the mechanism of T35, which is done. This is the suggested sequence. Each group is small enough for the grouped-task skill.

1. T40, then T41 and T42: local scratch, publication order and health. T41 and T42 depend on T40.
2. T43, then T44: the cookie setting and the report of stale cookies. They add `/health` fields, as T42 does, so do not run them in parallel with T42.
3. T46 and T47: the contract tests and end-to-end tests, written against the caption interface that T51 settled.
4. T49, then the remaining runs of T25 with it. T48 goes alongside the host checks of T10.

These tasks are outside the sequence:

- T25 needs the user's authorization for each run against real YouTube. Hard-link validation stays in T25.
- T10 collects host checks as tasks land.
- T34 follows T25 and the user's orchestrator design.
- T39 stays deferred until a real run with cookies, authorized under T25, informs its choice of backend (C52). T43, T44 and T51 make that run and that change easier.

## Shared constraints

A check that needs a Docker daemon is a host check, because the dev container has no daemon. Collect host checks in [T10](open/T10.md). [README Testing](../README.md#testing) describes how to simulate `docker compose config` in the dev container.

## Open tasks

- [T10](open/T10.md) — Low. Host checks that need Docker.
- [T25](open/T25.md) — Low. First end-to-end run against real YouTube.
- [T34](open/T34.md) — Medium, blocked on the user's orchestrator design. Integrate the orchestrator with the collector.
- [T39](open/T39.md) — Medium, deferred until a run with cookies. Make configured Firefox authentication available to caption acquisition.
- [T40](open/T40.md) — High. Download and merge media in a local scratch directory, then copy it to the share (C54).
- [T41](open/T41.md) — Medium. Publish the SRT before the MP4 (C57).
- [T42](open/T42.md) — High. Judge staging staleness only when the worker can touch the share (C55).
- [T43](open/T43.md) — Medium. Name the Firefox profile with an explicit setting and report missing cookies (C56).
- [T44](open/T44.md) — Medium. Report stale or rotated cookies (C56).
- [T46](open/T46.md) — Medium. Adapter contract tests against the real libraries (C58).
- [T47](open/T47.md) — Medium. Offline end-to-end tests of both workflows against a real service process (C58).
- [T48](open/T48.md) — Low. Script the image checks that need no YouTube (C58).
- [T49](open/T49.md) — Medium. A scripted, opt-in live canary against real YouTube (C58).

## Deferred findings

Each line is a review finding or a review item that a record deferred and that no open task here holds, with its revisit trigger. [README.md](README.md#defer-a-task-or-accept-it-without-change) says when a line is added and removed.

- `worktree_gates.py` does not check the types of the marks `started` and `reviewed` in its record. [T67](closed/T67.md#review-results), finding 1. agent-workflow-common's T36 holds it. Trigger: a release of agent-workflow-common that checks the marks.
- `mutate.py` reads `KILLED` for a `TypeError` or an `AttributeError` that the mutated code raises. [T63](closed/T63.md#review), deferred with a mitigation: the review skill accepts a kill only after its failure detail shows a behavioral failure. Trigger: a release of agent-workflow-common that changes how `mutate.py` classifies a kill.
- `mutate.py` copies the tracked files from the working tree that it is given, including unrelated edits. [T63](closed/T63.md#review), deferred with a mitigation: every scratch run passes the clean reviewer worktree with `--repo`. Trigger: a release of agent-workflow-common that changes what `mutate.py` copies.
- `COLLECTOR_PORT` means the published host port in `docker-compose.yaml` and the listen port in `config.Settings`. [T52](closed/T52.md), out of scope. Trigger: the user decides to rename a setting, or the next change to the port settings.
- The index `items_by_job` duplicates the one that `UNIQUE (job_id, position)` creates. [T52](closed/T52.md), out of scope. Trigger: the next change of the schema version.
- A `captions` job runs a full metadata extraction before it knows whether a caption track exists. [T52](closed/T52.md), out of scope. Trigger: the next change to how a `captions` job finds its tracks (DESIGN 5.7).
- An item's result exists in four shapes, plus the dictionaries that the store builds. [T52](closed/T52.md), out of scope. Trigger: the API grows.
