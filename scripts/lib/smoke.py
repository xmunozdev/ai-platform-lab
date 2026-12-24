"""Shared by every component's smoke.py: outcome checks on the throwaway k3d cluster (ADR 0022).

A smoke proves what a user or an attacker would notice: a request works, a denial holds (with a
control that shows the denial isn't just a broken path), nothing leaks. It never reads desired
state back (images, limits, specs): Git, scripts/policy.py and Flux cover that
(scripts/lib/code_rules.py enforces it). Standard library only.

    from smoke import Smoke
    s = Smoke("platform/x")                 # needs KUBE_CONTEXT; exits through s.done()
    a = s.probe("tools", "smoke-a", {"role": "client"}, image=s.CURL)
    s.ready(a)                              # Ready, then settled (see SETTLE)
    s.denial("tools can't reach x", control=s.tcp(b, "x", 80), blocked=not s.tcp(a, "x", 80))
    s.done()

Output: one `ok <what>` / `FAIL <what>: <why>` / `SKIP <what> (<why>)` line per check; scripts/e2e.sh
counts them. Probe pods carry the label smoke=<component> and are deleted on exit.
"""
import atexit, base64, hashlib, hmac, json, os, re, secrets, signal, struct, subprocess, sys, time
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

ROOT = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
BUSYBOX = "busybox:1.37"
CURL = "curlimages/curl:8.22.0"
NODE_NS = "lab-smoke"  # PSA privileged; VAP lab-smoke-probes admits only restricted hostNetwork pods
SETTLE = 10  # seconds for the policy controller to program a new pod (infra/k3s/README.md)
AUTH, CODE, HUB = "auth.lab.xmunoz.dev", "code.lab.xmunoz.dev", "hub.lab.xmunoz.dev"


# `kubectl exec -i` now and then delivers no stdin and still exits 0. Runs script $2 only when all $1
# bytes arrived, else exits STDIN_LOST. The x keeps trailing newlines.
STDIN_LOST = 117  # not one of curl's exit codes
WHOLE_STDIN = ('n="$1"; run="$2"; shift 2; in="$(cat; echo x)"; in="${in%x}"; '
               f'[ "$(printf %s "$in" | wc -c)" -eq "$n" ] || exit {STDIN_LOST}; '
               'printf %s "$in" | sh -c "$run" sh "$@"')


