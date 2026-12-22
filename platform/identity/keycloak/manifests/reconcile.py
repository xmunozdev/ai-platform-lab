"""Reconciles realm contoso's clients, roles and identity providers with realms/contoso.json, after --import-realm,
plus realms/agents.json: the hosted agents' clients, generated from the catalog, never in the import.

--import-realm skips a realm that exists, so this applies the file's realm roles (created, and
their description), groups (created) and the file's users' memberships of them (added, never removed),
clients (created, or updated in place: settings, secret, attributes), each client's protocol mappers, its realm-role scope mappings and its service account's realm
roles (missing ones added, extra ones among the file's realm roles removed), and its identity
providers (created, or updated in place: settings and config). Never otherwise users,
passwords, credentials, sessions or linked accounts; never deletes a provider, and a role only if it is RETIRED (the business
roles that are groups now: deleting one drops it from every user, client scope and service account). The one client it deletes
is one federated to the same service account of namespace agents as a client of the files, which don't have it:
Keycloak finds a federated client by its subject alone, so it would break the live one. Other clients that aren't in the
files (a removed agent's, the owner's, a smoke's) are left alone.

Signs in to realm master as client lab-bootstrap (client credentials). A client's `${VAR}`
secret and a provider's `${VAR}` config values are filled from the environment; an unset one
fails the run (a literal "${...}" would be a secret known from Git). Logs names and counts only, never tokens or secrets. Standard library.
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

KC = os.environ.get("KC", "http://keycloak:8080").rstrip("/")
REALM_FILE = os.environ.get("REALM_FILE", "/realms/contoso.json")
AGENTS_FILE = os.environ.get("AGENTS_FILE", "/app/agents.json")
VAR = re.compile(r"^\$\{([A-Z0-9_]+)\}$")
RETIRED = {"employee", "hr", "finance", "manager", "developer"}  # business roles that are groups now (ADR 0046)
# Never an agent's client: Keycloak's built-in ones, and the audience of every user's gateway token (as in hosted.py).
RESERVED = {"account", "account-console", "admin-cli", "broker", "realm-management", "security-admin-console", "lab-gateway"}
AGENTS_SUBJECT = "system:serviceaccount:agents:"  # a federated client of this subject is ours


class Failed(Exception):
    pass


def call(method, path, body=None, token=None, form=None):
    """(status, parsed JSON or None) of a request to Keycloak."""
    headers, data = {}, None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(KC + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            text = r.read().decode()
            return r.status, json.loads(text) if text.strip() else None
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, OSError) as e:
        raise Failed(f"{method} {path.split('?')[0]}: {e.__class__.__name__}") from None


class Admin:
    """Admin REST calls under /admin/realms/<realm>, with a fresh token when the last is old."""

    def __init__(self, realm):
        self.realm, self.tok, self.at = realm, "", 0.0

    def token(self):
        if time.time() - self.at > 30:
            code, d = call("POST", "/realms/master/protocol/openid-connect/token",
                           form={"grant_type": "client_credentials", "client_id": os.environ["CID"],
                                 "client_secret": os.environ["CS"]})
            if code != 200 or not (d or {}).get("access_token"):
                raise Failed(f"no token for the bootstrap client (HTTP {code}; check Secret keycloak-bootstrap-client)")
            self.tok, self.at = d["access_token"], time.time()
        return self.tok

    def __call__(self, method, path, body=None, ok=(200, 201, 204)):
        code, d = call(method, f"/admin/realms/{self.realm}{path}", body, self.token())
        if code not in ok:
            raise Failed(f"{method} realms/{self.realm}{path.split('?')[0]}: HTTP {code}")
        return d


def fill_secret(client):
    """The client with its `${VAR}` secret filled from the environment."""
    m = VAR.match(str(client.get("secret", "")))
    if not m:
        return client
    value = os.environ.get(m.group(1))
    if not value:
        raise Failed(f"client {client['clientId']}: ${{{m.group(1)}}} is not set")
    return {**client, "secret": value}


def fill_config(provider):
    """The identity provider with its `${VAR}` config values filled from the environment."""
    config = {}
    for k, v in (provider.get("config") or {}).items():
        m = VAR.match(str(v))
        if m and not os.environ.get(m.group(1)):
            raise Failed(f"identity provider {provider['alias']}: ${{{m.group(1)}}} is not set")
        config[k] = os.environ[m.group(1)] if m else v
    return {**provider, "config": config}


def sync_providers(realm, adm):
    for p in realm.get("identityProviders", []):
        p = fill_config(p)
        path = "/identity-provider/instances/" + urllib.parse.quote(p["alias"])
        cur = adm("GET", path, ok=(200, 404))
        if cur is None:
            adm("POST", "/identity-provider/instances", p)
            print(f"identity provider {p['alias']}: created")
        else:
            adm("PUT", path, {**cur, **p, "config": {**(cur.get("config") or {}), **p["config"]}})
            print(f"identity provider {p['alias']}: updated")


def check_client_flow(realm, adm):
    """A client signed in by a service-account token (federated-jwt) needs the realm's client
    authentication flow to offer it. A built-in flow can't be edited, so a realm made before Keycloak
    26.5 needs the console (Authentication: duplicate the flow, add "Signed JWT - Federated", bind it)."""
    if not any(c.get("clientAuthenticatorType") == "federated-jwt" for c in realm.get("clients", [])):
        return
    flow = adm("GET", "")["clientAuthenticationFlow"]
    offered = {e.get("providerId") for e in adm("GET", "/authentication/flows/" + urllib.parse.quote(flow) + "/executions") or []}
    if "federated-jwt" not in offered:
        raise Failed(f"realm client authentication flow {flow!r} lacks 'Signed JWT - Federated' (README, Gotchas)")


def sync_roles(adm, roles, have, want, add_path, label):
    """Make `have` (role representations) hold `want` (names), touching only the file's realm roles."""
    names = {r["name"] for r in have}
    add = [adm("GET", "/roles/" + urllib.parse.quote(n)) for n in want if n not in names]
    drop = [r for r in have if r["name"] in roles and r["name"] not in want]
    if add:
        adm("POST", add_path, add)
    if drop:
        adm("DELETE", add_path, drop)
    if add or drop:
        print(f"{label}: +{len(add)} -{len(drop)} realm roles")


