#!/bin/bash
# Tests-paths: libs/node_reboot.py libs/lab_registry.py libs/backend_base.py
# libs/node_reboot.py: a node is rebooted from inside first, then by its platform's soft reboot, then by its hard
# reset; a node that shows it is rebooting is waited for instead of escalated; its backend is found through the
# registry of running labs when no definition is given. The node, its platform and the clock are simulated.
# Independent container — see tests/run_tests.sh.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit

python3.11 tests/checks/183_node_reboot_test.py
