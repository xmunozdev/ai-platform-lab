"""reconcile.py against an in-memory realm (no Keycloak)."""
import json
import os
import pathlib
import unittest
from unittest import mock

import reconcile


class Fake:
    """A realm's clients, mappers, roles, scope mappings and service accounts; records writes."""

    def __init__(self):
        self.roles = {"employee": {"name": "employee", "description": ""}, "default-roles-contoso": {"name": "default-roles-contoso"}}
        self.clients, self.mappers, self.scope, self.sa_roles, self.writes = {}, {}, {}, {}, []
        self.users_touched = False
        self.providers = {}
        self.groups, self.members = {}, {"marta": ["extra"]}  # group name -> id; username -> its groups
        self.flow = [{"providerId": "client-secret"}, {"providerId": "federated-jwt"}]  # the realm's client authentication flow

    def add_client(self, rep, mappers=()):
        cid = "id-" + rep["clientId"]
        self.clients[cid] = {**rep, "id": cid}
        self.mappers[cid] = {f"m{i}": {**m, "id": f"m{i}"} for i, m in enumerate(mappers)}
        self.scope[cid], self.sa_roles[cid] = [], [self.roles["default-roles-contoso"]]
        return cid

    def __call__(self, method, path, body=None, ok=None):
        self.writes.append((method, path)) if method != "GET" else None
        parts = path.split("?")[0].strip("/").split("/")
        if not path:
            return {"clientAuthenticationFlow": "clients"}
        if parts[0] == "authentication":
            return self.flow
        if parts[0] == "identity-provider":  # /identity-provider/instances[/<alias>]
            if method == "GET":
                return self.providers.get(parts[2])
            self.providers[body["alias"]] = body
            return None
        if parts[0] == "groups":
            if method == "GET":
                want = path.split("search=")[1] if "search=" in path else None
                return [{"name": n, "id": i} for n, i in self.groups.items() if want in (None, n)]
            self.groups[body["name"]] = "g-" + body["name"]
            return None
        if parts[0] == "users" and "groups" in parts:  # /users/<name>/groups[/<gid>]
            who = self.members.setdefault(parts[1], [])
            if method == "GET":
                return [{"name": n} for n in who]
            who.append(parts[3].removeprefix("g-"))
            return None
        if parts[0] == "users" and "exact=true" in path:
            return [{"id": path.split("username=")[1]}]
        if parts[0] == "users" and "role-mappings" not in path:
            self.users_touched = True
        if parts[0] == "roles":
            if method == "GET" and len(parts) == 1:
                return list(self.roles.values())
            if method == "GET":
                return self.roles[parts[1]]
            if method == "POST":
                self.roles[body["name"]] = body
            elif method == "PUT":
                self.roles[parts[1]] = body
            elif method == "DELETE":
                del self.roles[parts[1]]
                for table in (self.scope, self.sa_roles):
                    for cid in table:
                        table[cid] = [r for r in table[cid] if r["name"] != parts[1]]
            return None
        if parts[0] == "clients" and len(parts) == 2 and method == "DELETE":
            del self.clients[parts[1]]
            return None
        if parts[0] == "clients" and len(parts) == 1:
            if method == "GET" and "clientId=" not in path:
                return list(self.clients.values())
            if method == "GET":
                want = path.split("clientId=")[1]
                return [c for c in self.clients.values() if c["clientId"] == want]
            self.add_client({k: v for k, v in body.items() if k != "protocolMappers"}, body.get("protocolMappers", []))
            return None
        cid = parts[1]
        if parts[0] == "users":  # /users/<sa>/role-mappings/realm, sa == client id here
            return self.roles_op(self.sa_roles, cid, method, body)
        if len(parts) == 2 and method == "PUT":
            self.clients[cid] = body
        elif parts[2] == "protocol-mappers":
            ms = self.mappers[cid]
            if method == "GET":
                return list(ms.values())
            if method == "POST":
                ms[f"n{len(ms)}"] = {**body, "id": f"n{len(ms)}"}
            elif method == "PUT":
                ms[parts[4]] = body
            elif method == "DELETE":
                del ms[parts[4]]
        elif parts[2] == "scope-mappings":
            return self.roles_op(self.scope, cid, method, body)
        elif parts[2] == "service-account-user":
            return {"id": cid}
        return None

    def roles_op(self, table, cid, method, body):
        if method == "GET":
            return list(table[cid])
        if method == "POST":
            table[cid] += body
        else:
            names = {r["name"] for r in body}
            table[cid] = [r for r in table[cid] if r["name"] not in names]
        return None


