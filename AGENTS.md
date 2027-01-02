This file owns the working principles of this project and the standards that every change must meet.

- All agents MUST read [WORKFLOW.md](WORKFLOW.md), and follow it, this file and the user's explicit instructions.
- Platform instructions with a higher priority prevail.
- The capitalized requirement words, such as MUST and MAY, have the meanings that BCP 14 (RFC 2119 and RFC 8174) defines.

# This Project

The sections below add what is specific to this project. Each one is a heading, so other documents can link to it, such as `AGENTS.md#safety`.

## Environment

- If you are not running in a Docker container, stop and confirm with the user before you continue.
- The repository assumes its own dev container (`.devcontainer/`), with harness permissions set to Full Access or bypass.
- The opt-in REAL DATA dev container (`.devcontainer/real-data/`) mounts the real staging share and the browser profile. Every rule here still applies inside it, and opening it authorizes no run.
- Neither dev container has a Docker daemon. A check that needs one, such as an image build or a run of the service, is a host check. Collect host checks in [T10](tasks/open/T10.md).

## Documents

[DESIGN.md](DESIGN.md) owns the product requirements, the architecture and the user's accepted decisions.

- [README.md](README.md) owns the procedures to build, run, configure and test, including how the gates run.
- [project-reviews.md](project-reviews.md) owns the historical project reviews and the provenance of their findings.
- The status line at the top of README is a further document for a closing, under the [task rules](tasks/README.md#close-a-task).

## Public interfaces

- The HTTP API ([DESIGN section 6](DESIGN.md#6-http-api-summary)).
- The settings, which are environment variables ([DESIGN section 7](DESIGN.md#7-deployment-and-operation)).
- The on-disk layout and the names in the staging area ([DESIGN 5.4](DESIGN.md#54-output-layout-and-naming)).
- The staging marker, `.youtube-collector-root` ([DESIGN 5.13](DESIGN.md#513-staging-availability)).

## Gates

`scripts/run-gates.sh` is the default script, with no gate added or changed.

## Tests

- No test reaches YouTube, or any other external service, through any client. The [network guard](tests/README.md#network) enforces this for Python sockets.
- Each test's SQLite database is test-owned, like every other path that a test reads or writes.
- The high-impact invariants include these, which need mutation evidence:
  - Nothing in staging is overwritten or deleted, and only a complete file is published ([DESIGN 5.4](DESIGN.md#54-output-layout-and-naming), [section 13](DESIGN.md#13-assumptions)).
  - No item starts or publishes while the staging marker is missing ([DESIGN 5.13](DESIGN.md#513-staging-availability)).
  - Queued and interrupted work survives a restart, and retention deletes only what has expired ([DESIGN 5.8](DESIGN.md#58-status-table-and-retention), [5.12](DESIGN.md#512-restart-recovery)).

## Review

Every formal review uses Codex. The harness of the current conversation decides how the reviewer starts:

- Under Codex, the main agent starts the reviewer as a Codex subagent.
- Under any other harness, `.agents/tools/dispatch.py` runs the Codex CLI without its sandbox, inside this dev container. The user accepted that on 2026-11-29.

## Safety

- Real host data is the staging share behind `ASSETS_DIR`, the browser profile behind `FIREFOX_PROFILE_DIR`, and the service's SQLite volume. No development run or test run reads or writes it.
- NEVER read or copy that browser profile. It holds live session cookies.
- `.env` contains no secrets. It is git-ignored. Do not commit it.

These actions need the user's explicit authorization:

- Each run of the service, or of any download code, against real YouTube. This includes a manual end-to-end check. Traffic to real YouTube can use the user's cookies, and it risks a flag on the user's account.
- `docker compose down -v`. It destroys the volume that holds queued jobs and failure records.
