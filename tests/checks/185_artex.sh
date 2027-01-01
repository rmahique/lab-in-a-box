#!/bin/bash
# Tests-paths: scripts/install_artex
# install_artex: the chart's values and networks, the generated secrets and their reuse, the setup token, podman mode's
# containers and networks, and what the preflight refuses. SSH, kubectl and podman are faked.
# Independent container — see tests/run_tests.sh.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit

python3.11 tests/checks/185_artex_test.py
