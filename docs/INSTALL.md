# Installing KiChow

KiChow needs **[KiCad 10](https://www.kicad.org/download/)** (10.0.x).
KiCad 9 can view and check designs but not edit them ([COMPATIBILITY.md](COMPATIBILITY.md)). Everything installs per user,
without admin rights.

- [Windows](#windows-kichow-setupexe) · [Install with uv](#install-with-uv) · [Claude Code plugin](#claude-code-plugin) · [Other AI apps](#other-ai-apps) ·
  [Updating and migrating](#updating-and-migrating) · [Setup and linking](#setup-and-linking) ·
  [Troubleshooting](#troubleshooting) · [Uninstall](#uninstall)

## Windows: KiChow-Setup.exe

1. Download [KiChow-Setup.exe](https://github.com/Hydr0neFN/KiChow/releases/latest/download/KiChow-Setup.exe) and open it. It needs no
   administrator rights, no Python and no uv.
2. The file has no paid signature, so Windows can show "Windows protected your PC": choose **More info**, then **Run anyway**. To check the file
   first, compare `Get-FileHash KiChow-Setup.exe` with `SHA256SUMS.txt` of the
   [release](https://github.com/Hydr0neFN/KiChow/releases/latest). If Smart App Control blocks it without a choice, install with uv (below).
3. Your AI apps are ticked in the list. At the end, the setup page opens in your browser.
4. Close your AI app and open it again.

To update or repair it, download the file again and open it. Setup finds your version, tests it and offers **Update** or **Repair**. It asks before it
replaces a newer version. Your settings stay, and an AI app that you disconnected stays disconnected. If you installed KiChow with uv before, Setup
moves your AI apps to the new copy and removes the one of uv (or pipx). What an older version left goes too. When an update fails, the older version comes back.

Remove it in Settings → Apps → KiChow → Uninstall.

## Install with uv

The same commands work on Windows, macOS and Linux. They need [uv](https://docs.astral.sh/uv/getting-started/installation/):

```bash
uv tool install kichow
kichow setup
```

If the terminal does not find `kichow`, run `uv tool update-shell` and open a new terminal. uv also names a second command, `kichoww`:
it is KiChow without a console window, for shortcuts on Windows.

Or connect your AI apps without opening the setup page:

```bash
kichow link
```

To install the newest state from GitHub instead (needs Git): `uv tool install git+https://github.com/Hydr0neFN/KiChow`.
From a local clone:

```bash
git clone https://github.com/Hydr0neFN/KiChow
cd KiChow
uv tool install .
```

## Claude Code plugin

Needs `uv` and Git on PATH (Claude Code gets the marketplace with Git; `uvx` runs the wheel from the GitHub release):

```bash
claude plugin marketplace add Hydr0neFN/KiChow
claude plugin install kichow@kichow
```

The plugin brings the KiChow MCP server and four design skills: `kicad-design`, `parts-sourcing`,
`design-review` and `fab-release`. Without the plugin:

```bash
claude mcp add kichow -s user -- kichow serve
```

Pick one: if `kichow link` already registered KiChow with Claude Code, every tool would be listed twice
(`kichow doctor` warns). Keep the plugin and run `kichow uninstall --client claude-code`, or skip the plugin.

## Other AI apps

After `uv tool install kichow`, run `kichow link` or paste the entry yourself:

| App | File | Entry |
|---|---|---|
| Cursor | `~/.cursor/mcp.json` | `{"mcpServers": {"kichow": {"command": "kichow", "args": ["serve"]}}}` |
| Claude Desktop | Settings → Developer → Edit config | same as Cursor |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` | same as Cursor |
| VS Code | `.vscode/mcp.json` or *MCP: Open User Configuration* | `{"servers": {"kichow": {"type": "stdio", "command": "kichow", "args": ["serve"]}}}` |
| Codex | `~/.codex/config.toml` | `[mcp_servers.kichow]` with `command = "kichow"`, `args = ["serve"]`, `tool_timeout_sec = 600` |
| Anything else | its MCP settings | command `kichow`, args `["serve"]`, transport stdio |

GUI apps sometimes do not inherit PATH; `kichow link` writes the absolute path to `kichow` for you.

## Updating and migrating

To update an existing installation:

```bash
uv tool upgrade kichow
```

With KiChow-Setup.exe, download the file again and open it: it updates or repairs the version that it finds. `kichow update` shows the newest version and the step for your
installation. Close your AI apps first, they keep the old version running.

An installation from GitHub (the way before 1.2.2) stays with GitHub. To change it to the releases on PyPI, run
`uv tool install --upgrade kichow` once.

**You had kicad-intent-mcp or Copper before?** KiChow installs next to it and leaves its files alone. With both <!-- old name: Copper -->
connected, your AI sees each tool twice (`kichow doctor` says so). Remove the one that you no longer use:

```bash
uv tool uninstall copper-kicad     # old name
claude mcp remove copper -s user   # Claude Code
```

In other apps, delete the server `copper` from the file in the [table above](#other-ai-apps). The Claude Code plugin goes
with `claude plugin uninstall copper@copper`. <!-- old name -->

Projects need no change. KiChow keeps its own settings in `~/.kichow`. To take yours along, copy `config.json`,
`parts.csv` and the folder `fabs` there from `~/.copper`, if you have them. <!-- old name -->
The autorouter in `~/.copper/tools` is found and used without a second download. <!-- old name -->

## Setup and linking

`kichow setup` opens a setup page in your browser. The page runs on your own computer, loads nothing from the
internet, and has six steps:

1. **KiCad**: the version it found, or what to do if KiCad is missing or is only KiCad 9.
2. **Your KiCad setup**: what to bring along from it (see below).
3. **AI apps**: the apps it found, connected in one click.
4. **GitHub**: optional.
5. **Autorouter**: the optional Freerouting download.
6. **Try it**: a test call that starts KiChow the way your AI app will, then a first prompt to copy.

Without a desktop, or with `kichow setup --tty`, the same questions are asked in the terminal. It asks before each
change; `kichow setup --yes` asks nothing and changes nothing in KiCad's own settings. The page works with the
keyboard alone (Alt+← / Alt+→ move between steps) and with screen readers.

**Try it first, on a throw-away folder.** `kichow setup --demo` runs the whole flow against a new temporary folder
that holds sample AI apps and KiCad 9 settings, so you can click through every step. No AI app, KiCad setting or
token on your computer is touched. Paths on screen read as a generic home such as `C:\Users\you`. `--demo DIR`
uses a folder of your choice. The same flag works for `kichow link`, `kichow install`, `kichow uninstall`,
`kichow doctor`, `kichow status` and `kichow config`. In demo mode, the Freerouting download is switched off, tools
such as `claude`, `gh` and `code` are never run, and a GitHub link is held in memory only.

**Already use KiCad?** Setup shows what you have and asks about each item: libraries (including your own), path
variables, colour themes, hotkeys, plugins, recent projects, design rules, and KiCad's scripting API. With
settings from an older KiCad it offers to copy them across; the old files are only read. Every file that changes
is backed up first. `kichow setup --undo` puts back the files that KiCad setup, the API switch and the library repair
changed; the entries in the AI apps go with `kichow uninstall`.

```bash
kichow link                  # every AI app on this computer, connected or not; one answer connects them all
kichow link --verify         # start KiChow the way each app would and check that it answers
kichow link cursor           # one app (claude-desktop, claude-code, codex, cursor, vscode, windsurf, zed, gemini, copilot-cli)
kichow link github           # optional
kichow link --unlink cursor
```

Each settings file KiChow touches is backed up once as `*.kichow-backup`, and KiChow's entry is merged in, so
your other servers, comments and formatting stay. KiChow never asks for a password and does not link AI-vendor
accounts: each app keeps its own login.

## Troubleshooting

```bash
kichow doctor          # green/red checks with the exact fix for each problem
kichow status          # version, KiCad, and which apps KiChow is registered with
kichow install --client claude-desktop --dry-run   # show the config change without writing it
kichow config --client generic                     # plain stdio JSON for any other MCP client
```

| Symptom | Fix |
|---|---|
| Claude Desktop doesn't show KiChow | Quit Claude Desktop from the tray icon and reopen it. |
| *KiCad was not found* | Install KiCad 10, or set `COPPER_KICAD_CLI` to the path of `kicad-cli`. |
| Codex times out on routing or exports | `kichow install --client codex` sets `tool_timeout_sec = 600` and `startup_timeout_sec = 60`. |
| Schematic edits are refused: *SCHEMATIC_OPEN* | Save and close the Schematic Editor (KiCad has no live schematic API), or use `while_open="revert"` and File → Revert. |
| An AI app shows no KiChow tools | `kichow link --verify` names the step that fails; `kichow link <app>` rewrites the entry. Restart the app. |
| Autorouting is unavailable | `kichow freerouting --install` downloads Freerouting and a Java runtime (about 120 MB, once). |
| Just upgraded KiCad | Run `kichow setup`: it finds the older version's settings and asks what to copy. |

## Uninstall

With KiChow-Setup.exe: Windows Settings → Apps → KiChow → Uninstall. With uv or pipx, on every system (Windows does not list KiChow under Apps then):

```bash
kichow uninstall --all    # shows what goes and asks first; --dry-run only shows
```

It puts back what `kichow setup` changed in KiCad, takes KiChow out of your AI apps, stops the KiChow that they run,
deletes its sign-ins and data, and removes the program. The download cache of uv stays, because uv shares
it between programs: `uv cache clean` empties it.

What stays: your projects (`.copper/` in a project holds your checkpoints and chats), your own files in `~/.kichow` <!-- old name -->
(`parts.csv`, `parts.json`, `fabs/`, `config.json`; `--delete-my-data` deletes them too), and each file that you
changed after KiChow: it is named, with its backup. `--keep-kicad-settings` keeps the settings copied from an older
KiCad.

The plugin of Claude Code goes with `claude plugin uninstall kichow@kichow && claude plugin marketplace remove kichow`.

Only the AI apps: `kichow uninstall`. It also removes the backup of a settings file. When you changed
the file since, it keeps the backup and shows its path. KiChow and its data stay.
