#!/usr/bin/env python3.11
# Unit tests for libs/node_reboot.py — see 183_node_reboot.sh.
import sys
from pathlib import Path
from unittest import mock

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "libs"))

import node_reboot  # noqa: E402

failures = []


def check(desc, cond):
    if not cond:
        failures.append(desc)
        print("FAIL:", desc)


class Clock:
    """A clock that moves only when the code under test sleeps."""

    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Node:
    """
    A simulated node. `works` names the steps that reboot it ("inside", "soft", "hard"); a working step takes it down
    for `down_for` seconds, after which it answers with a new boot ID. `reachable` False means SSH never answers
    before a reboot. `busy_at_start` makes its platform report it rebooting until `down_for` has passed.
    """

    def __init__(self, clock, works=("inside",), down_for=20, reachable=True, busy_at_start=False):
        self.clock, self.works, self.down_for = clock, set(works), down_for
        self.reachable, self.boot, self.down_since = reachable, "b0", None
        self.steps = []
        if busy_at_start:
            self.down_since = 0.0

    def request(self, step):
        self.steps.append(step)
        if step in self.works and self.down_since is None:
            self.down_since = self.clock.now

    def _settle(self):
        if self.down_since is not None and self.clock.now >= self.down_since + self.down_for:
            self.boot, self.down_since, self.reachable = "b1", None, True

    def answering(self):
        self._settle()
        return self.reachable and self.down_since is None

    def busy(self):
        self._settle()
        return self.down_since is not None


class Backend:
    NAME = "fake"
    REBOOTING_STATES = frozenset(("rebooting",))

    def __init__(self, node, soft=True, hard=True):
        self.node, self.soft, self.hard = node, soft, hard

    def soft_reboot_vm(self, vm_name):
        if not self.soft:
            return False
        self.node.request("soft")
        return True

    def hard_reset_vm(self, vm_name):
        if not self.hard:
            return False
        self.node.request("hard")
        return True

    def vm_state(self, vm_name):
        return "rebooting" if self.node.busy() else "running"


def run(node, backend, clock, definition=None, registry=None):
    """reboot_node() on `node`; (died, message)."""
    def ssh(host, command, **kwargs):
        if command == "systemctl reboot" and node.answering():
            node.request("inside")
        return mock.Mock(returncode=0)

    def ssh_command(host, command, timeout=0, interval=0):
        clock.sleep(1)
        if not node.answering():
            return False
        return True if command == "true" else node.boot != "b0"

    died = mock.Mock(side_effect=SystemExit)
    with mock.patch.object(node_reboot, "time", clock), \
            mock.patch.object(node_reboot, "boot_id", side_effect=lambda h: node.boot if node.answering() else ""), \
            mock.patch.object(node_reboot, "ssh_run", side_effect=ssh), \
            mock.patch.object(node_reboot, "wait_for_ssh_command", side_effect=ssh_command), \
            mock.patch.object(node_reboot, "log"), mock.patch.object(node_reboot, "warn") as warned, \
            mock.patch.object(node_reboot, "die", died), \
            mock.patch.object(node_reboot.backends, "get_backend", return_value=backend) as got, \
            mock.patch.object(node_reboot.lab_registry, "lab_of", return_value=registry or {}), \
            mock.patch.object(node_reboot.primary, "load_definition", return_value={"nodes": {"n1": {}}}), \
            mock.patch.object(node_reboot.primary, "config_file_exists", return_value=False):
        try:
            node_reboot.reboot_node("n1", definition=definition, config={})
        except SystemExit:
            pass
    run.got, run.warned = got, warned
    return died.called, (died.call_args[0][0] if died.called else "")


LAB = {"nodes": {"n1": {}}}

# ── the escalation ───────────────────────────────────────────────────────────
clock = Clock()
node = Node(clock, works=("inside",))
died, _ = run(node, Backend(node), clock, LAB)
check("a node that reboots from inside is not touched through its platform", not died and node.steps == ["inside"])

clock = Clock()
node = Node(clock, works=("soft",))
died, _ = run(node, Backend(node), clock, LAB)
check("a node that ignores the reboot from inside gets its platform's soft reboot",
      not died and node.steps == ["inside", "soft"])
check("...only after the grace period", clock.now >= node_reboot.REBOOT_GRACE_SECONDS)

clock = Clock()
node = Node(clock, works=("hard",))
died, _ = run(node, Backend(node), clock, LAB)
check("a node that ignores the soft reboot too gets a hard reset", not died and node.steps == ["inside", "soft", "hard"])

clock = Clock()
node = Node(clock, works=("hard",))
died, _ = run(node, Backend(node, soft=False), clock, LAB)
check("a platform with no soft reboot goes from inside straight to the hard reset",
      not died and node.steps == ["inside", "hard"])

clock = Clock()
node = Node(clock, works=(), down_for=10)
died, message = run(node, Backend(node), clock, LAB)
check("a node nothing brings back stops the run", died and "did not come back" in message)

# ── a node that is rebooting is waited for, not escalated ───────────────────
clock = Clock()
node = Node(clock, works=("inside",), down_for=300)
died, _ = run(node, Backend(node), clock, LAB)
check("a node that went down after the reboot from inside is waited for past the grace period, with no platform "
      "reboot on top", not died and node.steps == ["inside"] and clock.now >= 300)

clock = Clock()
node = Node(clock, works=("inside",), down_for=120, busy_at_start=True)
died, _ = run(node, Backend(node), clock, LAB)
check("a node its platform already reports rebooting is waited for, and asked for nothing",
      not died and node.steps == [] and node.boot == "b1")

clock = Clock()
node = Node(clock, works=("soft",), reachable=False)
died, _ = run(node, Backend(node), clock, LAB)
check("a node SSH cannot reach skips the reboot from inside and starts with the soft reboot",
      not died and node.steps == ["soft"])

# ── where the backend comes from ─────────────────────────────────────────────
clock = Clock()
node = Node(clock, works=("soft",))
died, _ = run(node, Backend(node), clock, definition=None, registry={"definition": "/labs/a.json", "nodes": ["n1"]})
check("without a definition the node's lab is found in the registry, and its backend for an existing VM",
      not died and node.steps == ["inside", "soft"] and run.got.call_args[1] == {"for_existing": True})

clock = Clock()
node = Node(clock, works=())
died, message = run(node, Backend(node), clock, definition=None, registry={})
check("a node in no recorded lab is rebooted from inside only, and says so when that fails",
      died and node.steps == ["inside"] and "only from inside" in message and run.warned.called)

clock = Clock()
node = Node(clock, works=("soft",))
died, _ = run(node, Backend(node), clock, {"nodes": {"n1": {"existing": True}}})
check("a pre-provisioned node has no platform this project may reboot", died and node.steps == ["inside"])

# ── the busy check ───────────────────────────────────────────────────────────
backend = mock.Mock(REBOOTING_STATES=frozenset(("stopping",)))
backend.vm_state.side_effect = NotImplementedError
check("a platform that cannot report a state is not taken as rebooting", node_reboot._platform_busy(backend, "n1") is False)
check("no backend is not rebooting", node_reboot._platform_busy(None, "n1") is False)

if failures:
    print("{} check(s) failed".format(len(failures)))
    sys.exit(1)
print("all node reboot checks passed")
