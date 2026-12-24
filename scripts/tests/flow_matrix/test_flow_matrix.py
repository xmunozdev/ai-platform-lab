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
    "flows": {"x/api": {8080: ["x/web"]}, "kube-system/kube-dns": {53: ["x/*"]},
              "kube-system/*": {"*": ["any-ip"]}, "default/*": {"*": ["any-ip"]}, "any-ip": {"*": ["kube-system/*", "default/*"]}},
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
        matrix = {**agents, "flows": {**MATRIX["flows"], "kube-system/kube-dns": {53: ["x/*"], 54: ["x/any-app"]}}}
        rc, out = self.run_check(OBJECTS + [out_all], matrix)
        self.assertEqual(rc, 0, out)
        # A job is no member: without flows it changes nothing, and one it has must be listed by name.
        job = {"kind": "CronJob", "metadata": {"name": "nightly", "namespace": "x"},
               "spec": {"jobTemplate": {"spec": {"template": {"metadata": {"labels": {"job": "nightly"}}}}}}}
        rc, out = self.run_check(OBJECTS + [out_all, job], matrix)
        self.assertEqual(rc, 0, out)
        own = [policy("nightly", {"matchLabels": {"job": "nightly"}}, None, [rule("to", app("api"), 8080)]),
               policy("api3", app("api")["podSelector"], [rule("from", {"podSelector": {"matchLabels": {"job": "nightly"}}}, 8080)])]
        self.fails("x/nightly -> x/api : 8080 is allowed", OBJECTS + [out_all, job] + own, matrix)

    def test_a_label_set_through_a_gateway_or_an_agent_grants_its_flow(self):
        client = policy("clients", {"matchLabels": {"client": "true"}}, None, [rule("to", app("api"), 8080)])
        admit = policy("admit", app("api")["podSelector"], [rule("from", {"podSelector": {"matchLabels": {"client": "true"}}}, 8080)])
        meta, template = {"name": "gw", "namespace": "x"}, {"metadata": {"labels": {"client": "true"}}}
        gateway = [{"kind": "Gateway", "metadata": meta, "spec": {"gatewayClassName": "c", "infrastructure": {"parametersRef": {"name": "gw"}}}},
                   {"kind": "AgentgatewayParameters", "metadata": meta, "spec": {"deployment": {"spec": {"template": template}}}}]
        agent = {"kind": "Agent", "metadata": {"name": "bot", "namespace": "x"},
                 "spec": {"declarative": {"deployment": {"labels": {"client": "true"}}}}}
        self.fails("x/gw -> x/api : 8080 is allowed", OBJECTS + [client, admit, *gateway])
        self.fails("x/bot -> x/api : 8080 is allowed", OBJECTS + [client, admit, agent])

    def test_admitting_a_namespace_without_policies_fails(self):
        def admit(values):
            sel = {"matchExpressions": [{"key": flow_matrix.NS_LABEL, "operator": "In", "values": values}]} if values else {}
            objects = [o for o in OBJECTS if o["metadata"]["name"] != "api" or o["kind"] == "Deployment"]
            return objects + [policy("api", app("api")["podSelector"], [rule("from", {"namespaceSelector": sel, **app("web")}, 8080)])]
        self.assertEqual(self.run_check(admit(["x"]))[0], 0)
        self.fails("default/* -> x/api : 8080 is allowed", admit(["x", "default"]))
        self.fails("default/* -> x/api : 8080 is allowed", admit(None))
        self.fails("unknown namespace typo", admit(["x", "typo"]))

    def test_an_extra_port_on_one_side_fails(self):
        extra = rule("from", app("web"), 8080)
        extra["ports"].append({"port": 9999})
        self.fails(": 9999 opens nothing", OBJECTS + [policy("i", app("api")["podSelector"], [extra])])

    def test_udp_ports(self):
        udp = lambda side, name, port: {side: [app(name)], "ports": [{"protocol": "UDP", **port}]}
        self.fails("x/web -> x/api : 99/UDP is allowed", OBJECTS + [
            policy("o", app("web")["podSelector"], None, [udp("to", "api", {})]),
            policy("i", app("api")["podSelector"], [udp("from", "web", {"port": 99})])])

    def test_two_pods_of_one_name_are_refused(self):
        self.fails("two pods of that name", OBJECTS + [{**pod("api"), "kind": "Job"}])

    def test_named_ports_are_refused(self):
        self.fails("by its number", OBJECTS + [policy("i", app("api")["podSelector"], [rule("from", app("web"), "http")])])


if __name__ == "__main__":
    unittest.main()
