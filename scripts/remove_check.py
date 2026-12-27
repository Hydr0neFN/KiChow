"""install -> use -> `kichow uninstall --all --yes` -> compare. What is not as before is printed, exit code 1.

    KICHOW_REMOVE_CHECK=1 python3 scripts/remove_check.py [--router]

For a throwaway Linux machine with KiCad 10 and `uv` on PATH (CI: the container kicad/kicad:10.0, user kicad). It
writes settings of KiCad and of AI apps into HOME, so it refuses to run without the variable or where ~/.kichow
exists. --router also downloads Freerouting and Java.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
H = Path(os.environ.get("HOME") or Path.home())
ROOTS = [str(H), "/tmp", "/usr/local", "/opt"]
ENV = dict(HOME=str(H), USER=os.environ.get("USER", "kicad"), LANG="C.UTF-8", PYTHONUTF8="1", UV_NO_PROGRESS="1",
           UV_PYTHON_DOWNLOADS="never", PATH=f"{H}/.local/bin:{os.environ.get('PATH', '')}")
CFG = H / ".config/kicad"
PRJ = H / "projects/pic_programmer"
FAILED: list[str] = []          # steps of the use that did not work: the check would prove nothing without them


def snap(skip: str) -> dict:
    out = {}
    for root in ROOTS:
        for d, dirs, files in os.walk(root):
            dirs[:] = [n for n in dirs if os.path.join(d, n) != skip]
            for n in dirs + files:
                p = os.path.join(d, n)
                try:
                    st = os.lstat(p)
                    if stat.S_ISLNK(st.st_mode):
                        what = "link " + os.readlink(p)
                    elif stat.S_ISREG(st.st_mode):
                        data = Path(p).read_bytes()
                        if n == "kicad_common.json":        # KiCad notes the folder it ran in last
                            data = re.sub(rb'"working_dir": "[^"]*"', b'"working_dir": ""', data)
                        what = hashlib.sha256(data).hexdigest()
                    else:
                        what = "dir" if stat.S_ISDIR(st.st_mode) else "other"
                    out[p] = (what, stat.S_IMODE(st.st_mode))
                except OSError as e:
                    out[p] = ("unreadable " + type(e).__name__, 0)
    return out


def allowed(p: str, added_dir: bool) -> bool:
    """KiCad's and uv's own files, and the project folders."""
    if p.endswith(".kicad_prl"):
        return True
    if not p.startswith(str(H) + "/"):
        return False
    rel = p[len(str(H)) + 1:]
    if rel == ".cache/uv" or rel.startswith(".cache/uv/"):
        return "kichow" not in rel.lower()
    if rel == ".cache/kicad" or rel.startswith((".cache/kicad/", "projects/")):
        return True
    if rel in (".local/share/uv/tools/.gitignore", ".local/share/uv/tools/.lock"):
        return True
    # the folders uv makes for its files and for the command
    return added_dir and rel in (".cache", ".local", ".local/bin", ".local/share", ".local/share/uv",
                                 ".local/share/uv/tools")


def differences(before: dict, after: dict) -> list[str]:
    out = []
    for p in sorted(before.keys() | after.keys()):
        a, b = before.get(p), after.get(p)
        if a != b and not allowed(p, a is None and b[0] == "dir"):
            out.append(f"{'+' if a is None else '-' if b is None else '~'} {p}")
    return out


def run(*cmd, env: dict | None = None, timeout: int = 600, check: bool = True) -> str:
    r = subprocess.run([str(c) for c in cmd], env=env or ENV, cwd=str(H), capture_output=True, text=True,
                       timeout=timeout, stdin=subprocess.DEVNULL)
    out = r.stdout + r.stderr
    print(f"\n$ {' '.join(str(c) for c in cmd)[:200]}\n[exit {r.returncode}]\n{out[-1500:]}", flush=True)
    if check and r.returncode:
        FAILED.append(f"exit {r.returncode}: {' '.join(str(c) for c in cmd)[:200]}")
    return out


def write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def prepare() -> None:
    """A HOME like a real user's: KiCad 9 and 10 settings with own entries, a project, AI apps with other servers."""
    shutil.copytree("/usr/share/kicad/demos/pic_programmer", PRJ)
    mylib = H / "eda/mylib.kicad_sym"
    write(mylib, '(kicad_symbol_lib (version 20241209) (generator "user"))\n')
    write(H / "eda/My.pretty/keep.txt", "own footprint folder\n")
    for ver in ("9.0", "10.0"):
        c = CFG / ver
        write(c / "kicad_common.json", json.dumps({"environment": {"vars": {"MYLIBS": str(H / "eda")}},
                                                   "api": {"enable_server": False, "interpreter_path": ""}},
                                                  indent=2) + "\n")
        write(c / "user.hotkeys", f"common.Control.save\tCtrl+S\t\n# mine {ver}\n")
        write(c / "colors/mine.json", '{"meta":{"name":"mine","version":5}}\n')
    write(CFG / "9.0/colors/solar.json", '{"meta":{"name":"solar","version":5}}\n')
    write(CFG / "9.0/eeschema.json", '{"meta":{"version":3},"mine":true}\n')
    write(CFG / "9.0/sym-lib-table", '(sym_lib_table\n\t(version 7)\n\t(lib (name "Own9")(type "KiCad")'
          '(uri "${MYLIBS}/mylib.kicad_sym")(options "")(descr "my old lib"))\n)\n')
    write(CFG / "9.0/fp-lib-table", '(fp_lib_table\n\t(version 7)\n\t(lib (name "OwnFp9")(type "KiCad")'
          '(uri "${MYLIBS}/My.pretty")(options "")(descr "my fps"))\n)\n')
    # KiCad 10: an own library and stale rows of an upgraded computer, so that the library repair has work
    rows = "".join(f'\t(lib (name "Old{i}")(type "KiCad")(uri "/nonexistent/Old{i}.kicad_sym")(options "")(descr ""))\n'
                   for i in range(8))
    write(CFG / "10.0/sym-lib-table", '(sym_lib_table\n\t(version 7)\n\t(lib (name "Own10")(type "KiCad")(uri "'
          f'{mylib}")(options "")(descr "mine"))\n{rows})\n')
    # a settings file that is a link into a folder of dotfiles: the link and its target must both be as before
    (H / "dotfiles").mkdir()
    shutil.copy("/usr/share/kicad/template/fp-lib-table", H / "dotfiles/fp-lib-table")
    (CFG / "10.0/fp-lib-table").symlink_to(H / "dotfiles/fp-lib-table")
    # old name: the folder of the program Copper by another author, with files of the same form as KiChow's
    for rel, text in {"state.json": '{"theme": "dark"}', "agent/usage.jsonl": "{}\n",
                      "agent/accounts.json": '[{"id": "cli-abc123", "kind": "cli", "label": "Mine", "created": 1}]',
                      "conversations/20260101-000000-abcdef.jsonl":
                          '{"kind": "meta", "v": 1, "conversation": "20260101-000000-abcdef"}\n',
                      "hosts/0123456789abcdef.json": '{"port": 1, "token": "t", "pid": 999999, "protocol": 1}'}.items():
        write(H / ".copper" / rel, text)                                                    # old name
    write(H / "Documents/KiCad/9.0/scripting/plugins/myplug/__init__.py", "# my plugin\n")
    other = '"other": {"command": "other-server", "args": ["x"]}'
    write(H / ".cursor/mcp.json", '{\n  // my own comment\n  "mcpServers": {\n    ' + other + '\n  }\n}\n')
    write(H / ".config/Claude/claude_desktop_config.json",
          '{\n  "mcpServers": {\n    ' + other + '\n  },\n  "theme": "dark"\n}\n')
    write(H / ".config/Code/User/mcp.json",
          '{\n  // my own comment\n  "servers": {\n    "other": {"type": "stdio", "command": "other-server"}\n  }\n}\n')
    write(H / ".codex/config.toml",
          '# my own comment\nmodel = "x"\n\n[mcp_servers.other]\ncommand = "other-server"  # keep\n\n')
    write(H / ".claude.json", '{\n  "numStartups": 3,\n  "mcpServers": {\n    ' + other + '\n  }\n}\n')
    write(H / ".claude/settings.json", '{"mine": true}\n')
    (H / ".codeium/windsurf").mkdir(parents=True)
    write(H / ".config/zed/settings.json", '// my own comment\n{\n  "vim_mode": true,\n  "context_servers": {\n'
          '    "other": {"command": "other-server", "args": []},\n  },\n}\n')
    write(H / ".gemini/settings.json", '{"mcpServers": {' + other + '}, "theme": "x"}')
    (H / ".copilot").mkdir()


