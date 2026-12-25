"""Release check: every public address a new user follows must answer.

    python scripts/check_release_urls.py [--offline-list]

Collects the http(s) addresses in README.md, docs/INSTALL.md, server.json and the plugin and marketplace manifests,
adds the wheel of this version on the GitHub release, fetches each one, and fails (exit 1) on anything that is not
2xx/3xx. ``--offline-list`` only prints them. Run it after the release and before you tell anybody.
"""
from __future__ import annotations

import argparse
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ["README.md", "docs/INSTALL.md", "server.json", ".claude-plugin/marketplace.json", ".agents/plugins/marketplace.json",
           "plugin/.claude-plugin/plugin.json", "plugin/.codex-plugin/plugin.json", "plugin/.mcp.json",
           "plugin/README.md"]
# placeholders, examples and endpoints that legitimately answer 4xx to a bare GET
SKIP = re.compile(r"[{}$<>]|example\.com|localhost|api\.adoptium\.net|astral\.sh/uv/install")
REPO = "Hydr0neFN/KiChow"
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "src/copper_kicad/__init__.py").read_text(encoding="utf-8")).group(1)
EXTRA = {f"https://github.com/{REPO}/releases/download/v{VERSION}/kichow-{VERSION}-py3-none-any.whl": ["the release"]}
URL = re.compile(r"https?://[^\s\"'<>)\]`|\\]+")


def urls() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {u: list(w) for u, w in EXTRA.items()}
    for rel in SOURCES:
        p = ROOT / rel
        if not p.exists():
            continue
        for u in URL.findall(p.read_text(encoding="utf-8", errors="replace")):
            u = u.rstrip(".,;:")
            if SKIP.search(u):
                continue
            found.setdefault(u, []).append(rel)
    return found


def fetch(u: str) -> tuple[str, int | None, str]:
    req = urllib.request.Request(u, headers={"User-Agent": "kichow-release-check"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return u, r.status, ""
    except urllib.error.HTTPError as e:
        return u, e.code, ""
    except Exception as e:  # noqa: BLE001
        return u, None, str(getattr(e, "reason", e))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline-list", action="store_true", help="only list the URLs")
    a = ap.parse_args(argv)
    found = urls()
    if a.offline_list:
        for u, where in sorted(found.items()):
            print(f"{u}    ({', '.join(sorted(set(where)))})")
        return 0
    bad = 0
    with ThreadPoolExecutor(8) as ex:
        for u, code, why in sorted(ex.map(fetch, found)):
            ok = code is not None and code < 400
            bad += not ok
            print(f"{'ok  ' if ok else 'FAIL'} {code or '---'} {u}" + (f"  ({why})" if why else "")
                  + ("" if ok else f"  <- {', '.join(sorted(set(found[u])))}"))
    print(f"\n{len(found)} URLs checked, {bad} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
