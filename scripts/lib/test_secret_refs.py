"""secret_refs.py: a reference the owner's script doesn't create is named; the cluster's own Secrets are not."""
import unittest

from secret_refs import unknown


def obj(kind, spec, name="x"):
    return {"kind": kind, "metadata": {"name": name, "namespace": "a"}, "spec": spec}


class Refs(unittest.TestCase):
    known = {"a/one/key"}

    def test_known_and_cluster_made_ones_pass(self):
        docs = [obj("Deployment", {"env": [{"valueFrom": {"secretKeyRef": {"name": "one", "key": "key"}}}],
                                   "volumes": [{"secret": {"secretName": "one"}}, {"secret": {"secretName": "tls"}}, {"secret": {"secretName": "chart"}}]}),
                obj("Certificate", {"secretName": "tls"}), obj("Secret", {}, "chart")]
        self.assertEqual(unknown(docs, self.known), [])

    def test_each_kind_of_unknown_reference_is_named(self):
        docs = [obj("Deployment", {"env": [{"valueFrom": {"secretKeyRef": {"name": "one", "key": "other"}}}],
                                   "volumes": [{"secret": {"secretName": "vol", "optional": True}},
                                               {"projected": {"sources": [{"secret": {"name": "proj"}}]}}], "imagePullSecrets": [{"name": "pull"}]}),
                obj("Model", {"auth": {"secretRef": {"name": "ref"}}}), obj("ModelConfig", {"apiKeySecret": "chat", "apiKeySecretKey": "k"})]
        self.assertEqual(unknown(docs, self.known), ["a/chat/k", "a/one/other", "a/proj", "a/pull", "a/ref", "a/vol"])


if __name__ == "__main__":
    unittest.main()
