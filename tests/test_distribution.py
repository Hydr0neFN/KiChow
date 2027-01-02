"""Distribution & onboarding tests: config merging, client registration,
CLI, doctor, skills, manifests, brand assets, installer script.

Runs with pytest or plainly:  python tests/test_distribution.py
Never touches real client configs: everything happens under a temp
COPPER_CONFIG_HOME_OVERRIDE / KICAD_CONFIG_HOME.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
# KiChow's own state (active project, recent list) must never land in the real ~/.kichow
os.environ.setdefault("COPPER_HOME", tempfile.mkdtemp(prefix="copper-dist-home-"))
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from copper_kicad.install import clients, jsonc  # noqa: E402


class Sandbox:
    """Temp fake HOME for client configs + KiCad config dir."""

    def __enter__(self):
        self.dir = Path(tempfile.mkdtemp(prefix="copper-dist-test-"))
        self.home = self.dir / "home"
        self.home.mkdir()
        self._old = {k: os.environ.get(k) for k in ("COPPER_CONFIG_HOME_OVERRIDE", "COPPER_LAUNCHER", "KICAD_CONFIG_HOME")}
        os.environ["COPPER_CONFIG_HOME_OVERRIDE"] = str(self.home)
        os.environ.pop("COPPER_LAUNCHER", None)
        return self

    def __exit__(self, *a):
        for k, v in self._old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, rel, text, bom=False):
        p = self.home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))
        return p


# ── jsonc ─────────────────────────────────────────────────────────────────
JSONC_CASES = [
    "",
    "{}",
    '{\n  "mcpServers": {\n    "other": {"command": "x"}\n  },\n  "foo": 1\n}\n',
    '// zed\n{\n  "theme": "One Dark", // trailing comment\n  "context_servers": {\n    // empty\n  },\n}\n',
    '{"a":1}',
    '{\r\n\t"mcpServers": {\r\n\t\t"x": {}\r\n\t}\r\n}\r\n',
    '{\n  /* block */ "mcpServers": {"a": {"command": "b", "args": ["/*not a comment*/", "//nor this"]}}\n}',
]


def test_jsonc_set_get_remove_roundtrip():
    entry = {"command": "C:\\Program Files\\KiChow\\copper.exe", "args": ["serve"], "env": {"K": "ü"}}
    for case in JSONC_CASES:
        key = ["context_servers" if "context_servers" in case else "mcpServers", "copper"]
        t1 = jsonc.set_value(case, key, entry)
        assert jsonc.get(t1, key) == entry, case
        before = jsonc.loads(case) if case.strip() else {}
        after = jsonc.loads(t1)
        # everything that was there is still there
        for k, v in before.items():
            if k != key[0]:
                assert after[k] == v
            else:
                for kk, vv in v.items():
                    assert after[k][kk] == vv
        t2 = jsonc.set_value(t1, key, {"command": "y"})
        assert jsonc.get(t2, key) == {"command": "y"}
        t3 = jsonc.remove(t1, key)
        assert jsonc.get(t3, key) is None
        assert jsonc.loads(t3).get(key[0], {}) == before.get(key[0], {}), case


def test_jsonc_append_then_remove_is_byte_identical():
    for case in [JSONC_CASES[2], JSONC_CASES[5], JSONC_CASES[6], JSONC_CASES[4]]:
        key = ["mcpServers", "copper"]
        if jsonc.get(case, ["mcpServers"]) is None:
            continue
        t = jsonc.set_value(case, key, {"command": "c", "args": []})
        assert jsonc.remove(t, key) == case, repr(case)


def test_jsonc_remove_keeps_the_comments_next_to_the_entry():
    """Taking one entry out also took the comments around it, or left one that swallowed the closing bracket."""
    for before, after in [
        ('{\n  "a": 1, // one\n  "k": 2, // two\n  "b": 3 // three\n}', '{\n  "a": 1, // one\n  // two\n  "b": 3 // three\n}'),
        ('{\n  "a": 1, // one\n  "k": 2 // two\n}', '{\n  "a": 1 // one\n// two\n}'),
        ('{\n  "a": 1,\n  /* about k */\n  "k": 2\n}', '{\n  "a": 1\n  /* about k */\n}'),
        ('{\n  "a": 1 // one\n  , "k": 2\n}', '{\n  "a": 1 // one\n}'),
        ('{\n  "k": 2 /* two */, "b": 3\n}', '{\n  /* two */"b": 3\n}'),
        ('{ "a": 1, "k": 2 }', '{ "a": 1 }'),
        ('{\n  // only k\n  "k": 2\n}', '{\n  // only k\n}'),
    ]:
        got = jsonc.remove(before, ["k"])
        assert got == after, (before, got)
        assert "k" not in jsonc.loads(got)


def test_jsonc_preserves_comments_and_strings():
    src = JSONC_CASES[3]
    t = jsonc.set_value(src, ["context_servers", "copper"], {"command": "c"})
    assert "// zed" in t and "// trailing comment" in t
    s = JSONC_CASES[6]
    assert jsonc.get(s, ["mcpServers", "a", "args"]) == ["/*not a comment*/", "//nor this"]


def test_jsonc_rejects_garbage():
    for bad in ['{"a": }', '{"a" 1}', "[1,2", '{"a": "unterminated}']:
        try:
            jsonc.parse(bad)
        except jsonc.JsoncError:
            continue
        raise AssertionError(f"accepted invalid JSON: {bad!r}")


# ── TOML (Codex) ──────────────────────────────────────────────────────────
def test_toml_block_and_remove():
    spec = clients.ServerSpec("C:\\KiChow\\copper.exe", ["serve"], {"PYTHONPATH": "C:\\src", "A B": "x\"y"})
    block = clients.toml_block("mcp_servers.copper", spec, {"startup_timeout_sec": 60})
    text = 'model = "o3"\n\n[mcp_servers.other]\ncommand = "o"\n\n' + block + "\n[profiles.x]\nmodel = \"y\"\n"
    got = clients.toml_get(text, "mcp_servers.copper")
    assert got["command"] == spec.command and got["args"] == ["serve"] and got["startup_timeout_sec"] == 60
    assert got["env"]["PYTHONPATH"] == "C:\\src"
    removed = clients.toml_remove(text, "mcp_servers.copper")
    assert "copper" not in removed
    assert "[mcp_servers.other]" in removed and "[profiles.x]" in removed and 'model = "o3"' in removed
    # a BOM hides nothing, the comment before the next table is not ours, and blank lines in a string are content
    keep = 'notes = """\n\n\nthree lines\n"""\n\n'
    text = '\ufeff[mcp_servers.copper]\ncommand = "z"\n\n# about b\n[b]\n' + keep
    assert clients.toml_get(text, "mcp_servers.copper") == {"command": "z"}
    assert clients.toml_remove(text, "mcp_servers.copper") == '\ufeff# about b\n[b]\n' + keep
    assert clients.toml_remove("[b]\n" + keep + '[mcp_servers.copper]\ncommand = "z"\n', "mcp_servers.copper") == "[b]\n" + keep
    # quoted table names are recognised too
    assert clients.toml_get('[mcp_servers."copper"]\ncommand = "z"\n', "mcp_servers.copper") == {"command": "z"}


# ── client registration ───────────────────────────────────────────────────
def _claude_cfg() -> Path:
    """Claude Desktop's primary config for THIS platform inside the active sandbox (call inside a Sandbox):
    %APPDATA%/Claude on Windows, ~/Library/Application Support/Claude on macOS, $XDG_CONFIG_HOME/Claude on Linux.
    Spelled out here from the sandbox home, NOT taken from the product, so a wrong folder in clients fails these tests."""
    home = Path(os.environ["COPPER_CONFIG_HOME_OVERRIDE"])
    base = {"win32": "AppData/Roaming", "darwin": "Library/Application Support"}.get(sys.platform, ".config")
    p = home / base / "Claude" / "claude_desktop_config.json"
    assert clients._claude_desktop_dirs()[0] / "claude_desktop_config.json" == p, (clients._claude_desktop_dirs(), p)
    return p


def _seed_clients(sb: Sandbox):
    claude = _claude_cfg()
    claude.parent.mkdir(parents=True)
    orig_claude = '{\n  "mcpServers": {\n    "fs": {"command": "npx", "args": ["-y", "fs"]}\n  },\n  "globalShortcut": ""\n}\n'
    claude.write_text(orig_claude, encoding="utf-8")
    orig_codex = 'model = "gpt-5"\n\n[mcp_servers.other]\ncommand = "foo"\n'
    sb.write(".codex/config.toml", orig_codex)
    (sb.home / ".cursor").mkdir()
    (sb.home / ".gemini").mkdir()
    zed = clients._zed_settings()
    zed.parent.mkdir(parents=True, exist_ok=True)
    zed.write_text('// Zed settings\n{\n  "theme": "One Dark",\n}\n', encoding="utf-8")
    return {"claude": (claude, orig_claude), "codex": (sb.home / ".codex/config.toml", orig_codex), "zed": (zed, zed.read_text())}


def test_detection_is_sandboxed():
    with Sandbox() as sb:
        assert not any(c["detected"] for c in clients.detect()), "empty fake HOME must detect nothing"
        _seed_clients(sb)
        det = {c["id"] for c in clients.detect() if c["detected"]}
        assert {"claude-desktop", "codex", "cursor", "gemini", "zed"} <= det, det
        assert "vscode" not in det and "windsurf" not in det


def test_install_dry_run_writes_nothing():
    with Sandbox() as sb:
        seeds = _seed_clients(sb)
        before = {p: p.read_bytes() for p in sb.home.rglob("*") if p.is_file()}
        res = clients.install("all", dry_run=True, launcher=str(sb.dir / "copper.exe"))
        after = {p: p.read_bytes() for p in sb.home.rglob("*") if p.is_file()}
        assert before == after
        assert res["diffs"] and all(c["action"] == "added" for c in res["changes"]), res["changes"]
        assert any("kichow" in d for d in res["diffs"])
        assert seeds


def test_install_idempotent_backup_uninstall():
    with Sandbox() as sb:
        seeds = _seed_clients(sb)
        exe = sb.dir / "KiChow" / "kichow.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"MZ")
        res = clients.install("all", launcher=str(exe))
        acts = {(c["client"], c["action"]) for c in res["changes"]}
        assert all(a == "added" for _, a in acts), acts
        # each client config now has a correct entry
        claude, orig = seeds["claude"]
        cfg = json.loads(claude.read_text(encoding="utf-8"))
        assert cfg["mcpServers"]["kichow"] == {"command": str(exe.resolve()), "args": ["serve"]}
        assert cfg["mcpServers"]["fs"] == {"command": "npx", "args": ["-y", "fs"]}
        assert cfg["globalShortcut"] == ""
        assert Path(str(claude) + clients.BACKUP_SUFFIX).read_text(encoding="utf-8") == orig
        codex = clients.toml_get(seeds["codex"][0].read_text(), "mcp_servers.kichow")
        assert codex["command"] == str(exe.resolve()) and codex["tool_timeout_sec"] == 600 and codex["startup_timeout_sec"] == 60
        zed = jsonc.loads(seeds["zed"][0].read_text())
        assert zed["context_servers"]["kichow"]["source"] == "custom"
        assert seeds["zed"][0].read_text().startswith("// Zed settings")
        gem = json.loads((sb.home / ".gemini/settings.json").read_text())
        assert gem["mcpServers"]["kichow"]["timeout"] >= 60000
        # doctor/status view
        ents = [e for e in clients.entries() if e["status"] != "absent"]
        assert {e["client"] for e in ents} >= {"claude-desktop", "codex", "cursor", "zed", "gemini"}
        assert all(e["status"] == "ok" for e in ents), ents
        # idempotent
        res2 = clients.install("all", launcher=str(exe))
        assert all(c["action"] == "unchanged" for c in res2["changes"]), res2["changes"]
        # launcher moved → updated, still exactly one entry
        exe2 = sb.dir / "KiChow2" / "kichow.exe"
        exe2.parent.mkdir()
        exe2.write_bytes(b"MZ")
        res3 = clients.install(["codex", "claude-desktop"], launcher=str(exe2))
        assert all(c["action"] == "updated" for c in res3["changes"]), res3["changes"]
        assert seeds["codex"][0].read_text().count("[mcp_servers.kichow]") == 1
        # backup is the pre-KiChow original, not overwritten by later installs
        assert Path(str(claude) + clients.BACKUP_SUFFIX).read_text(encoding="utf-8") == orig
        # uninstall restores the user's content exactly (Claude Desktop + Codex)
        un = clients.uninstall("all")
        assert {c["client"] for c in un["changes"]} >= {"claude-desktop", "codex", "zed"}
        assert claude.read_text(encoding="utf-8") == orig
        assert seeds["codex"][0].read_text().strip() == seeds["codex"][1].strip()
        assert "kichow" not in seeds["zed"][0].read_text()
        assert not [e for e in clients.entries() if e["status"] != "absent"]


def test_restore_backups():
    with Sandbox() as sb:
        seeds = _seed_clients(sb)
        clients.install(["claude-desktop"], launcher=sys.executable)
        claude, orig = seeds["claude"]
        cfg = json.loads(claude.read_text())
        cfg["mcpServers"]["added_later"] = {"command": "z"}
        claude.write_text(json.dumps(cfg))
        clients.uninstall(["claude-desktop"], restore_backups=True)
        assert claude.read_text(encoding="utf-8") == orig
        assert not Path(str(claude) + clients.BACKUP_SUFFIX).exists()


def test_explicit_client_creates_config_and_bom_preserved():
    with Sandbox() as sb:
        p = sb.write(".cursor/mcp.json", '{"mcpServers": {}}', bom=True)
        clients.install(["cursor", "windsurf"], launcher=sys.executable)
        raw = p.read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf")
        assert "kichow" in jsonc.loads(raw[3:].decode())["mcpServers"]
        ws = sb.home / ".codeium/windsurf/mcp_config.json"
        assert json.loads(ws.read_text())["mcpServers"]["kichow"]["args"] == ["-c", clients._boot()]


def test_invalid_config_is_not_clobbered():
    with Sandbox() as sb:
        p = sb.write(".cursor/mcp.json", '{"mcpServers": {"x": 1,,}}')
        res = clients.install(["cursor"], launcher=sys.executable)
        assert res["changes"][0]["action"] == "error"
        assert p.read_text() == '{"mcpServers": {"x": 1,,}}'


def test_unknown_client_name():
    try:
        clients.resolve_names("claude-desktop,notaclient")
    except ValueError as e:
        assert "notaclient" in str(e)
    else:
        raise AssertionError("unknown client accepted")
    assert [c.id for c in clients.resolve_names("claude,code")] == ["claude-desktop", "vscode"]


def test_server_spec_variants():
    old = os.environ.pop("COPPER_LAUNCHER", None)
    try:
        spec = clients.server_spec()
        assert Path(spec.command).is_absolute()
        assert "serve" in spec.args[-1]
        # the registered command really starts the server (answers ping) from any cwd
        r = subprocess.run(spec.argv(), input=json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}) + "\n",
                           capture_output=True, text=True, timeout=60, cwd=tempfile.gettempdir(),
                           env={**os.environ, **spec.env})
        assert '"id": 7' in r.stdout, r.stdout + r.stderr
        os.environ["COPPER_LAUNCHER"] = sys.executable
        assert clients.server_spec().args == ["-c", clients._boot()]
    finally:
        os.environ.pop("COPPER_LAUNCHER", None)
        if old:
            os.environ["COPPER_LAUNCHER"] = old


def test_deeplinks():
    import base64
    from urllib.parse import parse_qs, urlparse
    link = clients.cursor_deeplink()
    q = parse_qs(urlparse(link).query)
    assert q["name"] == ["kichow"]
    cfg = json.loads(base64.b64decode(q["config"][0]))
    assert cfg["command"] == "uvx" and cfg["args"][-2:] == ["kichow", "serve"]
    # the README of this fork has no Cursor badge: the npm launcher in upstream's badge installs the original
    assert "cursor.com/install-mcp" not in (ROOT / "README.md").read_text(encoding="utf-8")


# ── KiCad setup ───────────────────────────────────────────────────────────
def test_kicad_api_toggle_in_sandbox():
    from copper_kicad.install import kicad_setup
    from copper_kicad.kicad import env
    with Sandbox() as sb:
        os.environ["KICAD_CONFIG_HOME"] = str(sb.dir / "kicad" / "10.0")
        env.refresh()
        cfg = env.config_dir()     # wherever env.py resolves KICAD_CONFIG_HOME to
        assert str(cfg).startswith(str(sb.dir)), cfg
        cfg.mkdir(parents=True, exist_ok=True)
        (cfg / "kicad_common.json").write_text(json.dumps({"api": {"enable_server": False}, "keep": 1}), encoding="utf-8")
        try:
            r = kicad_setup.set_api(True, force=True)
            assert r["enabled"] and r["changed"], r
            d = json.loads((cfg / "kicad_common.json").read_text())
            assert d["api"]["enable_server"] is True and d["keep"] == 1
            assert (cfg / "kicad_common.json.kichow-backup").exists()
            assert kicad_setup.set_api(True, force=True)["changed"] is False
            # lib tables get created from KiCad's templates when KiCad is installed
            try:
                env.kicad()
                has_kicad = True
            except Exception:  # noqa: BLE001
                has_kicad = False
            if has_kicad:
                res = kicad_setup.ensure_lib_tables()
                st = kicad_setup.lib_tables_status()
                assert st["sym"]["exists"] and st["sym"]["libs"] > 50, res
                assert st["fp"]["exists"] and st["fp"]["libs"] > 50, res
        finally:
            os.environ.pop("KICAD_CONFIG_HOME", None)
            env.refresh()


# ── doctor + CLI ──────────────────────────────────────────────────────────
def test_doctor_without_kicad_gives_no_hint_about_its_settings():
    from copper_kicad.install import doctor
    orig = doctor.check_kicad
    doctor.check_kicad = lambda fast=False: [doctor.Check("kicad", "KiCad", "fail", "not found", "install KiCad 10")]
    try:
        with Sandbox():
            c = {x.id: x for x in doctor.run(fast=True, network=False, clients=False)}
    finally:
        doctor.check_kicad = orig
    assert c["kicad"].status == "fail" and c["lib_tables"].status == c["kicad_api"].status == "skip", c
    assert not c["lib_tables"].fix and not c["kicad_api"].fix, c


def test_doctor_shape():
    from copper_kicad.install import doctor
    with Sandbox():
        checks = doctor.run(fast=True, network=False)
        ids = {c.id for c in checks}
        assert {"python", "pillow", "kicad", "tools", "lib_tables"} <= ids, ids
        assert all(c.status in ("ok", "warn", "fail", "skip") for c in checks)
        assert all(c.fix for c in checks if c.status == "fail"), [c for c in checks if c.status == "fail" and not c.fix]
        s = doctor.summarize(checks)
        json.dumps(s)
        assert s["counts"]["ok"] >= 3
        b = doctor.brief()
        assert "healthy" in b and isinstance(b["problems"], list)


def _cli(*args, input=None, env_extra=None, timeout=120):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    env["NO_COLOR"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.update(env_extra or {})
    return subprocess.run([sys.executable, "-m", "copper_kicad", *args], input=input, capture_output=True,
                          text=True, encoding="utf-8", timeout=timeout, env=env, cwd=str(SRC))


def test_cli_version_config_install_json():
    with Sandbox() as sb:
        r = _cli("version")
        assert r.returncode == 0 and re.match(r"kichow \d+\.\d+\.\d+", r.stdout), r.stdout + r.stderr
        r = _cli("config", "--client", "codex")
        assert "[mcp_servers.kichow]" in r.stdout and "tool_timeout_sec = 600" in r.stdout
        r = _cli("config")
        assert "kichow" in json.loads(r.stdout)["mcpServers"]
        r = _cli("install", "--client", "cursor", "--dry-run", "--json")
        assert r.returncode == 0, r.stderr
        d = json.loads(r.stdout)
        assert d["dry_run"] and d["changes"][0]["action"] == "added"
        assert not (sb.home / ".cursor" / "mcp.json").exists()
        r = _cli("install", "--client", "cursor")
        assert r.returncode == 0 and (sb.home / ".cursor" / "mcp.json").exists(), r.stdout + r.stderr
        r = _cli("status", "--json")
        st = json.loads(r.stdout)
        # an interpreter inside uv's cache (`uv run --with …`) is correctly flagged as throw-away
        ok = ("ok", "warn") if clients._ephemeral(sys.executable) else ("ok",)
        assert any(c["client"] == "cursor" and c["status"] in ok for c in st["clients"]), st
        r = _cli("uninstall", "--client", "cursor")
        assert r.returncode == 0
        cur = sb.home / ".cursor" / "mcp.json"
        assert not cur.exists() or "kichow" not in cur.read_text()   # KiChow created it, so it may be deleted
        r = _cli("install", "--client", "bogus")
        assert r.returncode == 2 and "bogus" in r.stdout


def test_cli_doctor_json():
    with Sandbox():
        r = _cli("doctor", "--json", "--fast", "--offline")
        d = json.loads(r.stdout)
        assert d["version"] and isinstance(d["checks"], list) and d["checks"]
        assert r.returncode == (0 if d["healthy"] else 1)


def test_bare_copper_with_pipe_serves_mcp():
    with Sandbox():
        msg = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n"
        r = _cli(input=msg, timeout=60)
        line = next(ln for ln in r.stdout.splitlines() if ln.strip())
        assert json.loads(line) == {"jsonrpc": "2.0", "id": 1, "result": {}}, r.stdout + r.stderr


# ── skills, plugin, manifests ─────────────────────────────────────────────
def test_skills_frontmatter():
    from copper_kicad import skills
    sk = {s["name"]: s for s in skills.list_skills()}
    assert set(sk) >= {"kicad-design", "parts-sourcing", "design-review", "fab-release"}, set(sk)
    for name, s in sk.items():
        assert Path(s["path"]).parent.name == name
        assert 60 <= len(s["description"]) <= 1024, name
        assert re.fullmatch(r"[a-z0-9-]{1,64}", name)
        assert len(s["body"]) > 1500, f"{name} is too thin"
    body = sk["kicad-design"]["body"]
    for must in ("5.1", "100 nF", "sch_apply", "verify", "LCSC"):
        assert must in body, must
    plug = ROOT / "plugin" / "skills"
    if plug.exists():
        for name, s in sk.items():
            assert (plug / name / "SKILL.md").read_text(encoding="utf-8") == Path(s["path"]).read_text(encoding="utf-8"), \
                f"plugin/skills/{name} out of sync — run scripts/build_release.py"


def test_manifests():
    from copper_kicad import __version__
    man = json.loads((ROOT / "mcpb" / "manifest.json").read_text(encoding="utf-8"))
    for k in ("manifest_version", "name", "version", "description", "author", "server"):
        assert k in man, k
    assert man["manifest_version"] == "0.4" and man["server"]["type"] == "uv"
    assert "mcp_config" in man["server"] and "${__dirname}" in man["server"]["mcp_config"]["args"]
    assert (ROOT / "mcpb" / man["icon"]).exists()
    srv = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    assert srv["name"] == "io.github.Hydr0neFN/kichow" and len(srv["description"]) <= 100
    assert srv["version"] == __version__ and "packages" not in srv
    npm = json.loads((ROOT / "npm" / "package.json").read_text(encoding="utf-8"))
    assert npm["name"] == "kichow" and npm["version"] == __version__ and npm["mcpName"] == srv["name"], npm
    assert "Hydr0neFN/KiChow" in srv["repository"]["url"]
    # the registry marker proves who owns that name, so it stays out of the README of this fork
    assert "mcp-name:" not in (ROOT / "README.md").read_text(encoding="utf-8")
    mk = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    src = mk["plugins"][0]["source"]
    assert (ROOT / src / ".claude-plugin" / "plugin.json").exists()
    pj = json.loads((ROOT / "plugin" / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert pj["name"] == "kichow" and pj["version"] == __version__ and mk["plugins"][0]["version"] == __version__
    mcp = json.loads((ROOT / "plugin" / ".mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["kichow"]["args"][-2:] == ["kichow", "serve"]
    assert mcp["mcpServers"]["kichow"]["command"] == "uvx"
    assert f"v{__version__}/kichow-{__version__}-py3-none-any.whl" in mcp["mcpServers"]["kichow"]["args"][1]
    cx = json.loads((ROOT / "plugin" / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert len(cx["interface"]["defaultPrompt"]) <= 3


def test_brand_assets():
    from PIL import Image
    a = ROOT / "installer" / "windows" / "assets"
    with Image.open(a / "welcome.bmp") as im:
        assert im.size == (164, 314) and im.mode == "RGB"
    with Image.open(a / "header.bmp") as im:
        assert im.size == (150, 57)
    with Image.open(a / "kichow.ico") as im:
        sizes = im.info.get("sizes") or set()
        assert {(16, 16), (32, 32), (48, 48), (256, 256)} <= set(sizes), sizes
    with Image.open(ROOT / "mcpb" / "icon.png") as im:
        assert im.size == (512, 512)


def test_nsis_script_flow():
    nsi = (ROOT / "installer" / "windows" / "kichow.nsi").read_text(encoding="utf-8")
    pages = re.findall(r"!insertmacro MUI_PAGE_(\w+)", nsi)
    assert pages == ["WELCOME", "LICENSE", "COMPONENTS", "DIRECTORY", "INSTFILES", "FINISH"], pages
    assert "RequestExecutionLevel user" in nsi and '$LOCALAPPDATA\\Programs\\KiChow' in nsi
    for client in ("claude-desktop", "claude-code", "codex", "cursor", "vscode", "windsurf", "zed", "gemini",
                   "copilot-cli"):
        assert f'AddClient "{client}"' in nsi, client
        assert client in clients.BY_ID
    assert "kichow.exe\" uninstall" in nsi and "Uninstall.exe" in nsi
    assert "COPPER_CONFIG_HOME_OVERRIDE" in nsi


def test_licence_texts_ship_in_every_package():
    """LICENSE alone is not enough: KiChow's MIT text and NOTICE must travel with every copy."""
    import zipfile
    want = {"LICENSE", "NOTICE", "LICENSES/MIT-copper-kicad-mcp.txt"}
    files = json.loads((ROOT / "npm" / "package.json").read_text(encoding="utf-8"))["files"]
    assert {"LICENSE", "NOTICE", "LICENSES/"} <= set(files), files
    nsi = (ROOT / "installer" / "windows" / "kichow.nsi").read_text(encoding="utf-8")
    for put, drop in (('File "${STAGE}\\NOTICE.txt"', 'Delete "$INSTDIR\\NOTICE.txt"'),
                      ('File "${STAGE}\\LICENSES\\*.txt"', 'RMDir /r "$INSTDIR\\LICENSES"')):
        assert put in nsi and drop in nsi, (put, drop)
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_release as br
    old = br.BUILD, br.DIST
    with Sandbox() as sb:
        try:
            br.BUILD, br.DIST = sb.dir / "build", sb.dir / "dist"
            br.DIST.mkdir()
            with zipfile.ZipFile(br.build_mcpb("0")) as z:
                assert want <= set(z.namelist()), sorted(want - set(z.namelist()))
            f = sb.dir / "x.bin"
            f.write_bytes(b"x")
            stage = br.stage_installer("0", f, f, [], f, "py/x.bin")
            for name in ("LICENSE.txt", "NOTICE.txt", "LICENSES/MIT-copper-kicad-mcp.txt"):
                data = (stage / name).read_bytes()
                assert data and data.count(b"\n") == data.count(b"\r\n"), name
        finally:
            br.BUILD, br.DIST = old


