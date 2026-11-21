"""HTTP errors keep their own status code (a wrong method is 405, not 500)."""
import os
import tempfile
import unittest

from backend.main import create_app


class HttpErrorTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(db_path=os.path.join(tempfile.mkdtemp(), "t.db"))
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def test_wrong_method_is_405(self):
        r = self.client.post("/api/recruitment/status")
        self.assertEqual(r.status_code, 405)
        self.assertIn("error", r.get_json())

    def test_unknown_route_is_404(self):
        r = self.client.get("/api/does-not-exist")
        self.assertEqual(r.status_code, 404)
        self.assertIn("error", r.get_json())


if __name__ == "__main__":
    unittest.main()