class Smoke:
    BUSYBOX, CURL, NODE_NS = BUSYBOX, CURL, NODE_NS

    def __init__(self, component):
        self.component = component
        self.label = "smoke=" + component.rsplit("/", 1)[-1]
        self.ctx = os.environ["KUBE_CONTEXT"]
        self.full = os.environ.get("SMOKE_FULL") == "1"  # the full tier: weekly `e2e.sh --full`
        self.ci = os.environ.get("GITHUB_ACTIONS") == "true"  # a CI runner has direct internet
        self.failed = 0
        self._cleanups = []
        self._probe_ns = set()
        atexit.register(self._cleanup)
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))

    # ------------------------------------------------------------ results
    def ok(self, what):
        print("ok " + what, flush=True)
        return True

    def bad(self, what, why=""):
        print(f"FAIL {what}" + (f": {why}" if why else ""), flush=True)
        self.failed += 1
        return False

    def skip(self, what, why):
        print(f"SKIP {what} ({why})", flush=True)
        return False

    def check(self, what, cond, why=""):
        """ok if cond, else FAIL with why. Returns cond."""
        return self.ok(what) if cond else self.bad(what, why)

    def denial(self, what, control, blocked, why="", control_why="the allowed path failed"):
        """A denial means something only if the allowed path works: control False -> SKIP."""
        if not control:
            return self.skip(what, "control: " + control_why)
        return self.check(what, blocked, why or "it got through")

    def internet(self, what, reached, why=""):
        """A check that needs direct internet: FAIL in CI, SKIP in a sandbox without it."""
        if reached:
            return self.ok(what)
        return self.bad(what, why) if self.ci else self.skip(what, "no direct internet here" + (": " + why if why else ""))

    def done(self):
        sys.exit(1 if self.failed else 0)

    def core_ends(self):
        """The core tier (nightly, PRs that change an authorization path) stops here; the checks below
        run in the full tier only (weekly `e2e.sh --full`). Put each boundary's denial above."""
        if not self.full:
            self.done()

    def on_exit(self, fn):
        """Runs fn on exit (before the probes are deleted), even after a failure or SIGTERM."""
        self._cleanups.append(fn)

    # ------------------------------------------------------------ kubectl
    def run(self, cmd, input=None, timeout=120):
        """(rc, stdout + stderr) of a command; never raises."""
        try:
            p = subprocess.run(cmd, input=input, capture_output=True, text=True, timeout=timeout)
            return p.returncode, (p.stdout + p.stderr).strip()
        except subprocess.TimeoutExpired:
            return 124, f"timed out after {timeout}s: {' '.join(cmd[:4])}"

    def k(self, *args, input=None, timeout=120):
        """(rc, output) of kubectl --context <ctx> <args>."""
        return self.run(["kubectl", "--context", self.ctx, *args], input=input, timeout=timeout)

    def backup(self, ns, name, tag):
        """Runs CronJob <name>-backup now: (it completed, its log)."""
        job = f"smoke-backup-{tag}"
        drop = lambda: self.k("-n", ns, "delete", "job", job, "--ignore-not-found", "--wait=true", timeout=90)
        drop()
        self.on_exit(drop)
        self.k("-n", ns, "create", "job", job, f"--from=cronjob/{name}-backup")
        ok = self.k("-n", ns, "wait", "job/" + job, "--for=condition=complete", "--timeout=120s", timeout=150)[0] == 0
        return ok, self.out("-n", ns, "logs", "job/" + job, "--tail=-1")

    def restore(self, name, *copy):
        """(exit code, output) of scripts/restore.sh <name> [copy]: the service is down meanwhile."""
        return self.run([os.path.join(ROOT, "scripts", "restore.sh"), name, *copy], timeout=900)

    def k_split(self, *args, input=None, timeout=120):
        """(rc, stdout, stderr) of kubectl, for answers whose warnings must stay apart."""
        try:
            p = subprocess.run(["kubectl", "--context", self.ctx, *args], input=input, capture_output=True,
                               text=True, timeout=timeout)
            return p.returncode, p.stdout, p.stderr
        except subprocess.TimeoutExpired:
            return 124, "", f"timed out after {timeout}s"

    def out(self, *args, **kw):
        """kubectl output on success, "" on failure."""
        rc, out = self.k(*args, **kw)
        return out if rc == 0 else ""

    def get(self, *args):
        """kubectl get ... -o json as a dict ({} if missing)."""
        try:
            return json.loads(self.out("get", *args, "-o", "json"))
        except ValueError:
            return {}

    def secret(self, ns, name, key):
        """A Secret's value (fake in e2e), for comparing, never for printing."""
        v = self.out("-n", ns, "get", "secret", name, "-o", "jsonpath={.data." + key.replace(".", "\\.") + "}")
        return base64.b64decode(v).decode() if v else ""

    def can(self, user, verb, resource, ns="", group=""):
        """SubjectAccessReview: may <user> <verb> <resource> in <ns>?"""
        groups = ["system:authenticated"]
        if user.startswith("system:serviceaccount:"):
            groups += ["system:serviceaccounts", "system:serviceaccounts:" + user.split(":")[2]]
        sar = {"apiVersion": "authorization.k8s.io/v1", "kind": "SubjectAccessReview",
               "spec": {"user": user, "groups": groups,
                        "resourceAttributes": {"verb": verb, "resource": resource, "group": group, "namespace": ns}}}
        return self.out("create", "-f", "-", "-o", "jsonpath={.status.allowed}", input=json.dumps(sar)) == "true"

    def raw(self, path):
        """GET through the API server (service or pod proxy); "" on error."""
        return self.out("get", "--raw", path, timeout=60)

    # ------------------------------------------------------------ probe pods
    def probe(self, ns, name, labels=None, image=BUSYBOX, cmd=("sleep", "1800"), env=None,
              host_network=False, pod_security=None, mem="32Mi", uid=65534, claim=""):
        """Starts a long-lived, restricted pod; returns "ns/name". labels: dict of the labels under test;
        claim: a PersistentVolumeClaim to mount read-only at /claim."""
        lab = {self.label.split("=")[0]: self.label.split("=")[1], **(labels or {})}
        c = {"name": "c", "image": image, "command": list(cmd),
             "resources": {"requests": {"cpu": "10m", "memory": "16Mi"}, "limits": {"cpu": "100m", "memory": mem}},
             "securityContext": {"runAsNonRoot": True, "runAsUser": uid, "allowPrivilegeEscalation": False,
                                 "capabilities": {"drop": ["ALL"]}, "seccompProfile": {"type": "RuntimeDefault"}}}
        if env:
            c["env"] = env
        pod = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": name, "namespace": ns, "labels": lab},
               "spec": {"terminationGracePeriodSeconds": 1, "automountServiceAccountToken": False,
                        "hostNetwork": host_network, "restartPolicy": "Never",
                        "securityContext": pod_security or {}, "containers": [c]}}
        if claim:
            c["volumeMounts"] = [{"name": "claim", "mountPath": "/claim", "readOnly": True}]
            pod["spec"]["volumes"] = [{"name": "claim", "persistentVolumeClaim": {"claimName": claim}}]
        if not self._probe_ns:
            self._cleanup_probes()  # leftovers of an interrupted run
        self._probe_ns.add(ns)
        self.k("-n", ns, "delete", "pod", name, "--ignore-not-found", "--timeout=60s")
        self.k("apply", "-f", "-", input=json.dumps(pod))
        return f"{ns}/{name}"

    def ready(self, *pods, settle=True):
        """Waits until the pods are Ready, then once for SETTLE: a fresh pod is unfiltered until
        the policy controller programs it. Returns the pods that never got Ready."""
        bad = [p for p in pods if self.k("-n", p.split("/")[0], "wait", "pod/" + p.split("/")[1],
                                         "--for=condition=Ready", "--timeout=120s", timeout=150)[0]]
        if settle:
            time.sleep(SETTLE)
        return bad

    def sh(self, pod, script, *args, input=None, timeout=120):
        """(rc, output) of `sh -c script` in a pod; args are $1... input (text) reaches the script whole or not at all."""
        ns, name = pod.split("/")
        if input is None:
            return self.k("-n", ns, "exec", name, "--", "sh", "-c", script, "sh", *args, timeout=timeout)
        for _ in range(5):  # the script hasn't run when stdin was lost: a retry repeats nothing
            rc, out = self.k("-n", ns, "exec", "-i", name, "--", "sh", "-c", WHOLE_STDIN, "sh", str(len(input.encode())),
                             script, *args, input=input, timeout=timeout)
            if rc != STDIN_LOST:
                return rc, out
        return rc, "kubectl exec lost stdin 5 times"

    def tcp(self, pod, host, port, wait=5):
        """True if pod connects to host:port (busybox or curl nc)."""
        rc, out = self.sh(pod, f'nc -z -w {wait} "$1" "$2" && echo OPEN || echo CLOSED', host, str(port))
        return out.splitlines()[-1:] == ["OPEN"]

    def curl(self, pod, url, *args, timeout=30):
        """(status, body) of curl in a curl pod; status 0 if the connection failed (body: curl's error)."""
        rc, out = self.sh(pod, 't="$1"; shift; curl -sS -m "$t" -w "\\n%{http_code}" "$@"', str(timeout), url, *args,
                          timeout=timeout + 30)
        body, _, code = out.rpartition("\n")
        code = code.strip()
        return (int(code), body) if code.isdigit() and int(code) else (0, out)

    def scale(self, ns, deployment, n):
        """Scales a Deployment. At 0 Flux leaves it alone, else its 10-minute reconcile starts it again mid-check."""
        pause = "disabled" if n == 0 else None
        rc, out = self.k("-n", ns, "patch", "deployment", deployment, "--type=merge", "-p", json.dumps(
            {"metadata": {"annotations": {"kustomize.toolkit.fluxcd.io/reconcile": pause}}, "spec": {"replicas": n}}))
        if rc:
            print(f"scale {ns}/{deployment} to {n} failed: {out[:200]}", flush=True)

    def _cleanup_probes(self):
        for ns in sorted(self._probe_ns) or [None]:
            scope = ["-n", ns] if ns else ["-A"]
            self.k("delete", "pod", *scope, "-l", self.label, "--ignore-not-found", "--timeout=60s", timeout=90)

    def _cleanup(self):
        for fn in reversed(self._cleanups):
            try:
                fn()
            except Exception as e:  # cleanup must not hide the results
                print(f"cleanup: {e}", file=sys.stderr)
        if self._probe_ns:
            self._cleanup_probes()

    # ------------------------------------------------------------ Flux
    def flux_ready(self):
        """The component's Flux objects are Ready at the current revision (scripts/lib/flux.sh)."""
        rc, out = self.run(["bash", "-c", 'source "$1/scripts/lib/flux.sh" && flux_ready "$2"', "bash", ROOT,
                            self.component], timeout=600)
        print(out, flush=True)
        if rc:
            self.failed += 1
        return rc == 0


