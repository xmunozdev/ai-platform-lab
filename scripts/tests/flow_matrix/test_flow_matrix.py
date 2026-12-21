"""flow_matrix.py on a small render: web may call api on 8080, both may use DNS."""
import contextlib
import io
import pathlib
import sys
import tempfile
import unittest

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "lib"))
import flow_matrix  # noqa: E402

DNS_PEER = {"namespaceSelector": {"matchLabels": {"kubernetes.io/metadata.name": "kube-system"}},
            "podSelector": {"matchLabels": {"k8s-app": "kube-dns"}}}


def app(name):
    return {"podSelector": {"matchLabels": {"app": name}}}


def pod(name, **labels):
    return {"kind": "Deployment", "metadata": {"name": name, "namespace": "x"},
            "spec": {"template": {"metadata": {"labels": {"app": name, **labels}}}}}


def policy(name, selector, ingress=None, egress=None):
    spec = {"podSelector": selector, "policyTypes": [t for t, r in (("Ingress", ingress), ("Egress", egress)) if r is not None]}
    spec |= {k: r for k, r in (("ingress", ingress), ("egress", egress)) if r}
    return {"kind": "NetworkPolicy", "metadata": {"name": name, "namespace": "x"}, "spec": spec}


def rule(side, peer, port):
    return {side: [peer], "ports": [{"port": port, "protocol": "TCP"}]}


OBJECTS = [
    pod("web"), pod("api"),
    policy("default-deny", {}, [], []),
    policy("dns", {}, None, [rule("to", DNS_PEER, 53)]),
    policy("web", app("web")["podSelector"], None, [rule("to", app("api"), 8080)]),
    policy("api", app("api")["podSelector"], [rule("from", app("web"), 8080)]),
]
MATRIX = {
    "pods": {"kube-system/kube-dns": {"k8s-app": "kube-dns"}},
    "flows": {"x/api": {8080: ["x/web"]}, "kube-system/kube-dns": {53: ["x/*"], "*": ["any-ip"]},
              "any-ip": {"*": ["kube-system/kube-dns"]}},
}


class FlowMatrix(unittest.TestCase):
    def run_check(self, objects, matrix=MATRIX):
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / "platform__x.yaml").write_text(yaml.safe_dump_all(objects))
            doc = pathlib.Path(d) / "flows"
            doc.write_text(yaml.safe_dump(matrix))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = flow_matrix.main(d, str(doc))
            return rc, out.getvalue()

    def fails(self, text, objects, matrix=MATRIX):
        rc, out = self.run_check(objects, matrix)
        self.assertEqual(rc, 1, out)
        self.assertIn(text, out)

    def test_policies_equal_to_the_matrix_pass(self):
        rc, out = self.run_check(OBJECTS)
        self.assertEqual(rc, 0, out)

    def test_an_extra_allow_fails(self):
        more = [policy("api-out", app("api")["podSelector"], None, [rule("to", app("web"), 9090)]),
                policy("web-in", app("web")["podSelector"], [rule("from", app("api"), 9090)])]
        self.fails("x/api -> x/web : 9090 is allowed but not in", OBJECTS + more)

    def test_an_allow_to_the_internet_or_from_any_address_fails(self):
        everything = {"ipBlock": {"cidr": "0.0.0.0/0"}}
        self.fails("x/web -> any-ip : 443 is allowed", OBJECTS + [policy("o", app("web")["podSelector"], None, [rule("to", everything, 443)])])
        self.fails("any-ip -> x/api : 8080 is allowed", OBJECTS + [policy("i", app("api")["podSelector"], [rule("from", everything, 8080)])])

    def test_a_rule_without_peers_or_ports_opens_everything(self):
        self.fails("any-ip -> x/api : * is allowed", OBJECTS + [policy("i", app("api")["podSelector"], [{}])])

    def test_a_missing_allow_fails(self):
        for lost in ("web", "api"):  # either half closes the flow
            rest = [o for o in OBJECTS if not (o["kind"] == "NetworkPolicy" and o["metadata"]["name"] == lost)]
            self.fails("x/web -> x/api : 8080 is in", rest)

    def test_a_pod_without_default_deny_fails(self):
        rest = [o for o in OBJECTS if o["metadata"]["name"] != "default-deny"]
        self.fails("any-ip -> x/* : * is allowed", rest)

    def test_one_half_of_an_allow_fails(self):
        self.fails("opens nothing", OBJECTS + [policy("i", app("api")["podSelector"], [rule("from", app("web"), 9090)])])
        self.fails("opens nothing", OBJECTS + [policy("i", app("api")["podSelector"], [rule("from", app("typo"), 8080)])])
        self.fails("selects no known pod", OBJECTS + [policy("i", app("typo")["podSelector"], [])])

    def test_a_label_that_grants_a_flow_fails(self):
        client = policy("clients", {"matchLabels": {"client": "true"}}, None, [rule("to", app("api"), 8080)])
        admit = policy("admit", app("api")["podSelector"], [rule("from", {"podSelector": {"matchLabels": {"client": "true"}}}, 8080)])
        self.fails("x/job -> x/api : 8080 is allowed", OBJECTS + [client, admit, pod("job", client="true")])

    def test_a_group_lists_shared_flows_once_and_a_members_own_flow_apart(self):
        agents = {**MATRIX, "groups": {"x/any-app": "platform/x"}}
        own = [pod("web2"), policy("web2", app("web2")["podSelector"], None, [rule("to", app("api"), 8080)]),
               policy("api2", app("api")["podSelector"], [rule("from", app("web2"), 8080)])]
        self.fails("x/web2 -> x/api : 8080 is allowed", OBJECTS + own, agents)
        out_all = policy("all", {}, None, [rule("to", DNS_PEER, 54)])
        out_all["spec"]["podSelector"] = {"matchExpressions": [{"key": "app", "operator": "Exists"}]}
        matrix = {**agents, "flows": {**MATRIX["flows"], "kube-system/kube-dns": {53: ["x/*"], 54: ["x/any-app"], "*": ["any-ip"]}}}
        rc, out = self.run_check(OBJECTS + [out_all], matrix)
        self.assertEqual(rc, 0, out)

    def test_named_ports_are_refused(self):
        self.fails("by its number", OBJECTS + [policy("i", app("api")["podSelector"], [rule("from", app("web"), "http")])])


if __name__ == "__main__":
    unittest.main()
