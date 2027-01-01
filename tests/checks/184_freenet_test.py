#!/usr/bin/env python3.11
# install_freenet — see 184_freenet.sh.
import os
import sys
from pathlib import Path
from unittest import mock

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "libs"))

import addon_common as ac  # noqa: E402
import apps  # noqa: E402

fn = apps.load_addon_module("install_freenet", str(_REPO / "scripts"))
NODE = "ws1.mydemo.lab"
KEY = "a" * 64
failures = []


def check(desc, cond):
    if not cond:
        failures.append(desc)
        print("FAIL:", desc)


class Died(Exception):
    pass


def install(cfg, address="192.0.2.7", answers=True):
    """setup_freenet() on NODE; (SSH commands, what was written by stdin, deploys by container, the URL)."""
    cmds, written, deploys = [], {}, {}

    def ssh(host, cmd, **kw):
        cmds.append(cmd)
        if kw.get("input_text") is not None:
            written[cmd] = kw["input_text"]

    with mock.patch.object(fn, "ssh_run", side_effect=ssh), mock.patch.object(fn, "ssh_output", return_value=address), \
            mock.patch.object(fn.ps, "deploy", side_effect=lambda h, n, i, **kw: deploys.update({n: dict(kw, image=i)})), \
            mock.patch.object(fn.ps, "wait_for_http", return_value=answers), \
            mock.patch.object(fn, "die", side_effect=Died), mock.patch("builtins.print"):
        url = fn.setup_freenet(NODE, cfg)
    return cmds, written, deploys, url


def after(args, flag):
    """Every value that follows `flag` in `args`."""
    return [value for i, arg in enumerate(args) if arg == flag for value in args[i + 1:i + 2]]


# ── a personal node on the public network, which is the default ─────────────
cmds, written, deploys, url = install({})
node = deploys["freenet"]
check("default: Freenet's own image on the node's network, its data in a host directory, with time to stop cleanly",
      list(deploys) == ["freenet"] and node["image"] == "ghcr.io/freenet/freenet-core:latest" and node["network_host"]
      and node["volumes"] == ["/var/lib/freenet:/data:Z"] and node["stop_timeout"] == 45)
check("default: one person, no telemetry, the public network, and nothing else set",
      node["args"] == ["--telemetry-enabled=false", "--hosted-mode=false"])
check("default: the API keeps to the node itself, and the node updates itself",
      node["env"] == {"WS_API_PORT": "7509", "NETWORK_PORT": "31337"} and url == "http://127.0.0.1:7509/")
check("the settings Freenet saved on an earlier run are dropped, its identity is not touched",
      "mkdir -p /var/lib/freenet && rm -f /var/lib/freenet/config/config.toml" in cmds)
check("a proxy an earlier run left is removed from a personal node",
      any("podman rm -f freenet-proxy" in c for c in cmds))

_c, _w, deploys, url = install({"freenet_access": "lan", "freenet_allowed_cidrs": "100.64.0.0/10, 203.0.113.0/24",
                                "freenet_auto_update": False})
node = deploys["freenet"]
check("lan: the API listens on every address and accepts the node's own name",
      node["env"]["FREENET_WS_API_ADDRESS"] == "::" and after(node["args"], "--allowed-host") == [NODE + ":7509"]
      and url == "http://ws1.mydemo.lab:7509/")
check("lan: each further range is allowed", after(node["args"], "--allowed-source-cidrs") == ["100.64.0.0/10", "203.0.113.0/24"])
check("auto_update false, as JSON writes it, keeps the image's version", node["env"]["FREENET_DISABLE_AUTO_UPDATE"] == "1")

# ── a shared node ────────────────────────────────────────────────────────────
_c, written, deploys, url = install({"freenet_users": "many", "freenet_max_users": 50})
node, proxy = deploys["freenet"], deploys["freenet-proxy"]
check("many: hosted mode with the lab's limit, accepted at the HTTPS name only, the API still on the node itself",
      "--hosted-mode=true" in node["args"] and after(node["args"], "--hosted-max-active-users") == ["50"]
      and after(node["args"], "--allowed-host") == [NODE] and "FREENET_WS_API_ADDRESS" not in node["env"])
caddy = written["cat > /etc/freenet/Caddyfile"]
check("many: an HTTPS proxy on the same machine, with a certificate of its own, passing on the visitor's address",
      proxy["network_host"] and "https://ws1.mydemo.lab:443 {" in caddy and "tls internal" in caddy
      and "reverse_proxy 127.0.0.1:7509" in caddy and "header_up X-Freenet-Client-IP {client_ip}" in caddy
      and caddy.count("{") == caddy.count("}") and url == "https://ws1.mydemo.lab/")
_c, written, deploys, url = install({"freenet_users": "many", "freenet_https_port": 8443, "freenet_port": 7600})
check("many: another port is part of the name browsers send, and the proxy follows the API's port",
      after(deploys["freenet"]["args"], "--allowed-host") == [NODE + ":8443"] and url == "https://ws1.mydemo.lab:8443/"
      and "127.0.0.1:7600" in written["cat > /etc/freenet/Caddyfile"])
_c, written, _d, _u = install({"freenet_users": "many", "freenet_tls": "acme", "freenet_hostname": "free.example.org"})
check("many: with acme the proxy gets its certificate by itself for the public name",
      "tls internal" not in written["cat > /etc/freenet/Caddyfile"]
      and "https://free.example.org:443 {" in written["cat > /etc/freenet/Caddyfile"])

