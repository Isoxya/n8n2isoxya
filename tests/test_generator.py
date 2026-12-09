# -*- coding: utf-8 -*-
"""Tests for the n8n metadata reader and extension writer."""

import ast
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from n8n2isoxya.generate import build, write_archive  # noqa: E402
from n8n2isoxya.metadata import MetadataError, load, normalise_param  # noqa: E402

INTEGRATION = {
    "name": "Example Integration",
    "description": "Example n8n integration.",
    "operations": [
        {
            "name": "Create Item",
            "description": "Creates one item.",
            "endpoint": "https://n8n.example/webhook/create",
            "parameters": [
                {"name": "item", "displayName": "Item", "type": "string",
                 "required": True, "description": "Item text"},
                {"name": "count", "type": "number", "default": 2},
                {"name": "live", "type": "boolean", "default": False},
                {"name": "mode", "type": "options",
                 "options": ["fast", "slow"], "default": "fast"},
            ],
        },
        {
            "displayName": "Delete Item",
            "command": "node /opt/n8n/delete.js",
            "properties": [
                {"name": "id", "type": "string", "description": "Item id"},
            ],
        },
    ],
}


class MetadataTest(unittest.TestCase):
    def test_reads_both_metadata_styles(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "n8n.json"
            path.write_text(json.dumps(INTEGRATION), encoding="utf-8")
            result = load(path)
        self.assertEqual(result["name"], "Example Integration")
        self.assertEqual(len(result["operations"]), 2)
        first = result["operations"][0]
        self.assertEqual(first["endpoint"], "https://n8n.example/webhook/create")
        self.assertEqual([p["key"] for p in first["parameters"]],
                         ["item", "count", "live", "mode"])
        self.assertEqual(first["parameters"][1]["default"], 2.0)
        self.assertEqual(first["parameters"][2]["default"], False)
        second = result["operations"][1]
        self.assertEqual(second["command"], "node /opt/n8n/delete.js")
        # The reserved n8n name 'id' cannot collide with a subflow input.
        self.assertEqual(second["parameters"][0]["key"], "n8n_id")

    def test_single_node_with_properties(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "node.json"
            path.write_text(json.dumps({
                "displayName": "Send Message",
                "properties": [{"name": "text", "type": "string"}],
            }), encoding="utf-8")
            result = load(path)
        self.assertEqual(len(result["operations"]), 1)
        self.assertEqual(result["operations"][0]["name"], "Send Message")

    def test_bad_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            path.write_text("{}", encoding="utf-8")
            with self.assertRaises(MetadataError):
                load(path)


class GenerationTest(unittest.TestCase):
    def setUp(self):
        self.integration = {
            "name": INTEGRATION["name"],
            "description": INTEGRATION["description"],
            "operations": json.loads(json.dumps(INTEGRATION["operations"])),
        }

    def test_extension_shape(self):
        data, filename = build(self.integration)
        self.assertEqual(filename, "example_integration.isy")
        section = data["extension"]
        self.assertEqual(section["id"], "example_integration")
        self.assertEqual(len(section["actions"]), 2)
        self.assertEqual(section["actions"][0]["id"], "Create_Item")
        self.assertEqual(section["actions"][1]["id"], "Delete_Item")
        self.assertEqual(len(data["local_subflows"]), 2)
        record = data["local_subflows"][0]
        self.assertEqual(record["actions"][1],
                         {"name": "Return", "variables": "response"})
        self.assertIn("endpoint", record["inputs"])
        self.assertIn("api_key", record["inputs"])
        self.assertIn("mode", record["inputs"])
        self.assertEqual(record["variables"]["count"], 2.0)

    def test_no_secret_values_embedded(self):
        data, _ = build(self.integration)
        blob = json.dumps(data)
        self.assertNotIn("api_key\": \"Bearer", blob)
        self.assertEqual(data["local_subflows"][0]["variables"]["api_key"], "")
        for record in data["local_subflows"]:
            code = record["actions"][0]["code"]
            ast.parse(code)
            self.assertNotIn("flatpak-spawn", code.split("if ")[0])

    def test_command_variant_in_code(self):
        data, _ = build(self.integration)
        code = data["local_subflows"][1]["actions"][0]["code"]
        self.assertIn("flatpak-spawn", code)
        self.assertIn("subprocess.run", code)

    def test_generated_code_calls_endpoint(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading

        received = {}

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                received["body"] = self.rfile.read(length).decode("utf-8")
                received["auth"] = self.headers.get("Authorization")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ok": true}')

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            data, _ = build(self.integration)
            code = data["local_subflows"][0]["actions"][0]["code"]
            variables = {
                "endpoint": f"http://127.0.0.1:{server.server_port}/webhook",
                "api_key": "test-key",
                "item": "hello",
                "count": 2.0,
                "live": False,
                "mode": "fast",
            }
            exec(compile(code, "<generated>", "exec"),
                 {"variables": variables}, {"variables": variables})
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(json.loads(received["body"])["item"], "hello")
        self.assertEqual(received["auth"], "Bearer test-key")
        self.assertEqual(variables["response"], {"ok": True})

    def test_write_archive(self):
        data, filename = build(self.integration)
        with tempfile.TemporaryDirectory() as tmp:
            path = write_archive(Path(tmp) / filename, data)
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
                self.assertEqual(names,
                                 {"project.json", "chat.json", "manifest.json"})
                project = json.loads(archive.read("project.json"))
                manifest = json.loads(archive.read("manifest.json"))
        self.assertEqual(project["extension"]["id"], "example_integration")
        self.assertEqual(manifest["format"], "isoxya-project")
        self.assertEqual(manifest["version"], 1)
        self.assertEqual(manifest["schema_version"], 1)
        self.assertEqual(manifest["has_chat"], False)
        self.assertEqual(len(manifest["chat_sha256"]), 64)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "integration.json"
            source.write_text(json.dumps(INTEGRATION), encoding="utf-8")
            destination = Path(tmp) / "out.isy"
            result = subprocess.run(
                [sys.executable, "-m", "n8n2isoxya", str(source),
                 "-o", str(destination)],
                cwd=ROOT, env={"PYTHONPATH": str(SRC), "PATH": ""},
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(destination.is_file())


if __name__ == "__main__":
    unittest.main()
