import io
import uuid
import unittest
from unittest.mock import patch

from PIL import Image
from werkzeug.security import check_password_hash, generate_password_hash

from app import Item, UserAccount, app, db, pytesseract


def fake_ocr_data():
    words = [
        ("Ring", 120, 100, 60, 24),
        ("$8000", 170, 310, 60, 30),
        ("Ring", 520, 100, 60, 24),
        ("$8000", 570, 310, 60, 30),
        ("Watch", 920, 100, 60, 24),
        ("$", 970, 310, 20, 30),
        ("12000", 990, 310, 60, 30),
    ]
    return {
        "text": [word[0] for word in words],
        "left": [word[1] for word in words],
        "top": [word[2] for word in words],
        "width": [word[3] for word in words],
        "height": [word[4] for word in words],
        "conf": ["95"] * len(words),
    }


class CatalogueScanTests(unittest.TestCase):
    test_password = "test-only-password"

    def setUp(self):
        self.username = f"test-{uuid.uuid4().hex}"
        with app.app_context():
            self.user = UserAccount(
                username=self.username,
                password_hash=generate_password_hash(self.test_password),
                role="owner",
            )
            db.session.add(self.user)
            db.session.commit()

    def tearDown(self):
        with app.app_context():
            UserAccount.query.filter_by(username=self.username).delete()
            db.session.commit()

    def authenticated_client(self):
        client = app.test_client()
        client.get("/login")
        with client.session_transaction() as session:
            csrf_token = session["csrf_token"]
        response = client.post("/login", data={
            "username": self.username,
            "password": self.test_password,
            "csrf_token": csrf_token,
        })
        self.assertEqual(response.status_code, 302)
        return client

    def csrf_token(self, client):
        with client.session_transaction() as session:
            return session["csrf_token"]

    @classmethod
    def tearDownClass(cls):
        with app.app_context():
            db.session.remove()
            db.engine.dispose()

    def test_requires_login_and_uses_a_non_permanent_browser_session(self):
        with app.test_client() as guest:
            response = guest.get("/")
            self.assertEqual(response.status_code, 302)
            self.assertIn("/login", response.location)

        with self.authenticated_client() as client:
            self.assertEqual(client.get("/").status_code, 200)
            with client.session_transaction() as session:
                self.assertFalse(session.permanent)

        with app.test_client() as new_browser_session:
            self.assertEqual(new_browser_session.get("/").status_code, 302)

    def test_login_rejects_external_redirect_targets(self):
        for target in ("https://attacker.example", "//attacker.example", r"/\attacker.example"):
            client = app.test_client()
            client.get("/login")
            response = client.post(
                f"/login?next={target}",
                data={
                    "username": self.username,
                    "password": self.test_password,
                    "csrf_token": self.csrf_token(client),
                },
            )
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.location, "/")

    def test_scans_and_groups_cards_using_local_ocr(self):
        image_buffer = io.BytesIO()
        Image.new("RGB", (300, 100), "black").save(image_buffer, format="PNG")
        image_buffer.seek(0)

        with self.authenticated_client() as client:
            with patch("app.pytesseract.image_to_data", return_value=fake_ocr_data()) as ocr:
                response = client.post(
                    "/api/scan",
                    data={"image": (image_buffer, "catalogue.png")},
                    content_type="multipart/form-data",
                )

        self.assertEqual(response.status_code, 200)
        items = response.get_json()["items"]
        self.assertEqual([item["name"] for item in items], ["Ring", "Watch"])
        self.assertEqual([item["cost"] for item in items], ["8000", "12000"])
        self.assertEqual([item["quantity"] for item in items], [2, 1])
        self.assertEqual(ocr.call_args.kwargs["config"], "--psm 11")
        self.assertEqual(ocr.call_args.kwargs["output_type"], pytesseract.Output.DICT)

    def test_returns_clear_error_when_local_tesseract_is_missing(self):
        image_buffer = io.BytesIO()
        Image.new("RGB", (100, 100), "black").save(image_buffer, format="PNG")
        image_buffer.seek(0)

        with self.authenticated_client() as client:
            with patch(
                "app.pytesseract.image_to_data",
                side_effect=pytesseract.TesseractNotFoundError(),
            ):
                response = client.post(
                    "/api/scan",
                    data={"image": (image_buffer, "catalogue.png")},
                    content_type="multipart/form-data",
                )

        self.assertEqual(response.status_code, 503)
        self.assertIn("local OCR engine is unavailable", response.get_json()["error"])

    def test_lists_and_serves_photos_committed_with_the_repository(self):
        with self.authenticated_client() as client:
            manifest_response = client.get("/api/repository-photos")
            self.assertEqual(manifest_response.status_code, 200)
            photos = manifest_response.get_json()["photos"]
            names = {photo["name"] for photo in photos}
            self.assertIn("2.PNG", names)
            self.assertIn("Capture.PNG", names)

            image_response = client.get(next(
                photo["url"] for photo in photos if photo["name"] == "2.PNG"
            ))
            self.assertEqual(image_response.status_code, 200)
            self.assertEqual(image_response.mimetype, "image/png")
            image_response.close()
            self.assertEqual(client.get("/api/repository-photos/README.md").status_code, 404)

    def test_staff_can_view_and_scan_but_cannot_edit_or_open_settings(self):
        with app.app_context():
            user = UserAccount.query.filter_by(username=self.username).one()
            user.role = "staff"
            db.session.commit()

        with self.authenticated_client() as client:
            self.assertEqual(client.get("/items").status_code, 200)
            self.assertEqual(client.get("/snipper").status_code, 200)
            self.assertEqual(client.get("/settings").status_code, 403)
            response = client.post("/api/items", data={
                "name": "Forbidden item", "cost": "10", "markup": "25", "quantity": "1"
            })
            self.assertEqual(response.status_code, 403)

    def test_owner_can_create_users_with_hashed_passwords(self):
        username = f"staff-{uuid.uuid4().hex}"
        try:
            with self.authenticated_client() as client:
                dashboard = client.get("/")
                self.assertIn(b"Manage logins", dashboard.data)
                manage_logins = client.get("/users")
                self.assertIn(b'name="username"', manage_logins.data)
                self.assertIn(b'name="password"', manage_logins.data)
                response = client.post("/users", data={
                    "csrf_token": self.csrf_token(client),
                    "username": username,
                    "password": "a-strong-test-password",
                    "role": "staff",
                })

            self.assertEqual(response.status_code, 302)
            with app.app_context():
                user = UserAccount.query.filter_by(username=username).one()
                self.assertNotEqual(user.password_hash, "a-strong-test-password")
                self.assertTrue(check_password_hash(user.password_hash, "a-strong-test-password"))
        finally:
            with app.app_context():
                UserAccount.query.filter_by(username=username).delete()
                db.session.commit()

    def test_saving_same_item_increases_quantity_instead_of_adding_a_row(self):
        name = "Quantity test ring"
        with self.authenticated_client() as client:
            try:
                csrf_token = self.csrf_token(client)
                first = client.post("/api/items", data={
                    "csrf_token": csrf_token, "name": name, "cost": "12.50", "markup": "25", "quantity": "1"
                })
                second = client.post("/api/items", data={
                    "csrf_token": csrf_token, "name": name.upper(), "cost": "12.50", "markup": "25", "quantity": "2"
                })

                self.assertEqual(first.status_code, 200)
                self.assertFalse(first.get_json()["merged"])
                self.assertEqual(second.status_code, 200)
                self.assertTrue(second.get_json()["merged"])
                self.assertEqual(second.get_json()["quantity"], 3)
                item_id = second.get_json()["id"]
                self.assertIn(b"Black Label Apparel", client.get("/").data)
                snipper_page = client.get("/snipper")
                self.assertIn(b"Choose folder", snipper_page.data)
                self.assertIn(b"Load Pawn Shop Items", snipper_page.data)
                edit_page = client.get(f"/items/{item_id}/edit")
                self.assertEqual(edit_page.status_code, 200)
                self.assertIn(b'value="3"', edit_page.data)
                updated = client.post(f"/items/{item_id}/edit", data={
                    "csrf_token": csrf_token, "name": name, "cost": "12.50",
                    "markup": "25", "quantity": "4"
                })
                self.assertEqual(updated.status_code, 302)
                with app.app_context():
                    self.assertEqual(
                        Item.query.filter(db.func.lower(Item.name) == name.lower()).count(),
                        1,
                    )
                    self.assertEqual(
                        Item.query.filter(db.func.lower(Item.name) == name.lower()).one().quantity,
                        4,
                    )
                self.assertEqual(client.get("/").status_code, 200)
                self.assertIn(b"QUANTITY", client.get("/items").data)
                self.assertIn(b"Quantity", client.get("/export.csv").data)
                invalid = client.post("/api/items", data={
                    "csrf_token": csrf_token, "name": name, "cost": "12.50",
                    "markup": "25", "quantity": "0"
                })
                self.assertEqual(invalid.status_code, 400)
            finally:
                with app.app_context():
                    Item.query.filter(db.func.lower(Item.name) == name.lower()).delete(
                        synchronize_session=False
                    )
                    db.session.commit()


if __name__ == "__main__":
    unittest.main()