# ── the network ──────────────────────────────────────────────────────────────
_c, _w, deploys, _u = install({"freenet_network": "isolated"})
args = deploys["freenet"]["args"]
check("isolated, no gateway named: it is the private network's gateway, since Freenet starts no other way",
      "--skip-load-from-network" in args and "--is-gateway" in args
      and after(args, "--public-network-address") == ["192.0.2.7"] and after(args, "--public-network-port") == ["31337"])
_c, _w, deploys, _u = install({"freenet_network": "isolated", "freenet_gateways": "192.0.2.7:31337@" + KEY})
args = deploys["freenet"]["args"]
check("isolated, with a gateway: it joins that one, written as Freenet takes it",
      "--is-gateway" not in args and after(args, "--gateway") == ["192.0.2.7:31337," + KEY])
died = False
try:
    install({"freenet_network": "isolated"}, address="")
except Died:
    died = True
check("a gateway with no address to announce stops the run", died)

# ── every setting ────────────────────────────────────────────────────────────
SAMPLE = {fn.INTEGER: "7", fn.NUMBER: "0.5", fn.TEXT: "x", fn.URL: "http://c:4318", fn.SWITCH: "true", fn.FLAG: "true",
          fn.LIST: "192.0.2.1:1,192.0.2.2:2"}
for field, flag, kind, accepted in fn.SETTINGS + fn.SHARED_SETTINGS:
    cfg = {"freenet_users": "many", field: accepted[0] if accepted else SAMPLE[kind]}
    args = fn.node_args(cfg, NODE)
    expected = {fn.SWITCH: flag + "=true" in args, fn.FLAG: flag in args,
                fn.LIST: after(args, flag) == ["192.0.2.1:1", "192.0.2.2:2"]}.get(kind, after(args, flag) == [cfg[field]])
    check("{} becomes {}".format(field, flag), expected and fn.problems(cfg) == [])
check("a flag set to false is left out, a switch says so",
      "--reference-ping-enabled" not in fn.node_args({"freenet_reference_ping": "false"}, NODE)
      and "--enable-event-log=false" in fn.node_args({"freenet_event_log": False}, NODE))
check("zero is a value", after(fn.node_args({"freenet_shutdown_drain": 0}, NODE), "--shutdown-drain-secs") == ["0"])
check("extra arguments come last, as given",
      fn.node_args({"freenet_extra_args": ["--nonce", "n"]}, NODE)[-2:] == ["--nonce", "n"])
documented = (_REPO / "scripts" / "install_freenet").read_text().split("__version__")[0]
check("every field the add-on reads is documented",
      all("#   {} ".format(f) in documented for f in
          [row[0] for row in fn.SETTINGS + fn.SHARED_SETTINGS] + list(fn.CHOICES) + list(fn.SWITCHES) + list(fn.PORTS)))

# ── what the preflight refuses ───────────────────────────────────────────────
for cfg, word in (
        ({"freenet_users": "some"}, "freenet_users"), ({"freenet_port": "http"}, "freenet_port"),
        ({"freenet_hosting_disk_pct": "40"}, "0.0 to 1.0"), ({"freenet_telemetry": "yes"}, "freenet_telemetry"),
        ({"freenet_max_users": 5}, "needs freenet_users 'many'"),
        ({"freenet_users": "many", "freenet_access": "lan"}, "HTTPS address"),
        ({"freenet_users": "many", "freenet_tls": "acme"}, "freenet_hostname"),
        ({"freenet_gateway": "true"}, "freenet_public_address"), ({"freenet_gateways": "192.0.2.7"}, "<public key>"),
        ({"freenet_users": "many", "freenet_hostname": "a b {"}, "not a host name"),
        ({"freenet_extra_args": "--nonce n"}, "must be a list")):
    v = ac.Validator({"freenet": cfg})
    fn._validate(v)
    check("refused: {}".format(cfg), len(v.errors) == 1 and word in v.errors[0])
died = False
try:
    install({"freenet_users": "some"})
except Died:
    died = True
check("an invalid section also stops a run that skipped the preflight", died)
died = False
try:
    install({}, answers=False)
except Died:
    died = True
check("a node that never answers stops the run", died)

# ── dispatch, and the shared stop timeout ────────────────────────────────────
runs = []
definition = {"nodes": {NODE: {"addons": [{"freenet": {"freenet_port": "7600"}}]}}, "kclusters": {}, "freenet": {}}
with mock.patch.object(fn.primary, "load_definition", return_value=definition), \
        mock.patch.object(sys, "argv", ["install_freenet", "lab.json"]), mock.patch.dict(os.environ, {}, clear=True), \
        mock.patch.object(fn, "setup_freenet", side_effect=lambda h, c: runs.append((h, c))):
    fn.main()
check("main: runs on each node that lists it, with that node's own override", runs == [(NODE, {"freenet_port": "7600"})])
with mock.patch.object(fn.ps, "ssh_run") as ssh, mock.patch.object(fn.ps, "ensure_podman"), \
        mock.patch.object(fn.ps, "log"):
    slow = fn.ps.deploy("h", "svc", "img", stop_timeout=45)
    usual = fn.ps.deploy("h", "svc", "img")
    units = [c[1]["input_text"] for c in ssh.call_args_list if c[1].get("input_text")]
check("deploy: a longer stop timeout reaches both podman and the unit, and the usual one changes neither",
      "--stop-timeout 45" in slow and "stop -t 45 svc" in units[0] and "--stop-timeout" not in usual
      and "stop -t 10 svc" in units[1])

if failures:
    print("{} check(s) failed".format(len(failures)))
    sys.exit(1)
print("all freenet checks passed")
