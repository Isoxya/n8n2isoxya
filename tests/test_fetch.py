# -*- coding: utf-8 -*-
"""Tests for the official integration fetcher (no network required)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from n8n2isoxya.metadata import parse  # noqa: E402
from scripts import fetch_n8n_integrations as fetcher  # noqa: E402

TREE = {
    "tree": [
        {"type": "blob",
         "path": "packages/nodes-base/nodes/Demo/Demo.node.ts"},
        {"type": "blob",
         "path": "packages/nodes-base/nodes/Demo/descriptions/DemoFields.ts"},
        {"type": "tree", "path": "packages/nodes-base/nodes/Demo"},
        {"type": "blob", "path": "packages/README.md"},
    ]
}

NODE = """
export class Demo implements INodeType {
  description: INodeTypeDescription = {
    displayName: 'Demo API',
    name: 'demoApi',
    description: 'Work with Demo',
    properties: [
      {
        displayName: 'Operation',
        name: 'operation',
        type: 'options',
        options: [
          { name: 'Create', value: 'create' },
          { name: 'Delete', value: 'delete' },
        ],
        default: 'create',
      },
      ...demoFields,
    ],
  };
}
"""

EXTRA = """
export const demoFields = [
  {
    displayName: 'Title',
    name: 'title',
    type: 'string',
    required: true,
    default: '',
    description: 'Title to use',
  },
];
"""

FILES = {
    "tree": json.dumps(TREE),
    "Demo.node.ts": NODE,
    "DemoFields.ts": EXTRA,
}


def fake_request(url, token=None):
    for key, value in FILES.items():
        if key == "tree":
            if url.startswith("https://api.github.com/"):
                return value
        elif url.endswith("/" + key):
            return value
    raise AssertionError(f"unexpected URL {url}")


class FetchTest(unittest.TestCase):
    def test_matching_paths(self):
        found = fetcher.matching_paths(TREE, "n8n-io/n8n", "master")
        self.assertEqual(found, [
            ("Demo", "Demo", "packages/nodes-base/nodes/Demo/Demo.node.ts"),
        ])

    def test_fetch_writes_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            with mock.patch.object(fetcher, "request", fake_request):
                written, failed = fetcher.fetch_all(
                    "n8n-io/n8n", "master", None, out, 0, False, 0)
            self.assertEqual(failed, [])
            self.assertEqual(len(written), 1)
            data = json.loads((out / "Demo.json").read_text(encoding="utf-8"))
        self.assertEqual(data["name"], "Demo API")
        self.assertEqual([op["name"] for op in data["operations"]],
                         ["Create", "Delete"])
        self.assertEqual(data["operations"][0]["parameters"][0]["name"], "title")
        normalised = parse(data)
        self.assertEqual(len(normalised["operations"]), 2)

    def test_partial_failure_is_not_fatal(self):
        paths = [
            ("Good", "Good",
             "packages/nodes-base/nodes/Good/Good.node.ts"),
            ("Bad", "Bad",
             "packages/nodes-base/nodes/Bad/Bad.node.ts"),
        ]

        def mixed_request(url, token=None):
            if url.startswith("https://api.github.com/"):
                return fake_request(url, token)
            if url.endswith("/Good.node.ts"):
                return NODE.replace("Demo", "Good")
            raise fetcher.FetchError("unavailable")

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            with mock.patch.object(fetcher, "fetch_tree", lambda *a: TREE), \
                    mock.patch.object(fetcher, "matching_paths",
                                      lambda *a: paths), \
                    mock.patch.object(fetcher, "request", mixed_request):
                result = fetcher.main(["-o", str(out)])
            self.assertEqual(result, 0)
            self.assertTrue((out / "Good.json").is_file())
            self.assertFalse((out / "Bad.json").exists())

    def test_skip_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "Demo.json").write_text("{}", encoding="utf-8")
            with mock.patch.object(fetcher, "request", fake_request):
                written, failed = fetcher.fetch_all(
                    "n8n-io/n8n", "master", None, out, 0, True, 0)
            self.assertEqual(written, [])
            self.assertEqual(failed, [])
            self.assertEqual((out / "Demo.json").read_text(), "{}")


if __name__ == "__main__":
    unittest.main()
