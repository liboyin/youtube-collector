# TODO — Open work

This file holds the recommended order, the constraints that several tasks share, the index of open tasks and the index of deferred findings. [README.md](README.md) owns how tasks are recorded, bounded and closed.

- Read [WORKFLOW.md](../WORKFLOW.md), [AGENTS.md](../AGENTS.md), [DESIGN.md](../DESIGN.md) and the relevant operating instructions in the [project README](../README.md) before you accept an implementation task.
- A recorded task is not permission to combine unrelated changes or to redesign the service.
- For a group of related tasks, use the [grouped task execution skill](../.agents/skills/grouped-task-execution/SKILL.md).

## Recommended order

The decisions of the 2026-11-14 review (DESIGN C53 to C60) produced the tasks T40 to T52, and the mechanism of T35. T35 and the group of [T40](closed/T40.md), [T41](closed/T41.md) and [T42](closed/T42.md) are done. The [2026-12-25 review](../project-reviews.md#full-project-review--2026-12-25) added T76 to T81. This is the suggested sequence. Each group is small enough for the grouped-task skill.

1. T76: the refusal of running live streams.
2. T79: the shorter test run, which speeds up every later gate run.
3. T77: the category of share failures.
4. T80, then T81: the shorter DESIGN, and the two duplicated or unused declarations.
5. T43, then T48, then the host checks of T10. T48 scripts much of T10, and T43 changes the mount that it covers.
6. T44: the report of stale cookies. With T43, it adds `/health` fields beside T42's `activity`.
7. T46 and T47: the contract tests and end-to-end tests, written against the caption interface that T51 settled.
8. T49, then the remaining runs of T25 with it.

These tasks are outside the sequence:

- T78 needs the user, because it writes to the real share. Do it as early as possible. It blocks no code task, but its result decides whether the service can publish there at all.
- T25 needs the user's authorization for each run against real YouTube. It follows T78.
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
- [T43](open/T43.md) — Medium. Name the Firefox profile with an explicit setting and report missing cookies (C56).
- [T44](open/T44.md) — Medium. Report stale or rotated cookies (C56).
- [T46](open/T46.md) — Medium. Adapter contract tests against the real libraries (C58).
- [T47](open/T47.md) — Medium. Offline end-to-end tests of both workflows against a real service process (C58).
- [T48](open/T48.md) — Medium. Script the image checks that need no YouTube (C58).
- [T49](open/T49.md) — Medium. A scripted, opt-in live canary against real YouTube (C58).
- [T76](open/T76.md) — High. Refuse live streams that are still running.
- [T77](open/T77.md) — Medium. Record every failed share operation as `filesystem`.
- [T78](open/T78.md) — High, needs the user. Check publication on the real staging share.
- [T79](open/T79.md) — Medium. Shorten the test suite's run time.
- [T80](open/T80.md) — Medium. Move superseded decisions out of DESIGN.md.
- [T81](open/T81.md) — Low. Remove two duplicated or unused declarations.

## Deferred findings

Each line is a review finding or a review item that a record deferred and that no open task here holds, with its revisit trigger. [README.md](README.md#defer-a-task-or-accept-it-without-change) says when a line is added and removed.

- `COLLECTOR_PORT` means the published host port in `docker-compose.yaml` and the listen port in `config.Settings`. [T52](closed/T52.md), out of scope. Trigger: the user decides to rename a setting, or the next change to the port settings.
- The index `items_by_job` duplicates the one that `UNIQUE (job_id, position)` creates. [T52](closed/T52.md), out of scope. Trigger: the next change of the schema version.
- A `captions` job runs a full metadata extraction before it knows whether a caption track exists. [T52](closed/T52.md), out of scope. Trigger: the next change to how a `captions` job finds its tracks (DESIGN 5.7).
- An item's result exists in four shapes, plus the dictionaries that the store builds. [T52](closed/T52.md), out of scope. Trigger: the API grows.
