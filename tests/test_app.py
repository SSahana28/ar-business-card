"""Unit and integration tests for the AR Business Card Flask application."""

from __future__ import annotations

import os
import tempfile
import unittest


class ARBusinessCardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        os.environ["DATABASE_PATH"] = os.path.join(self.tmp_dir.name, "test_cards.db")

        import backend.db as db
        import app as app_module

        db.init_db()
        app_module.app.config["TESTING"] = True
        self.app = app_module.app
        self.client = app_module.app.test_client()

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_pages_and_health(self) -> None:
        for path in ("/", "/account", "/scanner", "/studio", "/card/AR101", "/health"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, f"Failed on {path}")

    def test_individual_profile_isolation_and_navbar_indicator(self) -> None:
        # Anonymous visitor sees "Not Signed In" in navbar and entrance sign-in gate
        home_anon = self.client.get("/")
        self.assertIn(b"Not Signed In", home_anon.data)
        self.assertIn(b"Sign In to Your AR Business Card Account", home_anon.data)

        # Sign in as Rahul -> sees only AR101 and his active profile in navbar
        login = self.client.post(
            "/api/auth/login",
            json={"email": "rahul@abctech.example", "password": "rahul123"},
        )
        self.assertEqual(login.status_code, 200)
        mine = self.client.get("/api/cards?mine=1").get_json()["cards"]
        self.assertEqual([c["card_id"] for c in mine], ["AR101"])

        home_rahul = self.client.get("/")
        self.assertIn(b"Rahul Kumar", home_rahul.data)
        self.assertIn(b"rahul@abctech.example", home_rahul.data)
        self.assertNotIn(b"Sign In to Your AR Business Card Account", home_rahul.data)

        # Separate client signed in as Priya -> sees only AR102
        priya_client = self.app.test_client()
        self.assertEqual(
            priya_client.post(
                "/api/auth/login",
                json={"email": "priya@xyzsolutions.example", "password": "priya123"},
            ).status_code,
            200,
        )
        priya_mine = priya_client.get("/api/cards?mine=1").get_json()["cards"]
        self.assertEqual([c["card_id"] for c in priya_mine], ["AR102"])

    def test_seed_cards_and_lookup(self) -> None:
        resp = self.client.get("/api/cards")
        self.assertEqual(resp.status_code, 200)
        cards = resp.get_json()["cards"]
        self.assertGreaterEqual(len(cards), 3)

        lookup = self.client.get("/api/cards/lookup?q=http://localhost:5050/card/AR101?src=qr")
        self.assertEqual(lookup.status_code, 200)
        self.assertEqual(lookup.get_json()["card"]["card_id"], "AR101")

    def test_qr_printable_and_vcard_security_gate(self) -> None:
        qr = self.client.get("/api/cards/AR101/qr.png")
        self.assertEqual(qr.status_code, 200)
        self.assertTrue(qr.data.startswith(b"\x89PNG"))

        printable = self.client.get("/api/cards/AR101/printable.png")
        self.assertEqual(printable.status_code, 200)
        self.assertTrue(printable.data.startswith(b"\x89PNG"))

        # Locked by default: private fields stripped & vCard returns 403
        locked_json = self.client.get("/api/cards/AR101").get_json()["card"]
        self.assertTrue(locked_json["locked"])
        self.assertEqual(locked_json["phone"], "")
        self.assertEqual(locked_json["email"], "")
        self.assertEqual(self.client.get("/api/cards/AR101/vcard").status_code, 403)

        # Wrong passcode rejected
        bad = self.client.post("/api/cards/AR101/unlock", json={"passcode": "0000"})
        self.assertEqual(bad.status_code, 401)

        # Valid demo passcode unlocks card & vCard
        ok = self.client.post("/api/cards/AR101/unlock", json={"passcode": "1234"})
        self.assertEqual(ok.status_code, 200)
        self.assertFalse(ok.get_json()["card"]["locked"])
        self.assertIn("9876543210", ok.get_json()["card"]["phone"])

        vcard = self.client.get("/api/cards/AR101/vcard")
        self.assertEqual(vcard.status_code, 200)
        self.assertIn(b"BEGIN:VCARD", vcard.data)
        self.assertIn(b"Rahul Kumar", vcard.data)

    def test_register_create_update_delete_and_analytics(self) -> None:
        reg = self.client.post(
            "/api/auth/register",
            json={"name": "Asha", "email": "asha@test.local", "password": "secret123"},
        )
        self.assertEqual(reg.status_code, 201)

        created = self.client.post(
            "/api/cards",
            json={
                "name": "Asha Verma",
                "designation": "AR Engineer",
                "company": "VisionLab",
                "phone": "+91 9000011111",
                "email": "asha@visionlab.example",
                "template": "glass-emerald",
                "require_passcode": True,
                "passcode": "pass77",
                "portfolio": [{"title": "WebAR Demo", "description": "3D viewer", "url": "https://example.com"}],
            },
        )
        self.assertEqual(created.status_code, 201)
        card_id = created.get_json()["card"]["card_id"]
        self.assertEqual(card_id, "AR104")

        # Separate anonymous viewer cannot access private fields until unlocking
        anon = self.app.test_client()
        anon_card = anon.get(f"/api/cards/{card_id}").get_json()["card"]
        self.assertTrue(anon_card["locked"])
        self.assertEqual(anon_card["phone"], "")
        self.assertEqual(anon.post(f"/api/cards/{card_id}/unlock", json={"passcode": "pass77"}).status_code, 200)
        self.assertEqual(anon.get(f"/api/cards/{card_id}").get_json()["card"]["phone"], "+91 9000011111")

        updated = self.client.put(f"/api/cards/{card_id}", json={"designation": "Lead AR Engineer"})
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.get_json()["card"]["designation"], "Lead AR Engineer")

        ev = self.client.post(f"/api/cards/{card_id}/events", json={"event_type": "click_phone", "source": "ar_camera"})
        self.assertEqual(ev.status_code, 200)

        stats = self.client.get(f"/api/cards/{card_id}/analytics")
        self.assertEqual(stats.status_code, 200)
        self.assertEqual(stats.get_json()["total_clicks"], 1)

        deleted = self.client.delete(f"/api/cards/{card_id}")
        self.assertEqual(deleted.status_code, 200)


if __name__ == "__main__":
    unittest.main()
