"""Unit tests run at image build (Dockerfile): token validation and row filtering
 without a cluster. The e2e smoke proves the same through Keycloak's real tokens."""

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


class Booking(unittest.TestCase):
    LUIS = ("luis", {"employee", "manager"})  # marta's and jordi's manager

    def setUp(self):
        hr.BOOKED.clear()

    def test_a_booked_absence_shows_in_the_employees_rows(self):
        row = hr.book_absence(*self.LUIS, "marta", "2027-01-11", "2027-01-15", "marta", "luis")
        self.assertEqual((row["employee"], row["status"], row["from"]), ("marta", "approved", "2027-01-11"))
        self.assertIn(row["id"], {r["id"] for r in hr.my_absences("marta")})
        self.assertNotIn(row["id"], {r["id"] for r in hr.my_absences("ana")})

    def test_booking_the_same_dates_again_is_the_same_booking(self):
        first = hr.book_absence(*self.LUIS, "marta", "2027-01-11", "2027-01-15", "marta", "luis")
        again = hr.book_absence(*self.LUIS, "marta", "2027-01-11", "2027-01-15", "marta", "luis")
        self.assertEqual((again["id"], len(hr.BOOKED)), (first["id"], 1))

    def test_only_the_employees_manager_or_hr_books_and_only_as_the_approver(self):
        for user, roles, approver in (("elena", {"manager"}, "elena"),  # not marta's manager
                                      ("luis", {"employee"}, "luis"),  # her manager in the data, but no manager role
                                      ("marta", {"employee", "finance", "platform-admin"}, "luis"),
                                      ("luis", {"manager"}, "ana")):  # someone else named as approver
            with self.subTest(user=user, roles=roles), self.assertRaises(hr.Forbidden):
                hr.book_absence(user, roles, "marta", "2027-01-11", "2027-01-15", "marta", approver)
        self.assertEqual(hr.BOOKED, [])
        self.assertTrue(hr.book_absence("ana", {"hr"}, "pablo", "2027-01-11", "2027-01-15", "pablo", "ana"))

    def test_bad_input_is_refused(self):
        for args in (("marta", "soon", "2027-01-15", "marta", "luis"), ("marta", "2027-01-15", "2027-01-11", "marta", "luis"),
                     ("marta", "2027-01-11", "2027-01-15", "nobody", "luis"), ("jordi", "2027-01-11", "2027-01-15", "luis", "luis")):
            with self.subTest(args), self.assertRaises(ValueError):
                hr.book_absence(*self.LUIS, *args)

    def test_the_audit_line_names_requester_and_approver(self):
        row = hr.book_absence(*self.LUIS, "marta", "2027-01-11", "2027-01-15", "marta", "luis")
        with self.assertLogs("contoso-hr", "WARNING") as logs:
            server.audit(row, "marta", "luis", "luis")
        self.assertIn("employee=marta requester=marta approver=luis by=luis", logs.output[0])


if __name__ == "__main__":
    unittest.main()
