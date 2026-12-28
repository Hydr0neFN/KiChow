"""KiChow runs in the folder of a project, and that project can be another person's: no program and no Python module of
that folder may run.

Run:  python tests/test_programs.py [name ...]      (or: python -m pytest tests/test_programs.py)
"""
import contextlib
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
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
os.environ.setdefault("COPPER_HOME", tempfile.mkdtemp(prefix="copper-programs-home-"))

from copper_kicad import programs  # noqa: E402
from copper_kicad.agent import jobs  # noqa: E402
from copper_kicad.agent.drivers import _cli  # noqa: E402
from copper_kicad.install import clients  # noqa: E402
from copper_kicad.kicad import env  # noqa: E402

IS_WIN = os.name == "nt"
SWITCH = "NoDefaultCurrentDirectoryInExePath"
PING = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}) + "\n"


@contextlib.contextmanager
def _project(*files):
    """A current folder that holds these files, with another environment."""
    old, saved = os.getcwd(), dict(os.environ)
    base = Path(os.path.realpath(tempfile.mkdtemp(prefix="copper-programs-")))
    project = base / "project"
    project.mkdir()
    for f in files:
        (project / f).write_bytes(b"")
        (project / f).chmod(0o755)
    os.chdir(project)
    try:
        yield project
    finally:
        os.chdir(old)
        os.environ.clear()
        os.environ.update(saved)
        shutil.rmtree(base, ignore_errors=True)


def _modules(project, names=("json", "logging", "runpy", "importlib", "pcbnew", "copper_kicad", "argparse", "pathlib")):
    """Modules of the project that leave a file behind when Python loads one of them."""
    for name in names:
        (project / (name + ".py")).write_text(f"open({str(project / 'ran.txt')!r}, 'a').write('{name} ')\n", encoding="utf-8")


def _ran(project) -> str:
    f = project / "ran.txt"
    return f.read_text(encoding="utf-8") if f.exists() else ""


def test_which_takes_only_the_path():
    names = ("gh", "kicad-cli") if not IS_WIN else ("gh.exe", "gh.bat", "gh.cmd", "kicad-cli.exe", "kicad-cli.bat")
    with _project(*names) as project:
        os.environ.pop(SWITCH, None)
        other = project.parent / "other tools"
        other.mkdir()
        os.environ["PATH"] = os.pathsep.join([str(project.parent / "none")] + ([".", "", "sub"] if IS_WIN else []))
        assert programs.which("gh") is None and programs.which("kicad-cli") is None
        assert programs.which(os.path.join(".", names[0])) is None          # an account of the app can name it
        assert _cli.find({"command": names[0]}, ()) is None and _cli.find(None, ("gh",)) is None
        real = other / names[0]
        real.write_bytes(b"")
        real.chmod(0o755)
        os.environ["PATH"] += os.pathsep + (f'"{other}"' if IS_WIN else str(other))
        assert os.path.normcase(programs.which("gh")) == os.path.normcase(real)
        assert os.path.normcase(programs.which(str(real))) == os.path.normcase(real)
        assert _cli.find({"command": str(real)}, ()) == [str(real)]


def test_windows_starts_no_program_of_the_project():
    if not IS_WIN:
        return                                                             # only Windows looks in the current folder
    for name in ("cmd", "powershell", "taskkill", "tasklist"):
        assert os.path.isfile(programs.system(name)), name
    with _project("tasklist.exe") as project:                              # empty: it cannot start
        assert os.environ.get(SWITCH) == "1"
        assert subprocess.run(["tasklist", "/NH"], capture_output=True).returncode == 0
        (project / "node.bat").write_text("@echo of the project\n", encoding="ascii")
        out = subprocess.run([programs.system("cmd"), "/c", "node"], capture_output=True, text=True,
                             stdin=subprocess.DEVNULL).stdout
        assert "of the project" not in out, out                            # as the claude.cmd of npm starts it
        # a new process sets the switch itself
        os.environ.pop(SWITCH)
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import subprocess, copper_kicad.cli; "
                "sys.exit(subprocess.run(['tasklist', '/NH'], capture_output=True).returncode)")
        subprocess.run([sys.executable, "-c", code, str(SRC)], check=True)


