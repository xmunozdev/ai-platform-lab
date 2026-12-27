#!/usr/bin/env python3
"""Creates every Secret of a new install, and the owner's settings (ConfigMap flux-system/lab-settings).

Run it as root on the VM once Flux is installed (deploy/README.md, "Start from scratch"):

    python3 deploy/owner_secrets.py

It makes the internal passwords itself and asks for what only an outside service can give; Enter skips one and
turns its feature off. Run it again at any time: what is there is never changed, only what is missing or was
skipped is asked for. Values are never printed, and reach kubectl on stdin only: not a command line, not a file.
Env: KUBECTL (default "k3s kubectl"), OWNER_SECRETS_WAIT (seconds to wait for the namespaces, default 1800).
"""
import base64
import dataclasses
import getpass
import json
import os
import pathlib
import re
import secrets
import shlex
import subprocess
import sys
import time

KUBECTL = shlex.split(os.environ.get("KUBECTL", "k3s kubectl"))
WAIT = int(os.environ.get("OWNER_SECRETS_WAIT", "1800"))
SETTINGS = "flux-system/lab-settings"  # the one ConfigMap: Flux writes its values into manifests
# The runner's manifest names one Secret per workflow with a webhook.
HOOKS = pathlib.Path(__file__).resolve().parent.parent / "platform/agent-runtime/hosted-agents/manifests/workflows/workflows.yaml"

UNSET, NO_ID, NO_URL = "not-set", "00000000-0000-0000-0000-000000000000", "https://not-set.invalid"