REALM = {
    "realm": "contoso",
    "roles": {"realm": [{"name": "employee"}, {"name": "hr"}]},
    "clients": [
        {"clientId": "app", "secret": "${APP_SECRET}", "redirectUris": ["https://git/*"], "serviceAccountsEnabled": True,
         "attributes": {"a": "git"},
         "protocolMappers": [{"name": "aud", "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper", "config": {"x": "1"}}]},
        {"clientId": "new-one", "publicClient": True},
    ],
    "scopeMappings": [{"client": "app", "roles": ["employee", "hr"]}],
    "groups": [{"name": "employee"}, {"name": "hr"}],
    "users": [{"username": "marta", "groups": ["/employee"]}, {"username": "ana", "groups": ["/employee", "/hr"]}, {"username": "service-account-app", "serviceAccountClientId": "app", "realmRoles": ["hr"]}],
}


class Reconcile(unittest.TestCase):
    def setUp(self):
        os.environ["APP_SECRET"] = "s3cret"
        self.kc = Fake()
        self.app = self.kc.add_client({"clientId": "app", "redirectUris": ["https://drift/*"], "attributes": {"a": "live", "b": "kept"}},
                                      [{"name": "aud", "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper", "config": {"x": "2"}},
                                       {"name": "owner-made", "protocol": "openid-connect", "protocolMapper": "x", "config": {}}])
        self.kc.add_client({"clientId": "not-in-git"})
        self.kc.scope[self.app] = [self.kc.roles["employee"], {"name": "offline_access"}]
        self.kc.sa_roles[self.app].append(self.kc.roles["employee"])

    def test_live_realm_matches_the_file_and_users_are_untouched(self):
        reconcile.reconcile(REALM, self.kc)
        app = self.kc.clients[self.app]
        self.assertEqual((app["redirectUris"], app["secret"], app["attributes"]), (["https://git/*"], "s3cret", {"a": "git", "b": "kept"}))
        self.assertEqual([(m["name"], m["config"]) for m in self.kc.mappers[self.app].values()], [("aud", {"x": "1"})])
        self.assertIn("hr", self.kc.roles)
        self.assertEqual(sorted(r["name"] for r in self.kc.scope[self.app]), ["employee", "hr", "offline_access"])
        self.assertEqual(sorted(r["name"] for r in self.kc.sa_roles[self.app]), ["default-roles-contoso", "hr"])
        self.assertTrue([c for c in self.kc.clients.values() if c["clientId"] == "new-one"])
        self.assertIn("id-not-in-git", self.kc.clients)
        self.assertFalse(self.kc.users_touched)
        self.assertFalse([w for w in self.kc.writes if w[0] == "DELETE" and "/clients/" in w[1] and w[1].count("/") == 2])

    def test_a_retired_role_is_deleted_everywhere_and_another_role_is_kept(self):
        self.kc.roles["old"] = {"name": "old"}
        self.kc.roles["owner-made"] = {"name": "owner-made"}
        self.kc.scope[self.app].append(self.kc.roles["old"])
        with mock.patch.object(reconcile, "RETIRED", {"old"}):
            reconcile.reconcile(REALM, self.kc)
        self.assertNotIn("old", self.kc.roles)
        self.assertIn("owner-made", self.kc.roles)
        self.assertNotIn("old", [r["name"] for r in self.kc.scope[self.app]])

    def test_groups_are_created_and_members_added_never_removed(self):
        reconcile.reconcile(REALM, self.kc)
        self.assertEqual(sorted(self.kc.groups), ["employee", "hr"])
        self.assertEqual((self.kc.members["marta"], self.kc.members["ana"]), (["extra", "employee"], ["employee", "hr"]))
        reconcile.reconcile(REALM, self.kc)
        self.assertEqual(self.kc.members["marta"], ["extra", "employee"])
        self.assertFalse([w for w in self.kc.writes if w[0] == "DELETE" and "groups" in w[1]])

    def test_a_client_sharing_a_live_ones_service_account_is_deleted_and_a_removed_agents_is_kept(self):
        fed = lambda cid, sub: {"clientId": cid, "clientAuthenticatorType": "federated-jwt", "attributes": {"jwt.credential.sub": sub}}
        removed = self.kc.add_client(fed("old-agent", "system:serviceaccount:agents:old-agent"))
        stale = self.kc.add_client(fed("workflow-old", "system:serviceaccount:agents:workflows"))
        other_ns = self.kc.add_client(fed("someone-elses", "system:serviceaccount:tools:x"))
        live = fed("workflows", "system:serviceaccount:agents:workflows")
        reconcile.reconcile({**REALM, "clients": [*REALM["clients"], live]}, self.kc)
        self.assertNotIn(stale, self.kc.clients)
        self.assertIn("id-workflows", self.kc.clients)
        self.assertIn(removed, self.kc.clients)
        self.assertIn(other_ns, self.kc.clients)
        self.assertIn("id-not-in-git", self.kc.clients)  # not federated: the owner's or a smoke's

    def test_second_run_writes_only_the_client_settings(self):
        reconcile.reconcile(REALM, self.kc)
        self.kc.writes.clear()
        reconcile.reconcile(REALM, self.kc)
        self.assertEqual({m for m, _ in self.kc.writes}, {"PUT"})
        self.assertTrue(all(p.count("/") == 2 for _, p in self.kc.writes), self.kc.writes)

    def test_an_unset_secret_fails_the_run(self):
        del os.environ["APP_SECRET"]
        with self.assertRaises(reconcile.Failed):
            reconcile.reconcile(REALM, self.kc)