def wait_until(fn, secs, step=2):
    """fn() until truthy or secs elapsed; returns the last value."""
    end = time.time() + secs
    while True:
        v = fn()
        if v or time.time() >= end:
            return v
        time.sleep(step)


def jwt_claims(token):
    """The payload of a JWT (not verified: for comparing claims only)."""
    try:
        p = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))
    except (IndexError, ValueError):
        return {}


def jload(text, default=None):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def secret_env(name, secret, key):
    """An env entry from a Secret key, for probes that use a value without printing it."""
    return {"name": name, "valueFrom": {"secretKeyRef": {"name": secret, "key": key}}}


# ---------------------------------------------------------------- realm contoso tokens
class Contoso:
    """Access tokens of realm contoso for Marta (Ana and Luis on request). lab-cli needs a browser,
    so start() copies it (same scope mappings and audience mapper) as two public direct-grant
    clients: smoke-gw-<tag> (5 min) and smoke-gw-<tag>-short (10 s). Admin calls and the users'
    passwords stay in a probe in identity (Secret env); tokens stay in variables, never printed."""

    def __init__(self, s, tag):
        self.s, self.tag, self.pod = s, tag, None
        self._tok, self._at = "", 0.0
        self.passwords = {}  # of add_user's users

    def _sh(self, script, *args):
        """Runs in the probe with $KC, $AT (a master admin token) and the users' passwords set."""
        pre = ('AT="$(curl -sS -m 30 -d grant_type=password -d client_id=admin-cli --data-urlencode "username=$KCU" '
               '--data-urlencode "password=$KCP" "$KC/realms/master/protocol/openid-connect/token" | '
               'sed -n "s/.*\\"access_token\\":\\"\\([^\\"]*\\)\\".*/\\1/p")"; ')
        return self.s.sh(self.pod, pre + script, *args)[1]

    def admin(self, method, path, body=None):
        """(status, parsed JSON or None) of an admin REST call under /admin/realms."""
        out = self._sh('if [ -n "$3" ]; then curl -sS -m 30 -X "$1" -w "\\n%{http_code}" -H "Authorization: Bearer $AT" '
                       '-H "content-type: application/json" -d "$3" "$KC/admin/realms$2"; '
                       'else curl -sS -m 30 -X "$1" -w "\\n%{http_code}" -H "Authorization: Bearer $AT" "$KC/admin/realms$2"; fi',
                       method, path, json.dumps(body) if body is not None else "")
        body, _, code = out.rpartition("\n")
        return (int(code) if code.strip().isdigit() else 0), jload(body)

    def adm(self, method, path, body=None):
        """Admin REST call under /admin/realms/contoso; the parsed JSON (or None)."""
        return self.admin(method, "/contoso" + path, body)[1]

    def _client_id(self, client):
        found = self.adm("GET", "/clients?clientId=" + client) or []
        return found[0]["id"] if found else ""

    def _delete_clients(self):
        for c in (f"smoke-gw-{self.tag}", f"smoke-gw-{self.tag}-short"):
            cid = self._client_id(c)
            if cid:
                self.adm("DELETE", "/clients/" + cid)

    def start(self, extra_env=()):
        """True once the probe and both clients exist. extra_env: more env entries for the probe."""
        ref = secret_env
        env = [{"name": "KC", "value": "http://keycloak:8080"}, ref("KCU", "keycloak-admin", "username"),
               ref("KCP", "keycloak-admin", "password"), ref("MA", "keycloak-contoso-users", "marta"),
               ref("AN", "keycloak-contoso-users", "ana"), ref("LU", "keycloak-contoso-users", "luis"), *extra_env]
        self.pod = self.s.probe("identity", "smoke-ct-" + self.tag, {"lab.ai/keycloak-client": "true"},
                                image=CURL, env=env)
        if self.s.ready(self.pod):
            return False
        self.s.on_exit(self._delete_clients)
        self._delete_clients()  # leftovers of an interrupted run
        lc = (self.adm("GET", "/clients?clientId=lab-cli") or [{}])[0]
        if not lc.get("id"):
            return False
        roles = self.adm("GET", f"/clients/{lc['id']}/scope-mappings/realm") or []
        for client, life in ((f"smoke-gw-{self.tag}", "300"), (f"smoke-gw-{self.tag}-short", "10")):
            d = {k: v for k, v in lc.items() if k not in ("id", "protocolMappers")}
            d.update(clientId=client, directAccessGrantsEnabled=True, standardFlowEnabled=False, redirectUris=[],
                     webOrigins=[], protocolMappers=[{k: v for k, v in m.items() if k != "id"}
                                                     for m in lc.get("protocolMappers", [])])
            d.setdefault("attributes", {})["access.token.lifespan"] = life
            self.adm("POST", "/clients", d)
            cid = self._client_id(client)
            if not cid:
                return False
            self.adm("POST", f"/clients/{cid}/scope-mappings/realm", roles)
        return True

    def add_user(self, user, groups):
        """A throwaway user in these groups, deleted on exit: its own `sub`, so its own full budget.
        For BUDGET_USER (scripts/lib/code_rules.py). True once it exists; its password: self.passwords."""
        drop = lambda: [self.adm("DELETE", f"/users/{u['id']}") for u in self.adm("GET", f"/users?exact=true&username={user}") or []]
        self.s.on_exit(drop)
        drop()
        self.passwords[user] = secrets.token_hex(16)
        return self.admin("POST", "/contoso/users", {
            "username": user, "email": f"{user}@contoso.example", "emailVerified": True, "firstName": "Smoke", "lastName": "Budget",
            "enabled": True, "groups": ["/" + g for g in groups],
            "credentials": [{"type": "password", "value": self.passwords[user], "temporary": False}]})[0] == 201

    def grant(self, user="marta", short=False):
        """The token endpoint's JSON for a password grant ({} on failure)."""
        client = f"smoke-gw-{self.tag}" + ("-short" if short else "")
        out = self._sh('case "$2" in ana) PW="$AN" ;; luis) PW="$LU" ;; marta) PW="$MA" ;; *) PW="$3" ;; esac; '
                       'curl -sS -m 30 -d grant_type=password -d client_id="$1" -d scope=openid '
                       '--data-urlencode username="$2" --data-urlencode "password=$PW" '
                       '"$KC/realms/contoso/protocol/openid-connect/token"', client, user, self.passwords.get(user, ""))
        return jload(out, {}) or {}

    def mint(self, user="marta", short=False):
        return self.grant(user, short).get("access_token", "")

    def token(self):
        """Marta's 5 min token, re-minted after 240 s."""
        if not self._tok or time.time() - self._at > 240:
            self._tok, self._at = self.mint(), time.time()
        return self._tok

    def exchange(self, subject_token, client="lab-gateway-exchange", audience="contoso-hr"):
        """RFC 8693 token exchange: (status, token endpoint JSON). lab-gateway-exchange
        authenticates with $GX (start() with GX in extra_env); any other client is public."""
        out = self._sh('if [ "$1" = lab-gateway-exchange ]; then a="-u"; b="$1:$GX"; else a="-d"; b="client_id=$1"; fi; '
                       'curl -sS -m 30 -w "\\n%{http_code}" "$a" "$b" -d grant_type=urn:ietf:params:oauth:grant-type:token-exchange '
                       '-d subject_token_type=urn:ietf:params:oauth:token-type:access_token --data-urlencode "subject_token=$3" '
                       '-d "audience=$2" "$KC/realms/contoso/protocol/openid-connect/token"', client, audience, subject_token)
        body, _, code = out.rpartition("\n")
        return (int(code) if code.strip().isdigit() else 0), (jload(body, {}) or {})

    def renew(self, refresh_token):
        """The access token of a refresh_token grant (roles re-read)."""
        out = self._sh('curl -sS -m 30 -d grant_type=refresh_token -d client_id="$1" --data-urlencode "refresh_token=$2" '
                       '"$KC/realms/contoso/protocol/openid-connect/token"', f"smoke-gw-{self.tag}", refresh_token)
        return (jload(out, {}) or {}).get("access_token", "")

    def group(self, action, user, group):
        """add|remove a user's membership of a group (a role's IdP group); False if the user or group isn't found."""
        u = self.adm("GET", f"/users?username={user}&exact=true") or []
        g = [x for x in self.adm("GET", "/groups?exact=true&search=" + group) or [] if x["name"] == group]
        if not u or not g:
            return False
        self.adm("PUT" if action == "add" else "DELETE", f"/users/{u[0]['id']}/groups/{g[0]['id']}")
        return True


