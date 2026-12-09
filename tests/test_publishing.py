# -*- coding: utf-8 -*-
"""Tests for credential-safe metadata and the batch build."""

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from n8n2isoxya.generate import build  # noqa: E402
from scripts.build_all import build_one  # noqa: E402

TOKEN_METADATA = {
    "name": "Credential Test",
    "operations": [{
        "name": "Send",
        "parameters": [
            {"name": "apiToken", "type": "string", "default": "top-secret"},
            {"name": "password", "type": "string", "default": "hunter2",
             "description": "Password"},
            {"name": "text", "type": "string", "default": "visible"},
        ],
    }],
}


class PublishingTest(unittest.TestCase):
    def test_credentials_never_reach_the_extension(self):
        data, _ = build(TOKEN_METADATA)
        record = data["local_subflows"][0]
        self.assertEqual(record["variables"]["apiToken"], "")
        self.assertEqual(record["variables"]["password"], "")
        self.assertEqual(record["variables"]["text"], "visible")
        self.assertTrue(record["variables"]["apiToken"] == "")
        self.assertEqual(record["variables"]["api_key"], "")
        blob = json.dumps(data)
        self.assertNotIn("top-secret", blob)
        self.assertNotIn("hunter2", blob)
        self.assertIn("Provide this value at run time.",
                      record["input_descriptions"]["password"])

    def test_generated_code_has_no_embedded_credentials(self):
        data, _ = build(TOKEN_METADATA)
        code = data["local_subflows"][0]["actions"][0]["code"]
        self.assertNotIn("top-secret", code)
        self.assertNotIn("hunter2", code)
        self.assertIn('variables.get("api_key")', code)

    def test_build_all_splits_large_integrations(self):
        integration = {
            "name": "Big Integration",
            "operations": [
                {"name": f"Operation {index}",
                 "parameters": [{"name": "value", "type": "string"}]}
                for index in range(120)
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "big.json"
            source.write_text(json.dumps(integration), encoding="utf-8")
            output = root / "out"
            written = build_one(source, output, "0.1.0", "Isoxya")
            self.assertEqual(len(written), 2)
            ids = []
            for path in written:
                self.assertTrue(path.is_file())
                with zipfile.ZipFile(path) as archive:
                    data = json.loads(archive.read("project.json"))
                ids.append(data["extension"]["id"])
                self.assertLessEqual(len(data["local_subflows"]), 100)
        self.assertEqual(ids, ["big_integration_1", "big_integration_2"])


if __name__ == "__main__":
    unittest.main()
