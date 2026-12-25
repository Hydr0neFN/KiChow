#!/usr/bin/env python3
"""Rebrand Copper for KiCad files to KiChow.

docs/RELEASING.md says how to take in a new Copper version with it.
"Copper" is also the metal. KEEP lists the texts after the word that mean the metal: after a run, read the
diff, and when a sentence about the metal was changed, add its text to KEEP and start again.
A line with the words "old name" is skipped: it names the original program on purpose.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

SKIP_PREFIXES = (
    "src/copper_kicad/agent/",
    "src/copper_kicad/host/",
    "bench/",
    "examples/",
    "docs/media/",
    "tests/data/",
    "tests/fixtures/",
    "tests/budget/",
    "LICENSES/",
)
SKIP_FILES = {
    "LICENSE",
    "scripts/make_brand_assets.py",
    "scripts/make_social_preview.py",
    "scripts/rebrand.py",
    "README.md",
    "CHANGELOG.md",
    "NOTICE",
}
BINARY_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".bmp", ".webp", ".svg",
    ".mp4", ".webm", ".pdf", ".zip", ".tar", ".gz", ".whl", ".ttf", ".otf",
    ".woff", ".woff2", ".kicad_pcb", ".kicad_sch", ".kicad_sym", ".kicad_mod",
}
SUBCOMMANDS = (
    "setup", "doctor", "install", "uninstall", "link", "status", "config",
    "freerouting", "render", "canvas", "kicad-api", "version", "serve",
    "tool", "credits", "share", "--help", "--version",
)
RENAMES = (
    ("installer/windows/copper.nsi", "installer/windows/kichow.nsi"),
    ("installer/windows/assets/copper.ico", "installer/windows/assets/kichow.ico"),
    ("installer/macos/copper-kicad.rb", "installer/macos/kichow.rb"),
    ("npm/bin/copper-kicad.js", "npm/bin/kichow.js"),
)

KEEP = (
    # the metal ("FileFunction,Copper,L1" is an attribute in gerber files)
    r" (?:pour|layers?|clearance|per layer|to routed|and dielectric|read back|follows the nets|lives in the RouteState"
    r"|without piece ids|v2 placed itself|that v2 itself|of (?:the pours|this run|other parts|nets))\b",
    r" ≥", r"-(?:to-edge|clash)\b", r",L\d",
    # the desktop program of the original author, and its version 1.0.0
    r" (?:app|1\.0\.0)\b",
)

_SUB_RE = "|".join(re.escape(s) for s in SUBCOMMANDS)
RULES = (
    # 1. The product name.
    (re.compile(r"Copper for KiCad"), "KiChow"),
    (re.compile(r'(?<!"KiCad )(?<!X-)\bCopper\b(?!' + "|".join(KEEP) + ")"), "KiChow"),
    # 2. CLI command and GUI wrapper.
    (
        re.compile(
            r"(^|[^\w./\\-]|\x1b\[[0-9;]*m)copper (?=(?:" + _SUB_RE + r")(?![\w-]))"
        ),
        r"\g<1>kichow ",
    ),
    (re.compile(r"\bcopperw\b"), "kichoww"),
    (re.compile(r"\bcopper@copper\b"), "kichow@kichow"),        # the Claude Code plugin
    (re.compile(r"\bdocuments/copper\b"), "documents/kichow"),   # the projects folder on Windows, in another case
    # 3. The data folder of the user, the backups and the entries in the credential store. The original keeps its own,
    #    so that neither program can delete them for the other. The folder ".copper" of a project keeps its name.
    (re.compile(r'(Path\.home\(\) / |\b(?:sb|self)\.home / |\bo / |\bd / (?="\.copper"(?:,| / "clients)))"\.copper"'), r'\1".kichow"'),
    (re.compile(r"(OVERRIDE, |homedir\(\), |'kichow-demo', )'\.copper'"), r"\1'.kichow'"),
    (re.compile(r"(~/|%USERPROFILE%\\|C:\\Users\\me\\|DIR/)\.copper\b"), r"\1.kichow"),
    (re.compile(r"\.copper-backup\b"), ".kichow-backup"),
    (re.compile(r'(SERVICE|UserName) = "copper(?:-kicad)?"'), r'\1 = "kichow"'),
    # 4. Package/folder prefix/User-Agent "copper-kicad", but never "copper-kicad-mcp".
    (re.compile(r"copper-kicad(?!-mcp)"), "kichow"),
    # 5. Upstream URLs and repository slugs.
    (re.compile(r"https://coppereda\.com"), "https://github.com/Hydr0neFN/KiChow"),
    (
        re.compile(r"https://github\.com/claynicholson/copper-kicad-mcp"),
        "https://github.com/Hydr0neFN/KiChow",
    ),
    (
        re.compile(r"https://raw\.githubusercontent\.com/claynicholson/copper-kicad-mcp"),
        "https://raw.githubusercontent.com/Hydr0neFN/KiChow",
    ),
    (re.compile(r"claynicholson/copper-kicad-mcp"), "Hydr0neFN/KiChow"),
)


def _should_skip(rel: str) -> bool:
    if rel in SKIP_FILES or rel.startswith(SKIP_PREFIXES):
        return True
    if rel.startswith("docs/internal/") and rel != "docs/internal/REPO_SETTINGS.md":
        return True
    return Path(rel).suffix.lower() in BINARY_EXTS


def _rebrand_text(text: str) -> str:
    out = []
    for line in text.splitlines(keepends=True):
        if "old name" in line.lower():
            out.append(line)
            continue
        for pat, repl in RULES:
            line = pat.sub(repl, line)
        out.append(line)
    return "".join(out)


def _git_files(root: Path) -> list[str]:
    res = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True
    )
    return [p for p in res.stdout.decode("utf-8").split("\0") if p]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Rebrand Copper for KiCad to KiChow.")
    ap.add_argument("--check", action="store_true", help="Report changes without writing.")
    ap.add_argument("root", nargs="?", default=".", help="Repository root.")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()

    changed: list[str] = []
    for rel in _git_files(root):
        if _should_skip(rel):
            continue
        path = root / rel
        if not path.is_file():
            continue
        raw = path.read_bytes()
        if b"\x00" in raw:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        new_text = _rebrand_text(text)
        if new_text != text:
            changed.append(rel)
            if not args.check:
                path.write_bytes(new_text.encode("utf-8"))

    for src, dst in RENAMES:
        if (root / src).exists() and not (root / dst).exists():
            changed.append(f"{src} -> {dst}")
            if not args.check:
                subprocess.run(["git", "mv", src, dst], cwd=root, check=True)

    if args.check:
        for item in changed:
            print(item)
        return 1 if changed else 0

    for item in changed:
        print(f"updated: {item}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