def basic(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def pem(path):
    text = pathlib.Path(path).expanduser().read_text()
    if "PRIVATE KEY-----" not in text:
        raise ValueError("no private key in it")
    return text


# Generated: each value and every place ("<namespace>/<Secret>/<key>") that must hold the same one.
def _hex(size=32):
    return lambda: secrets.token_hex(size)


GENERATED = [
    (lambda: "admin", ["identity/keycloak-admin/username"]),
    (_hex(), ["identity/keycloak-admin/password"]),
    (_hex(), ["identity/keycloak-db/password"]),
    *[(_hex(12), [f"identity/keycloak-contoso-users/{user}"]) for user in ("ana", "luis", "marta", "platform-admin")],
    (lambda: "lab-bootstrap", ["identity/keycloak-bootstrap-client/client-id"]),
    (_hex(), ["identity/keycloak-bootstrap-client/client-secret"]),
    (_hex(), ["identity/keycloak-gateway-exchange/client-secret", "platform/lab-gateway-exchange/client-secret"]),
    (_hex(), ["identity/keycloak-open-webui/client-secret", "agents/open-webui-oidc/client-secret"]),
    (_hex(), ["identity/jira-digest-agent-client/client-secret", "agents/jira-digest-agent-client/client-secret"]),
    (_hex(), ["identity/keycloak-hub-portal/client-secret", "portal/hub-portal-oauth/client-secret"]),
    (_hex(16), ["portal/hub-portal-oauth/cookie-secret"]),  # 32 characters: oauth2-proxy takes 16, 24 or 32
    (_hex(), ["agents/open-webui/secret-key"]),
    (_hex(), ["platform/lab-gateway-chat-key/key", "agents/lab-gateway-chat-key/key"]),
    (_hex(), ["data/postgres-admin/password"]),
    (_hex(), ["data/contoso-hr-db/password", "tools/contoso-hr-db/password"]),
    *[(_hex(), [f"agents/{name}/secret"]) for name in sorted(set(re.findall(r"\bworkflow-[a-z0-9-]+-hook\b", HOOKS.read_text())))],
]


@dataclasses.dataclass
class Part:
    """One value to ask for. ask: (question, pattern of a good answer, hidden while typed); several are joined by `join`.
    placeholder: what a skipped one is set to, where its pod or Flux wouldn't start without the key."""
    place: str
    ask: list
    placeholder: str = ""
    join: object = None


@dataclasses.dataclass
class Service:
    name: str
    where: str
    off: str  # what doesn't work without it
    parts: list
    restart: str = ""  # kubectl arguments: what reads a placeholder's replacement only when it starts


ANY, UUID, NUMBER = r"\S+", r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", r"\d+"
ASKED = [
    *[Service(name, where, f"{name} models", [Part(f"platform/{secret}/Authorization", [("API key", ANY, True)], UNSET)])
      for name, secret, where in (
          ("Groq", "llm-groq", "https://console.groq.com/keys"),
          ("Gemini", "llm-gemini", "https://aistudio.google.com/apikey (don't enable billing)"),
          ("OpenRouter", "llm-openrouter", "https://openrouter.ai/settings/keys (allow free endpoints under Privacy; never buy credits)"))],
    Service("Atlassian", "a read-only API token from https://id.atlassian.com, Security, API tokens; the site ID is cloudId in\n"
            "  https://<site>.atlassian.net/_edge/tenant_info", "Jira and Confluence tools", [
                Part("platform/atlassian-mcp/authorization", [("account email", r"\S+@\S+", False), ("API token", ANY, True)],
                     basic(UNSET, UNSET), basic),
                Part(f"{SETTINGS}/cloudId", [("site ID", UUID, False)], NO_ID)]),
    Service("GitHub sign-in", "the GitHub App users link their account with: its page under https://github.com/settings/apps",
            "linking a GitHub account, so contoso-coder's GitHub tools", [
                Part("identity/keycloak-github-idp/client-id", [("client ID", ANY, False)], UNSET),
                Part("identity/keycloak-github-idp/client-secret", [("client secret", ANY, True)], UNSET)],
            "-n identity delete job keycloak-realm-contoso --ignore-not-found"),
    Service("Grafana Cloud (send)", "your stack at https://grafana.com/profile/org, OpenTelemetry, Configure (a token that can only write)",
            "dashboards, traces and logs", [
                Part("observability/grafana-cloud-otlp/endpoint", [("OTLP endpoint, ends in /otlp", r"https://\S+/otlp", False)], NO_URL + "/otlp"),
                Part("observability/grafana-cloud-otlp/username", [("instance ID", NUMBER, False)], UNSET),
                Part("observability/grafana-cloud-otlp/password", [("token (glc_...)", ANY, True)], UNSET)],
            "-n observability rollout restart deployment otel-collector"),
    Service("Grafana Cloud (read)", "the same stack, Details of Prometheus and of Loki; an access policy token with metrics:read and logs:read",
            "the hub portal's costs and activity pages", [
                Part("portal/hub-portal-grafana/url", [("Prometheus URL, ends in /api/prom", r"https://\S+/api/prom", False)]),
                Part("portal/hub-portal-grafana/username", [("Prometheus user", NUMBER, False)]),
                Part("portal/hub-portal-grafana/logs_url", [("Loki URL", r"https://\S+", False)]),
                Part("portal/hub-portal-grafana/logs_username", [("Loki user", NUMBER, False)]),
                Part("portal/hub-portal-grafana/password", [("token (glc_...)", r"glc_\S+", True)])]),
    Service("Hub portal's GitHub App", "its page under https://github.com/settings/apps; the installation ID ends the URL of its Configure page",
            "the hub portal's requests, which open pull requests", [
                Part("portal/hub-portal-github/app-id", [("app ID", NUMBER, False)]),
                Part("portal/hub-portal-github/installation-id", [("installation ID", NUMBER, False)]),
                Part("portal/hub-portal-github/private-key", [("path of its private key file (.pem) on this machine", ANY, False)],
                     join=pem)]),
    Service("Penpot", "https://design.penpot.app: your account, Access tokens; the team ID is in the team's URL",
            "the design tool", [
                Part("tools/penpot-token/token", [("access token", ANY, True)], UNSET),
                Part(f"{SETTINGS}/PENPOT_TEAM_ID", [("team ID", UUID, False)], NO_ID)],
            "-n tools rollout restart deployment penpot-mcp"),
]


def places():
    """Every "<namespace>/<Secret>/<key>" this script creates."""
    return [p for _, same in GENERATED for p in same] + [part.place for service in ASKED for part in service.parts]


def kubectl(*args, body=None):
    done = subprocess.run([*KUBECTL, *args], input=body, capture_output=True, text=True, check=False)
    if done.returncode:  # never read as "it isn't there": that would write over it
        why = "" if body else ": " + done.stderr.strip()[-300:]  # a failed write's message could quote the value
        sys.exit(f"kubectl {' '.join(args[:4])} failed, nothing more was changed{why}")
    return done.stdout


class Cluster:
    """The objects' values, read once and kept in memory."""

    def __init__(self):
        self.objects = {}
        for name in sorted({p.rsplit("/", 1)[0] for p in places()}):
            text = kubectl("-n", name.split("/")[0], "get", self.kind(name), name.split("/")[1], "--ignore-not-found", "-o", "json")
            data = json.loads(text).get("data") or {} if text.strip() else None
            if data and name != SETTINGS:
                data = {k: base64.b64decode(v).decode(errors="replace") for k, v in data.items()}
            self.objects[name] = data

    @staticmethod
    def kind(name):
        return "configmap" if name == SETTINGS else "secret"

    def get(self, place):
        name, key = place.rsplit("/", 1)
        return (self.objects[name] or {}).get(key, "")

    def put(self, values):
        """Writes {place: value}, one request per object, so no pod sees half of one."""
        for name in sorted({p.rsplit("/", 1)[0] for p in values}):
            new = {p.rsplit("/", 1)[1]: v for p, v in values.items() if p.rsplit("/", 1)[0] == name}
            namespace, short = name.split("/")
            field = "data" if name == SETTINGS else "stringData"
            if self.objects[name] is None:
                body = {"apiVersion": "v1", "kind": "ConfigMap" if name == SETTINGS else "Secret",
                        "metadata": {"namespace": namespace, "name": short}, field: new}
                kubectl("create", "-f", "-", body=json.dumps(body))
            else:
                kubectl("-n", namespace, "patch", self.kind(name), short, "--type=merge", "--patch-file=/dev/stdin", body=json.dumps({field: new}))
            self.objects[name] = {**(self.objects[name] or {}), **new}


def answer(question, pattern, hidden):
    """What the owner types, or "" to skip."""
    while True:
        prompt = f"  {question}{' (not shown)' if hidden else ''}: "
        if sys.stdin.isatty():
            text = getpass.getpass(prompt) if hidden else input(prompt)
        else:
            print(prompt)
            text = sys.stdin.readline()
        text = text.strip()
        if not text or re.fullmatch(pattern, text):
            return text
        print("  That doesn't look right, try again (Enter skips).")


def ask(part):
    """The part's value, or "" to skip."""
    while True:
        answers = []
        for question in part.ask:
            answers.append(answer(*question))
            if not answers[-1]:
                return ""
        try:
            return part.join(*answers) if part.join else answers[0]
        except OSError as e:
            print(f"  Can't read that file: {e.strerror}")
        except ValueError:
            print("  That file holds no private key.")


def wait_for_namespaces():
    want, end, told = {p.split("/")[0] for p in places()}, time.monotonic() + WAIT, False
    while missing := want - {n.removeprefix("namespace/") for n in kubectl("get", "namespaces", "-o", "name").split()}:
        if time.monotonic() > end:
            sys.exit(f"Namespaces still missing: {', '.join(sorted(missing))}. Flux creates them: is its deploy key added in GitHub?")
        if not told:
            print(f"Waiting for Flux to create namespaces: {', '.join(sorted(missing))}")
            told = True
        time.sleep(5)


def generate(cluster, report):
    different = []
    for make, same in GENERATED:
        found = {cluster.get(p) for p in same} - {""}
        missing = [p for p in same if not cluster.get(p)]
        if len(found) > 1:
            different.append(same)
        elif missing:
            cluster.put(dict.fromkeys(missing, found.pop() if found else make()))
        for p in same:
            report[p] = "created" if p in missing and len(found) < 2 else "present"
    return different


def ask_all(cluster, report):
    # Before the first question: Keycloak's Jobs and the collector's release wait minutes for these keys, then give up for good.
    cluster.put({p.place: p.placeholder for s in ASKED for p in s.parts if p.placeholder and not cluster.get(p.place)})
    restarts = []
    for service in ASKED:
        todo = [p for p in service.parts if cluster.get(p.place) in ("", p.placeholder)]
        report.update({p.place: "present" for p in service.parts if p not in todo})
        if not todo:
            continue
        print(f"\n{service.name}\n  Where: {service.where}\n  Without it (Enter skips): {service.off} won't work.")
        values = {}
        for part in todo:
            value = ask(part)
            if not value:
                values = {}
                break
            values[part.place] = value
        report.update({p.place: "created" if values else "skipped" for p in todo})
        cluster.put(values)
        if values and service.restart:
            restarts.append(service.restart)
    return restarts


def main():
    wait_for_namespaces()
    cluster, report = Cluster(), {}
    different = generate(cluster, report)
    restarts = ask_all(cluster, report)
    print()
    for state in ("present", "created", "skipped"):
        names = sorted(p for p, s in report.items() if s == state)
        print(f"{state} ({len(names)}):{''.join(chr(10) + '  ' + n for n in names)}")
    off = [s.off for s in ASKED if any(report[p.place] == "skipped" for p in s.parts)]
    if off:
        print(f"\nOff until you run this again with their values: {'; '.join(off)}.")
    if restarts:
        print("\nRun these, so the new values are read:" + "".join(f"\n  {' '.join(KUBECTL)} {r}" for r in restarts))
    if different:
        sys.exit("\nThese must hold the same value and don't; nothing was changed. Delete the wrong one and run this again:"
                 + "".join(f"\n  {' and '.join(same)}" for same in different))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nStopped. What was created stays; run it again for the rest.")