def sync_groups(realm, adm):
    """The file's top-level groups exist, and each file user already in the realm is in its groups: only
    ever added to a group (the IdP admin removes people), never created or changed otherwise."""
    live = {g["name"]: g["id"] for g in adm("GET", "/groups?max=1000") or []}
    for g in realm.get("groups", []):
        if g["name"] not in live:
            adm("POST", "/groups", {"name": g["name"]})
            live[g["name"]] = next(x["id"] for x in adm("GET", "/groups?exact=true&search=" + urllib.parse.quote(g["name"])) or []
                                   if x["name"] == g["name"])
            print(f"group {g['name']}: created")
    for u in realm.get("users", []):
        want = [x.lstrip("/") for x in u.get("groups", [])]
        found = adm("GET", "/users?exact=true&username=" + urllib.parse.quote(u["username"])) if want else []
        if not found:
            continue
        have = {g["name"] for g in adm("GET", f"/users/{found[0]['id']}/groups") or []}
        add = [n for n in want if n not in have and n in live]
        for n in add:
            adm("PUT", f"/users/{found[0]['id']}/groups/{live[n]}")
        if add:
            print(f"user {u['username']}: +{len(add)} groups")


def with_agents(realm, agents):
    """The realm file plus the agents' clients and scope mappings, and the protocol mappers they add to its clients.
    An agent never takes over a client of the realm file or a reserved one."""
    clients = {c["clientId"]: c for c in realm["clients"]}
    taken = sorted((clients.keys() | RESERVED) & {c["clientId"] for c in agents["clients"]})
    lost = sorted(agents["protocolMappers"].keys() - clients.keys())
    if taken or lost:
        raise Failed(f"agents.json: clients already in the realm: {taken}; mappers for clients not in it: {lost}")
    own = [{**c, "protocolMappers": c.get("protocolMappers", []) + agents["protocolMappers"][c["clientId"]]}
           if c["clientId"] in agents["protocolMappers"] else c for c in realm["clients"]]
    return {**realm, "clients": agents["clients"] + own,
            "scopeMappings": realm.get("scopeMappings", []) + agents["scopeMappings"]}


def mapper_key(m):
    return (m.get("protocol"), m.get("protocolMapper"), json.dumps(m.get("config") or {}, sort_keys=True))


