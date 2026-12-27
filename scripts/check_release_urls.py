"""Release check: every public address a new user follows must answer.

    python scripts/check_release_urls.py [--offline-list]

Collects the http(s) addresses in README.md, docs/INSTALL.md, server.json and the plugin and marketplace manifests,
adds the wheel of this version on the GitHub release, fetches each one, and fails (exit 1) on anything that is not
2xx/3xx. ``--offline-list`` only prints them. Run it after the release and before you tell anybody.
"""
from __future__ import annotations

import argparse
import hashlib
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
SKIP = re.compile(r"[{}$<>]|example\.com|localhost|astral\.sh/uv/install")
REPO = "Hydr0neFN/KiChow"
VERSION = re.search(r'__version__ = "([^"]+)"', (ROOT / "src/copper_kicad/__init__.py").read_text(encoding="utf-8")).group(1)
_RELEASE = f"https://github.com/{REPO}/releases/download/v{VERSION}/"
WHEEL, SUMS = _RELEASE + f"kichow-{VERSION}-py3-none-any.whl", _RELEASE + "SHA256SUMS.txt"
EXTRA = {WHEEL: ["the release"], SUMS: ["the release"]}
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


def download(u: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "kichow-release-check"}), timeout=60) as r:
        return r.read()


def sum_problem() -> str:
    """The one-line installers refuse a wheel that SHA256SUMS.txt of the same release does not name: "" when
    it names the sum of the wheel that the release carries, else what is wrong."""
    try:
        sums, wheel = download(SUMS).decode("utf-8", "replace"), download(WHEEL)
    except Exception as e:  # noqa: BLE001
        return f"could not fetch: {e}"
    name = WHEEL.rsplit("/", 1)[1]
    want = next((x.split()[0].lower() for x in sums.splitlines() if x.split()[1:] in ([name], ["*" + name])), None)
    if want is None:
        return f"does not list {name}"
    got = hashlib.sha256(wheel).hexdigest()
    return "" if want == got else f"wrong sum for {name}: it says {want}, the wheel is {got}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline-list", action="store_true", help="only list the URLs")
    a = ap.parse_args(argv)
    found = urls()
    if a.offline_list:
        for u, where in sorted(found.items()):
            print(f"{u}    ({', '.join(sorted(set(where)))})")
        return 0
    bad, fetched = 0, set()
    with ThreadPoolExecutor(8) as ex:
        for u, code, why in sorted(ex.map(fetch, found)):
            ok = code is not None and code < 400
            bad += not ok
            if ok:
                fetched.add(u)
            print(f"{'ok  ' if ok else 'FAIL'} {code or '---'} {u}" + (f"  ({why})" if why else "")
                  + ("" if ok else f"  <- {', '.join(sorted(set(found[u])))}"))
    if {WHEEL, SUMS} <= fetched and (why := sum_problem()):      # a missing file is counted above
        bad += 1
        print(f"FAIL --- {SUMS}  ({why})")
    print(f"\n{len(found)} URLs checked, {bad} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
