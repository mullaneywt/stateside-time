#!/usr/bin/env python3
"""Makes the public demo: a folder of plain files that any web host, such as GitHub Pages, can serve.

    python3 tools/build-demo.py [folder]        (the folder is demo-site unless you name one)

The demo is index.html with two settings changed, so it can't fall behind the page:
    time-source  "host": the time that the web host puts on its own replies, so that
                 the demo contacts nobody but the host itself
    status-page  "no": there is no receiver to report on

GitHub Pages doesn't let us send headers of our own, so the security policy that server.py
sends as a header is written into the page instead.

.github/workflows/demo.yml publishes the folder. DEMO.md has the steps.
"""
import re
import shutil
import sys
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPOSITORY))
import server


def replace_once(text, old, new):
    """Replaces the one place where `old` occurs. Stops the build if there isn't exactly one,
    since the demo would otherwise be published with something missing."""
    if text.count(old) != 1:
        sys.exit(f"Expected exactly one {old!r}, but found {text.count(old)}")
    return text.replace(old, new)


def demo_page():
    """Returns index.html with the demo's settings and security policy."""
    server.time_source, server.status_page = "host", False
    page, policy = server.page()
    text = page.decode("utf-8")
    for setting in ('<meta name="time-source" content="host">', '<meta name="status-page" content="no">'):
        replace_once(text, setting, setting)  # changes nothing: stops the build if server.py didn't set it

    # Browsers ignore this rule, and complain about it, when the policy is in the page itself
    policy = replace_once(policy, "; frame-ancestors 'none'", "")
    # The demo asks nobody but its own host
    policy = replace_once(policy, "connect-src 'self' https://www.cloudflare.com;", "connect-src 'self';")
    policy_in_page = re.search(r'<meta http-equiv="Content-Security-Policy" content="[^"]*">', text)[0]
    return replace_once(text, policy_in_page, f'<meta http-equiv="Content-Security-Policy" content="{policy}">')


def build(folder):
    """Writes the demo into `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_bytes(demo_page().encode("utf-8"))
    for name in ("LICENSE", "THIRD-PARTY.txt"):  # the terms of the page and what is embedded in it
        shutil.copyfile(REPOSITORY / name, folder / name)


if __name__ == "__main__":
    demo_folder = Path(sys.argv[1]) if len(sys.argv) > 1 else REPOSITORY / "demo-site"
    build(demo_folder)
    print(f"The demo is in {demo_folder}")