# ---------------------------------------------------------------- browser on the public entry
class Response:
    """A curl -i answer: st, headers (lowercase), cookies (Set-Cookie values), body, loc, query."""

    def __init__(self, raw):
        # Universal newlines (subprocess text mode) already turned CRLF into LF.
        lines = raw.replace("\r\n", "\n").rstrip("\n").split("\n")
        self.st = int(lines[-1]) if lines and lines[-1].strip().isdigit() else 0
        head, _, self.body = "\n".join(lines[:-1]).partition("\n\n")
        while self.body.startswith("HTTP/") and "\n\n" in self.body:  # 100 Continue and the like
            head, _, self.body = self.body.partition("\n\n")
        self.headers, self.cookies = {}, []
        for line in head.split("\n")[1:]:
            key, _, v = line.partition(":")
            key, v = key.strip().lower(), v.strip()
            self.headers[key] = v
            if key == "set-cookie":
                self.cookies.append(v)
        self.loc = self.headers.get("location", "")
        self.query = {k: v[0] for k, v in parse_qs(urlsplit(self.loc).query).items()}
        self.raw = raw

    def json(self):
        return jload(self.body)

    def form(self, field):
        """The form holding an input named field: {"action", "names", "hidden"} or None."""
        class Forms(HTMLParser):
            def __init__(p):
                super().__init__(); p.forms, p.cur = [], None

            def handle_starttag(p, t, a):
                a = dict(a)
                if t == "form":
                    p.cur = {"action": a.get("action") or "", "names": [], "hidden": {}}; p.forms.append(p.cur)
                elif t == "input" and p.cur is not None and a.get("name"):
                    p.cur["names"].append(a["name"])
                    if a.get("type") == "hidden":
                        p.cur["hidden"][a["name"]] = a.get("value") or ""

            def handle_endtag(p, t):
                if t == "form":
                    p.cur = None
        f = Forms(); f.feed(self.body)
        return next((x for x in f.forms if field in x["names"]), None)

    def cookie_check(self, rx, life_max=0):
        """"ok" if every cookie matching rx is host-only (a `__Host-` name, no Domain, Path=/), Secure,
        HttpOnly, SameSite=Lax (and lives at most life_max s), else what is wrong. Values are never shown."""
        cs = [c for c in self.cookies if re.match(rx, c)]
        if not cs:
            return "no cookie " + rx
        errs = set()
        for c in cs:
            a = {}
            for x in c.split(";")[1:]:
                key, _, v = x.strip().partition("="); a[key.lower()] = v
            if not c.startswith("__Host-"):
                errs.add("name without __Host-")
            if "domain" in a:
                errs.add("Domain=" + a["domain"])
            if a.get("path") != "/":
                errs.add("Path=" + a.get("path", "-"))
            errs |= {"no " + f for f in ("secure", "httponly") if f not in a}
            if a.get("samesite", "").lower() != "lax":
                errs.add("SameSite=" + a.get("samesite", "-"))
            if life_max:
                life = None
                if "max-age" in a:
                    life = int(a["max-age"])
                elif "expires" in a and "date" in self.headers:
                    life = int((parsedate_to_datetime(a["expires"]) - parsedate_to_datetime(self.headers["date"])).total_seconds())
                if life is None or not 0 < life <= life_max:
                    errs.add(f"lifetime={life}")
        return "ok" if not errs else " ".join(sorted(errs))

    def brief(self):
        """What a failed step may print: status, Location without its query, the page title; curl's error if no answer."""
        if not self.st:
            return "0 " + (re.findall(r"curl: \(\d+\).*|<no form with .*>", self.raw) or ["no answer"])[0]
        title = (re.findall(r"<title>([^<]*)", self.body) or ["-"])[0].strip()
        return f"{self.st} {self.loc.split('?')[0]} {title}"


