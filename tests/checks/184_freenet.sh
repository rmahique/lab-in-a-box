#!/bin/bash
# Tests-paths: scripts/install_freenet libs/podman_service.py
# install_freenet: a personal and a shared node, the public and an isolated network, every setting's argument, the
# HTTPS proxy's configuration and what the preflight refuses. SSH and podman are faked.
# Independent container — see tests/run_tests.sh.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit

python3.11 tests/checks/184_freenet_test.py
