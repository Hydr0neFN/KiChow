"""Regression tests for link.redact.safe_url and mcp.server.Server.log edge cases."""
from __future__ import annotations

import io
import os
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
sys.path.insert(0, str(SRC))

# Isolate KiChow state before importing copper_kicad (required by test_test_modules_isolate_copper_home).
os.environ.setdefault("COPPER_HOME", tempfile.mkdtemp(prefix="copper-test-home-"))

from copper_kicad.link import redact  # noqa: E402
from copper_kicad.mcp.server import Server  # noqa: E402


def test_safe_url_preserves_ipv6_brackets():
    assert redact.safe_url("http://[2001:db8::1]:8080/path?token=abc") == "http://[2001:db8::1]:8080/path?token=…"
    assert redact.safe_url("https://user:pass@[::1]/api?k=v") == "https://[::1]/api?k=…"
    assert redact.safe_url("https://example.com:8443/x?a=1") == "https://example.com:8443/x?a=…"


def test_mcp_server_log_ignores_unknown_level():
    buf = io.StringIO()
    srv = Server(stdout=buf)
    srv.log("verbose", "ignored")
    assert buf.getvalue() == ""
    srv.log("warning", "shown")
    assert "warning" in buf.getvalue()


if __name__ == "__main__":
    passed = failed = 0
    for name, fn in sorted((k, v) for k, v in dict(globals()).items() if k.startswith("test_") and callable(v)):
        try:
            fn()
            passed += 1
            print(f"PASS {name}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL {name}: {type(e).__name__}: {e}")
    print(f"\n{passed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