class Agents(unittest.TestCase):
    AGENTS = {"clients": [{"clientId": "helper", "clientAuthenticatorType": "federated-jwt", "protocolMappers": [],
                           "attributes": {"a": "git", "jwt.credential.sub": "system:serviceaccount:agents:helper"}}],
              "scopeMappings": [{"client": "helper", "roles": []}],
              "protocolMappers": {"app": [{"name": "audience helper", "protocolMapper": "oidc-audience-mapper", "config": {}}]}}

    def setUp(self):
        os.environ["APP_SECRET"] = "s3cret"
        self.kc = Fake()

    def test_an_agents_client_is_created_then_updated_with_its_audience_on_the_exchange_client(self):
        realm = reconcile.with_agents(REALM, self.AGENTS)
        reconcile.reconcile(realm, self.kc)
        self.assertEqual({c["clientId"] for c in self.kc.clients.values()}, {"app", "new-one", "helper"})
        self.assertEqual([m["name"] for m in self.kc.mappers["id-app"].values()], ["aud", "audience helper"])
        self.kc.clients["id-helper"]["attributes"] = {"a": "drift"}
        self.kc.scope["id-helper"] = [self.kc.roles["employee"]]
        reconcile.reconcile(realm, self.kc)
        self.assertEqual((self.kc.clients["id-helper"]["attributes"]["a"], self.kc.scope["id-helper"]), ("git", []))
        self.assertEqual([m["name"] for m in REALM["clients"][0]["protocolMappers"]], ["aud"])  # the input is untouched

    def test_a_removed_agent_keeps_its_client_and_loses_its_audience(self):
        reconcile.reconcile(reconcile.with_agents(REALM, self.AGENTS), self.kc)
        none = {"clients": [], "scopeMappings": [], "protocolMappers": {"app": []}}
        reconcile.reconcile(reconcile.with_agents(REALM, none), self.kc)
        self.assertIn("id-helper", self.kc.clients)
        self.assertEqual([m["name"] for m in self.kc.mappers["id-app"].values()], ["aud"])

    def test_an_agent_never_takes_over_a_client_of_the_realm(self):
        for name in ("app", "account-console", "realm-management", "lab-gateway"):
            with self.assertRaisesRegex(reconcile.Failed, f"already in the realm: ..{name}"):
                reconcile.with_agents(REALM, {**self.AGENTS, "clients": [{"clientId": name}]})
        with self.assertRaisesRegex(reconcile.Failed, "not in it: ..nope"):
            reconcile.with_agents(REALM, {**self.AGENTS, "protocolMappers": {"nope": []}})

    def test_the_files_in_git_merge_and_no_agents_client_carries_an_agents_audience(self):
        read = lambda f: json.loads((pathlib.Path(__file__).parent / "realms" / f).read_text())
        agents = read("agents.json")
        names = {c["clientId"] for c in agents["clients"]}
        realm = reconcile.with_agents(read("contoso.json"), agents)
        for c in realm["clients"]:
            auds = {v for m in c.get("protocolMappers", []) for k, v in m["config"].items() if k.startswith("included.")}
            self.assertEqual(auds & names, names if c["clientId"] == "lab-gateway-exchange" else set(), c["clientId"])


