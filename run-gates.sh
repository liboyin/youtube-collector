#! /bin/bash
# The gates: CI, the main agent and the review procedure run this script and nothing else.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
.agents/tools/check_coverage.py
mypy youtube_collector
ruff check .
.agents/tools/check_docs.py
.agents/tools/sync.py --check