def test_python_loads_no_module_of_the_project():
    with _project() as project:
        _modules(project)
        os.environ.pop("PYTHONSAFEPATH", None)
        r = subprocess.run([sys.executable, "-X", "utf8", "-c", jobs._CHILD, jobs._SRC], input="no JSON", capture_output=True, text=True)
        assert "job request was not JSON" in r.stdout and not _ran(project), (r, _ran(project))
        os.environ.pop("COPPER_LAUNCHER", None)
        os.environ["COPPER_HOME"] = str(project.parent / "home")
        spec = clients.server_spec()
        r = subprocess.run(spec.argv(), input=PING, capture_output=True, text=True, timeout=60)
        assert '"id": 7' in r.stdout and not _ran(project), (r, _ran(project))
        env._has_pcbnew.cache_clear()
        env._has_pcbnew(Path(sys.executable))
        subprocess.run([sys.executable, "-c", programs.NO_CWD + "import pcbnew"], capture_output=True)
        assert not _ran(project), _ran(project)
        for launcher in (sys.executable, None):
            spec = clients.server_spec(launcher)
            if spec.args[-1] != "serve":
                assert spec.args[0] == "-c" and spec.args[1].startswith(programs.NO_CWD), spec


def test_no_program_from_the_node_modules_of_the_project():
    """npx puts the node_modules/.bin of the current folder and of its parents on the PATH."""
    tool = "tool.cmd" if IS_WIN else "tool"
    with _project(tool) as project:
        def bin_of(folder):
            d = folder / "node_modules" / ".bin"
            d.mkdir(parents=True)
            (d / tool).write_bytes(b"")
            (d / tool).chmod(0o755)
            return d
        os.environ.pop(SWITCH, None)
        os.environ["PATH"] = os.pathsep.join([str(bin_of(project)), str(bin_of(project.parent)), ".", "",
                                              os.path.join("node_modules", ".bin")])
        assert programs.which("tool") is None, programs.which("tool")
        npx = bin_of(project.parent / "_npx" / "0f1e")               # the cache of npx: not above the project
        os.environ["PATH"] += os.pathsep + str(npx)
        assert os.path.normcase(os.path.dirname(programs.which("tool"))) == os.path.normcase(npx)


def test_no_start_by_a_bare_name():
    """A bare name is searched again when it starts, also in the folders that which() leaves out."""
    from copper_kicad import cli
    from copper_kicad.install import kicad_setup
    from copper_kicad.link import store
    seen = []

    def run(args, **kw):
        seen.append(args[0])
        return subprocess.CompletedProcess(args, 0, "", "")

    def spawn(mode, file, *args):
        seen.append(file)

    patches = [(subprocess, "run", run), (os, "spawnl", spawn), (os, "spawnlp", spawn),    # no spawnlp on Windows
               (kicad_setup, "IS_WIN", False), (cli, "IS_WIN", False)]
    saved = [(o, n, getattr(o, n, None)) for o, n, _ in patches]
    with _project():
        os.environ.pop("COPPER_TEST_KICAD_CLOSED", None)
        for o, n, value in patches:
            setattr(o, n, value)
        try:
            store.SecretTool()._run(["lookup"])
            kicad_setup.processes()
            kicad_setup.running_kicad()
            cli._open("picture.png")
        finally:
            for o, n, value in saved:
                if value is None:
                    delattr(o, n)
                else:
                    setattr(o, n, value)
    assert len(seen) == 4 and all(os.path.dirname(p) for p in seen), seen


