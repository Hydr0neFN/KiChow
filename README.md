<p align="center">
  <img src="docs/media/kichow.gif" width="840" alt="A dark garage. The headlight of a race car lights up, and its beam makes the traces of a circuit board shine.">
</p>

# KiChow

[![ci](https://github.com/Hydr0neFN/KiChow/actions/workflows/ci.yml/badge.svg)](https://github.com/Hydr0neFN/KiChow/actions/workflows/ci.yml)
[![kicad-matrix](https://github.com/Hydr0neFN/KiChow/actions/workflows/kicad-matrix.yml/badge.svg)](https://github.com/Hydr0neFN/KiChow/actions/workflows/kicad-matrix.yml)

KiChow lets an AI draw KiCad schematics that people can read, and lay out the board from the same design intent. Use it as a
command line tool or as a local MCP server.

| 1. What an agent draws first | 2. After `sch_tidy`: same netlist |
|---|---|
| ![raw sheet](docs/media/sheet-raw.png) | ![tidied sheet](docs/media/intent-with.png) |
| **3. The board, placed and routed** | **4. The same board in 3D** |
| ![board](docs/media/board-2d.png) | ![board in 3D](docs/media/board-3d.png) |

Nobody moved a part or drew a track by hand. KiCad 10.0.8 reports 0 ERC errors, 0 DRC errors and 0 unrouted connections on
this board (2 warnings: one track stub, one symbol that differs from the library copy). Open the files yourself:
[`examples/rs485-node`](examples/rs485-node). The board has not been made at a factory, and its parts have no order numbers yet.

KiChow builds on [copper-kicad-mcp](https://github.com/claynicholson/copper-kicad-mcp) by Clay Nicholson. Net-based schematic
edits, LCSC parts, placement, routing, ERC, DRC, renders and fab files come from there. [What KiChow adds](#what-kichow-adds) is
what the drawings and boards lacked.

Does the circuit work? [KiSpice](https://github.com/Hydr0neFN/KiSpice), the sister project, gives power to the same KiCad project,
simulates it and helps to debug the real board.

## Install

First install [KiCad 10](https://www.kicad.org/download/) and your AI app (Claude, Cursor, Codex, VS Code and others).

**Windows:** download [KiChow-Setup.exe](https://github.com/Hydr0neFN/KiChow/releases/latest/download/KiChow-Setup.exe) and open it.
It connects the AI apps that it finds. Windows can show "Windows protected your PC", because the file has no paid signature:
choose **More info**, then **Run anyway**.

**macOS and Linux:** install [uv](https://docs.astral.sh/uv/getting-started/installation/), a small program that installs Python tools. Then:

```sh
uv tool install kichow
kichow setup
```

`kichow setup` opens a page in your browser that checks KiCad and connects your AI apps. If the terminal does not find `kichow`, run
`uv tool update-shell` and open a new terminal. These commands work on Windows too.

Then open your AI app again and ask it, for example: "Use KiChow to draw a 5 V to 3.3 V regulator in KiCad".

| Later | Windows with KiChow-Setup.exe | macOS, Linux, or installed with uv |
|---|---|---|
| Something does not work | Start menu → KiChow doctor | `kichow doctor` |
| Update or repair | download KiChow-Setup.exe again and open it: it finds your version | `uv tool upgrade kichow` |
| Remove | Settings → Apps → KiChow → Uninstall | `kichow uninstall --all` |

[docs/INSTALL.md](docs/INSTALL.md) has the Claude Code plugin, the setup page and the entries for other apps.

**You had kicad-intent-mcp or Copper before?** KiChow installs next to it and leaves its files alone. With both connected, your
AI sees each tool twice, so remove the one that you no longer use:

```sh
uv tool uninstall copper-kicad
claude mcp remove copper -s user     # in other apps: delete the server "copper"
```

Projects need no change. KiChow keeps its own settings in `~/.kichow`: copy `config.json`, `parts.csv` and `fabs/` from
`~/.copper` if you have them.

## Command line or MCP

Both run the same tools on your own computer.

- **Command line:** `kichow tool` lists the tools, `kichow tool verify --help-tool` prints a manual, and
  `kichow tool verify project=path/to/project` runs one. Tool calls write JSON to stdout: exit `0` on success or `1`
  on a tool error. Unknown tools and CLI argument parsing errors exit `2` with plain text on stderr.
  Longer arguments come from a file (`@args.json`) or from stdin (`-`).
- **MCP:** `kichow serve` talks to the AI app that started it over stdin and stdout. It opens no network port, so other
  people and other computers cannot reach it.

The setup page and KiChow Canvas are web pages for your own browser. They listen on 127.0.0.1 only, and only while you use them.

## Does it need an outside server?

No. Drawing, layout, routing, ERC, DRC, renders and fab files all run on your computer with your own KiCad. This project has no
server and no account. Some features use the internet: part search and download, the one-time Freerouting download, and the
second look if you turn it on. [Privacy](#privacy) has the full list.

The AI is separate: if your AI app uses a cloud model, that app sends the model what the tools return, pictures included.

## What design intent changes

The same RS-485 node, laid out by the same engine. The netlist cannot say which of the 100 nF capacitors on +5V belongs to
which chip, so without intent C9 lands at the regulator, C1 at the connector, and the sensor U4 shows no capacitor. With one
`Serves` field per capacitor, C1 and C2 stand at the regulator's input and output, and C9 stands at U4. The connections are the same.

On this board the gain is in the drawing and in the check, not in the copper: without intent every chip also gets a 100 nF
capacitor beside it, only with another number. With intent, the `intent` tool can measure each one. Here all six stand within
2.5 mm of the pin they serve.

| Without `Serves` fields | With `Serves` fields |
|---|---|
| ![without](docs/media/intent-without.png) | ![with](docs/media/intent-with.png) |

## What KiChow adds

- **Design intent.** ERC, DRC and the netlist cannot tell which chip a 100 nF capacitor on +5V belongs to. A symbol field can:
  `Serves = "U1.VIN"`, or `"U1.VIN <=3mm"` with a limit. The sheet layout draws the part at that pin and board placement
  puts it there. The `intent` tool checks the statements, measures the distance on the board, and proposes missing ones.
  When a hand-drawn sheet is laid out again, what it shows about its capacitors is recorded first.
- **Sheets that read better.** Driven connectors are titled OUTPUT and not POWER INPUT, mounting holes stand in their own
  column, and a net name is not printed twice because two labels have different arrows.
- **Silkscreen that names the right part.** A reference that stands nearer to another part is moved. If there is no room it is
  reported as `SILK_MISLEADING`.
- **Measured fab check.** `verify(what=['fab'])` measures real board geometry against the active fab profile's published `capabilities` limits (and `fab_export` warns on failures).
- **An optional second look.** A small decision model checks close-ups of the sheet for overlaps and loose parts. It is off by
  default, it only advises, and nothing needs it. The model used and measured here is Google's `gemini-decision-2`, with your own
  API key ([setup](docs/CONFIG.md#second-look)).

### Versions

| Version | What it added |
|---|---|
| [1.2.9](https://github.com/Hydr0neFN/KiChow/releases/tag/v1.2.9), the latest | KiChow-Setup.exe clears what an older version left, and puts the older version back when an update fails |
| [1.2.8](https://github.com/Hydr0neFN/KiChow/releases/tag/v1.2.8) | KiChow-Setup.exe finds an installed version and updates or repairs it with one click |
| [1.2.7](https://github.com/Hydr0neFN/KiChow/releases/tag/v1.2.7) | KiChow-Setup.exe for Windows: install with a few clicks, remove in Settings → Apps. `kichow update` names the newest version and how to get it |
| [1.2.6](https://github.com/Hydr0neFN/KiChow/releases/tag/v1.2.6) | repairs for slow and broken connections: searches ask again, and downloads go on where they stopped. Clearer messages from `kichow setup` and `kichow doctor` |
| [1.2.5](https://github.com/Hydr0neFN/KiChow/releases/tag/v1.2.5) | `parts_import` warns when the pads of a footprint are too near its holes. Repairs: dead track ends after the router, ground pads that the pour left open, near values and oscillators in the parts search |
| [1.2.4](https://github.com/Hydr0neFN/KiChow/releases/tag/v1.2.4) | security: KiChow runs no program and no Python module of the project folder. About 70 repairs after tests with users played by AI agents |
| [1.2.3](https://github.com/Hydr0neFN/KiChow/releases/tag/v1.2.3) | `kichow uninstall --all` removes KiChow in one step. Repair: on Linux, the tools for the board work when KiChow starts through `uvx`, as the plugins do |
| [1.2.2](https://github.com/Hydr0neFN/KiChow/releases/tag/v1.2.2) | KiChow is on PyPI: `uv tool install kichow`, without Git. The tools are those of 1.2.1 |
| [1.2.1](https://github.com/Hydr0neFN/KiChow/releases/tag/v1.2.1) | repairs: KiCad 10.0.7 and later dropped the board note of KiChow at each save, and the chat in KiCad could lose its last answer |
| [1.2.0](https://github.com/Hydr0neFN/KiChow/releases/tag/v1.2.0), the first of KiChow | everything in the list above, the advice on EMC (`design_review`), and each tool as a command (`kichow tool`) |
| 1.1.1 and older | Copper for KiCad, the base of KiChow <!-- old name --> |

The [changelog](CHANGELOG.md) has the details of each version.

### How good is the second look?

Measured on the sheets of 10 public designs, each with 4 faults put in on purpose (text on text, part on part, a wire through a
part, a part off its wire). Every fault was then looked for in the close-ups that show it.

| | Google `gemini-decision-2` |
|---|---|
| Fault found and named correctly | 38 of 40 |
| Fault flagged under any name | 39 of 40 |
| Good close-ups flagged by mistake | 1 of 97 |
| Time per sheet (median) | about 15 s |

The faults are synthetic, so expect lower numbers on real mistakes. If you use your own server, measure it before you trust it.

## What it does

Ask for something like "Design a USB-C powered ESP32-C3 board with a status LED, 30 x 40 mm". Your AI then works
through it the way an engineer would:

- It connects pins to nets by name (`U1.PA9 → USB_DP`), never by coordinates.
- It searches LCSC/JLCPCB for real parts (Basic parts first, live stock) and imports each part's symbol and
  footprint, plus its 3D model when EasyEDA has one.
- KiCad's ERC and DRC re-run after every change, and each finding comes with a ready fix.
- It places parts and routes the board: a staged router with length matching, differential pairs and width
  classes, copper pours, and Freerouting.
- It looks at its work: schematic, layer and ray-traced 3D renders go back to the model.
- It writes Gerbers, drill, BOM and placement files for JLCPCB (or PCBWay, OSH Park, generic), zipped.

The server has 33 tools and works with any MCP app and any model. The model is your AI app's.

### What is tested where

- **Linux, KiCad 10.0.9 and 10.0.6:** CI runs all 62 test files in the official KiCad images for every pull request and every
  change of `main`: drawing, placement, routing, ERC and DRC. Some tests need board files that are not in this repository, and
  skip. KiCad 9 can only view and check a project ([versions](docs/COMPATIBILITY.md)).
- **macOS, KiCad 10.0.8:** the example board above was made there. The full suite is not part of CI on macOS. In the last full run
  (2026-12-22), 132 of about 1,380 tests failed on the test machine, many of them because KiCad's demo projects were not installed.
- **Windows:** no KiCad is installed in CI, so drawing and routing on Windows are not tested yet. CI installs the package, starts the
  command and runs the intent, second-look and MCP protocol tests, on macOS too. It also installs, uses and removes KiChow-Setup.exe. Reports are welcome.
- **Not tested:** a board made at a factory, and whether tracks are wide enough for their current. Check both yourself.

## Docs

[Install](docs/INSTALL.md) · [Configuration](docs/CONFIG.md) · [Parts providers](docs/PROVIDERS.md) · [Fab profiles](docs/FAB_PROFILES.md) ·
[KiCad compatibility](docs/COMPATIBILITY.md) · [Architecture](docs/ARCHITECTURE.md) · [Changelog](CHANGELOG.md)

## Privacy

KiChow runs on your machine and has no telemetry. Your AI app may send tool results to its own model. KiChow itself goes online only to:

- send pictures of a schematic to Google (`gemini-decision-2`) or to a server you name, if you turn on the second look (off by default)
- search and download parts: LCSC, JLCPCB and EasyEDA, with the jlcsearch.tscircuit.com mirror as a fallback
- check for a newer KiCad (gitlab.com) during `setup`, `doctor` and `status`; `COPPER_NO_UPDATE_CHECK=1` turns only this check off
- ask pypi.org for the newest KiChow, only when you run `kichow update`
- unless run with `--offline`, `doctor` probes JLCPCB, EasyEDA and the `jlcsearch.tscircuit.com` mirror when LCSC is enabled
- download Freerouting and a Java runtime (Eclipse Temurin) from GitHub, about 120 MB once, when you ask for autorouting
- sign in to GitHub, if you link it without the GitHub CLI

Every project KiChow creates or edits gets one text variable in its `.kicad_pro`: `COPPER_MCP` = the KiChow
version, e.g. `1.2.9`. It records only that the tool was used, nothing about you or the design. It shows nowhere on
the sheet or board unless you put `${COPPER_MCP}` in a text item, and you can delete it in KiCad's
Schematic Setup ▸ Text Variables (KiChow writes it again the next time it edits the project). While the project
is open in KiCad it is left alone, because the editor's next save would overwrite it; the next
edit with the project closed adds it.

Apart from the second look, the MCP server and CLI never call a model. The package also holds `copper_kicad.agent`, a chat sidecar for
Copper's separate desktop app; nothing in the server or CLI starts it.

## Names that stay

The Python package `copper_kicad`, the tools `copper_status` and `copper_help`, the folder `.copper` in a project and the
`COPPER_...` variables keep their names. Projects from Copper work without a change, and new versions of Copper can be merged.

## License

[Apache-2.0](LICENSE), copyright 2026 Hydr0neFN. The code from Copper stays under its [MIT license](LICENSES/MIT-copper-kicad-mcp.txt),
copyright 2026 Clay Nicholson. See [NOTICE](NOTICE). Not affiliated with Copper, KiCad, LCSC, JLCPCB or any other vendor named here.