def test_one_line_installers():
    ps = (ROOT / "installer" / "install.ps1").read_bytes()
    assert all(b < 128 for b in ps), "install.ps1 must be ASCII (PowerShell 5.1 reads BOM-less files as ANSI)"
    assert b"setup" in ps and b"tool install" in ps
    sh = (ROOT / "installer" / "install.sh").read_text(encoding="utf-8")
    assert sh.startswith("#!/bin/sh") and "set -eu" in sh and "uv tool install" in sh
    bash = shutil.which("bash")
    if bash and sys.platform == "win32" and Path(bash).parent.name.lower() in ("system32", "windowsapps"):
        bash = None                          # the starter of WSL, which may have no Linux behind it
        print("  (skipped: bash -n, only the starter of WSL is on PATH)")
    if bash:
        r = subprocess.run([bash, "-n", str(ROOT / "installer" / "install.sh")], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr


# ── regressions found by the skeptical-tester pass ───────────────────────
LAUNCHER = r"C:\Program Files\KiChow\copper.exe"


def test_doctor_warns_about_an_entry_that_starts_npx():
    from copper_kicad.install import doctor
    for entry, warns in (({"command": "npx", "args": ["-y", "kichow"]}, True),
                         ({"command": "cmd", "args": ["/c", "npx", "-y", "kichow"]}, True),
                         ({"command": LAUNCHER, "args": ["serve"]}, False)):
        with Sandbox():
            p = _claude_cfg()
            p.parent.mkdir(parents=True)
            p.write_text(json.dumps({"mcpServers": {"kichow": entry}}), encoding="utf-8")
            chk = [c for c in doctor.check_clients() if c.id == "client_npx"]
            assert bool(chk) == warns, (entry, chk)
            if warns:
                assert chk[0].status == "warn" and "`npx -y kichow link`" in chk[0].fix, chk


def test_utf16_config_does_not_crash_doctor_or_status():
    # PowerShell 5.1 `Out-File`/`Set-Content -Encoding Unicode` writes UTF-16.
    from copper_kicad.install import doctor
    with Sandbox() as sb:
        p = _claude_cfg()
        p.parent.mkdir(parents=True)
        p.write_text('{"mcpServers": {}}', encoding="utf-16")
        before = p.read_bytes()
        res = clients.install("claude-desktop", launcher=LAUNCHER)
        ch = res["changes"][0]
        assert ch["action"] == "error" and "UTF-16" in ch["detail"], ch
        assert p.read_bytes() == before
        ent = [e for e in clients.entries() if e["client"] == "claude-desktop"]
        assert ent and ent[0]["status"] == "fail" and "UTF-16" in ent[0]["detail"]
        chk = [c for c in doctor.check_clients() if c.id == "client_claude-desktop"][0]
        assert chk.status == "fail" and "repair" in chk.fix, chk
        r = _cli("status", "--json")
        assert r.returncode == 0, r.stderr


def test_non_utf8_bytes_survive_round_trip():
    # A cp1252 "é" typed into the file in Notepad must come back byte-identical.
    with Sandbox() as sb:
        p = sb.home / ".cursor" / "mcp.json"
        p.parent.mkdir(parents=True)
        orig = '{\n  "note": "caf\xe9",\n  "mcpServers": {}\n}\n'.encode("cp1252")
        p.write_bytes(orig)
        assert clients.install("cursor", launcher=LAUNCHER)["changes"][0]["action"] == "added"
        assert b"caf\xe9" in p.read_bytes()
        clients.uninstall("cursor")
        assert p.read_bytes() == orig


def test_duplicate_copper_keys_are_collapsed():
    # JSON parsers keep the LAST duplicate: editing only the first one was a silent no-op.
    with Sandbox() as sb:
        p = sb.write(_claude_cfg(), '{"mcpServers": {"kichow": {"command": "old"}, "x": {"command": "y"}, '
                                 '"kichow": {"command": "old2"}}}')
        res = clients.install("claude-desktop", launcher=LAUNCHER)
        assert res["changes"][0]["action"] == "updated"
        d = json.loads(p.read_text(encoding="utf-8"))
        assert d["mcpServers"]["kichow"]["command"] == LAUNCHER
        assert d["mcpServers"]["x"] == {"command": "y"}
        assert p.read_text(encoding="utf-8").count('"kichow"') == 1
        assert clients.install("claude-desktop", launcher=LAUNCHER)["changes"][0]["action"] == "unchanged"
        sb.write(_claude_cfg(), '{"mcpServers": {"kichow": {"command": "a"}, "kichow": {"command": "b"}}}')
        clients.uninstall("claude-desktop")
        assert "kichow" not in json.loads(p.read_text(encoding="utf-8"))["mcpServers"]


def test_readonly_config_reports_and_leaves_no_temp_file():
    with Sandbox() as sb:
        p = sb.write(".cursor/mcp.json", "{}")
        os.chmod(p, 0o444)
        try:
            ch = clients.install("cursor", launcher=LAUNCHER)["changes"][0]
        finally:
            os.chmod(p, 0o666)
        # refused on every OS: a POSIX rename ignores the target's mode, so clients._write checks it itself
        assert ch["action"] == "error" and "read-only" in ch["detail"], ch
        assert not list(p.parent.glob("*.copper-tmp"))


def test_claude_cli_style_entry_is_idempotent():
    # `claude mcp add-json` stores "env": {} — a second install must not rewrite it.
    with Sandbox() as sb:
        entry = {"type": "stdio", "command": LAUNCHER, "args": ["serve"], "env": {}}
        p = sb.write(".claude.json", json.dumps({"mcpServers": {"kichow": entry}, "numStartups": 3}))
        before = p.read_bytes()
        ch = clients.install("claude-code", launcher=LAUNCHER)["changes"][0]
        assert ch["action"] == "unchanged", ch
        assert p.read_bytes() == before


def test_codex_keeps_user_keys_and_is_idempotent():
    tomllib = __import__("tomllib") if sys.version_info >= (3, 11) else None
    with Sandbox() as sb:
        p = sb.write(".codex/config.toml",
                     'model = "o3"\n\n[mcp_servers.kichow]\ncommand = "kichow"\nargs = ["serve"]\nenabled = true\n'
                     'env_vars = [\n  "HTTPS_PROXY",\n]\n\n[mcp_servers.kichow.env]\nHTTPS_PROXY = "http://p:8080"\n\n'
                     '[mcp_servers.other]\ncommand = "x"\n')
        assert clients.install("codex", launcher=LAUNCHER)["changes"][0]["action"] == "updated"
        text = p.read_text(encoding="utf-8")
        if tomllib:
            d = tomllib.loads(text)
            cu = d["mcp_servers"]["kichow"]
            assert cu["command"] == LAUNCHER and cu["args"] == ["serve"] and cu["tool_timeout_sec"] == 600
            assert cu["enabled"] is True and cu["env_vars"] == ["HTTPS_PROXY"]
            assert cu["env"] == {"HTTPS_PROXY": "http://p:8080"}
            assert d["mcp_servers"]["other"] == {"command": "x"} and d["model"] == "o3"
        assert clients.install("codex", launcher=LAUNCHER)["changes"][0]["action"] == "unchanged"
        clients.uninstall("codex")
        text = p.read_text(encoding="utf-8")
        assert "kichow" not in text and "[mcp_servers.other]" in text and 'model = "o3"' in text


def test_codex_inline_and_dotted_definitions_are_replaced():
    # Appending [mcp_servers.kichow] next to `kichow = {…}` made config.toml unparseable for Codex.
    tomllib = __import__("tomllib") if sys.version_info >= (3, 11) else None
    for src in ('[mcp_servers]\nkichow = { command = "old", args = ["serve"] }\nother = { command = "x" }\n',
                'mcp_servers.kichow.command = "old"\nmcp_servers.kichow.args = ["serve"]\nmodel = "o3"\n'):
        with Sandbox() as sb:
            p = sb.write(".codex/config.toml", src)
            ent = [e for e in clients.entries() if e["client"] == "codex"][0]
            assert ent["status"] == "fail", ent
            ch = clients.install("codex", launcher=LAUNCHER)["changes"][0]
            assert ch["action"] == "updated", ch
            text = p.read_text(encoding="utf-8")
            assert text.count("[mcp_servers.kichow]") == 1 and "kichow =" not in text, text
            assert "kichow.command" not in text and "kichow.args" not in text, text
            if tomllib:
                d = tomllib.loads(text)
                assert d["mcp_servers"]["kichow"]["command"] == LAUNCHER
            assert clients.install("codex", launcher=LAUNCHER)["changes"][0]["action"] == "unchanged"


def test_invalid_toml_is_not_clobbered():
    if sys.version_info < (3, 11):
        return
    with Sandbox() as sb:
        p = sb.write(".codex/config.toml", 'model = "o3\n[mcp_servers\n')
        before = p.read_bytes()
        ch = clients.install("codex", launcher=LAUNCHER)["changes"][0]
        assert ch["action"] == "error" and "TOML" in ch["detail"], ch
        assert p.read_bytes() == before


def test_symlinked_config_is_written_through():
    with Sandbox() as sb:
        real = sb.write("dotfiles/mcp.json", '{"mcpServers": {}}')
        link = sb.home / ".cursor" / "mcp.json"
        link.parent.mkdir(parents=True)
        try:
            link.symlink_to(real)
        except (OSError, NotImplementedError):
            return                       # Windows without Developer Mode
        clients.install("cursor", launcher=LAUNCHER)
        assert link.is_symlink(), "the symlink was replaced by a regular file"
        assert "kichow" in json.loads(real.read_text(encoding="utf-8"))["mcpServers"]


def test_claude_config_dir_is_honoured():
    old = os.environ.get("CLAUDE_CONFIG_DIR")
    try:
        os.environ["CLAUDE_CONFIG_DIR"] = r"C:\cfg\claude" if os.name == "nt" else "/cfg/claude"
        with Sandbox():                  # sandbox mode ignores it, never touches the real dir
            assert clients._claude_code_json().parent != Path(os.environ["CLAUDE_CONFIG_DIR"])
        saved = os.environ.pop("COPPER_CONFIG_HOME_OVERRIDE", None)
        try:
            assert clients._claude_code_json() == Path(os.environ["CLAUDE_CONFIG_DIR"]) / ".claude.json"
        finally:
            if saved is not None:
                os.environ["COPPER_CONFIG_HOME_OVERRIDE"] = saved
    finally:
        if old is None:
            os.environ.pop("CLAUDE_CONFIG_DIR", None)
        else:
            os.environ["CLAUDE_CONFIG_DIR"] = old


def test_uvx_cache_launch_is_not_registered():
    # `uvx kichow setup` runs from uv's cache; that path vanishes on `uv cache clean`.
    assert clients._ephemeral(r"C:\Users\a\AppData\Local\uv\cache\archive-v0\Xy12\Lib\site-packages\copper_kicad")
    assert clients._ephemeral("/home/a/.cache/uv/archive-v0/abc/lib/python3.12/site-packages/copper_kicad")
    assert not clients._ephemeral(r"C:\Users\a\AppData\Roaming\uv\tools\kichow\Lib\site-packages\copper_kicad")
    assert not clients._ephemeral(r"C:\Users\a\AppData\Local\Programs\KiChow\tools\kichow\Lib\site-packages")
    st, detail = clients.inspect_entry({"command": sys.executable, "args": ["-c", "import sys; sys.path.insert(0, "
                                        "'C:\\\\nowhere\\\\gone\\\\src'); from copper_kicad.cli import main"]})
    assert st == "fail" and "moved" in detail, (st, detail)


def test_install_hints_only_for_changed_clients():
    with Sandbox() as sb:
        (sb.home / ".cursor").mkdir()
        _cli("install", "--client", "cursor")
        r = _cli("install", "--client", "cursor")
        assert "picks it up automatically" not in r.stdout and "nothing to restart" in r.stdout, r.stdout


def test_cli_config_claude_code_prints_command():
    r = _cli("config", "--client", "claude-code")
    assert r.returncode == 0 and "claude mcp add-json kichow -s user" in r.stdout, r.stdout


def test_setup_does_not_preempt_kicad_settings_import():
    # Creating <config>/10.0 before KiCad 10's first start silently skips its
    # "Import settings from KiCad 9" step (custom libraries lost).
    from copper_kicad.install import kicad_setup
    from copper_kicad.kicad import env
    with Sandbox() as sb:
        root = sb.dir / "kicad"
        (root / "9.0").mkdir(parents=True)
        (root / "9.0" / "kicad_common.json").write_text("{}", encoding="utf-8")
        os.environ["KICAD_CONFIG_HOME"] = str(root / "10.0")
        env.refresh()
        try:
            cfg = env.config_dir()
            if cfg.name != "10.0" or cfg.parent != root:
                return                   # env.py resolves KICAD_CONFIG_HOME differently; nothing to check
            assert kicad_setup.pending_migration() == root / "9.0"
            r = kicad_setup.set_api(True)
            assert r.get("refused") and "Import settings" in r["refused"]
            r = kicad_setup.ensure_lib_tables()
            assert r.get("error") and not r["created"]
            assert not cfg.exists(), "KiChow created the new config dir before KiCad's first start"
            cfg.mkdir()
            assert kicad_setup.pending_migration() is None
        finally:
            env.refresh()


def test_installers_survive_running_server_and_stderr():
    nsi = (ROOT / "installer" / "windows" / "kichow.nsi").read_text(encoding="utf-8")
    core = nsi[nsi.index('Section "KiChow core'):nsi.index("SectionEnd", nsi.index('Section "KiChow core'))]
    assert core.index("Call StopRunningKiChow") < core.index("tool install"), "stop the running server before uv"
    assert '\\bin\\kichow.exe" version' in core, "verify the environment runs, not just that kichow.exe exists"
    un = nsi[nsi.index('Section "Uninstall"'):]
    assert "Call un.StopRunningKiChow" in un
    # KiCad is open: exit code 2 and nothing changed, so the program must not go yet; test mode never uses --all
    step = un[un.index('$NoSystem == "1"'):un.index("_winpath remove")]
    assert step.index("--client all") < step.index("${Else}") < step.index("uninstall --all --yes"), step
    assert step.index('$0 == "2"') < step.index("IDRETRY again") < step.index("Abort"), step
    assert un.index("Abort") < un.index("tool uninstall kichow")
    # Setup is 32-bit: WOW64 PowerShell cannot see 64-bit process paths
    assert "Sysnative\\WindowsPowerShell" in nsi
    # test mode (COPPER_CONFIG_HOME_OVERRIDE) must not edit the real KiCad config either
    assert '${If} $NoKiCadCfg != "1"' in core and "setup --yes" in core
    api = nsi[nsi.index('Section "Enable KiCad scripting API"'):]
    assert api.index('$NoKiCadCfg == "1"') < api.index("kicad-api enable")
    assert 'ReadEnvStr $R3 "KICAD_CONFIG_HOME"' in nsi
    ps = (ROOT / "installer" / "install.ps1").read_text(encoding="ascii")
    # PS 5.1 + ErrorActionPreference=Stop + a redirected native stderr line = terminating error
    for ln in ps.splitlines():
        if re.search(r"&\s*\$uv\b.*(2>|\*>)", ln):
            pre = ps[:ps.index(ln)]
            assert pre.rfind("$ErrorActionPreference = 'Continue'") > pre.rfind("$ErrorActionPreference = 'Stop'"), ln
    assert "Stop-Process" in ps and "version" in ps
    sh = (ROOT / "installer" / "install.sh").read_text(encoding="utf-8")
    assert "setup --yes < /dev/tty" not in sh and "(exec </dev/tty)" in sh
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_release
    assert 'if not exist "%HERE%uv.exe"' in build_release.PORTABLE_INSTALL
    assert "Stop-Process" in build_release.PORTABLE_INSTALL and 'kichow.exe" version' in build_release.PORTABLE_INSTALL


# ── regressions from the fresh-user / dogfood pass ───────────────────────
def _env_without(*names, **extra):
    env = {k: v for k, v in os.environ.items() if k not in names}
    env.update(extra)
    return env


def _cli_env(env, *args, input=None, timeout=120):
    env = dict(env)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    env["NO_COLOR"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run([sys.executable, "-m", "copper_kicad", *args], input=input, capture_output=True,
                          text=True, encoding="utf-8", timeout=timeout, env=env, cwd=str(SRC))


BAD_ESCAPE = '{"mcpServers":{"filesystem":{"command":"npx","args":["C:\\Users\\me"]}}}'


def test_invalid_escape_config_is_reported_not_a_traceback():
    # a Windows path typed with single backslashes: json raises JSONDecodeError, not JsoncError
    try:
        jsonc.parse('{\n  "a": "C:\\Users\\me"\n}')
        raise AssertionError("invalid escape accepted")
    except jsonc.JsoncError as e:
        msg = str(e)
        assert "line 2, column 11" in msg and "doubled" in msg, msg
    with Sandbox() as sb:
        p = sb.write(_claude_cfg(), BAD_ESCAPE)
        es = [e for e in clients.entries() if e["client"] == "claude-desktop"]
        assert es and es[0]["status"] == "fail" and "not valid JSON" in es[0]["detail"], es
        for args in (("doctor", "--fast", "--offline"), ("status",), ("doctor", "--json", "--fast", "--offline")):
            r = _cli(*args)
            assert "Traceback" not in r.stderr and "Traceback" not in r.stdout, (args, r.stderr[-2000:])
            assert "not valid JSON" in r.stdout and "line 1, column" in r.stdout or args == ("status",), r.stdout
        r = _cli("install", "--client", "claude-desktop", "--json")
        d = json.loads(r.stdout)
        assert d["changes"][0]["action"] == "error" and "not valid JSON" in d["changes"][0]["detail"], d
        assert "line 1, column 57" in d["changes"][0]["detail"], d   # the file position, not the token's
        assert p.read_text(encoding="utf-8") == BAD_ESCAPE, "an unparseable file must never be rewritten"


def test_doctor_network_blocked_is_not_green():
    from copper_kicad.install import doctor
    orig = doctor._http_code
    try:
        doctor._http_code = lambda name, url, timeout: (403, "", 5)
        c = doctor._probe("jlcpcb", "https://x", "stock", 1)
        assert c.status == "warn" and "blocked" in c.detail and c.fix, c
        c = doctor._probe_easyeda(1)
        assert c.status == "warn" and "mirror" in c.detail, c
        doctor._http_code = lambda name, url, timeout: ((403, "", 5) if name == "easyeda" else (200, "", 7))
        c = doctor._probe_easyeda(1)
        assert c.status == "ok" and "via mirror" in c.detail and "403" in c.detail, c
        doctor._http_code = lambda name, url, timeout: (None, "timed out", 4000)
        assert doctor._probe("jlcsearch", "https://x", "search", 1).status == "warn"
    finally:
        doctor._http_code = orig
    urls = dict(doctor.EASYEDA_SOURCES)
    from copper_kicad.parts import easyeda
    assert urls["easyeda"] == easyeda.EE_URL.format(lcsc="C25804")
    assert urls["mirror"] == easyeda.EE_MIRROR.format(lcsc="C25804")


def test_doctor_says_autorouting_is_missing():
    import io
    from copper_kicad import cli
    from copper_kicad.install import doctor, freerouting
    orig = freerouting.find
    try:
        freerouting.find = lambda: {"ok": False, "problem": "Freerouting 2.2.3 is not installed",
                                    "fix": freerouting._fix("/x/tools"), "tools_dir": "/x/tools"}
        c = doctor.check_freerouting()
    finally:
        freerouting.find = orig
    assert c.status == "warn" and c.group == "pcb" and "/x/tools" in c.fix and "COPPER_HOME" in c.fix, c
    buf = io.StringIO()
    cli._print_doctor(cli.UI(buf, color=False), [doctor.Check("python", "Python", "ok"), c])
    out = buf.getvalue()
    assert "KiChow is ready" in out and "kichow freerouting --install" in out.split("KiChow is ready")[1], out
    assert "Optional" not in out, out


def test_freerouting_reuses_shared_tools_dir():
    from copper_kicad.install import freerouting

    class FakeFr:
        FREEROUTING_VERSION, JAVA_MAJOR = "9.9.9", 99

        def __init__(self, d, java=None):
            self.d, self.java = d, java

        def tools_dir(self):
            return self.d

        def shared_tools(self):
            return [sb.dir / "missing", shared]

        def find_java(self):
            return self.java

    with Sandbox() as sb:
        shared, mine, other = sb.dir / "shared", sb.dir / "mine", sb.dir / "other"
        java = shared / "jre-99" / "bin" / "java.exe"
        java.parent.mkdir(parents=True)
        java.write_bytes(b"j")
        (shared / "freerouting-9.9.9.jar").write_bytes(b"x" * 10)
        mine.mkdir()
        other.mkdir()
        got = freerouting.reuse_shared(FakeFr(mine, java))             # find_java() sees the shared folder too
        assert got == {"freerouting-9.9.9.jar": shared, "jre-99": shared}, got
        assert (mine / "jre-99" / "bin" / "java.exe").exists() and (mine / "freerouting-9.9.9.jar").exists()
        assert freerouting.reuse_shared(FakeFr(mine)) == {}            # nothing left to copy
        assert freerouting.reuse_shared(FakeFr(shared)) == {}          # same dir: no-op
        assert set(freerouting.reuse_shared(FakeFr(other, Path("/usr/bin/java")))) == {"freerouting-9.9.9.jar"}
        # another process copies too and is first: its files stay, nothing fails, no half copy is left
        race, copytree = sb.dir / "race", shutil.copytree
        race.mkdir()

        def second(src, dst):
            shutil.copytree = copytree
            copytree(src, dst)
            copytree(src, race / "jre-99")
            (race / "jre-99" / "first").write_text("")
        try:
            shutil.copytree = second
            assert set(freerouting.reuse_shared(FakeFr(race, java))) == {"freerouting-9.9.9.jar"}
        finally:
            shutil.copytree = copytree
        assert (race / "jre-99" / "first").exists() and sorted(os.listdir(race)) == ["freerouting-9.9.9.jar", "jre-99"]
        # a copy that fails (disk full, a virus scanner) is no error: the router also runs from the shared folder
        full = sb.dir / "full"
        full.mkdir()

        def no_space(src, dst):
            Path(dst).mkdir()
            raise OSError(28, "No space left on device")
        try:
            shutil.copytree = no_space
            assert set(freerouting.reuse_shared(FakeFr(full, java))) == {"freerouting-9.9.9.jar"}
        finally:
            shutil.copytree = copytree
        assert os.listdir(full) == ["freerouting-9.9.9.jar"], os.listdir(full)
        # the same when our own folder cannot be written at all
        denied, mkdtemp = sb.dir / "denied", tempfile.mkdtemp
        denied.mkdir()

        def no_right(*a, **k):
            raise PermissionError(13, "Permission denied")
        try:
            tempfile.mkdtemp = no_right
            assert freerouting.reuse_shared(FakeFr(denied, java)) == {}
        finally:
            tempfile.mkdtemp = mkdtemp


def test_two_processes_can_download_the_router_at_the_same_time():
    """Both wrote to <file>.part: the first one moved it away and the second one ended in a crash report."""
    import io
    import threading
    import time
    import urllib.request
    from copper_kicad.mcp.registry import ToolError
    from copper_kicad.pcb import freerouting as fr

    body, both, errors = b"jar" * 1000, threading.Barrier(2, timeout=20), []

    class Answer(io.BytesIO):
        def __init__(self, length=len(body), wait=None):
            super().__init__(body)
            self.headers, self.wait = {"Content-Length": str(length)}, wait

        def read(self, n=-1):
            chunk = super().read(n)
            if not chunk and self.wait:
                self.wait.wait()          # both files are complete before one of them is moved
            return chunk

    def load():
        try:
            fr._download("https://example.invalid/router.jar", dest)
        except Exception as e:  # noqa: BLE001 — the test reports it
            errors.append(e)

    orig = urllib.request.urlopen
    with Sandbox() as sb:
        tools = sb.dir / "tools"
        tools.mkdir()
        dest = tools / "router.jar"
        try:
            urllib.request.urlopen = lambda req, timeout=None: Answer(wait=both)
            threads = [threading.Thread(target=load) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(30)
            assert not errors and dest.read_bytes() == body, errors
            assert os.listdir(tools) == ["router.jar"], os.listdir(tools)
            # what a killed process left goes away; the file of a download that still runs stays
            old, live = tools / "router.jar.part", tools / "router.jar.0123456789ab.part"
            for p in (old, live):
                p.write_bytes(b"x")
            os.utime(old, (time.time() - 7200,) * 2)
            urllib.request.urlopen = lambda req, timeout=None: Answer()
            load()
            assert not errors and not old.exists() and live.exists(), (errors, os.listdir(tools))
            # half a file is not a router
            dest.unlink()
            urllib.request.urlopen = lambda req, timeout=None: Answer(length=len(body) + 1)
            load()
            assert [getattr(e, "code", e) for e in errors] == ["DOWNLOAD_FAILED"] and isinstance(errors[0], ToolError), errors
            assert os.listdir(tools) == [live.name], os.listdir(tools)
        finally:
            urllib.request.urlopen = orig


def test_the_java_runtime_of_another_process_stays():
    """Two first routes at the same time: the slower one deleted the runtime the faster one already ran on."""
    import io
    import tarfile
    import zipfile
    from copper_kicad.pcb import freerouting as fr

    exe = "java.exe" if sys.platform == "win32" else "java"

    def fake_download(url, arc, *a):
        if arc.suffix == ".zip":
            with zipfile.ZipFile(arc, "w") as z:
                z.writestr(f"jdk/bin/{exe}", b"mine")
        else:
            with tarfile.open(arc, "w:gz") as t:
                info = tarfile.TarInfo(f"jdk/bin/{exe}")
                info.size, info.mode = 4, 0o755
                t.addfile(info, io.BytesIO(b"mine"))
        if first:                          # meanwhile the other process finished
            first.parent.mkdir(parents=True)
            first.write_bytes(b"first")

    orig = fr.find_java, fr._download, os.environ.get("COPPER_HOME")
    with Sandbox() as sb:
        jre = sb.dir / "kichow" / "tools" / f"jre-{fr.JAVA_MAJOR}"
        try:
            os.environ["COPPER_HOME"] = str(sb.dir / "kichow")
            fr.find_java = lambda: None
            fr._download = fake_download
            first = jre / "jdk" / "bin" / exe
            assert fr.ensure_java().read_bytes() == b"first"
            shutil.rmtree(jre)
            (jre / "half").mkdir(parents=True)     # a folder without a java is no runtime: replaced
            first = None
            assert fr.ensure_java().read_bytes() == b"mine" and not (jre / "half").exists()
            assert os.listdir(jre.parent) == [jre.name], os.listdir(jre.parent)
        finally:
            fr.find_java, fr._download = orig[:2]
            os.environ.pop("COPPER_HOME") if orig[2] is None else os.environ.update(COPPER_HOME=orig[2])


def test_an_install_goes_to_its_place_in_one_step():
    """A look first and the rename later let a second process delete the runtime that the first one had just installed."""
    import time
    from copper_kicad.pcb import freerouting as fr

    exe = "java.exe" if sys.platform == "win32" else "java"
    real, naps, refuse = (os.replace, time.sleep, shutil.rmtree), [], 0

    def replace(a, b):
        nonlocal refuse
        if refuse:
            refuse -= 1
            raise PermissionError(13, "a virus scanner reads the new files")
        real[0](a, b)

    def rmtree(path, *a, **kw):
        assert not fr._find_java_in(Path(path)), f"deletes a runtime: {path}"
        real[2](path, *a, **kw)

    with Sandbox() as sb:
        dest = sb.dir / "jre"

        def new(text):
            d = sb.dir / "new"
            real[2](d, ignore_errors=True)
            (d / "bin").mkdir(parents=True)
            (d / "bin" / exe).write_text(text)
            return d
        try:
            os.replace, time.sleep, shutil.rmtree = replace, naps.append, rmtree
            assert fr.put_in_place(new("a"), dest, fr._find_java_in) and not naps
            assert not fr.put_in_place(new("b"), dest, fr._find_java_in)              # the first one stays
            assert (dest / "bin" / exe).read_text() == "a" and not naps
            real[2](dest)
            (dest / "half").mkdir(parents=True)                                       # no runtime: replaced
            assert fr.put_in_place(new("c"), dest, fr._find_java_in) and os.listdir(dest) == ["bin"]
            real[2](dest)
            naps.clear()
            refuse = 2
            assert fr.put_in_place(new("d"), dest, fr._find_java_in) and len(naps) == 2, naps
            real[2](dest)
            refuse = 99
            try:
                fr.put_in_place(new("e"), dest, fr._find_java_in)
                raise AssertionError("no error")
            except PermissionError:
                assert not dest.exists() and sum(naps) < 10, naps
        finally:
            os.replace, time.sleep, shutil.rmtree = real


def test_leftovers_of_killed_downloads_go_away():
    import time
    from copper_kicad.pcb import freerouting as fr

    orig = fr.find_java, os.environ.get("COPPER_HOME")
    with Sandbox() as sb:
        tools = sb.dir / "kichow" / "tools"
        try:
            os.environ["COPPER_HOME"] = str(sb.dir / "kichow")
            fr.find_java = lambda: Path("java")
            for n, age in (("copper-jre-old", 2), ("copper-copy-old", 2), ("copper-jre-live", 0), ("jre-25", 9)):
                (tools / n / "x").mkdir(parents=True)
                os.utime(tools / n, (time.time() - age * 86400,) * 2)
            jar = "freerouting-2.2.3.jar"
            for n, age in ((f"{jar}.0123456789ab.part", 2), (f"{jar}.ba9876543210.part", 0), (jar, 9)):
                (tools / n).write_text("x")
                os.utime(tools / n, (time.time() - age * 86400,) * 2)
            fr.ensure_java()
            assert sorted(os.listdir(tools)) == ["copper-jre-live", jar, f"{jar}.ba9876543210.part", "jre-25"], os.listdir(tools)
        finally:
            fr.find_java = orig[0]
            os.environ.pop("COPPER_HOME") if orig[1] is None else os.environ.update(COPPER_HOME=orig[1])


def test_java_and_the_router_are_known_files():
    """December 2026: a break-in at Adoptium. Its API went offline, and nobody without Java 25 could route. The newest file
    with a checksum from the same site would be no better: both can be exchanged."""
    import io
    import platform
    import re
    import urllib.request
    from unittest import mock
    from copper_kicad.mcp.registry import ToolError
    from copper_kicad.pcb import freerouting as fr

    v = fr.JAVA_VERSION.replace("+", "_")
    names = {("windows", "x64"): f"OpenJDK25U-jre_x64_windows_hotspot_{v}.zip",
             ("mac", "aarch64"): f"OpenJDK25U-jre_aarch64_mac_hotspot_{v}.tar.gz",
             ("mac", "x64"): f"OpenJDK25U-jre_x64_mac_hotspot_{v}.tar.gz",
             ("linux", "x64"): f"OpenJDK25U-jre_x64_linux_hotspot_{v}.tar.gz",
             ("linux", "aarch64"): f"OpenJDK25U-jre_aarch64_linux_hotspot_{v}.tar.gz"}
    assert set(names) == set(fr.JAVA_SHA256) and len(set(fr.JAVA_SHA256.values())) == 5
    assert all(re.fullmatch("[0-9a-f]{64}", h) for h in (*fr.JAVA_SHA256.values(), fr.FREEROUTING_SHA256["2.2.3"]))
    asked = []

    class Answer(io.BytesIO):
        headers = {}

    def urlopen(req, timeout=None):
        asked.append(req.full_url)
        return Answer(b"another file")

    def refused(call, code):
        try:
            call()
        except ToolError as e:
            assert e.code == code and "COPPER_JAVA" in e.fix, e
            return True

    orig = fr.find_java, fr._os_arch, urllib.request.urlopen, fr.FREEROUTING_VERSION, fr.shared_tools
    home, jar = os.environ.get("COPPER_HOME"), os.environ.pop("COPPER_FREEROUTING_JAR", None)
    with Sandbox() as sb:
        try:
            os.environ["COPPER_HOME"] = str(sb.dir / "kichow")
            fr.find_java, urllib.request.urlopen, fr.FREEROUTING_VERSION = lambda: None, urlopen, "2.2.3"
            fr.shared_tools = lambda: []
            for system, name in names.items():
                fr._os_arch = lambda: system
                assert refused(fr.ensure_java, "DOWNLOAD_CORRUPT"), system
                assert asked.pop().endswith(f"/adoptium/temurin25-binaries/releases/download/jdk-{fr.JAVA_VERSION}/{name}")
            assert refused(fr.ensure_jar, "DOWNLOAD_CORRUPT") and len(asked) == 1, asked       # and nobody asks an API
            assert os.listdir(sb.dir / "kichow" / "tools") == [], "a file with a wrong checksum stays"
            fr._os_arch = lambda: ("windows", "aarch64")
            assert refused(fr.ensure_java, "JAVA_MISSING") and len(asked) == 1, asked
            fr._os_arch = orig[1]
            for osn, machine, known in (("win32", "AMD64", True), ("darwin", "arm64", True), ("darwin", "x86_64", True),
                                        ("linux", "x86_64", True), ("linux", "aarch64", True), ("linux", "armv7l", False),
                                        ("linux", "i686", False), ("linux", "riscv64", False), ("freebsd15", "amd64", False),
                                        ("win32", "", True)):       # Python 3.11, started by Codex
                with mock.patch.object(sys, "platform", osn), mock.patch.object(platform, "machine", lambda: machine):
                    assert (fr._os_arch() in fr.JAVA_SHA256) is known, (osn, machine)
                    assert known or refused(fr.ensure_java, "JAVA_MISSING"), (osn, machine)
            with mock.patch.object(sys, "platform", "linux"), mock.patch.object(sys, "maxsize", 2**31 - 1):
                for machine in ("aarch64", "x86_64"):       # a 32-bit system on a 64-bit kernel
                    with mock.patch.object(platform, "machine", lambda: machine):
                        assert refused(fr.ensure_java, "JAVA_MISSING"), machine
            assert len(asked) == 1, asked       # nobody gets the Java of another system
        finally:
            fr.find_java, fr._os_arch, urllib.request.urlopen, fr.FREEROUTING_VERSION, fr.shared_tools = orig
            os.environ.pop("COPPER_HOME") if home is None else os.environ.update(COPPER_HOME=home)
            if jar is not None:
                os.environ["COPPER_FREEROUTING_JAR"] = jar


def test_a_download_that_breaks_off_goes_on_from_the_last_byte():
    import hashlib
    import urllib.request
    from copper_kicad.pcb import freerouting as fr
    data, asked = b"0123456789" * 50, []

    class R:
        def __init__(self, body, size, status):
            self.body, self.status, self.headers = body, status, {"Content-Length": str(size)}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n=-1):
            out, self.body = self.body, b""
            return out
    for ranges in (True, False):
        asked.clear()

        def urlopen(req, timeout=None):
            rng = req.get_header("Range")
            asked.append(rng)
            if rng and ranges:
                at = int(rng[6:-1])
                return R(data[at:], len(data) - at, 206)
            return R(data if len(asked) > 1 else data[:170], len(data), 200)
        orig, waits = urllib.request.urlopen, fr.RESUME_WAITS
        with tempfile.TemporaryDirectory() as d:
            try:
                urllib.request.urlopen, fr.RESUME_WAITS = urlopen, (0,)
                fr._download("https://example.invalid/x.jar", Path(d) / "x.jar", hashlib.sha256(data).hexdigest())
            finally:
                urllib.request.urlopen, fr.RESUME_WAITS = orig, waits
            assert (Path(d) / "x.jar").read_bytes() == data and asked == [None, "bytes=170-"], asked


def test_a_network_that_cuts_every_answer_still_gets_the_file():
    import hashlib
    import urllib.error
    import urllib.request
    from copper_kicad.mcp.registry import ToolError
    from copper_kicad.pcb import freerouting as fr
    data, n = bytes(range(256)) * 400, [0]

    class R:
        status = 206

        def __init__(self, at, keep):
            self.body, self.headers = data[at:at + keep], {"Content-Length": str(len(data) - at)}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, size=-1):
            out, self.body = self.body, b""
            return out

    def cut(req, timeout=None):                     # each answer loses a third of its rest
        n[0] += 1
        at = int((req.get_header("Range") or "bytes=0-")[6:-1])
        return R(at, max(1, (len(data) - at) * 2 // 3))

    def dead(req, timeout=None):                    # a first piece, then nothing
        n[0] += 1
        if n[0] > 1:
            raise urllib.error.URLError("refused")
        return R(0, 100)
    orig = urllib.request.urlopen, fr.RESUME_WAITS, fr.time.sleep
    with tempfile.TemporaryDirectory() as d:
        try:
            fr.RESUME_WAITS, fr.time.sleep = (0, 0), lambda s: None
            urllib.request.urlopen = cut
            fr._download("https://example.invalid/x.jar", Path(d) / "x.jar", hashlib.sha256(data).hexdigest())
            assert (Path(d) / "x.jar").read_bytes() == data and n[0] > 6, n
            n[0], urllib.request.urlopen = 0, dead
            try:
                fr._download("https://example.invalid/y.jar", Path(d) / "y.jar")
                raise AssertionError("accepted")
            except ToolError as e:
                assert e.code == "DOWNLOAD_FAILED" and n[0] == 4, n
        finally:
            urllib.request.urlopen, fr.RESUME_WAITS, fr.time.sleep = orig
        assert [x.name for x in Path(d).iterdir()] == ["x.jar"]


def test_linux_python_beside_a_pinned_kicad_cli():
    from copper_kicad.kicad import env
    orig = env._has_pcbnew
    with tempfile.TemporaryDirectory() as d:
        py = Path(d) / "python3"
        py.write_text("", encoding="utf-8")
        try:
            env._has_pcbnew = lambda p: p == py
            assert env._linux_python(Path(d)) == py
        finally:
            env._has_pcbnew = orig


def test_an_argument_with_a_json_mistake_names_the_place():
    from copper_kicad.mcp import registry
    ToolError = registry.ToolError
    sch = {"type": "array", "items": {"type": "object"}}
    assert registry._check('[{"op": "place"}]', sch, "ops") == [{"op": "place"}]
    try:
        registry._check('[{"op":"place", bad json', sch, "ops")
        raise AssertionError("accepted")
    except ToolError as e:
        assert "not valid JSON" in str(e) and "bad json" in e.fix, (str(e), e.fix)


def test_setup_writes_no_empty_library_table():
    from copper_kicad.install import kicad_import as K
    orig = K.env.kicad

    def none():
        raise RuntimeError("no KiCad here")
    with tempfile.TemporaryDirectory() as d:
        try:
            K.env.kicad = none
            r = K._merge_table(None, "sym", None, Path(d), False)
        finally:
            K.env.kicad = orig
        assert "nothing was written" in r["error"] and not list(Path(d).iterdir()), r


def test_a_footprint_filter_with_a_library_part():
    from types import SimpleNamespace
    from copper_kicad.sch import ops
    ctx = SimpleNamespace(warnings=[])
    ops._check_fp_filters(ctx, "J2", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", "Connector*:*_1x??_*", "x:y")
    assert not ctx.warnings, ctx.warnings
    ops._check_fp_filters(ctx, "J2", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "Connector*:*_1x??_*", "x:y")
    assert len(ctx.warnings) == 1, ctx.warnings


def test_a_failed_download_says_what_to_do():
    with Sandbox() as sb:
        home = str(sb.home)
        r = _cli("freerouting", "--install", env_extra={
            "HOME": home, "USERPROFILE": home, "PATH": home, "COPPER_HOME": str(sb.dir / "kichow"), "COPPER_JAVA": "",
            "https_proxy": "http://127.0.0.1:9"})
        assert r.returncode == 1 and "download failed" in r.stdout and "COPPER_JAVA" in r.stdout, r.stdout + r.stderr
        assert "Traceback" not in r.stdout + r.stderr and "ToolError" not in r.stdout, r.stdout + r.stderr


def test_winpath_gives_the_path_back_exactly():
    from copper_kicad import cli
    d = os.path.join(os.sep, "x", "KiChow", "bin")
    for before in ("", "a", "a;b", "a;b;", ";a", "a;;b"):
        with_it = cli._path_value(before, "add", d)
        assert d in with_it.split(";") and cli._path_value(with_it, "add", d) == with_it, (before, with_it)
        assert cli._path_value(with_it, "remove", d) == before, (before, with_it)
        assert cli._path_value(before, "remove", d) == before


def test_takeover_moves_the_apps_and_removes_the_copy_of_uv():
    from copper_kicad.install import takeover
    with tempfile.TemporaryDirectory() as tmp:
        tools, bins = Path(tmp) / "tools", Path(tmp) / "bin"
        old = tools / "kichow"
        old.mkdir(parents=True)
        exe = str(bins / ("kichow.exe" if os.name == "nt" else "kichow"))
        entries = lambda: [{"client": "cursor", "entry": {"command": exe}}, {"client": "zed", "entry": {"command": "/else/kichow"}},  # noqa: E731
                           {"client": "codex", "entry": None}, {"client": "gemini", "entry": {"command": [str(old / "bin" / "python")]}}]
        calls, moved = [], []

        def call(uv, *args):
            if args[:1] == ("environment",):
                return 1, ""                                         # no pipx here
            calls.append(args)
            return 0, {("tool", "dir"): str(tools), ("tool", "dir", "--bin"): str(bins)}.get(args, "")

        def go(action="updated"):
            calls.clear()
            moved.clear()
            return " ".join(takeover.run("uv", lambda names: moved.extend(names) or {"changes": [{"action": action}]}, entries, call, lambda: []))

        gone = ("tool", "uninstall", "kichow")
        assert go() == "" and gone not in calls                      # no receipt: not made by uv
        (old / "uv-receipt.toml").write_text('requirements = [{ name = "kichow", editable = "/src" }]', encoding="utf-8")
        assert go().startswith("kept") and gone not in calls and not moved
        (old / "uv-receipt.toml").write_text('requirements = [{ name = "kichow" }]', encoding="utf-8")
        assert "removed" in go() and gone in calls and moved == ["cursor", "gemini"], (calls, moved)
        assert go("error").startswith("kept") and gone not in calls  # an app still needs the old copy


def test_takeover_removes_a_copy_of_pipx_and_old_downloads():
    from unittest import mock

    from copper_kicad.install import takeover
    with tempfile.TemporaryDirectory() as tmp:
        old = Path(tmp) / "venvs" / "kichow"
        old.mkdir(parents=True)
        calls = []

        def call(tool, *args):
            calls.append((tool, *args))
            return {"PIPX_LOCAL_VENVS": (0, str(old.parent)), "PIPX_BIN_DIR": (0, str(Path(tmp) / "bin"))}.get(args[-1], (1, "") if tool == "uv" else (0, ""))

        with mock.patch.object(takeover.programs, "which", lambda name: "pipx"):
            go = lambda: takeover.run("uv", lambda names: {"changes": []}, lambda: [], call, lambda: [])  # noqa: E731
            (old / "pipx_metadata.json").write_text('{"main_package": {"pip_args": ["--editable"]}}', encoding="utf-8")
            assert go()[0].startswith("kept") and ("pipx", "uninstall", "kichow") not in calls
            (old / "pipx_metadata.json").write_text('{"main_package": {"pip_args": []}}', encoding="utf-8")
            assert go()[0].startswith("removed") and ("pipx", "uninstall", "kichow") in calls
        tools = Path(tmp) / "home" / "tools"
        (tools / "jre-21" / "bin").mkdir(parents=True)
        (tools / "jre-25").mkdir()
        for name in ("freerouting-2.1.0.jar", "freerouting-2.2.3.jar", "mine.jar"):
            (tools / name).write_text("x")
        with mock.patch.dict(os.environ, {"COPPER_HOME": str(tools.parent)}):
            os.environ.pop("COPPER_FREEROUTING_VERSION", None)
            assert len(takeover.clear_downloads()) == 2
        assert sorted(p.name for p in tools.iterdir()) == ["freerouting-2.2.3.jar", "jre-25", "mine.jar"]


def test_update_names_the_step_and_changes_nothing():
    with Sandbox():
        r = _cli("update", "--json", env_extra={"COPPER_NO_UPDATE_CHECK": "1"})
        d = json.loads(r.stdout)
        assert r.returncode == 0 and d["step"] and d["newest"] is None and r.stdout.count(d["installed"]) == 1, r.stdout


def test_help_hides_internal_winpath():
    from copper_kicad import cli
    r = _cli("--help")
    assert r.returncode == 0 and "SUPPRESS" not in r.stdout and "_winpath" not in r.stdout, r.stdout
    a = cli._winpath_parser().parse_args(["add", "C:\\x"])
    assert a.action == "add" and a.dir == "C:\\x"


def test_bare_copper_explains_itself_and_detects_mintty():
    import re as _re
    from copper_kicad import cli
    with Sandbox():
        msg = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n"
        r = _cli(input=msg, timeout=60)
        assert "serving MCP on stdio" in r.stderr and "kichow --help" in r.stderr, r.stderr
        assert all(json.loads(ln) for ln in r.stdout.splitlines() if ln.strip())   # stdout stays pure JSON-RPC
    assert _re.search(cli._PTY_PIPE, r"\msys-1888ae32e00d56aa-pty0-from-master")
    assert _re.search(cli._PTY_PIPE, r"\cygwin-e022582115c10879-pty3-to-master")
    assert not _re.search(cli._PTY_PIPE, r"\Device\NamedPipe\anthropic-claude-mcp-1234")
    assert cli._mintty_pipe(None) is False


def test_config_override_sandboxes_kicad_config_and_copper_home():
    with Sandbox() as sb:
        env = _env_without("KICAD_CONFIG_HOME", "COPPER_HOME")
        r = _cli_env(env, "kicad-api", "status")
        assert r.returncode == 0 and str(sb.home) in r.stdout, r.stdout + r.stderr
        r = _cli_env(env, "freerouting", "--json")
        assert json.loads(r.stdout)["tools_dir"].startswith(str(sb.home)), r.stdout
        # an explicit KICAD_CONFIG_HOME still wins
        r = _cli_env({**env, "KICAD_CONFIG_HOME": str(sb.dir / "kc")}, "kicad-api", "status")
        assert str(sb.dir / "kc") in r.stdout, r.stdout


def test_setup_yes_banner_is_honest():
    with Sandbox() as sb:
        r = _cli_env(dict(os.environ, KICAD_CONFIG_HOME=str(sb.dir / "kc")), "setup", "--yes", "--clients", "none",
                     "--api", "skip", "--no-libs", "--no-doctor")
        assert r.returncode == 0, r.stdout + r.stderr
        assert "Nothing is changed without asking" not in r.stdout and "--yes" in r.stdout, r.stdout


def test_config_claude_code_works_in_both_powershells():
    r = _cli("config", "--client", "claude-code")
    lines = r.stdout.splitlines()
    i7 = next(i for i, ln in enumerate(lines) if "PowerShell 7.3+" in ln)
    i5 = next(i for i, ln in enumerate(lines) if "PowerShell 5.1" in ln)
    ps7, ps5 = lines[i7 + 1], lines[i5 + 1]
    j7 = ps7[ps7.index("'") + 1:ps7.rindex("'")].replace("''", "'")
    assert json.loads(j7)["args"][-1] in ("serve",) or json.loads(j7)["command"], ps7    # verbatim, valid JSON
    assert '\\"' in ps5 and '\\"' not in ps7, (ps5, ps7)
    assert "kichow install --client claude-code" in r.stdout


def test_install_with_nothing_detected_prints_exact_commands():
    with Sandbox():
        r = _cli("install", "--client", "all")
        assert r.returncode == 0 and "kichow install --client claude-desktop" in r.stdout, r.stdout


def test_uninstall_removes_files_copper_created_and_lists_backups():
    with Sandbox() as sb:
        sb.write(".gemini/settings.json", '{"theme": "x"}\n')
        assert _cli("install", "--client", "cursor,gemini,codex").returncode == 0
        assert _cli("install", "--client", "cursor").returncode == 0           # repeat keeps "created"
        man = json.loads((sb.home / ".kichow" / "clients.json").read_text(encoding="utf-8"))
        assert man["cursor"][str(sb.home / ".cursor" / "mcp.json")]["created"] == "dir", man
        assert "created" not in man["gemini"][str(sb.home / ".gemini" / "settings.json")]
        r = _cli("uninstall", "--json")
        d = json.loads(r.stdout)
        assert not (sb.home / ".cursor" / "mcp.json").exists() and not (sb.home / ".cursor").exists()
        assert not (sb.home / ".codex" / "config.toml").exists()
        g = sb.home / ".gemini" / "settings.json"
        assert g.read_text(encoding="utf-8") == '{"theme": "x"}\n'                    # the user's own file, as it was
        assert d["backups"] == [] and not Path(str(g) + clients.BACKUP_SUFFIX).exists(), d
        r = _cli("uninstall")
        assert "nothing" in r.stdout.lower() or "not registered" in r.stdout


def test_uninstall_keeps_created_file_the_user_added_to():
    with Sandbox() as sb:
        _cli("install", "--client", "cursor")
        p = sb.home / ".cursor" / "mcp.json"
        p.write_text(jsonc.set_value(p.read_text(encoding="utf-8"), ["mcpServers", "mine"], {"command": "x"}),
                     encoding="utf-8")
        _cli("uninstall", "--client", "cursor")
        assert p.exists() and '"mine"' in p.read_text(encoding="utf-8") and "kichow" not in p.read_text(encoding="utf-8")


def test_doctor_warns_about_plugin_plus_user_server():
    from copper_kicad.install import doctor
    with Sandbox() as sb:
        clients.install(["claude-code"])
        assert not any(c.id == "client_claude-code_dup" for c in doctor.check_clients())
        sb.write(".claude/plugins/installed_plugins.json", json.dumps({"version": 2, "plugins": {"kichow@kichow": [{}]}}))
        dup = [c for c in doctor.check_clients() if c.id == "client_claude-code_dup"]
        assert dup and dup[0].status == "warn" and "claude plugin uninstall kichow@kichow" in dup[0].fix, dup


def test_mcpb_entry_point_runs_as_plain_script():
    man = json.loads((ROOT / "mcpb" / "manifest.json").read_text(encoding="utf-8"))
    ep = ROOT / man["server"]["entry_point"]
    env = _env_without("PYTHONPATH", NO_COLOR="1", PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, str(ep), "version"], capture_output=True, text=True, env=env,
                       cwd=tempfile.gettempdir(), timeout=60)
    assert r.returncode == 0 and r.stdout.startswith("kichow "), r.stdout + r.stderr
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_release
    src = Path(build_release.__file__).read_text(encoding="utf-8")
    assert '".mcpbignore")' not in src, "the bundle must not ship .mcpbignore"


def test_build_release_detects_stale_dist():
    import zipfile
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_release as br
    with Sandbox() as sb:
        dist = sb.dir / "dist"
        dist.mkdir()
        assert br.check(dist) and "BUILD-INFO" in br.check(dist)[0]
        # a wheel built from exactly src/ passes, one stale file fails
        whl = dist / "kichow-0-py3-none-any.whl"
        pkg = SRC / "copper_kicad"
        files = [p for p in br._source_files() if pkg in p.parents]
        with zipfile.ZipFile(whl, "w") as z:
            for p in files:
                z.write(p, p.relative_to(SRC).as_posix())
        br.check_wheel_matches_src(whl)
        stale = dist / "stale.whl"
        with zipfile.ZipFile(stale, "w") as z:
            for p in files:
                data = p.read_bytes() + (b"\n# old" if p.name == "cli.py" else b"")
                z.writestr(p.relative_to(SRC).as_posix(), data)
        try:
            br.check_wheel_matches_src(stale)
            raise AssertionError("stale wheel accepted")
        except SystemExit as e:
            assert "cli.py" in str(e), e
        stale.unlink()
        info = {"version": br.version(), "source_sha256": br.source_digest(), "artifacts": {whl.name: br.sha256(whl)}}
        (dist / "BUILD-INFO.json").write_text(json.dumps(info), encoding="utf-8")
        assert br.check(dist) == [], br.check(dist)
        info["source_sha256"] = "0" * 64
        (dist / "BUILD-INFO.json").write_text(json.dumps(info), encoding="utf-8")
        (dist / "KiChow-0.9-Setup.exe").write_bytes(b"old")
        probs = " | ".join(br.check(dist))
        assert "src/ changed" in probs and "Setup.exe was not produced" in probs, probs


def test_installer_offers_every_client_and_autorouting():
    nsi = (ROOT / "installer" / "windows" / "kichow.nsi").read_text(encoding="utf-8")
    added = set(re.findall(r'AddClient "([\w-]+)"', nsi))
    assert added == set(clients.BY_ID), set(clients.BY_ID) ^ added          # incl. copilot-cli
    assert 'SectionSetText ${SEC} ""' not in nsi, "undetected apps must stay visible (unticked)"
    for sec in re.findall(r"Section \"[^\"]+\" (Sec\w+)\n\s+!insertmacro AddClient", nsi):
        assert re.search(r"!insertmacro ShowIf \$\{" + sec + r"\} \$R4 \"[^\"]+\"", nsi), sec
    fr = re.search(r'Section (/o )?"[^"]*Freerouting[^"]*" SecFreerouting', nsi)
    assert fr and not fr.group(1), "Freerouting must be ticked by default"
    init = nsi[nsi.index("Function .onInit"):]
    assert 'ReadEnvStr $R3 "COPPER_HOME"' in init and "UnselectSection ${SecFreerouting}" in init
    texts = nsi[nsi.index("Function DetectInstalled"):nsi.index("FunctionEnd", nsi.index("Function DetectInstalled"))]
    assert "KiChow setup opens" in texts and "open it again" in texts and "MUI_FINISHPAGE_TEXT_LARGE" in nsi, texts
    # an update must connect no app that the user disconnected: each app is unticked
    update = init[init.index("an update connects no app"):]
    for sec in re.findall(r"Section \"[^\"]+\" (Sec\w+)\n\s+!insertmacro AddClient", nsi) + ["SecApi", "SecFreerouting"]:
        assert "UnselectSection ${" + sec + "}" in update, sec


def test_one_liners_ask_before_changing_things():
    ps = (ROOT / "installer" / "install.ps1").read_text(encoding="ascii")
    assert "[Console]::IsInputRedirected" in ps and "else { @('--yes') }" not in ps
    sh = (ROOT / "installer" / "install.sh").read_text(encoding="utf-8")
    assert '"$KICHOW" setup ${COPPER_SETUP_ARGS:-} </dev/tty' in sh
    assert '"$KICHOW" setup ${COPPER_SETUP_ARGS:---yes} </dev/null' in sh


def test_codex_plugin_metadata_follows_docs():
    cx = json.loads((ROOT / "plugin" / ".codex-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert "defaultPrompts" not in cx["interface"] and isinstance(cx["interface"]["defaultPrompt"], list)
    for f in ("README.md", "plugin/README.md"):
        assert "codex plugin add" not in (ROOT / f).read_text(encoding="utf-8"), f


def test_readme_commands_match_cli():
    """Every `kichow …` command shown in the README and docs/INSTALL.md parses with the real CLI."""
    import shlex
    from copper_kicad import cli
    text = "\n".join((ROOT / f).read_text(encoding="utf-8") for f in ("README.md", "docs/INSTALL.md"))
    # `npx -y kichow <args>` passes <args> to the same CLI
    text += "\n".join("`kichow " + a + "`" for a in re.findall(r"npx -y kichow ([a-z][^`|\n]*)", text))
    cmds = set(re.findall(r"`(kichow [^`<]+)`", text))
    cmds |= {ln.split("#")[0].strip() for ln in re.findall(r"(?m)^(kichow .+)$", text)}
    assert len(cmds) >= 8, cmds
    p = cli.build_parser()
    for c in sorted(cmds):
        argv = shlex.split(c.replace("\\|", "|"))[1:]
        try:
            a = p.parse_args(argv)
        except SystemExit as e:
            if e.code == 0:          # --help
                continue
            raise AssertionError(f"README shows a command the CLI rejects: {c}")
        assert getattr(a, "fn", None) or a.version, c
    for cid in re.findall(r"--client ([\w,-]+)", text):
        for n in cid.split(","):
            if n not in ("all", "json", "generic"):
                assert clients.ALIASES.get(n, n) in clients.BY_ID, n


def test_config_prints_a_plain_stdio_entry_for_any_client_and_rejects_unknown_names_cleanly():
    """`kichow config --client generic` used to die with a ValueError traceback: a client KiChow has no installer
    for must still get the plain stdio JSON, and a typo must be one line on stderr with exit code 2."""
    plain = _cli("config")
    assert plain.returncode == 0 and "mcpServers" in json.loads(plain.stdout), plain.stderr
    for name in ("generic", "json", "mcp", "stdio"):
        r = _cli("config", "--client", name)
        assert r.returncode == 0 and json.loads(r.stdout) == json.loads(plain.stdout), (name, r.stderr)
    bad = _cli("config", "--client", "no-such-client")
    assert bad.returncode == 2 and "Traceback" not in bad.stderr and "--client generic" in bad.stderr, bad.stderr


def test_canvas_command_parses_as_documented_and_calls_serve():
    """`kichow canvas [project] [--port N] [--no-open]` (README / docs/FOCUS.md) → focus.canvas.serve(project, port, launch)."""
    import shlex
    import types
    from copper_kicad import cli
    p = cli.build_parser()
    docs = "".join((ROOT / f).read_text(encoding="utf-8") for f in ("README.md", "docs/FOCUS.md") if (ROOT / f).exists())
    shown = {c.strip() for c in re.findall(r"`(kichow canvas[^`\[<]*)`", docs)}
    assert "kichow canvas" in shown, shown                       # the docs do tell people to run it
    for c in sorted(shown | {"kichow canvas", "kichow canvas --no-open", "kichow canvas C:/boards/amp --port 8765 --no-open",
                             "kichow canvas ./amp/amp.kicad_pro"}):
        a = p.parse_args(shlex.split(c)[1:])
        assert a.fn is cli.cmd_canvas, c
    a = p.parse_args(["canvas"])
    assert (a.project, a.port, a.no_open) == (None, 0, False), a
    for bad in (["canvas", "--port", "abc"], ["canvas", "a", "b"]):
        import contextlib
        import io
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                p.parse_args(bad)
            raise AssertionError(f"accepted {bad}")
        except SystemExit as e:
            assert e.code == 2
    assert "kichow canvas [project] [--port N] [--no-open]" in cli.__doc__
    assert "canvas" in _cli("--help").stdout
    # the command hands exactly (project, port, launch) to the canvas; the focus package is imported only then
    calls = []
    fake = types.ModuleType("copper_kicad.focus.canvas")
    fake.serve = lambda project=None, port=0, launch=True: calls.append((project, port, launch)) or 0
    import copper_kicad.focus as focus_pkg
    saved_mod, saved_attr = sys.modules.get("copper_kicad.focus.canvas"), getattr(focus_pkg, "canvas", None)
    sys.modules["copper_kicad.focus.canvas"] = fake
    focus_pkg.canvas = fake
    try:
        assert cli.main(["canvas", "C:/boards/amp", "--port", "8765", "--no-open"]) == 0
        assert cli.main(["canvas"]) == 0
    finally:
        if saved_mod is not None:
            sys.modules["copper_kicad.focus.canvas"] = saved_mod
        else:
            sys.modules.pop("copper_kicad.focus.canvas", None)
        if saved_attr is not None:
            focus_pkg.canvas = saved_attr
        else:
            delattr(focus_pkg, "canvas")
    assert calls == [("C:/boards/amp", 8765, False), (None, 0, True)], calls
    from copper_kicad.focus import canvas as real          # the real entry point has the signature the CLI relies on
    import inspect
    assert list(inspect.signature(real.serve).parameters)[:3] == ["project", "port", "launch"]
    r = _cli("canvas", str(ROOT / "no-such-project-dir-xyz"), "--no-open")
    assert r.returncode == 1 and "Traceback" not in (r.stdout + r.stderr), (r.returncode, r.stderr[-400:])


def test_first_use_download_counts_as_autorouting_available():
    import io
    from copper_kicad import cli
    from copper_kicad.install import doctor, freerouting

    class FakeFr:
        JAVA_MAJOR = 25

        def __init__(self, st):
            self.st = st

        def status(self):
            return self.st

        def tools_dir(self):
            return "/x/tools"
    first = ["Java 25 runtime (~60 MB)", "Freerouting 2.2.3 (~60 MB)"]
    orig = freerouting._backend
    try:
        freerouting._backend = lambda: FakeFr({"java": None, "java_version": None, "freerouting_jar": None,
                                               "freerouting_version": "2.2.3", "ready": False, "first_route_downloads": first})
        f = freerouting.find()
        assert f["ok"] is False and f["available"] is True and f["first_use_downloads"] == first, f
        assert "downloads on first use" in freerouting.describe(f) and "Freerouting 2.2.3" in freerouting.describe(f)
        c = doctor.check_freerouting()
        assert c.status == "ok" and c.group == "pcb" and "downloads on first use" in c.detail, c
        assert "kichow freerouting --install" in c.detail, c.detail          # still says how to pre-download
        buf = io.StringIO()
        cli._print_doctor(cli.UI(buf, color=False), [doctor.Check("python", "Python", "ok"), c])
        out = buf.getvalue()
        assert "KiChow is ready" in out and "not installed yet" not in out and "downloads on first use" in out, out
        freerouting._backend = lambda: FakeFr({"java": "/j", "java_version": "25", "freerouting_jar": "/x/fr.jar",
                                               "freerouting_version": "2.2.3", "ready": True})
        f = freerouting.find()
        assert f["ok"] and f["available"] and f["first_use_downloads"] == [] and f["fix"] is None, f
        # a backend that reports neither ready nor a first-use download is still a warning
        freerouting._backend = lambda: FakeFr({"java": None, "java_version": None, "freerouting_jar": "/x/fr.jar",
                                               "freerouting_version": "2.2.3", "ready": False})
        f = freerouting.find()
        assert not f["ok"] and not f["available"] and "Java" in f["problem"], f
        assert doctor.check_freerouting().status == "warn"
    finally:
        freerouting._backend = orig
    r = _cli("freerouting", "--json")
    live = json.loads(r.stdout)
    assert live["available"] is True and r.returncode == 0, (r.returncode, live)


def test_marketplaces_carry_codex_policy():
    from copper_kicad import __version__
    cl = json.loads((ROOT / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    ag = json.loads((ROOT / ".agents" / "plugins" / "marketplace.json").read_text(encoding="utf-8"))
    assert ag["interface"] == {"displayName": "KiChow"} and ag["name"] == cl["name"] == "kichow"
    for mk in (cl, ag):
        pl = mk["plugins"][0]
        assert pl["policy"] == {"installation": "AVAILABLE", "authentication": "ON_INSTALL"}, pl
        assert pl["category"] == "Development" and pl["version"] == __version__ and pl["source"] == "./plugin", pl
        assert (ROOT / pl["source"] / ".codex-plugin" / "plugin.json").exists()
    assert {k: v for k, v in ag.items() if k != "interface"} == cl          # one source of truth, two locations


def test_an_entry_copper_is_never_touched():
    """The original program, and KiChow before 1.2.0, register a server `copper`. KiChow adds and removes only its
    own entry next to it, and says that the AI now sees each tool twice."""
    from copper_kicad.install import doctor
    theirs = '"copper": {"command": "/opt/bin/copper", "args": ["serve"]}'                                 # old name
    for json_old in ('{\n  "mcpServers": {\n    THEIRS\n  }\n}\n',
                     '{\n  "mcpServers": {\n    THEIRS,\n    "x": {"command": "x"}\n  }\n}\n',
                     '{\n  "mcpServers": {\n    // the original\n    THEIRS // keep\n  }\n}\n'):
        json_old = json_old.replace("THEIRS", theirs)
        toml_old = '# mine\n[mcp_servers.copper]\ncommand = "/opt/bin/copper"\nargs = ["serve"]\n'         # old name
        with Sandbox() as sb:
            cur, codex = sb.write(".cursor/mcp.json", json_old), sb.write(".codex/config.toml", toml_old)
            res = clients.install(["cursor", "codex"], launcher=sys.executable)
            assert [c["action"] for c in res["changes"]] == ["added", "added"], res["changes"]
            assert jsonc.get(cur.read_text(encoding="utf-8"), ["mcpServers", "copper"])["command"] == "/opt/bin/copper"  # old name
            assert codex.read_text(encoding="utf-8").startswith(toml_old)
            assert {b["client"] for b in res["beside_copper"]} == {"cursor", "codex"}
            hints = {c.id: c for c in doctor.check_clients() if c.id.endswith("_copper")}
            assert set(hints) == {"client_cursor_copper", "client_codex_copper"}, hints
            assert all(h.status == "warn" and "twice" in h.detail and "remove 'copper'" in h.fix for h in hints.values())
            r = _cli("install", "--client", "cursor")
            assert r.returncode == 0 and "it also has a server 'copper'" in r.stdout, r.stdout + r.stderr   # old name
            clients.uninstall(["cursor", "codex"])
            assert cur.read_text(encoding="utf-8") == json_old
            assert codex.read_text(encoding="utf-8").rstrip("\n") == toml_old.rstrip("\n")
            assert not clients.beside_copper()
            assert clients.uninstall("all")["changes"] == []


def test_purge_leaves_the_data_of_the_original_program_alone():
    """Both used ~/.kichow: `kichow uninstall --purge` deleted the settings, links and router of the other program."""
    with Sandbox() as sb:
        theirs = [sb.write(f".copper/{n}", "theirs") for n in ("state.json", "clients.json", "credentials.bin", "tools/x.jar")]
        ours = sb.write(".kichow/state.json", "{}")
        r = _cli("uninstall", "--purge", "--json")
        assert r.returncode == 0 and not ours.exists(), r.stdout + r.stderr
        assert [p.read_text(encoding="utf-8") for p in theirs] == ["theirs"] * 4


def test_only_a_line_that_kichow_wrote_is_its_own():
    from copper_kicad.link.apps import is_copper_entry
    good = [
        {"command": "/opt/bin/kichow", "args": ["serve"]},
        {"command": "C:\\Tools\\kichow.exe", "args": ["serve"]},
        {"command": "uvx", "args": ["--from", "kichow", "kichow", "serve"]},
        {"command": "uvx", "args": ["--from", "git+https://github.com/Hydr0neFN/KiChow", "kichow", "serve"]},          # before 1.2.2
        {"command": "uvx", "args": ["--from", "https://github.com/Hydr0neFN/KiChow/releases/download/v1.2.0/kichow-1.2.0-py3-none-any.whl", "kichow", "serve"]},
        {"command": "uv", "args": ["tool", "run", "--from", "git+https://github.com/Hydr0neFN/KiChow", "kichow", "serve"]},
        {"command": "npx", "args": ["-y", "kichow", "serve"]},
        {"command": "npx", "args": ["-y", "kichow"]},
        {"command": "npx", "args": ["-y", "kichow@1.2.0", "serve"]},
        {"command": sys.executable, "args": ["-m", "copper_kicad", "serve"]},
    ]
    for e in good:
        ok, why = is_copper_entry(e)
        assert ok, (e, why)
    bad = [
        {"command": "/opt/bin/copper", "args": ["serve"]},                                  # old name
        {"command": "uvx", "args": ["--from", "copper-kicad", "copper", "serve"]},          # old name
        {"command": "npx", "args": ["-y", "copper-kicad", "serve"]},                        # old name
        {"command": "uvx", "args": ["--from", "evil.example/pkg", "kichow", "serve"]},
        {"command": "python", "args": ["-c", "print(1)"]},
        {"command": "other", "args": ["serve"]},
        {"command": "npx", "args": ["-y", "other-pkg", "serve"]},
    ]
    for e in bad:
        ok, _ = is_copper_entry(e)
        assert not ok, e


def test_dru_replaces_old_markers_without_duplicating():
    import types
    from copper_kicad.pcb import rules
    with Sandbox() as sb:
        dru = sb.dir / "board.kicad_dru"
        old_block = (
            '(version 1)\n\n'
            '(rule "user rule"\n\t(constraint clearance (min 0.2mm)))\n\n'
            '# --- copper:begin (managed by Copper; edits inside are overwritten) ---\n'  # old name
            '(rule "Copper jlcpcb: old"\n\t(constraint clearance (min 0.5mm)))\n'  # old name
            '# --- copper:end ---\n'  # old name
        )
        dru.write_text(old_block, encoding="utf-8")
        pr = types.SimpleNamespace(dir=sb.dir, name="board", pro=sb.dir / "board.kicad_pro", pcb=sb.dir / "board.kicad_pcb")
        rules.write_dru(pr, "jlcpcb")
        txt = dru.read_text(encoding="utf-8")
        assert txt.count(":begin") == 1 and txt.count(":end") == 1, txt
        assert rules.BEGIN in txt and rules.END in txt, txt
        assert "copper:begin" not in txt and "copper:end" not in txt, txt  # old name
        assert '"user rule"' in txt and '"KiChow jlcpcb:' in txt, txt
        # the original program worked on the project again and added its own block: one block is left
        dru.write_text(txt + old_block.split("\n\n", 2)[2], encoding="utf-8")
        rules.write_dru(pr, "jlcpcb")
        txt = dru.read_text(encoding="utf-8")
        assert txt.count(":begin") == 1 and "copper:begin" not in txt and '"user rule"' in txt, txt  # old name


def test_machine_line_accepts_old_comment():
    from copper_kicad.sch.pro import emit
    from copper_kicad import sexpr
    old_line = "Layout: Copper sch_tidy - comments 1-2 and the frame notes are generated"  # old name
    tree = sexpr.loads(
        '(kicad_sch (version 20250114) (generator "eeschema") '
        f'(title_block (title "T") (comment 1 "old fn") (comment 2 "old rails") (comment 4 "{old_line}")))'
    )
    sch = type("Sch", (), {"tree": tree})()
    emit.fill_title_block_v2(sch, "proj", None, "New fn", "Rails: +5V")
    tb = sexpr.find(tree, "title_block")
    cm = {int(e[1]): str(e[2]) for e in sexpr.find_all(tb, "comment")}
    assert 4 not in cm, cm
    assert cm[emit.MACHINE_SLOT] == emit.MACHINE_LINE, cm
    assert cm[1] == "New fn" and cm[2] == "Rails: +5V", cm


# ── runner ────────────────────────────────────────────────────────────────
def _main() -> int:
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = 0
    for n, f in tests:
        try:
            f()
            print(f"PASS {n}")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL {n}\n{traceback.format_exc()}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(_main())
