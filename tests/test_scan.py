import io
import unittest
from unittest.mock import patch

from PIL import Image

from app import Item, app, db, pytesseract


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
    @classmethod
    def tearDownClass(cls):
        with app.app_context():
            db.session.remove()
            db.engine.dispose()

    def test_scans_and_groups_cards_using_local_ocr(self):
        image_buffer = io.BytesIO()
        Image.new("RGB", (300, 100), "black").save(image_buffer, format="PNG")
        image_buffer.seek(0)

        with app.test_client() as client:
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

        with app.test_client() as client:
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
        with app.test_client() as client:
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

    def test_saving_same_item_increases_quantity_instead_of_adding_a_row(self):
        name = "Quantity test ring"
        with app.test_client() as client:
            try:
                first = client.post("/api/items", data={
                    "name": name, "cost": "12.50", "markup": "25", "quantity": "1"
                })
                second = client.post("/api/items", data={
                    "name": name.upper(), "cost": "12.50", "markup": "25", "quantity": "2"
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
                    "name": name, "cost": "12.50", "markup": "25", "quantity": "4"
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
                    "name": name, "cost": "12.50", "markup": "25", "quantity": "0"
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