def kicad_control(work: Path) -> None:
    """Let KiCad write its own cache and settings files before the snapshot."""
    c = work / "control"
    shutil.copytree(PRJ, c)
    sch, pcb = c / "pic_programmer.kicad_sch", c / "pic_programmer.kicad_pcb"
    for args in (("sch", "erc", "-o", c / "erc.rpt", sch), ("pcb", "drc", "-o", c / "drc.rpt", pcb),
                 ("sch", "export", "svg", "-o", c / "svg", sch), ("pcb", "render", "-o", c / "r.png", pcb)):
        run("kicad-cli", *args, check=False)


def mcp_session() -> None:
    p = subprocess.Popen(["kichow", "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=ENV, cwd=str(PRJ),
                         text=True)

    def send(msg: dict) -> dict:
        p.stdin.write(json.dumps({"jsonrpc": "2.0", **msg}) + "\n")
        p.stdin.flush()
        while "id" in msg:
            line = p.stdout.readline()
            if not line:
                return {"error": "the server ended"}
            answer = json.loads(line)
            if answer.get("id") == msg["id"] and "method" not in answer:
                return answer
        return {}

    send({"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                                      "clientInfo": {"name": "remove-check", "version": "1"}}})
    send({"method": "notifications/initialized"})
    calls = [("copper_status", {}), ("project_open", {"path": str(PRJ)}),
             ("pcb_read", {"project": str(PRJ), "what": ["summary"]}),
             ("render", {"project": str(PRJ), "target": "pcb"}),
             ("verify", {"project": str(PRJ), "what": ["erc", "drc"]}),
             ("library", {"project": str(PRJ), "action": "repair", "dry_run": False}),
             ("checkpoint", {"project": str(PRJ), "action": "create", "label": "remove-check"})]
    for i, (name, arguments) in enumerate(calls, 2):
        a = send({"id": i, "method": "tools/call", "params": {"name": name, "arguments": arguments}})
        print(f"\nMCP {name}: {json.dumps(a)[:600]}", flush=True)
        if "error" in a or a.get("result", {}).get("isError"):
            FAILED.append(f"MCP call {name}")
    p.stdin.close()
    try:
        p.wait(60)
    except subprocess.TimeoutExpired:
        p.kill()
        FAILED.append("kichow serve did not end")


def use(router: bool) -> None:
    run("kichow", "setup", "--yes", "--clients", "all", "--no-doctor")
    run("kichow", "kicad-api", "enable")
    run("kichow", "setup", "--yes", "--from", "9.0", "--clients", "none", "--no-doctor", "--import",
        "sym_libs,fp_libs,env_vars,themes,hotkeys,other_settings,plugins,recent,design_defaults,api")
    mcp_session()
    run("kichow", "doctor", check=False)         # warnings give a non-zero code
    run("kichow", "status", check=False)
    # the account of the chat in KiCad, without a secret: a container has no credential store
    run(H / ".local/share/uv/tools/kichow/bin/python", "-c",
        "from copper_kicad.agent import accounts, drivers; drivers.describe(); "
        "accounts.add(next(k for k in drivers.DRIVERS if k != 'none'), label='remove-check')")
    if router:
        run("kichow", "freerouting", "--install", timeout=900)


def main(argv: list[str]) -> int:
    if os.environ.get("KICHOW_REMOVE_CHECK") != "1" or (H / ".kichow").exists():
        print("remove_check.py changes the settings in HOME: only for a throwaway machine. It needs "
              "KICHOW_REMOVE_CHECK=1 and no ~/.kichow.", file=sys.stderr)
        return 2
    work = Path(tempfile.mkdtemp(prefix="remove-check-", dir="/tmp"))     # not part of the snapshot
    # a cache of its own: building must not put "kichow" into the cache that is compared
    run("uv", "build", "--wheel", "--out-dir", work / "dist", REPO, env={**ENV, "UV_CACHE_DIR": str(work / "cache")})
    wheel = next((work / "dist").glob("*.whl"))
    prepare()
    kicad_control(work)
    before = snap(str(work))
    run("uv", "tool", "install", wheel)
    use("--router" in argv)
    # an AI app is open: its server runs while KiChow is removed
    server = subprocess.Popen(["kichow", "serve"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=ENV, cwd=str(PRJ))
    time.sleep(5)
    if server.poll() is not None:
        FAILED.append("the server of the AI app ended by itself")
    run("kichow", "uninstall", "--all", "--yes")
    try:
        server.wait(5)
    except subprocess.TimeoutExpired:
        server.kill()
        FAILED.append("the server of the AI app still ran after the uninstall")
    left = differences(before, snap(str(work)))
    print(f"\n{len(left)} path(s) are not as before the install" + (":" if left else "."))
    for line in left:
        print(line)
    for step in FAILED:
        print(f"FAILED {step}")
    return 1 if left or FAILED else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
