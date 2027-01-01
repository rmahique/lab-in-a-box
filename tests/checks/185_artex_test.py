#!/usr/bin/env python3.11
# install_artex — see 185_artex.sh.
import base64
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "libs"))

import addon_common as ac  # noqa: E402
import apps  # noqa: E402

ax = apps.load_addon_module("install_artex", str(_REPO / "scripts"))
NODE = "ws1.mydemo.lab"
TOKEN_LINE = "2027/01/01 10:00:00 [auth] no admin password is set. Setup token for the /setup page: abc123\n"
failures = []


def check(desc, cond):
    if not cond:
        failures.append(desc)
        print("FAIL:", desc)


class Died(Exception):
    pass


def die(message):
    """Stands for the add-on's die(): raises instead of ending the program."""
    raise Died(message)


def died(call, *args, **kw):
    """The message `call` stops the run with, "" when it does not."""
    with mock.patch.object(ax, "die", die), mock.patch("builtins.print"):
        try:
            call(*args, **kw)
        except Died as error:
            return str(error)
    return ""


def kubectl(nodes=1, pods="10.42.{}.0/24", initialized=False):
    """An ssh_output() that answers as a kcluster of `nodes` nodes does."""
    def answer(host, cmd, **kw):
        if "releases/latest" in cmd:
            return "https://github.com/BaaRai/ARTEX/releases/tag/v0.7.3"
        if "get nodes" in cmd:
            return json.dumps({"items": [{"spec": {"podCIDRs": [pods.format(i)]}, "status": {"addresses": [
                {"type": "InternalIP", "address": "192.0.2.{}".format(10 + i)},
                {"type": "Hostname", "address": "n{}".format(i)}]}} for i in range(nodes)]})
        if "get services" in cmd:
            return json.dumps({"items": [{"metadata": {"name": "kubernetes"}, "spec": {"clusterIP": "10.43.0.1"}}]})
        if "get endpointslices" in cmd:
            return json.dumps({"items": [{"endpoints": [{"addresses": ["192.0.2.10"]}]}]})
        if "auth/status" in cmd:
            return json.dumps({"initialized": initialized})
        return TOKEN_LINE if "Setup token" in cmd else ""
    return answer


def install(cfg, earlier=None, **cluster):
    """setup_artex() on NODE; (SSH commands, chart values, Secret data, reported secrets, hostname)."""
    cmds, sent, reported = [], {}, []
    stored = json.dumps({"data": {k: base64.b64encode(v.encode()).decode() for k, v in earlier.items()}}) \
        if earlier else ""

    def ssh(host, cmd, **kw):
        cmds.append(cmd)
        if kw.get("input_text"):
            sent["values" if "helm upgrade" in cmd else "secret"] = json.loads(kw["input_text"])
        return SimpleNamespace(stdout=stored if "get secret" in cmd else "")

    with mock.patch.object(ax, "ssh_run", side_effect=ssh), \
            mock.patch.object(ax, "ssh_output", side_effect=kubectl(**cluster)), \
            mock.patch.object(ax.lab_secrets, "report", side_effect=lambda *a: reported.append(a)), \
            mock.patch("builtins.print"):
        host = ax.setup_artex(NODE, "c1", "mydemo.lab", cfg, "traefik")
    data = {k: base64.b64decode(v).decode() for k, v in sent["secret"]["data"].items()}
    return cmds, sent["values"], data, reported, host


# ── kubernetes mode ──────────────────────────────────────────────────────────
cmds, values, data, reported, host = install({})
helm = next(c for c in cmds if "helm upgrade --install" in c)
check("kubernetes: the newest release's own chart and images", "/archive/refs/tags/v0.7.3.tar.gz" in helm
      and values["images"]["tag"] == "0.7.3" and values["images"]["runner"]["repository"] == "ghcr.io/baarai/artex-runner")
