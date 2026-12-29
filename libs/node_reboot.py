#!/usr/bin/env python3
# Part of lab-in-a-box — reboot a lab node, escalating from the guest to its platform.
# Author/s: Raul Mahiques
# License: GPLv3
"""
libs/node_reboot.py: reboot a lab node whatever runs it, and wait until it is back.

    reboot_node(vm_name, host="", definition=None, config=None)

Three steps, each tried only when the one before did not bring the node back:

    1. from inside: `systemctl reboot` over SSH;
    2. a soft reboot through the node's platform (VMBackend.soft_reboot_vm(): ACPI or the provider's graceful call);
    3. a hard reset through the platform (VMBackend.hard_reset_vm(): a power cycle).

A backend that has no call for a step skips it. The node is back when it answers SSH with a boot ID other than the
one it had before. After each step the node has REBOOT_GRACE_SECONDS to show that it is rebooting, either by no longer
answering SSH or by its platform reporting one of its backend's REBOOTING_STATES; once it does, it has
timeout seconds to come back. A node its platform already reports as rebooting is waited for before any step.

The node's backend comes from its lab definition. Without one, the lab is found in the registry of running labs
(lab_registry.lab_of()); a node in no recorded lab is rebooted from inside only.
"""

__version__ = "__LABVERSION__"

import shlex
import time

import backends
import lab_creation
from backend_base import REBOOT_GRACE_SECONDS
import lab_registry
import primary
from targets import is_existing_node
from lab_creation import REBOOT_TIMEOUT_SECONDS, boot_id, die, log, ssh_run, wait_for_ssh_command, warn

# How often the node and its platform are asked while waiting.
POLL_SECONDS = 5


def reboot_node(vm_name: str, host: str = "", definition: dict = None, config: dict = None,
                timeout: int = REBOOT_TIMEOUT_SECONDS) -> None:
    """
    Reboot node `vm_name`, reached over SSH at `host` (its name when empty), and return once it is back. Dies when
    no step brings it back. `definition` and `config` name its lab and this node's settings; when not given they
    are read from the registry of running labs and lab_creation.cfg.
    """
    host = host or vm_name
    backend = _backend_of(vm_name, definition, config)
    before = boot_id(host)
    if _platform_busy(backend, vm_name):
        log("- '{}' is already rebooting; waiting for it".format(vm_name))
        if _wait_until_back(backend, vm_name, host, before, timeout, rebooting=True):
            return
    for label, step in _steps(backend, vm_name, host, before):
        if _is_back(host, before):
            return
        log("- Rebooting {}{}{} {}".format(lab_creation._RED, vm_name, lab_creation._RESET, label))
        if step() and _wait_until_back(backend, vm_name, host, before, timeout):
            return
    die("'{}' did not come back after any reboot this project can do{}".format(
        vm_name, "" if backend else " (no lab definition names its platform, so only from inside was tried)"))


def _steps(backend, vm_name: str, host: str, before: str) -> list:
    """(label, callable) of each step in order; a callable returns False when the step could not be taken."""
    steps = [("from inside", lambda: _reboot_from_inside(host, before))]
    if backend:
        steps.append(("with a soft reboot through {}".format(backend.NAME), lambda: backend.soft_reboot_vm(vm_name)))
        steps.append(("with a hard reset through {}".format(backend.NAME), lambda: backend.hard_reset_vm(vm_name)))
    return steps


def _reboot_from_inside(host: str, before: str) -> bool:
    """Run `systemctl reboot` on `host`; False when it cannot be reached, which `before` being "" already shows."""
    if not before:
        return False
    ssh_run(host, "systemctl reboot", check=False, capture=True)
    return True


def _wait_until_back(backend, vm_name: str, host: str, before: str, timeout: int, rebooting: bool = False) -> bool:
    """
    True once `host` is back (_is_back()). False when it has not shown within REBOOT_GRACE_SECONDS that it is
    rebooting,
    or has not come back within `timeout` seconds of starting to wait. `rebooting` says it already is.
    """
    start = time.monotonic()
    while True:
        if _is_back(host, before):
            return True
        rebooting = rebooting or not _answers(host) or _platform_busy(backend, vm_name)
        if time.monotonic() - start > (timeout if rebooting else REBOOT_GRACE_SECONDS):
            return False
        time.sleep(POLL_SECONDS)


def _is_back(host: str, before: str) -> bool:
    """Whether `host` answers SSH with a boot ID other than `before`; with no `before`, whether it answers at all."""
    if not before:
        return _answers(host)
    return wait_for_ssh_command(host, "test \"$(cat /proc/sys/kernel/random/boot_id)\" != {}".format(shlex.quote(before)),
                                timeout=POLL_SECONDS, interval=POLL_SECONDS)


def _answers(host: str) -> bool:
    """Whether `host` accepts an SSH command right now."""
    return wait_for_ssh_command(host, "true", timeout=POLL_SECONDS, interval=POLL_SECONDS)


def _platform_busy(backend, vm_name: str) -> bool:
    """Whether the platform reports `vm_name` in one of its backend's REBOOTING_STATES; False when it cannot say."""
    if not backend or not backend.REBOOTING_STATES:
        return False
    try:
        return backend.vm_state(vm_name) in backend.REBOOTING_STATES
    except (NotImplementedError, RuntimeError, OSError):
        return False


def _backend_of(vm_name: str, definition, config):
    """The backend that runs `vm_name`, or None when no lab definition names it or it is not a VM of this project."""
    if definition is None:
        entry = lab_registry.lab_of(vm_name)
        if not entry:
            warn("'{}' is in no lab this node has recorded: it can only be rebooted from inside".format(vm_name))
            return None
        definition = primary.load_definition(entry["definition"])
    if config is None:
        config = primary.load_config() if primary.config_file_exists() else {}
    node = (definition.get("nodes") or {}).get(vm_name)
    if node is None or is_existing_node(node):
        return None
    try:
        return backends.get_backend(definition, config, vm_name, for_existing=True)
    except SystemExit:
        warn("the platform of '{}' cannot be reached: it can only be rebooted from inside".format(vm_name))
        return None
