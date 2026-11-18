"""Unit tests run at image build (Dockerfile): token validation (#23 AC3) and row filtering
(AC1, AC2) without a cluster. The e2e smoke proves the same through Keycloak's real tokens."""

import os
import time
import unittest
from pathlib import Path

if "HR_DATA" not in os.environ:  # in the repo; the image sets it
    os.environ["HR_DATA"] = str(Path(__file__).resolve().parents[3] / "data/fake-contoso/hr")

import anyio  # noqa: E402
import jwt  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402

import hr  # noqa: E402
import server  # noqa: E402

REALM = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeJwks:
    def get_signing_key_from_jwt(self, _token):
        return jwt.PyJWK.from_dict(jwt.algorithms.RSAAlgorithm.to_jwk(REALM.public_key(), as_dict=True) | {"alg": "RS256"})


def token(key=REALM, **over):
    now = int(time.time())
    c = {"iss": server.ISSUER, "aud": "contoso-hr", "sub": "s-marta", "preferred_username": "marta",
         "iat": now, "exp": now + 300, "typ": "Bearer", "azp": "lab-gateway-exchange", "realm_access": {"roles": ["employee"]}}
    return jwt.encode({k: v for k, v in (c | over).items() if v is not None}, key, algorithm="RS256")


class Verify(unittest.TestCase):
    v = server.JwtVerifier(FakeJwks())

    def check(self, tok):
        return anyio.run(self.v.verify_token, tok)

    def test_exchanged_token_accepted(self):
        self.assertEqual(self.check(token()).claims["preferred_username"], "marta")

    def test_refused(self):
        now = int(time.time())
        for why, tok in {
            "gateway audience": token(aud="lab-gateway"),
            "expired": token(iat=now - 600, exp=now - 300),
            "other signer": token(key=OTHER),
            "other issuer": token(iss="https://auth.lab.xmunoz.dev/realms/lab-admin"),
            "no username": token(preferred_username=None),
            "id token": token(typ="ID"),
            "not a jwt": "x.y.z",
        }.items():
            with self.subTest(why):
                self.assertIsNone(self.check(tok))


class Rows(unittest.TestCase):
    def test_my_absences_are_mine(self):
        rows = hr.my_absences("marta")
        self.assertTrue(rows)
        self.assertEqual({r["employee"] for r in rows}, {"marta"})

    def test_manager_sees_reports_only(self):
        self.assertEqual({r["employee"] for r in hr.team_absences("luis", {"employee", "manager"})}, {"marta", "jordi"})

    def test_hr_sees_every_team(self):
        teams = {e["team"] for e in hr.EMPLOYEES.values()}
        self.assertEqual({r["team"] for r in hr.team_absences("ana", {"employee", "hr"})}, teams)

    def test_role_needed(self):
        with self.assertRaises(hr.Forbidden):
            hr.team_absences("marta", {"employee"})
        with self.assertRaises(hr.Forbidden):
            hr.salary_bands({"employee", "manager"})
        self.assertTrue(hr.salary_bands({"finance"}))


if __name__ == "__main__":
    unittest.main()