def reconcile(realm, adm):
    roles = {r["name"] for r in realm.get("roles", {}).get("realm", [])}
    live = {r["name"]: r for r in adm("GET", "/roles?briefRepresentation=false&max=1000") or []}
    for r in realm.get("roles", {}).get("realm", []):
        want = {"name": r["name"], "description": r.get("description", "")}
        if r["name"] not in live:
            adm("POST", "/roles", want)
            print(f"role {r['name']}: created")
        elif (live[r["name"]].get("description") or "") != want["description"]:
            adm("PUT", "/roles/" + urllib.parse.quote(r["name"]), {**live[r["name"]], **want})
            print(f"role {r['name']}: updated")

    sync_groups(realm, adm)
    for name in sorted(RETIRED & set(live) - roles):
        adm("DELETE", "/roles/" + urllib.parse.quote(name))
        live.pop(name)
        print(f"role {name}: deleted (retired)")

    sync_providers(realm, adm)
    check_client_flow(realm, adm)
    scope = {m["client"]: m.get("roles", []) for m in realm.get("scopeMappings", []) if "client" in m}
    accounts = {u["serviceAccountClientId"]: u.get("realmRoles", []) for u in realm.get("users", [])
                if u.get("serviceAccountClientId")}
    mine = {c["clientId"] for c in realm.get("clients", [])}
    subjects = {(c.get("attributes") or {}).get("jwt.credential.sub") for c in realm.get("clients", [])}
    for cur in adm("GET", "/clients?max=1000") or []:
        sub = (cur.get("attributes") or {}).get("jwt.credential.sub", "")
        if cur.get("clientAuthenticatorType") == "federated-jwt" and sub.startswith(AGENTS_SUBJECT) and sub in subjects \
                and cur["clientId"] not in mine:
            adm("DELETE", f"/clients/{cur['id']}")
            print(f"client {cur['clientId']}: deleted (federated to {sub}, another client's)")
    for c in realm.get("clients", []):
        c = fill_secret(c)
        cid = c["clientId"]
        found = adm("GET", "/clients?search=false&clientId=" + urllib.parse.quote(cid)) or []
        if not found:
            adm("POST", "/clients", c)
            found = adm("GET", "/clients?search=false&clientId=" + urllib.parse.quote(cid)) or []
            print(f"client {cid}: created")
        else:
            cur = found[0]
            rep = {k: v for k, v in c.items() if k != "protocolMappers"}
            rep["attributes"] = {**(cur.get("attributes") or {}), **(c.get("attributes") or {})}
            adm("PUT", f"/clients/{cur['id']}", {**rep, "id": cur["id"]})
            have = {m["name"]: m for m in adm("GET", f"/clients/{cur['id']}/protocol-mappers/models") or []}
            want = {m["name"]: m for m in c.get("protocolMappers", [])}
            for name, m in want.items():
                if name not in have:
                    adm("POST", f"/clients/{cur['id']}/protocol-mappers/models", m)
                elif mapper_key(have[name]) != mapper_key(m):
                    adm("PUT", f"/clients/{cur['id']}/protocol-mappers/models/{have[name]['id']}",
                        {**m, "id": have[name]["id"]})
            for name, m in have.items():
                if name not in want:
                    adm("DELETE", f"/clients/{cur['id']}/protocol-mappers/models/{m['id']}")
            print(f"client {cid}: updated ({len(want)} mappers)")
        uid = found[0]["id"]
        if cid in scope:
            sync_roles(adm, roles, adm("GET", f"/clients/{uid}/scope-mappings/realm") or [], scope[cid],
                       f"/clients/{uid}/scope-mappings/realm", f"client {cid} scope")
        if cid in accounts and c.get("serviceAccountsEnabled"):
            sa = adm("GET", f"/clients/{uid}/service-account-user")["id"]
            sync_roles(adm, roles, adm("GET", f"/users/{sa}/role-mappings/realm") or [], accounts[cid],
                       f"/users/{sa}/role-mappings/realm", f"client {cid} service account")


def main():
    with open(REALM_FILE) as f:
        realm = json.load(f)
    with open(AGENTS_FILE) as f:
        agents = json.load(f)
    for _ in range(200):  # Keycloak's first boot is slow
        try:
            if call("GET", "/realms/" + realm["realm"])[0] == 200:
                break
        except Failed:
            pass
        time.sleep(3)
    else:
        print("Keycloak or realm " + realm["realm"] + " not up after 10 min")
        return 1
    try:
        reconcile(with_agents(realm, agents), Admin(realm["realm"]))
    except Failed as e:
        print(f"realm {realm['realm']}: {e}")
        return 1
    print(f"realm {realm['realm']}: clients, roles, groups and identity providers match the files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
