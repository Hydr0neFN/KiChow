"""Regression tests for link.redact.safe_url and mcp.server.Server.log edge cases."""
import io

from copper_kicad.link import redact
from copper_kicad.mcp.server import Server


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