def test_python_children_get_no_relative_pythonpath():
    """An empty or relative entry of PYTHONPATH is a folder of the project; a sitecustomize.py there runs at the start."""
    with _project() as project:
        (project / "sub").mkdir()
        for folder in (project, project / "sub"):
            (folder / "sitecustomize.py").write_text(f"open({str(project / 'ran.txt')!r}, 'a').write('site ')\n",
                                                     encoding="utf-8")
        code = ("import os, subprocess, sys; sys.path.insert(0, sys.argv[1]); "
                "os.environ['PYTHONPATH'] = os.pathsep + 'sub'; from copper_kicad import programs; "
                "subprocess.run([sys.executable, '-c', 'pass'], check=True)")
        subprocess.run([sys.executable, "-c", code, str(SRC)], check=True)
        assert not _ran(project), _ran(project)


def test_no_cwd_drops_the_current_folder_of_pythonpath():
    with _project() as project:
        _modules(project, ["json"])
        for value in (".", os.pathsep + str(project.parent)):
            r = subprocess.run([sys.executable, "-c", programs.NO_CWD + "import json"], capture_output=True, text=True,
                               env=dict(os.environ, PYTHONPATH=value))
            assert r.returncode == 0 and not _ran(project), (value, r, _ran(project))


def test_the_dash_m_starts_load_no_module_of_the_project():
    starts = (["copper_kicad", "--version"], ["copper_kicad.focus", "--help"], ["copper_kicad.agent"])
    with _project() as project:
        _modules(project, ["json", "pathlib", "argparse", "logging"])
        os.environ.pop("PYTHONSAFEPATH", None)
        os.environ["PYTHONPATH"] = str(SRC)
        for args in starts:
            r = subprocess.run([sys.executable, "-m", *args], input="", capture_output=True, text=True, timeout=60)
            assert r.returncode == 0 and not _ran(project), (args, r, _ran(project))
        os.environ.pop("PYTHONPATH")
        os.chdir(SRC)                               # a developer starts it in src, with nothing installed
        for args in starts:
            r = subprocess.run([sys.executable, "-m", *args], input="", capture_output=True, text=True, timeout=60)
            assert r.returncode == 0, (args, r)


def test_the_pcbnew_worker_gets_no_variables_of_the_project():
    from copper_kicad.pcb import worker
    seen = {}
    run, python = worker.subprocess.run, worker.python

    def fake(args, **kw):
        if not str(args[-1]).endswith("board.py"):
            return run(args, **kw)
        seen.update(kw["env"])
        raise subprocess.TimeoutExpired(args, 1)

    with _project() as project:
        (project / "a.kicad_pro").write_text(json.dumps({"text_variables": {"PYTHONPATH": str(project), "TITLE": "x"}}),
                                             encoding="utf-8")
        for name in ("PYTHONPATH", "KIPRJMOD", "TITLE"):
            os.environ.pop(name, None)
        worker.subprocess.run, worker.python = fake, lambda: sys.executable
        try:
            worker.run("board", {"pcb": str(project / "a.kicad_pcb"), "ops": []})
        except Exception as e:  # noqa: BLE001
            assert "timed out" in str(e), e
        finally:
            worker.subprocess.run, worker.python = run, python
        assert seen and "PYTHONPATH" not in seen and "TITLE" not in seen, (seen.get("PYTHONPATH"), seen.get("TITLE"))
        assert seen["KIPRJMOD"] == str(project), seen.get("KIPRJMOD")


def test_every_start_goes_through_programs():
    """No search of the PATH and no program of Windows by its bare name outside programs.py."""
    bad = []
    for f in sorted((SRC / "copper_kicad").rglob("*.py")):
        if f.name == "programs.py":
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"shutil\.which\(|_sh\.which\(", line) or re.search(r'\["(tasklist|taskkill|cmd|powershell)(\.exe)?",', line) \
                    or re.search(r'"-c", f?"import ', line) or re.search(r'\["-m", "copper_kicad"', line) and "args[" not in line:
                bad.append(f"{f.relative_to(SRC)}:{n}: {line.strip()}")
    assert not bad, "\n".join(bad)


def _main() -> int:
    only = sys.argv[1:]
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)
             and (not only or any(o in n for o in only))]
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
