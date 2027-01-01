"""On-demand Freerouting + Java runtime management.

The tools folder is ``$COPPER_HOME/tools`` (default ``~/.kichow/tools``). When it has no install yet, an
install in a shared folder is used as it is (read-only) instead of downloading ~120 MB again: the default
folder when COPPER_HOME points somewhere else, then ``~/.copper/tools`` of the original program (old name).

Freerouting 2.2.x needs Java 25+. We use, in order:
  1. ``COPPER_JAVA`` (path to a java executable),
  2. a Temurin JRE previously downloaded into ``$COPPER_HOME/tools/jre-<major>``,
  3. the same in a shared folder,
  4. a ``java`` on PATH if new enough,
  5. otherwise download Temurin JRE ``JAVA_VERSION`` from GitHub.

The Freerouting jar is pinned (``FREEROUTING_VERSION``, override with
``COPPER_FREEROUTING_VERSION`` or point ``COPPER_FREEROUTING_JAR`` at a jar)
and downloaded from GitHub releases into ``$COPPER_HOME/tools`` (a shared folder's jar is used
when it is already there).
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from http.client import HTTPException
import uuid
import zipfile
from pathlib import Path

from .. import programs
from ..mcp.registry import ToolError

# 2.2.3 is the release other projects report as deterministic/stable for CLI use
# (2.1.0 had CLI bugs, 2.4.x is much slower).
FREEROUTING_VERSION = os.environ.get("COPPER_FREEROUTING_VERSION", "2.2.3")
# Both downloads are fixed files and their checksums stand here. "The newest one" with a checksum from the same site is no
# protection: on 24 December 2026 Adoptium had a break-in, and the account that uploads its releases was one of the targets.
FREEROUTING_SHA256 = {"2.2.3": "9d3e7fc6263b273992e10803578304c6e4e0b4323bff487f68f60c4fd2ce2ddb"}
JAVA_MAJOR = 25  # freerouting 2.2.x jars are class-file 69 (Java 25)
JAVA_VERSION = "25.0.5.1+2"
# joschi/java-metadata names the same five (commit of 20 November 2026). nixpkgs, Scoop and adoptium/containers name the same
# ones where they carry this version.
JAVA_SHA256 = {
    ("windows", "x64"): "3260a1b9899f30ac80d737daafc053042c525249f52d066101fbf81d78d73f25",
    ("mac", "aarch64"): "70adbb3ce5cf924c8b60dd84272fdd5fba6d021014aa0c1f5cf66a198bd270c5",
    ("mac", "x64"): "fac7e81bba96b45cfc3381dbc8bbca6ffd129e3e30aed70493245b61dde7d639",
    ("linux", "x64"): "2edef9e4f81ec5ee426d023336d4cfbd7b4644e99884e7a73a6a867b70b17acf",
    ("linux", "aarch64"): "c6161dcfb365024fbfbcda265343d562d6f821c78dd8e7aeaeaf294893f6ff8b",
}
UA = {"User-Agent": "kichow (+https://github.com/Hydr0neFN/KiChow)"}
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def tools_dir() -> Path:
    d = Path(os.environ.get("COPPER_HOME", Path.home() / ".kichow")) / "tools"
    d.mkdir(parents=True, exist_ok=True)
    return d


def shared_tools() -> list[Path]:
    """Folders that are only read, for an install that is already there: the default one (COPPER_HOME can
    point elsewhere) and the one of the original program, which uses the same router and Java."""
    home = Path.home()
    return [home / ".kichow" / "tools", home / ".copper" / "tools"]  # old name: Copper for KiCad


def _os_arch() -> tuple[str, str]:
    """The names that Temurin uses. A system it does not know (armv7l, riscv64, freebsd15) keeps its own name: there is no file for it."""
    m = platform.machine().lower()
    if sys.platform == "win32":
        m = m or "amd64"        # Python before 3.12 reads a variable here, and an MCP client can leave that out
    elif sys.maxsize < 2**32:   # a 32-bit system on a 64-bit kernel, such as Raspberry Pi OS: the kernel gives its own name
        m = {"aarch64": "armv8l", "x86_64": "i686"}.get(m, m)
    return ({"win32": "windows", "darwin": "mac"}.get(sys.platform, sys.platform),
            {"arm64": "aarch64", "amd64": "x64", "x86_64": "x64"}.get(m, m))


def _java_version(java: str) -> int:
    try:
        # without the option, Java leaves hsperfdata_<user>/ in the system's temporary folder
        r = subprocess.run([java, "-XX:-UsePerfData", "-version"], capture_output=True, text=True, timeout=30,
                           creationflags=_NO_WINDOW)
        m = re.search(r'version "(\d+)(?:\.(\d+))?', (r.stderr or "") + (r.stdout or ""))
        if not m:
            return 0
        major = int(m.group(1))
        return int(m.group(2) or 0) if major == 1 else major
    except (OSError, subprocess.SubprocessError):
        return 0


def _find_java_in(d: Path) -> Path | None:
    exe = "java.exe" if sys.platform == "win32" else "java"
    for p in d.rglob(exe):
        if p.parent.name == "bin":
            return p
    return None


def put_in_place(new: Path, dest: Path, ready=Path.exists) -> bool:
    """Rename a finished file or folder to its place. False when another process was first: its install stays,
    because a router can already run on it."""
    for wait in (0.3, 0.6, 1.2, 2.4, None):
        try:
            os.replace(new, dest)
            return True
        except OSError:
            if ready(dest):
                return False
            if wait is None:
                raise
        shutil.rmtree(dest, ignore_errors=True)     # a folder without a java is no install
        time.sleep(wait)                            # Windows: a virus scanner can still read the new files


def _clear_leftovers() -> None:
    """A process that was killed leaves its working folder (up to 200 MB) or half a router. After a day nobody uses them."""
    tools = tools_dir()
    for old in (*tools.glob("copper-jre-*"), *tools.glob("copper-copy-*"), *tools.glob("*.part")):
        try:
            if time.time() - old.stat().st_mtime > 86400:
                old.unlink() if old.is_file() else shutil.rmtree(old, ignore_errors=True)
        except OSError:
            pass


RESUME_WAITS = (1, 2, 4)      # seconds before the next try when a try brought nothing new
MAX_RESUMES = 60              # a network that cuts each answer still gets the file, piece by piece


def _download(url: str, dest: Path, sha256: str | None = None, progress=None, label=""):
    # a temporary file of its own: two processes (two AI apps, or one app and the shell) can download the same file
    tmp = dest.with_name(f"{dest.name}.{uuid.uuid4().hex[:12]}.part")
    for old in dest.parent.glob(f"{dest.name}*.part"):
        # left behind by a process that was killed: a running download writes at least once per timeout (60 s)
        try:
            if time.time() - old.stat().st_mtime > 300:
                old.unlink()
        except OSError:
            pass
    h = hashlib.sha256()
    got, last, idle = 0, 0.0, 0
    try:
        with open(tmp, "wb") as f:
            for turn in range(MAX_RESUMES + 1):
                before = got
                req = urllib.request.Request(url, headers={**UA, **({"Range": f"bytes={got}-"} if got else {})})
                try:
                    with urllib.request.urlopen(req, timeout=60) as r:
                        if got and getattr(r, "status", 200) != 206:      # the server sends the whole file again
                            f.seek(0)
                            f.truncate()
                            h, got, before = hashlib.sha256(), 0, float("inf")      # no progress: it cannot go on
                        total = got + int(r.headers.get("Content-Length") or 0)
                        while True:
                            chunk = r.read(1 << 20)
                            if not chunk:
                                break
                            f.write(chunk)
                            h.update(chunk)
                            got += len(chunk)
                            if progress and total and time.time() - last > 1:
                                last = time.time()
                                progress(got / total, f"downloading {label} {got >> 20}/{total >> 20} MB")
                    if got < total:
                        raise OSError(f"the connection closed after {got} of {total} bytes")
                    break
                except (OSError, HTTPException):
                    idle = 0 if got > before else idle + 1
                    if not got or idle > len(RESUME_WAITS) or turn == MAX_RESUMES:   # nothing at all: say it at once
                        raise
                    time.sleep(RESUME_WAITS[idle - 1] if idle else 0.2)     # it broke off: go on from the last byte
        if sha256 and h.hexdigest().lower() != sha256.lower():
            raise ToolError(f"checksum mismatch for {label}", code="DOWNLOAD_CORRUPT",
                            fix="retry once. When it fails again, the file on the server is not the known one: do not use it, "
                                "set COPPER_JAVA / COPPER_FREEROUTING_JAR to files that you trust")
        # Windows refuses it when another process was first and its Java has the file open. It is the same file.
        put_in_place(tmp, dest, lambda d: d.is_file() and d.stat().st_size == got)
    except (OSError, HTTPException) as e:
        raise ToolError(f"download failed for {label or url}: {e}", code="DOWNLOAD_FAILED",
                        fix="check the network connection (or set COPPER_JAVA / COPPER_FREEROUTING_JAR to local files) and retry")
    finally:
        tmp.unlink(missing_ok=True)


def _get_json(url: str):
    req = urllib.request.Request(url, headers={**UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def find_java() -> Path | None:
    env = os.environ.get("COPPER_JAVA")
    if env and Path(env).exists():
        return Path(env)
    for d in (tools_dir(), *shared_tools()):
        jre = d / f"jre-{JAVA_MAJOR}"
        j = _find_java_in(jre) if jre.is_dir() else None
        if j:
            return j
    w = programs.which("java")
    if w and _java_version(w) >= JAVA_MAJOR:
        return Path(w)
    return None


def ensure_java(progress=None) -> Path:
    _clear_leftovers()
    j = find_java()
    if j:
        return j
    osn, arch = _os_arch()
    checksum = JAVA_SHA256.get((osn, arch))
    if not checksum:
        raise ToolError(f"there is no Java {JAVA_MAJOR} runtime to download for {osn} on {arch}", code="JAVA_MISSING",
                        fix=f"install Java {JAVA_MAJOR}+ and set COPPER_JAVA to its java executable")
    name = f"OpenJDK{JAVA_MAJOR}U-jre_{arch}_{osn}_hotspot_{JAVA_VERSION.replace('+', '_')}.{'zip' if osn == 'windows' else 'tar.gz'}"
    link = f"https://github.com/adoptium/temurin{JAVA_MAJOR}-binaries/releases/download/jdk-{JAVA_VERSION}/{name}"
    work = Path(tempfile.mkdtemp(prefix="copper-jre-", dir=str(tools_dir())))
    try:
        arc = work / name
        _download(link, arc, checksum, progress, f"Java {JAVA_MAJOR} runtime (Temurin)")
        out = work / "x"
        out.mkdir()
        if name.endswith(".zip"):
            with zipfile.ZipFile(arc) as z:
                z.extractall(out)
        else:
            with tarfile.open(arc) as t:
                t.extractall(out)  # a known file: its checksum is in JAVA_SHA256
        dest = tools_dir() / f"jre-{JAVA_MAJOR}"
        put_in_place(out, dest, _find_java_in)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    j = _find_java_in(dest)
    if not j:
        raise ToolError("downloaded Java runtime has no bin/java", code="JAVA_MISSING",
                        fix="install Java 25+ and set COPPER_JAVA to its java executable")
    if sys.platform != "win32":
        j.chmod(0o755)
    return j


def jar_path() -> Path:
    env = os.environ.get("COPPER_FREEROUTING_JAR")
    if env:
        return Path(env)
    p = tools_dir() / f"freerouting-{FREEROUTING_VERSION}.jar"
    return next((j for j in (p, *(d / p.name for d in shared_tools())) if _jar_ok(j)), p)


def _jar_ok(p: Path) -> bool:
    try:
        return p.stat().st_size > 1_000_000
    except OSError:
        return False


def ensure_jar(progress=None) -> Path:
    jp = jar_path()
    if _jar_ok(jp):
        return jp
    if os.environ.get("COPPER_FREEROUTING_JAR"):
        raise ToolError(f"COPPER_FREEROUTING_JAR points to a missing file: {jp}", code="FREEROUTING_MISSING")
    v = FREEROUTING_VERSION
    url = f"https://github.com/freerouting/freerouting/releases/download/v{v}/freerouting-{v}.jar"
    sha = FREEROUTING_SHA256.get(v)
    if not sha:     # COPPER_FREEROUTING_VERSION names another one: ask GitHub for its checksum
        try:
            rel = _get_json(f"https://api.github.com/repos/freerouting/freerouting/releases/tags/v{v}")
            for a in rel.get("assets", []):
                if a.get("name") == f"freerouting-{v}.jar":
                    url = a.get("browser_download_url", url)
                    dg = a.get("digest") or ""
                    if dg.startswith("sha256:"):
                        sha = dg.split(":", 1)[1]
        except (OSError, ValueError):
            pass  # rate-limited API — fall back to the direct URL
    _download(url, jp, sha, progress, f"Freerouting {v}")
    return jp


def status() -> dict:
    j = find_java()
    jp = jar_path()
    ready = bool(j and jp.exists())
    out = {"java": str(j) if j else None, "java_version": _java_version(str(j)) if j else None,
           "freerouting_jar": str(jp) if jp.exists() else None, "freerouting_version": FREEROUTING_VERSION,
           "ready": ready, "tools_dir": str(tools_dir())}
    if not ready:
        # not an error: the first pcb_route downloads what is missing (and says so in its result)
        out["first_route_downloads"] = [x for x, miss in ((f"Java {JAVA_MAJOR} runtime (~60 MB)", not j),
                                                          (f"Freerouting {FREEROUTING_VERSION} (~60 MB)", not jp.exists()))
                                        if miss]
    return out


_FATAL = re.compile(r"StackOverflowError|OutOfMemoryError|HeadlessException|UncaughtExceptionHandler|"
                    r"Exception in thread")


def run(dsn: Path, ses: Path, passes: int = 30, timeout: int = 600, threads: int | None = None,
        progress=None, log_file: Path | None = None, stall: float = 240.0) -> dict:
    """Run Freerouting headless on ``dsn`` writing ``ses`` in the same folder. Returns run info."""
    java = ensure_java(progress)
    jar = ensure_jar(progress)
    # one thread keeps Freerouting deterministic run-to-run (multi-threaded optimisation is not)
    threads = threads or 1
    # without these, Java and Freerouting leave hsperfdata_<user>/ and freerouting/ in the system's temporary folder
    tmp = tools_dir() / "tmp"
    tmp.mkdir(exist_ok=True)
    # it starts in that folder and gets names, not paths: Freerouting takes a path apart at a space
    cmd = [str(java), "-Djava.awt.headless=true", "-XX:-UsePerfData", f"-Djava.io.tmpdir={tmp}", "-jar", str(jar),
           "-de", Path(dsn).name, "-do", Path(ses).name, "-mp", str(int(passes)), "-mt", str(threads),
           "--gui.enabled=false"]
    # telemetry / update checks off where the version supports these settings
    cmd += ["--usage_and_diagnostic_data.disable_analytics=true", "--feature_flags.save_jobs=0"]
    t0 = time.time()
    out_lines: list[str] = []
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
                             cwd=str(Path(dsn).parent))
    except OSError as e:
        raise ToolError(f"could not start Java/Freerouting: {e}", code="FREEROUTING_FAILED")
    import threading

    def pump():
        for line in p.stdout:  # type: ignore[union-attr]
            out_lines.append(line.rstrip())
            if progress:
                m = re.search(r"pass\s*(?:#|no\.?)?\s*(\d+)", line, re.I)
                if m:
                    progress(min(0.95, int(m.group(1)) / max(1, passes)), line.strip()[:120])
    th = threading.Thread(target=pump, daemon=True)
    th.start()
    # Freerouting sometimes loses its routing thread (StackOverflowError in PolylineTrace.combine, then a
    # HeadlessException from the uncaught-exception handler) and the JVM idles until killed: watch the
    # log and stop it a few seconds after such a fatal line, or when it has been silent too long.
    timed_out, crashed, fatal_at = False, None, None
    last_n, last_change = 0, time.time()
    while True:
        try:
            p.wait(timeout=1.0)
            break
        except subprocess.TimeoutExpired:
            pass
        now = time.time()
        if len(out_lines) != last_n:
            last_n, last_change = len(out_lines), now
            if fatal_at is None and any(_FATAL.search(x) for x in out_lines[-20:]):
                fatal_at = now
        if now - t0 > timeout:
            timed_out = True
        elif fatal_at is not None and now - last_change > 8:
            crashed = "router crashed: " + next((x.strip()[:160] for x in out_lines if _FATAL.search(x)), "fatal error")
        elif now - last_change > stall:
            crashed = f"router stalled: no output for {int(stall)} s"
        elif Path(ses).exists() and Path(ses).stat().st_size > 0 and now - last_change > 15:
            break   # session written and the JVM is just not exiting
        else:
            continue
        p.kill()
        break
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass
    th.join(5)
    if log_file:
        try:
            log_file.write_text(chr(10).join(out_lines), encoding="utf-8")
        except OSError:
            pass
    done = [int(m.group(1)) for x in out_lines for m in [re.search(r"pass #(\d+)\b.*was completed", x)] if m]
    return {"returncode": p.returncode, "seconds": round(time.time() - t0, 1), "timed_out": timed_out,
            "crashed": crashed, "passes_done": max(done) if done else None,
            "ses_written": Path(ses).exists() and Path(ses).stat().st_size > 0,
            "log_tail": out_lines[-15:], "command": " ".join(cmd[cmd.index("-jar") + 1:])}
