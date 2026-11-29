# Review Profile

This file names the review focus areas and the scratch-copy safety rules of this project. The [review skill](skills/adversarial-review/SKILL.md) tells the reviewer to read it. It is local to this project, and a sync never touches it.

## Focus areas

- SQLite transactions and retention deletes.
- The API's isolation from the worker thread.
- Restart recovery and the staging marker.
- Atomic publication.
- Ownership of resources and of concurrent work.
- Paths.
- Failure handling for yt-dlp and for captions.

## Risk appetite

Classify findings against realistic use of this project:

- A finding is Blocking only if realistic use can corrupt data, break a public contract, weaken security or certify the wrong work.
- A finding that needs an unusual environment outside this project's documented assumptions is at most Non-blocking.
- A visible failure that stops clearly and succeeds on a retry after a fix is at most Non-blocking.

## Scratch-copy safety

- A scratch copy does not isolate settings, services or host data. The safety rules of [AGENTS.md](../AGENTS.md#this-project) apply to every scratch run.
- No scratch run contacts YouTube. An invalid hostname, synthetic credentials or temporary settings do not prevent a network attempt.
- A mutant that weakens the network guard removes its protection. Its probes MUST target destinations that reach nothing, as the [network conventions](../tests/README.md#network) describe.
- Run scratch runs in the default dev container, not the REAL DATA one. There, the real staging share is the repository's `assets/`, and the browser profile is under the real `HOME`. A mutant that bypasses a test's staging or `HOME` override could reach them.