check("kubernetes: a failed install is rolled back, with Helm 3's option or Helm 4's",
      "--atomic" in helm and "--rollback-on-failure" in helm)
check("kubernetes: generated secrets go into the Secret the chart reads, and not into its values",
      set(data) == {"POSTGRES_PASSWORD", "ARTEX_RUNNER_TOKEN"} and values["existingSecret"] == "artex-secrets"
      and not any(v in json.dumps(values) + " ".join(cmds) for v in data.values()))
check("kubernetes: no task reaches the pods, the services, a node or the API server",
      values["sandbox"]["clusterCIDRs"] == ["10.42.0.0/16", "10.43.0.0/16", "192.0.2.10/32"]
      and values["networkPolicy"]["apiServerCIDRs"] == ["10.43.0.1/32", "192.0.2.10/32"])
check("kubernetes: behind the kcluster's ingress", host == "artex.c1.mydemo.lab"
      and values["ingress"] == {"enabled": True, "host": host, "className": "traefik"})
check("kubernetes: the setup token is kept with the lab's secrets",
      reported == [("artex setup token (http://artex.c1.mydemo.lab/setup)", "abc123")])

kept = {"POSTGRES_PASSWORD": "p", "ARTEX_RUNNER_TOKEN": "t"}
cmds, _v, data, reported, _h = install({}, earlier=kept, initialized=True)
check("a second run keeps the secrets, restarts nothing, and reports no used token",
      data == kept and reported == [] and not any("rollout restart" in c for c in cmds))
cmds, values, data, _r, _h = install({"artex_llm_provider": "openai", "openai_api_key": "sk-1"}, earlier=kept)
check("a new model key reaches the Secret alone, and the panel restarts to read it",
      data["OPENAI_API_KEY"] == "sk-1" and "sk-1" not in json.dumps(values)
      and values["panel"]["env"] == {"ARTEX_LLM_PROVIDER": "openai"}
      and any("rollout restart deployment/artex-panel" in c for c in cmds))
_c, values, _d, _r, _h = install({
    "artex_llm_provider": "ollama", "artex_llm_base_url": "http://ollama.ai.svc.cluster.local:11434/v1",
    "artex_task_budget_usd": 5, "artex_env": {"ARTEX_NOISE_PROFILE": "quiet"}, "artex_worker_memory": 4096,
    "artex_chart_values": {"sandbox": {"worker": {"cpuLimit": "4"}}}})
check("a model server of the kcluster is opened to the panel",
      values["networkPolicy"]["panelEgressTo"][0]["namespaceSelector"]["matchLabels"]
      == {"kubernetes.io/metadata.name": "ai"}
      and values["panel"]["env"]["ARTEX_LLM_PRIVATE_ENDPOINTS"] == "ollama.ai.svc.cluster.local:11434")
check("settings, further variables and further chart values are all there",
      values["panel"]["env"]["ARTEX_TASK_BUDGET_USD"] == "5" and values["panel"]["env"]["ARTEX_NOISE_PROFILE"] == "quiet"
      and values["sandbox"]["worker"] == {"memoryLimit": "4096Mi", "cpuLimit": "4"})
with mock.patch.object(ax, "ssh_output", side_effect=kubectl(pods="10.244.{}.0/24")):
    check("pod networks the lab did not name stop the run", "10.244.0.0/24" in died(ax.kcluster_networks, NODE, {}))
with mock.patch.object(ax, "ssh_output", side_effect=kubectl(nodes=7)):
    check("more nodes than the chart takes stop the run", "artex_cluster_cidrs" in died(ax.kcluster_networks, NODE, {}))
    nets = ax.kcluster_networks(NODE, {"artex_cluster_cidrs": "10.42.0.0/16, 10.43.0.0/16, 192.0.2.0/24"})
    check("unless the nodes' network is named", nets[0] == ["10.42.0.0/16", "10.43.0.0/16", "192.0.2.0/24"])
