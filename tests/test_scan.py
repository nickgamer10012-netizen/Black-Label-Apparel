import io
import json
import os
import unittest
from unittest.mock import patch

from PIL import Image

from app import Item, app, db


class CatalogueScanTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        with app.app_context():
            db.session.remove()
            db.engine.dispose()

    def test_scans_every_readable_card_and_uses_its_printed_price(self):
        image_buffer = io.BytesIO()
        Image.new("RGB", (200, 100), "black").save(image_buffer, format="PNG")
        image_buffer.seek(0)
        model_response = {
            "candidates": [{
                "content": {
                    "parts": [{
                        "text": json.dumps({
                            "items": [
                                {
                                    "name": "Gold ring",
                                    "price": 8000,
                                    "box": [0, 0, 490, 490],
                                    "confidence": 0.99,
                                },
                                {
                                    "name": "Unreadable price",
                                    "price": 0,
                                    "box": [0, 500, 490, 1000],
                                },
                                {
                                    "name": "Printed card",
                                    "price": 12000,
                                    "box": [500, 500, 1000, 1000],
                                    "confidence": 0.95,
                                },
                                {
                                    "name": "Gold ring",
                                    "price": 8000,
                                    "box": [0, 0, 490, 490],
                                    "confidence": 0.99,
                                },
                            ]
                        }),
                    }]
                }
            }]
        }

        with app.test_client() as client, patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}):
            with patch("app.requests.post") as post:
                post.return_value.json.return_value = model_response
                post.return_value.raise_for_status.return_value = None
                response = client.post(
                    "/api/scan",
                    data={"image": (image_buffer, "catalogue.png")},
                    content_type="multipart/form-data",
                )

        self.assertEqual(response.status_code, 200)
        items = response.get_json()["items"]
        self.assertEqual([item["name"] for item in items], ["Gold ring", "Printed card"])
        self.assertEqual([item["cost"] for item in items], ["8000", "12000"])
        self.assertEqual([item["quantity"] for item in items], [2, 1])
        prompt = post.call_args.kwargs["json"]["contents"][0]["parts"][0]["text"]
        self.assertIn("printed price is the only source", prompt)
        self.assertIn("never use it to guess the price", prompt)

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