def totp(secret, offset=0):
    """RFC 6238 code for Keycloak's raw (not base32) secret."""
    h = hmac.new(secret.encode(), struct.pack(">Q", int(time.time()) // 30 + offset), hashlib.sha1).digest()
    o = h[-1] & 15
    return "%06d" % ((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1000000)


class Browser:
    """A hostNetwork curl pod in lab-smoke calling the public LoadBalancer IP with --resolve, so
    requests take the internet's path (ServiceLB, listener, route, backend). Cookie jars stay
    in the pod; it trusts Pebble's intermediate from the public certificate (never tls.key)."""

    def __init__(self, s, name):
        self.s, self.pod = s, s.probe(NODE_NS, name, {"role": "internet"}, image=CURL, host_network=True)
        self.lb, self.res = "", []

    def start(self):
        if self.s.ready(self.pod, settle=False):
            return False
        self.lb = self.s.out("-n", "platform", "get", "svc", "public-gateway",
                             "-o", "jsonpath={.status.loadBalancer.ingress[0].ip}")
        self.res = [x for h in (AUTH, CODE, HUB) for x in ("--resolve", f"{h}:443:{self.lb}", "--resolve", f"{h}:80:{self.lb}")]
        chain = self.s.secret("platform", "public-gateway-tls", "tls.crt")
        ca = "".join(re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----\n?", chain, re.S)[1:2])
        return bool(self.lb and ca) and self.s.sh(self.pod, "cat > /tmp/ca.pem", input=ca)[0] == 0

    def get(self, jar, *args, timeout=30):
        """curl -i in the pod with its own cookie jar; no -L, so each hop is checked."""
        rc, out = self.s.sh(self.pod, 'j="$1"; t="$2"; shift 2; curl -sS -i -m "$t" --cacert /tmp/ca.pem -b "/tmp/$j" '
                                      '-c "/tmp/$j" -w "\\n%{http_code}" "$@"', jar, str(timeout), *self.res, *args,
                            timeout=timeout + 30)
        return Response(out)

    def new_jar(self, jar):
        self.s.sh(self.pod, ': > "/tmp/$1"', jar)

    def follow(self, jar, r):
        """Follows redirects while they stay on the auth host."""
        for _ in range(5):
            if r.st not in (301, 302, 303, 307) or not r.loc.startswith(f"https://{AUTH}/"):
                break
            r = self.get(jar, r.loc)
        return r

    def submit(self, jar, field, page, **values):
        """Posts the form holding input <field> with its hidden fields and values."""
        f = page.form(field)
        if not f or not f["action"].startswith(f"https://{AUTH}/"):
            return Response(f"<no form with {field}>\n0")
        data = [x for k, v in {**f["hidden"], **values}.items() for x in ("--data-urlencode", f"{k}={v}")]
        return self.get(jar, *data, f["action"])

    def user(self, action, name, email="", password=""):
        """create|delete a throwaway user in realm lab-admin (kcadm as the bootstrap admin inside
        the Keycloak pod; KC_CLI_PASSWORD keeps the password off command lines). True on success."""
        script = '''set -eu
kc=/opt/keycloak/bin/kcadm.sh cfg=/tmp/kcadm-$2.config
trap 'rm -f "$cfg"' EXIT
KC_CLI_PASSWORD="$KC_BOOTSTRAP_ADMIN_PASSWORD" $kc config credentials --config "$cfg" \\
  --server http://localhost:8080 --realm master --user "$KC_BOOTSTRAP_ADMIN_USERNAME" >/dev/null 2>&1
id="$($kc get users --config "$cfg" -r lab-admin -q username="$2" -q exact=true --fields id --format csv --noquotes)"
[ -z "$id" ] || $kc delete "users/$id" --config "$cfg" -r lab-admin
[ "$1" = delete ] && { echo done; exit 0; }
$kc create users --config "$cfg" -r lab-admin -s username="$2" -s email="$3" -s emailVerified=true \\
  -s firstName=Smoke -s lastName="$2" -s enabled=true -s 'requiredActions=["CONFIGURE_TOTP"]' >/dev/null 2>&1
$kc set-password --config "$cfg" -r lab-admin --username "$2" --new-password "$4" >/dev/null
echo done'''
        rc, out = self.s.k("-n", "identity", "exec", "deploy/keycloak", "-c", "keycloak", "--", "bash", "-c", script,
                           "user", action, name, email, password, timeout=120)
        return out.splitlines()[-1:] == ["done"]

    def login(self, jar, user, password, host=CODE, title="<title>Open WebUI"):
        """lab-admin password + TOTP enrolment on `host` until its page (`title` in it; default
        Open WebUI at code.lab). Returns (step, secret, callback, last): step "home" when done,
        else the last step reached."""
        self.new_jar(jar)
        step, secret, cb = "start", "", None
        r = self.follow(jar, self.get(jar, f"https://{host}/"))
        if r.form("password"):
            step, r = "password", self.follow(jar, self.submit(jar, "password", r, username=user, password=password))
        if step == "password" and r.form("totp") and "totpSecret" in r.form("totp")["hidden"]:
            step, secret = "totp", r.form("totp")["hidden"]["totpSecret"]
            while time.time() % 30 > 26:  # not at the end of a 30 s window
                time.sleep(1)
            r = self.submit(jar, "totp", r, totp=totp(secret), userLabel="smoke")
        if step == "totp" and r.st == 302 and r.loc.startswith(f"https://{host}/oauth2/callback?"):
            step, r = "callback", self.get(jar, r.loc)
            cb = r
        if step == "callback" and r.st == 302 and r.loc in ("/", f"https://{host}/"):
            step, r = "landed", self.get(jar, f"https://{host}/")
        if step == "landed" and r.st == 200 and title in r.body:
            step = "home"
        return step, secret, cb, r