with mock.patch.object(ax, "ssh_output", return_value=""):
    check("an unreadable newest release stops the run", "artex_version" in died(ax.release_version, NODE, {}))
    check("a release the lab names is not looked up", ax.release_version(NODE, {"artex_version": "0.7.3"}) == "0.7.3")


# ── podman mode ──────────────────────────────────────────────────────────────
def install_podman(cfg, earlier="", healthy=True):
    """setup_artex_podman() on NODE; (SSH commands, deploys by container, env files, reported secrets, the URL)."""
    cmds, deploys, envs, reported = [], {}, {}, []
    with mock.patch.object(ax, "ssh_run", side_effect=lambda h, c, **kw: cmds.append(c)), \
            mock.patch.object(ax, "ssh_output", side_effect=kubectl()), mock.patch.object(ax, "ensure_podman"), \
            mock.patch.object(ax, "wait_for_ssh_command", return_value=healthy), \
            mock.patch.object(ax.ps, "env_value", return_value=earlier), \
            mock.patch.object(ax.ps, "write_env_file", side_effect=lambda h, p, v: envs.update({p: v})), \
            mock.patch.object(ax.ps, "deploy", side_effect=lambda h, n, i, **kw: deploys.update({n: dict(kw, image=i)})), \
            mock.patch.object(ax.ps, "wait_for_http", return_value=True), \
            mock.patch.object(ax.lab_secrets, "report", side_effect=lambda *a: reported.append(a)), \
            mock.patch.object(ax, "die", die), mock.patch("builtins.print"):
        url = ax.setup_artex_podman(NODE, cfg)
    return cmds, deploys, envs, reported, url


ACCEPTED = {"artex_podman_unisolated": "true"}
cmds, deploys, envs, reported, url = install_podman(dict(ACCEPTED, openai_api_key="sk-1", artex_env={"X_TOKEN": "s"}))
panel, runner = deploys["artex"], deploys["artex-runner"]
check("podman: the database, then the runner, then the panel", list(deploys) == ["artex-postgres", "artex-runner", "artex"])
check("podman: only the runner gets the engine's socket, with no capability but CHOWN",
      [n for n, d in deploys.items() if any("podman.sock" in v for v in d["volumes"])] == ["artex-runner"]
      and "--cap-drop ALL" in runner["options"] and "--cap-add CHOWN" in runner["options"])
check("podman: the runner's and the capture networks have no way out",
      sorted(c.split()[-1] for c in cmds if "network create --internal" in c) == ["artex-capture", "artex-runner"]
      and panel["options"][0] == "--network artex,artex-runner,artex-capture")
check("podman: the images of the tasks' containers are there before the first task",
      {"podman pull ghcr.io/baarai/artex-worker:0.7.3", "podman pull ghcr.io/baarai/artex-egress-proxy:0.7.3"} <= set(cmds))
check("podman: the runner names the host's own paths of the tasks' files",
      runner["env"]["ARTEX_HOST_WORKSPACE_ROOT"] == "/var/lib/artex/data/tasks")
secret = envs["/etc/artex/artex.env"]
check("podman: every secret is in a root-only file, the same for the two containers that share it, on no command line",
      secret["ARTEX_PG_PASSWORD"] == envs["/etc/artex/artex-postgres.env"]["POSTGRES_PASSWORD"]
      and secret["ARTEX_RUNNER_TOKEN"] == envs["/etc/artex/artex-runner.env"]["ARTEX_RUNNER_TOKEN"]
      and secret["OPENAI_API_KEY"] == "sk-1" and secret["X_TOKEN"] == "s"
      and not any(v in str(cmds) + str(deploys) for v in (secret["ARTEX_PG_PASSWORD"], secret["ARTEX_RUNNER_TOKEN"], "sk-1")))
check("podman: the console on the node's name, its token kept", panel["ports"] == ["8787:8787"]
      and url == "http://ws1.mydemo.lab:8787" and reported[0][1] == "abc123")