class ClientFlow(unittest.TestCase):
    realm = {"clients": [{"clientId": "agent", "clientAuthenticatorType": "federated-jwt", "attributes": {}}]}

    def test_a_flow_without_signed_jwt_federated_fails_the_run_naming_it(self):
        kc = Fake()
        reconcile.reconcile(self.realm, kc)
        self.assertTrue([c for c in kc.clients.values() if c["clientId"] == "agent"])
        kc = Fake()
        kc.flow = [{"providerId": "client-secret"}]
        with self.assertRaisesRegex(reconcile.Failed, "'clients' lacks 'Signed JWT - Federated'"):
            reconcile.reconcile(self.realm, kc)
        self.assertFalse(kc.clients)  # nothing written


class Providers(unittest.TestCase):
    PROVIDER = {"alias": "github", "providerId": "github", "storeToken": True, "linkOnly": True,
                "config": {"clientId": "${GH_ID}", "clientSecret": "${GH_SECRET}", "githubJsonFormat": "true"}}

    def setUp(self):
        os.environ.update(GH_ID="app-id", GH_SECRET="app-secret")
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("GH_ID", "GH_SECRET")])
        self.kc = Fake()

    def test_provider_is_created_then_put_back_with_its_secrets_filled(self):
        realm = {"realm": "contoso", "identityProviders": [self.PROVIDER]}
        reconcile.reconcile(realm, self.kc)
        self.assertEqual(self.kc.providers["github"]["config"]["clientSecret"], "app-secret")
        self.kc.providers["github"] = {**self.kc.providers["github"], "storeToken": False, "internalId": "x",
                                       "config": {"clientSecret": "drift", "guiOrder": "1"}}
        reconcile.reconcile(realm, self.kc)
        live = self.kc.providers["github"]
        self.assertEqual((live["storeToken"], live["internalId"], live["config"]["clientId"],
                          live["config"]["clientSecret"], live["config"]["guiOrder"]), (True, "x", "app-id", "app-secret", "1"))
        self.assertFalse(self.kc.users_touched)

    def test_an_unset_provider_secret_fails_the_run(self):
        del os.environ["GH_SECRET"]
        with self.assertRaises(reconcile.Failed):
            reconcile.reconcile({"realm": "contoso", "identityProviders": [self.PROVIDER]}, self.kc)


class RealmFile(unittest.TestCase):
    def test_every_secret_placeholder_has_a_variable_name(self):
        realm = json.loads((pathlib.Path(__file__).parent / "realms" / "contoso.json").read_text())
        for c in realm["clients"]:
            if "secret" in c:
                self.assertRegex(c["secret"], reconcile.VAR, c["clientId"])


if __name__ == "__main__":
    unittest.main()
