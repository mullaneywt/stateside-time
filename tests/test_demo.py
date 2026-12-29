"""Checks the public demo that tools/build-demo.py makes.

    python3 -m unittest discover tests
"""
import base64
import hashlib
import importlib.util
import re
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

REPOSITORY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPOSITORY))
import server

# Loaded by its path, because a name with a dash in it can't be imported
specification = importlib.util.spec_from_file_location("build_demo", REPOSITORY / "tools" / "build-demo.py")
build_demo = importlib.util.module_from_spec(specification)
specification.loader.exec_module(build_demo)


class ScriptCollector(HTMLParser):
    """Collects the text of every script in a page, as a browser would find them."""

    def __init__(self, page):
        super().__init__()
        self.scripts = []
        self.is_in_script = False
        self.feed(page)

    def handle_starttag(self, tag, attributes):
        self.is_in_script = tag == "script"
        if self.is_in_script:
            self.scripts.append("")

    def handle_endtag(self, tag):
        self.is_in_script = False

    def handle_data(self, text):
        if self.is_in_script:
            self.scripts[-1] += text


class Demo(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        # The build changes the server's settings; put them back for the other tests
        for setting, value in (("time_source", None), ("status_page", True), ("_page", (None, b"", ""))):
            patch = mock.patch.object(server, setting, value)
            patch.start()
            self.addCleanup(patch.stop)
        build_demo.build(self.folder)
        self.page = (self.folder / "index.html").read_bytes().decode("utf-8")

    def test_only_these_files_are_published(self):
        files = {path.relative_to(self.folder).as_posix() for path in self.folder.rglob("*") if path.is_file()}
        self.assertEqual(files, {"index.html", "LICENSE", "THIRD-PARTY.txt"})

    def test_settings(self):
        self.assertIn('<meta name="time-source" content="host">', self.page)
        self.assertIn('<meta name="status-page" content="no">', self.page)

    def test_policy_allows_exactly_the_scripts_in_the_page(self):
        policy = re.search(r'http-equiv="Content-Security-Policy" content="([^"]*)"', self.page)[1]
        script_rule = re.search(r"script-src ([^;]*)", policy)[1]
        fingerprints = ["'sha256-" + base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode() + "'"
                        for script in ScriptCollector(self.page).scripts]
        self.assertEqual(script_rule.split(), fingerprints)
        self.assertIn("connect-src 'self';", policy)


if __name__ == "__main__":
    unittest.main()