_c, deploys, envs, _r, url = install_podman(dict(ACCEPTED, artex_access="local", artex_port=9000), earlier="old")
check("podman local: the console on the node itself only, the earlier secrets kept",
      deploys["artex"]["ports"] == ["127.0.0.1:9000:8787"] and url == "http://127.0.0.1:9000"
      and envs["/etc/artex/artex-runner.env"] == {"ARTEX_RUNNER_TOKEN": "old"})
check("podman: a database that never starts stops the run", "database" in died(install_podman, ACCEPTED, healthy=False))
check("podman: refused until the lab accepts what it means", "artex_podman_unisolated" in died(install_podman, {}))

# ── the preflight ────────────────────────────────────────────────────────────
ON_KCLUSTER = {"kclusters": {"c1": {"addons": ["artex"]}}, "nodes": {}}
with mock.patch.dict(os.environ, {}, clear=True):
    for cfg, word in (
            ({"artex_llm_provider": "other"}, "artex_llm_provider"), ({"artex_version": "latest"}, "0.7.3"),
            ({"artex_worker_memory": "2Gi"}, "MiB"), ({"artex_llm_provider": "ollama"}, "artex_llm_base_url"),
            ({"artex_env": "A=1"}, "object"), ({"artex_env": {"A-B": "1"}}, "A-B"),
            ({"artex_cluster_cidrs": "10.42.0.5/16"}, "artex_cluster_cidrs"), ({"artex_data_size": "big"}, "artex_data_size")):
        v = ac.Validator(dict(ON_KCLUSTER, artex=cfg))
        ax._validate(v)
        check("refused: {}".format(cfg), len(v.errors) == 1 and word in v.errors[0])
    on_node = {"kclusters": {}, "nodes": {NODE: {"addons": ["artex"]}}, "artex": {}}
    v = ac.Validator(on_node)
    ax._validate(v)
    check("refused: podman mode nobody accepted", len(v.errors) == 1 and "podman mode" in v.errors[0])
    on_node["nodes"][NODE]["addons"] = [{"artex": ACCEPTED}]
    v = ac.Validator(on_node)
    ax._validate(v)
    check("a node's own entry accepts it", v.errors == [])
    v = ac.Validator(dict(ON_KCLUSTER, artex={}))
    ax._validate(v)
    check("a kcluster needs no setting at all", v.errors == [])

    ran = []
    with mock.patch.object(ax.primary, "load_definition", return_value=on_node), \
            mock.patch.object(sys, "argv", ["install_artex", "lab.json"]), \
            mock.patch.object(ax, "setup_artex_podman", side_effect=lambda h, c: ran.append((h, c))):
        ax.main()
    check("main: podman mode on each node that lists it", ran == [(NODE, ACCEPTED)])
    dns = []
    with mock.patch.object(ax.primary, "load_definition", return_value=dict(ON_KCLUSTER, artex={})), \
            mock.patch.object(sys, "argv", ["install_artex", "lab.json"]), mock.patch.object(ax, "setup_helm"), \
            mock.patch.object(ax.k8s, "first_server_node", return_value=(NODE, "")), \
            mock.patch.object(ax.k8s, "get_vm_kcluster", return_value="c1"), \
            mock.patch.object(ax.k8s, "load_kclu_vars", return_value={"mydomain": "mydemo.lab"}), \
            mock.patch.object(ax.k8s, "cluster_choice", return_value="nginx"), \
            mock.patch.object(ax, "setup_artex", return_value="artex.c1.mydemo.lab"), \
            mock.patch.object(ax.ac, "register_service_dns", side_effect=lambda *a: dns.append(a[1:])):
        ax.main()
    check("main: kubernetes mode registers the ingress's name", dns == [("c1", "artex.c1.mydemo.lab")])

if failures:
    print("{} check(s) failed".format(len(failures)))
    sys.exit(1)
print("all artex checks passed")
