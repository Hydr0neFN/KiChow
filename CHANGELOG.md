# Changelog

All notable changes to KiChow are documented here. The entries from "Unreleased" down are those of Copper for KiCad 1.1.1, the
version that KiChow started from. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [KiChow 1.2.9] - 2027-01-02

### Added

- KiChow-Setup.exe removes what an older version left: its program files, its packages, its private Python, and older routers and Java runtimes.
  It also takes over a KiChow from `pipx`, as it does for `uv`. Your settings, parts, projects and sign-ins stay.

### Changed

- When an update fails, KiChow-Setup.exe puts the older version back, so your AI apps keep a KiChow that works.

## [KiChow 1.2.8] - 2027-01-02

### Added

- KiChow-Setup.exe looks for an installed KiChow and tests if it starts. It offers to update an older version or to repair a broken one with
  one click, and it asks before it replaces a newer one. Your settings stay, and an AI app that you disconnected stays disconnected.
- A KiChow from `uv tool install` becomes the Windows app: Setup moves its AI apps to the new copy and removes the old one. An installation from
  a source folder stays.

## [KiChow 1.2.7] - 2027-01-01

### Added

- `KiChow-Setup.exe` for Windows is part of the release. It installs KiChow without a terminal, Python or uv, and Windows lists KiChow
  in Settings → Apps, where you remove it. CI installs, uses, updates and removes it on a clean Windows.
- `kichow update` shows the newest version and the step that updates your kind of installation. It changes nothing.

### Changed

- The install part of the README starts with the download for Windows, and it names how to update and how to remove KiChow.
- `kichow doctor` and `kichow status` propose `kichow link`, as the README does. Before, they proposed `kichow install --client`.

### Fixed

- `kichow doctor` without KiCad no longer reports a missing Python of KiCad.
- `kichow uninstall --all` says that the download cache of uv stays, and how to empty it.
- The uninstaller for Windows gives back the user's PATH exactly. Before, it dropped a `;` at the end.

## [KiChow 1.2.6] - 2027-01-01

### Fixed

- A parts search or an import asks again when the answer of a server breaks off half-way. Before, one cut answer gave an
  empty result.
- When a parts server did not answer, an empty `parts_search` says so and tells you to try again. Before, it told you to
  write the query in other words.
- The download of Java and Freerouting goes on from the last byte when the connection breaks off.
- `kichow setup` no longer writes an empty library table when the default table of KiCad is missing. It says so, and an import
  that you named and that failed gives exit code 1.
- On Linux, KiChow finds the `python3` beside the `kicad-cli` that `COPPER_KICAD_CLI` names.
- No more footprint warning for a symbol whose filter names the library too, such as a pin header on `Conn_01x02`.
- An argument with a JSON mistake gives the place of the mistake. Before, the message was "must be array, got str".
- `kichow doctor` without KiCad no longer proposes `kichow setup` and `kichow kicad-api enable`. Both need KiCad first.

## [KiChow 1.2.5] - 2027-01-01

### Added

- `parts_import` measures the gap between the pads and the holes of the footprint. It gives a warning with the pads, the
  gap and the limit when the footprint breaks the rule of the project. Before, only the DRC of the finished board showed it.

### Fixed

- `pcb_route` removes the dead track ends that the router leaves on finished nets, and cuts a track back to its last
  junction when it runs past it. Copper from before the call stays as it is.
- `parts_search` and placement by value say when a part only comes near the value ("5k" gives 4.99k). `parts_source_bom`
  does not assign such a part by itself; it shows the part as an option.
- A powered oscillator is no longer listed as a crystal, and "25MHz oscillator" finds oscillators.
- `parts_alternatives` finds the other memory sizes of a radio module (ESP32-C3-MINI-1-N4 and -H4).
- Imported capacitors, crystals and other passive parts get passive pins.
- `parts_source_bom(boards=0)` and a negative `min_stock` give an error. They were accepted without a message.
- `pcb_route` with only ignored nets open (a ground that waits for the pour) says that there is nothing to route. Before,
  it failed with "Freerouting produced no session file".
- `pcb_pour` finds the place for the via in a narrow island of the pour. Before, a ground pad between tracks could stay
  open although there was room.
- The fab data of a board without tracks no longer show a minimum track width of 2147 mm.

## [KiChow 1.2.4] - 2027-01-01

### Security

- An AI app starts KiChow in the project folder, and a downloaded project is the work of another person. KiChow and its
  npm launcher now do not run these things of the project:
  - a program: `gh.bat` or `tasklist.exe` in the folder (Windows looks there before the PATH), the `node_modules/.bin`
    of the project, or a program in a PATH entry that is not a full path;
  - a Python module: a `json.py` or `pcbnew.py` in the folder, also through an empty or relative entry of PYTHONPATH,
    and also through the text variables of the `.kicad_pro` in the pcbnew worker;
  - the settings and hooks of the project in a Claude Code that KiChow starts.
- If you use KiChow through npx, run `npx -y kichow link` one time from your home folder. `kichow doctor` shows a warning
  when an entry starts `npx`.
- Run `kichow link` one time when the entry of KiChow in your AI app starts with `python -m copper_kicad`.
- Not repaired: `npx` first runs the `kichow` of the current folder. KiChow cannot prevent this.
- Not repaired: an empty or relative entry of your own PYTHONPATH acts before KiChow starts, when your AI app starts
  Python itself. Remove such an entry.

### Changed

- `sch_apply`: `set_field` with the field `dnp` sets the DNP mark of KiCad (`yes` or `no`). A field of your own with the name
  `dnp` no longer counts as this mark.
- `sch_apply` warns when a footprint does not match the footprint filters of the symbol, when a swap keeps the number of a
  connected pin but changes its name (BC547 to 2N3904), and when the sheet that it changes is used more than once.
- `kichow render --view bottom` draws the bottom side also without `--3d`. `front` and `iso_bottom` say that they need `--3d`.
- A part text without a clear value no longer becomes a guessed resistor (`AMS1117-3.3 0402`), and `resistor 0603` no longer
  takes a part with some value.
- `project_open` says when the project has an older KiCad format, before the first edit changes the format (`format.note`).
- `kichow uninstall` and its docs say which backups go away and which stay.
- README: which network calls `status` and `doctor` make, exit code 1 against 2, and an entry for an AI app that works without
  `kichow` on the PATH. The fab page gives the correct PCBWay header.

### Fixed

- `sch_apply` lets KiCad check a schematic before it replaces your file. When KiCad refuses it, your file stays as it was.
- `sch_apply` refuses an empty field name, and a reference with a space, a quote or a parenthesis.
- `rename_net` can change only the case of a net name. The netlist check follows a new name in the same call and also checks
  pins that were already on the net.
- `pcb_setup` changes the design rules only after the board accepted the other changes. It refuses a rectangle outside 5 to
  1000 mm and points outside the range of KiCad.
- `sch_apply` says why automatic placement took a larger page.
- macOS: the local pages of KiChow start at once also when the name service of the network is slow.
- `10k 0603 1 %`, `10k 1/4W` and `10k 100 mW` keep the value 10k. Before, the tolerance or the power replaced it.
- `pcb_edit` refuses a track width of zero or less and a via whose drill is not smaller than its size. Before, it saved them or
  took the default.
- Vias of the plane fan-out and of the pour repair no longer drill into a solder pad, also not into a pad of the same net.
  Thermal vias in a large exposed pad stay possible.
- `kichow status` shows a KiCad that is installed but cannot run, with the repair. Before, it showed a green mark.
- `kichow setup --demo` no longer asks for Freerouting and no longer tries to download it.
- `kichow uninstall --dry-run` also lists the old backup files that the real run removes.
- `kichow tool` gives `board_build` 100 s for one call. The limits in the AI apps do not change.
- `copper_status` and `project_summary` show a wrong `second_look` setting before the first use.
- `design_review` answers a wrong `rail_volts` with `BAD_ARGUMENT` and an example.
- An unconnected pair of pads with the same number no longer gets the advice to route the pad to itself.
- Files of KiCad 5 to 8 are named with their own version. Before, KiChow called them files of KiCad 9.
- Fab check: the limit for plugged vias is compared with the hole, not with the outer diameter. The `via_in_pad` row counts pads.
- An empty or missing `HOME` on Linux gives the advice to set `HOME`, not to install KiCad again.
- A `COPPER_KICAD_CLI` that points to a missing file is refused with `KICAD_CLI_BROKEN`. Before, KiChow took another KiCad.
- `export` refuses to replace a file outside its own folder without `overwrite=true`. It never replaces a design file.
- Two edits of one project at the same time: the second `sch_apply` stops with `PROJECT_BUSY`. Before, one edit was lost.
- `checkpoint(action='restore')` refuses links and paths outside the project, and no longer changes the `.kicad_pro` after it.
- `project_open` refuses an empty path, and a project of KiCad 5 or 6 with `LEGACY_PROJECT` and what to do.
- `pcb_setup`, `pcb_pour` and `pcb_place` refuse wrong sizes, positions and angles before they change the board.
- `fab_export` reads a relative `out_dir` from the project folder, and names parts with pads of both kinds for the assembly.
- `board_build` no longer calls a board without pads ready for the fab.
- `pcb_route` with `nets` leaves the silkscreen as it was. Without `nets` it lists the references that it moved, shrank or hid.
- Plane fan-out takes the track and via sizes of the net class. `reduced_escapes` lists the pads that got smaller ones.
- Boards of KiCad 7: `project_open`, `project_summary` and the checkpoint comparison count footprints, tracks and vias correctly.
- `sch_read(query='unconnected')` lists pins alone on a named net separately (`single_pin_nets`).
- A sub-sheet is protected when its root sheet is open in KiCad, and the message names the root. Another design in the same folder
  no longer blocks the edit.
- `design_review` no longer proposes a ceramic capacitor for each regulator. It asks for the value and ESR of the data sheet.
- Footprints from EasyEDA: arcs turn the right way. Before, a rounded outline could become much too large.
- `parts_alternatives` keeps the tolerance, the load capacitance of a crystal and the current rating.
- `parts_source_bom` lists unknown part numbers as a risk, and says when stock and prices are not live.
- `verify` names the part and its position for silkscreen findings, asks for a look at the DRC warnings before `fab_export`, and
  gives repairs that can work when the two pads belong to one footprint.
- `kichow serve` ends cleanly when the AI app closes the connection. One answer with a broken character
  no longer stops the later answers.
- A checkpoint refuses a `.copper` folder that is a link to another folder. Before, a downloaded project with such a link could
  make KiChow delete folders outside the project.
- Two board edits of one project at the same time wait for each other, also an edit and a router. Before, one of them could be lost.
- `pcb_setup` keeps what KiCad saved in the `.kicad_pro` while the board was changed.

## [KiChow 1.2.3] - 2026-12-27

### Added

- `kichow uninstall --all` removes KiChow in one step: its changes in KiCad, its entries in the AI apps, its sign-ins,
  its data and the program. It shows what goes and asks first. Your projects and your own files stay.

### Fixed

- Linux: the tools for the board work when KiChow starts through `uvx`, as the plugins for Claude Code and Codex do, or in a
  virtual environment. KiChow took the first `python3` on the PATH, and that one does not see the `pcbnew` of KiCad
  (`NO_PCBNEW`). It now takes the `python3` that has it.
- `kichow uninstall` gives an AI app's settings file back byte for byte when you did not change it since, and deletes
  its backup. Before, a blank line or a comma could be lost.
- `kichow uninstall` no longer leaves an empty `clients.json` and an empty `~/.kichow` behind.
- `kichow uninstall --purge` also deletes the chat, agent and runtime folders in `~/.kichow`.
- The uninstaller of Setup.exe and of the portable zip removes all of KiChow, not only the entries in the AI apps.
- `kichow setup --undo` also takes back a repair of the library tables and the switch of the KiCad API. Each run takes back one
  change.
- Turning the KiCad API off after KiChow turned it on leaves `kicad_common.json` as it was.
- The repair of the library tables names the rows that it drops, and a second repair keeps your first `*.kichow-backup`.
- The accounts, usage, chats and host files of KiChow are in `~/.kichow`. Before, they were in the folder of Copper for KiCad
  (`~/.copper`); KiChow moves its own files once. When Copper uses that folder too, nothing in it changes.
- Freerouting no longer leaves files in the temporary folder of the system.
- The one-line installers work: a release now carries `SHA256SUMS.txt`, and they refuse a wheel without it. `install.ps1` deletes
  its temporary folder also when a check fails.

### Changed

- `kichow doctor` names the Python that cannot load `pcbnew`.

## [KiChow 1.2.2] - 2026-12-27

### Added

- KiChow is on [PyPI](https://pypi.org/project/kichow/): `uv tool install kichow`. Git is no longer needed. GitHub uploads each
  release there by itself.

### Changed

- The repair hints of `kichow doctor` and the one-click links for Cursor and VS Code use the package on PyPI. Entries that load
  KiChow from GitHub still count as entries of KiChow.
- The tools are those of 1.2.1.

## [KiChow 1.2.1] - 2026-12-25

### Fixed

- KiCad 10.0.7 and later: KiChow keeps its note in the board file (`COPPER_OUTLINE`: where the outline came from, the height
  limits of an enclosure, and whether KiChow placed all parts). KiCad drops it at each save since 10.0.7. A board that KiChow
  had sized was then scored like one the user drew, and after routing a reference without room on the silkscreen was never
  hidden. KiChow now writes the note back after each of its saves.
- The chat in KiCad: an answer is on the disk before the app hears that the turn is done. Before, a question that followed at
  once could go to the model without the last answer.
- The board tools work when the variable `PYTHONSAFEPATH` is set.

### Changed

- CI runs every test file on KiCad 10.0.x. Before, it ran 11 of 62.

## [KiChow 1.2.0] - 2026-12-25

Fork of Copper 1.1.1 (0c1b033), before this version named kicad-intent-mcp.

### Added

- `design_review(checks=['emc'])`: opt-in EMC layout and connector advice (signal lines without ESD parts, return-path gaps, dead ground pour, signal vias far from a ground return, long parallel runs, decoupling distance). Advice only, not a pass or fail; the board file is not written.
- Design intent: the symbol field `Serves`, the tool `intent`, and its use in sheet layout and board placement.
- `sch_second_look`: optional advice from a decision model (Google's `gemini-decision-2`), off by default. Only the user config can turn it on.
- `kichow tool`: every tool of the server from the shell, with JSON output and an exit code. No MCP client needed.
- Finding `SILK_MISLEADING`: a reference that stands nearer to another part.
- `sch_apply` connect: `shape` sets the arrow of a global or hierarchical label. Without it the arrow follows the pin types.
  When they do not tell the direction (GPIO, connector, passive part) the batch is refused with `LABEL_DIRECTION`.
- `verify(what=['fab'])`: measures real board geometry against optional published limits in a fab profile's `capabilities`
  key (`jlcpcb` populated from JLCPCB's capabilities page). Not in the default `verify()` set; `fab_export` runs it and
  adds failures as `fab_limits` warnings without blocking export. It refills zones in memory, checks spacing between
  tracks, vias, pads, zones and copper graphics, reports thin silk lines and holes over the drill range as advice, and
  skips copper weights the profile has no data for. A problem in the fab check does not lose the ERC and DRC results.
- `pcb_edit` op `silk_fix`: silkscreen text height, line width and pad distance to the fab profile's limits. Locked items
  are reported, not changed.
- Fab check row `antenna_copper`: copper inside the antenna area of an RF module (advice).
- `pcb_edit` op `prune_tracks`: removes unlocked tracks of the named nets that no pad needs, and lists them.
- The fab check also judges visible user fields of a footprint on the silkscreen.
- Fab check row `same_net_track_space`: also finds a slit of 0.5 mm or longer between two tracks of one net that enter
  the same pad or via.

### Changed

- Sheet layout: driven connectors are titled OUTPUT, mounting holes get their own block, unplaced small parts stand in one
  column, and one global name drawn with two arrow shapes is printed once.
- Tool catalogue: the short texts of `sch_tidy` and `fab_export` match their arguments again.
- License: Apache-2.0 for the additions; Copper's code stays under MIT.
- Name: the project, the Python distribution, the command and the MCP server are called KiChow (`kichow`). The Python package
  `copper_kicad`, the `copper_` tools, the project folder `.copper/` and the `COPPER_` variables keep their names. Projects and
  design rules that Copper wrote are still recognised.
- KiChow and Copper can be installed side by side. KiChow has its own command, server entry, settings folder (`~/.kichow`),
  backup files and login entries, and never changes those of Copper. `kichow doctor` says when an app has both. The router
  in `~/.copper/tools` is used, so there is no second download.
- New projects go to `Documents/KiChow` when no folder is given (before: `Documents/Copper`).
- Every install file installs KiChow. Nothing of KiChow is on npm.

### Fixed

- Two programs can download the router or its Java runtime at the same time (two AI apps, for example). Before, both wrote
  to one temporary file and the slower one failed, or it deleted the runtime that the faster one already used. A download
  or a copy that stops early no longer leaves half a file that looks ready, and what a killed one left is deleted after a day.
- The first autoroute without Java 25 works again. The Adoptium API that named the newest Java is offline since a break-in there
  on 2026-12-24. KiChow now downloads one fixed Java (Temurin 25.0.5.1+2, from GitHub) and compares it with the checksum in its
  own source. The router is checked the same way. A system without such a Java (32-bit ARM, RISC-V, FreeBSD) gets a message that
  says what to do. Before, it got the Java for x64.
- Autorouting works when the temporary folder has a space in its path. Freerouting takes a path apart at a space, so it
  did not find the board.
- `pcb_route` on a routed board keeps track pieces shorter than 5 µm. Freerouting leaves such pieces now and then. They
  crash its next run, so they stay out of its input file, but they were deleted from the board too.
- `kichow uninstall` keeps the comments next to its entry in the settings file of an AI app. A `config.toml` of Codex that
  starts with a byte-order mark is read right, and blank lines in a text of that file stay.
- JLCPCB profile: text height is at least 1.0 mm (was 0.8 mm) and the annular ring of a plated pad at least 0.18 mm on the
  standard rules (was 0.15 mm), as JLCPCB publishes for 2 layers. DRC let both pass before. The templates have the same numbers.
- Sheet layout: a global or hierarchical name stands at a wire end, at a corner or on a short branch. Before, the wire of
  a net in one piece could run through the text of the name (the pull-up of an I2C line, for example).
- Antenna keepout: a dev board such as the ESP32 DevKit gets one too, when its footprint has the text "ANTENNA". Its two
  ends are equally long, so the size alone did not tell which end is the antenna. A footprint with its own keepout gets
  no second one.
- `pcb_pour`: a pour fragment whose via only reaches another isolated fragment no longer counts as joined. The pour adds
  a via to the main copper, or `POUR_ISLAND` names the pad. Found on a real board with a boxed-in IC ground pin.
- Sheet layout: two parts on different sheets with the same reference no longer block the layout. The check gives them
  different references in its temporary copies, and the answer names them. Two on the sheet itself are still refused, and
  the message says how to fix it.
- Opening a project within 10 ms of another program's save no longer writes the `COPPER_MCP` marker to its `.kicad_pro`.
  Whether a call edited the project is now decided by comparing its files, not by time. Copper's own CI failed on this.

## [Unreleased]

### Added

- Provenance marker: after any tool call that changes a project's files, Copper sets the text variable
  `COPPER_MCP` = its version in the `.kicad_pro`. Read-only and refused calls, tools that never edit a design
  (focus, export, fab_export, library), shadow checkouts and projects open in KiCad or the app are left alone.
  Edits to sub-sheets in subfolders and to the project's own libraries count. Every other project setting is kept,
  non-ASCII text included. KiCad keeps text variables when it saves. Documented under
  Privacy in the README.
- `pcb_sync(eco=true)`: after a schematic change on a routed board, only the copper the change invalidated is
  ripped up (copper of nets that lost a pad, back to the nearest junction; vanished nets; other nets' copper that a
  swapped footprint's pads now collide with), then dangling copper on those nets is pruned. Returns `eco` with what was deleted, the open
  connections and the next call. Locked tracks and vias are never removed (`locked_kept`), and pruning only
  follows copper left hanging where something was removed (a via-in-pad or a stub elsewhere stays). `board_build()` takes this path on a board that already has tracks, and rips up
  the tracks that newly placed parts collide with.
- `pcb_route(nets=[...])` in auto mode routes only those nets: every other net's copper stays fixed as a keep-out.
  On a 106-part 4-layer board with 4 nets ripped, re-routing took 81 s, where the old full route took 196 s.
- Routing preflight: before Freerouting starts, `pcb_route` checks in about 1 s that every pad it has to connect
  has a way out at the fab's minimum track and clearance. A pad that is provably walled in stops the call with
  `ROUTE_PREFLIGHT_FAILED`, with the pads, hot spots and suggested moves, and nothing is written. `force=true`
  routes the rest anyway; `board_build()` does that itself and notes the walled pads. Congestion is only
  reported, under `preflight.congested`. With `clear_existing=true` and `nets=[...]`, only those nets' copper is
  deleted first; `nets` that are all also in `ignore_nets` is refused (`BAD_ARGUMENT`).
- `pcb_route(layer_policy="auto")`: when connections are still open after the main pass, each inner layer whose
  pours are all non-ground (a GND plane is never opened) becomes a signal layer for one more round on the leftover
  nets only. A whole-board pour on it is first shrunk to the convex hull of the pads, vias and tracks it has to
  reach. The round is kept only if fewer connections are left open and DRC errors do not go up; `planes_opened`
  says what was opened or shrunk. A round (or its finisher) that splits a pour net on the opened layer, even an
  ignored or frozen one, is discarded, and the report then describes the board that was kept. The default,
  `"planes_only"`, keeps the old behaviour.
- `pcb_pour(region=...)` limits a pour to `"auto"` (the hull of the net's copper on that layer), a rectangle
  `[x0,y0,x1,y1]` or a polygon, and `refs=[...]` limits it to the hull of those parts (`region_margin`, default 1 mm).
  `"auto"` takes each layer's own hull. A polygon with no area, or none inside the board, is refused before the
  net's existing pour is touched.
- The guided finisher now retries once with a targeted rip-up when it leaves connections open. It rips up the
  failed nets and the nets whose copper crosses their pins' escape regions: only nets that had no copper before
  the call (never ground, pour, frozen or big rail nets, and never tracks that were already on the board).
  The retry is kept only if fewer connections are left open and DRC errors do not go up; otherwise the previous
  board is restored. `finish_ripup=false` turns this off. Blocker labels such as 'track' or 'via' are never
  passed to the rip-up as net names.
- `design_review` datasheet rules (new checks `cap_voltage`, `tvs_clamp`, `ic_supply`, `joined_pins`,
  `mcu_pins`, on by default): capacitor voltage derating (1.5× ceramic, 1.25× electrolytic/tantalum; rating
  from Value, the LCSC record or the Samsung/Yageo/Murata MPN code), TVS stand-off below its rail or clamp above
  a protected IC's absolute maximum, IC supply pins outside the part's range, tact-switch pins joined inside the
  part placed on two nets (a permanent short), STM32 SWD/SWO pins shared with another function and STM32G4
  PB8/BOOT0 driven at reset. Every number lives in `review/data/electrical.json` with its datasheet source.
  A TVS clamp above an IC's absolute maximum is an error only when a TVS that still stands off the rail could
  clamp lower; otherwise (the usual 5 V / 3.3 V case) it is a note. Electrolytic EIA voltage codes (1V = 35 V)
  are decoded, negative rails keep their sign, and a bare crystal load-cap value ('22') is read as pF.
- `design_review(rail_volts={'VBUS_M': 24})`: voltages for rails whose name has none, remembered per project
  (values may be numbers or '24V' / '3V3'; anything else is a clear error). In the app they are kept with the real
  project, not the shadow checkout, so `sch_apply` and `verify(what=['review'])` there see them too.
- Datasheet rules also check U/IC parts that LCSC describes with the word "diode" (gate drivers with a bootstrap
  diode); `VBUS_24V`-style names keep their voltage; an SWD header wired with plain wires or pin-named nets, or an
  ESD array on SWDIO/SWCLK, no longer reads as a pin conflict; the TS-1187A rule matches its LCSC number exactly.
- `sch_apply` reports the same rules for the parts a call touched, under `electrical` (advisory; never blocks).
- `parts_search(queries=[...])`: several part searches in one call, run concurrently (at most 6 at a time).
  Each entry is a query string or an object with its own filters (`package`, `category`, `limit`, ...); the
  answer is keyed by query, and a failing query reports its own `error` without sinking the rest. `query`
  alone works as before.

### Changed

- `pcb_route` skips Freerouting's second ('continue') round when round 1 left fewer than 20 connections or made
  no progress, and hands the rest straight to the guided finisher. Each round writes its own
  `.copper/freerouting-round<N>.log`; `freerouting.log` is still the latest round's log.
- `pcb_edit` with `{"op":"delete","all_tracks":true}` on a routed board now warns (`ALL_TRACKS_DELETED`) and
  points to the ECO path.
- `parts_search` is faster. A bare C-number (`C25804`) is now one record lookup; before, it returned no
  results. A single exact part number (`STM32G431CBT6`) that JLC has in stock skips the jlcsearch
  supplement. A short C-number that is also a part number (`C1815`, `C945`) still finds the transistor by
  part number and names the LCSC part under `lcsc_code`; `LCSC C1815` asks for the code only.
  Independent live requests run side by side. Each source gets about 5 s, retries included.
  A host that times out or answers 5xx on two calls in a row is skipped for 10 minutes. Search answers are
  cached for 24 h under the Copper cache folder (empty answers 1 h), and stock older than an hour is labelled
  in `stock_note`.
  The per-host request spacing is now 0.25 s for JLC and 0.2 s for jlcsearch.
  Live check, 3 queries: about 5.5 s before, 2.8 s after one by one, 2.1 s as one batch.

### Fixed

- Placing a part by LCSC number (`sch_apply` `place`) no longer re-converts it: when the project's
  `copper-lcsc` library already holds a symbol stamped with that LCSC number, the symbol and its footprint
  are used as they are and nothing under `libs/` is rewritten, so a hand-corrected symbol, footprint or 3D
  model survives placement. Re-conversion stays one call away through `parts_import` (or `prefer='easyeda'`).
- `pcb_route`: a via that Freerouting gave a Power-class net with the smaller signal padstack no longer comes back
  with its class's larger drill, which left a 0.6/0.4 mm via with a 0.1 mm annular ring and a DRC error. On the
  106-part board, round 1 left 12 to 15 such errors. The via now keeps its padstack's drill
  (`via_drills_fixed` in the import result). When two padstacks share a diameter with different drills, the via
  is left as it is.
- `crystal_caps` now compares C1·C2/(C1+C2) + 3–5 pF stray with the crystal's load capacitance when known
  (`crystal_load_mismatch`), and a load cap on one terminal no longer turns a missing cap on the other into a note.
- Linux and macOS: Copper no longer overwrites a schematic, board, project or AI-app config file that is marked
  read-only. It now refuses with `WRITE_FAILED`, as it already did on Windows.
- Linux and macOS: editing a schematic or board no longer changes the file's permissions (a schematic used to
  end up readable only by its owner).
- Linux: Copper now also detects Claude Desktop from the community `claude-desktop` launcher, and
  `copper setup --demo` puts the demo Claude Desktop config where Copper looks for it on Linux and macOS.
- Linux and macOS: a client entry that starts Copper by a Windows-style path (`C:\...\copper.exe`) is now
  recognised as Copper.

## [1.1.1] — 2026-11-13

### Added

- `design_review(checks=['schematic_style'])`: drawing-style advice based on the KiCon talk on readable
  schematics. It runs only when asked for (not in the default `design_review` or in `verify(what=['review'])`),
  reads the saved sheets and returns its findings apart, under `style`, each with the `rule` id it comes from.
  It reports power symbols drawn sideways or upside down, four-way junctions, label pairs between neighbouring
  parts, generic rail names (`VCC`, `VDD`), rails without a voltage and current note, sheets without a
  standard-parts note, passives with no package, discrete transistors without the envelope circle,
  package-shaped or unfilled IC symbols, test points without an expected reading, unexplained floating inputs,
  multi-sheet designs without inter-sheet references or with circuitry on the root sheet, and crammed sheets.
  The wiring checks skip a sheet that is still exactly as Copper's layout engine drew it, and `sch_tidy()` is
  only offered as a fix where it can re-lay the sheet. No finding is an error, and no `fix` changes the
  netlist. `copper_help(tool='design_review')` lists the rules.

### Changed

- The `kicad-design` skill has a short list of drawing rules (flow, symbol direction, wires over label pairs,
  rail names that become power symbols, notes) and an example that applies as written; the `design-review`
  skill covers the new pass.
- New projects have inter-sheet references switched on.

### Fixed

- `sch_apply`: a pin-to-pin `wire` could run through another net's label stub and be joined to it, while the
  connectivity check still reported ok. The router now treats every wire end, label, junction and pin of another
  net as blocked and detours, or refuses with `NO_ROUTE` naming the net in the way. Before writing, `sch_apply`
  also compares KiCad's netlist of the sheet before and after the batch and refuses it (`NET_MERGE`, nothing
  written) if two nets were joined that the batch did not ask to join. This adds two netlist exports, run side
  by side: about 0.5-1 s per batch that wires, labels or moves on a large sheet. A `wire` given as `points`
  that joins two named nets now says so in a warning.
- `sch_apply`: a `label` on a pin that already has a wire goes on that wire instead of failing with `NO_ROOM`,
  at a point no other net's wire crosses. A `connect` whose straight stub spot is taken tries a short stub to the
  side.
- `sch_apply`: `move` re-draws the moved part's wires; a label on those wires is now moved back onto them. It used
  to be left behind, which split the net. As a backstop, a batch is refused (`NET_SPLIT`, nothing written) if
  KiCad's netlist shows a net split in two that none of its `delete`, `disconnect`, `rename_net` or `swap` ops
  touches.
- `sch_apply`: a pin-to-pin `wire` is never drawn as a diagonal; when no orthogonal route is clean it is refused
  with `NO_ROUTE`. A `label` placed at coordinates where two separate wires cross gets a warning that it joins them.
  Wire runs are traced the way KiCad joins them: a wire end on the middle of another wire joins it only at a
  junction.

## [1.1.0] — 2026-11-12

What is new since 1.0.0, in short:

- **Router v2 is the default.** `pcb_route_guided` now routes in stages (power first, fine-pitch fan-out,
  corridors, detail search, repair, polish) with KiCad's own DRC as the judge. The old single-pass router is
  still there as `engine: "guided"`.
- **Length matching, differential pairs and width classes.** Length-matched groups get tuned with chamfered
  serpentines; differential pairs are routed as coupled lanes with skew compensation; per-layer widths and
  impedance classes are honoured; keep-short nets stay short. Constraints come from the plan or from KiCad's
  own rules and net classes, and every result reports what was met and what was not.
- **Cleaner schematics.** `sch_tidy` draws in the new `pro2` style by default: standard drawings for common
  circuits (regulators, op-amp loops, crystals, LED chains, dividers), signal-flow columns and design notes.
  Nothing is written unless KiCad's netlist stays identical.
- **KiCad's own symbols first.** Placing an LCSC part uses a stock KiCad symbol whenever it passes a
  pin-by-pin check against the supplier's pin data; otherwise the imported one.
- **Better parts.** `parts_search` finds long-tail parts by description, flags partial matches and lists
  out-of-stock hits separately. `fab_export` checks live stock for every BOM part and spells out JLC
  assembly fees.
- **Board details.** Locked footprints (`lock` / `unlock`), footprint Edge.Cuts graphics moved out of the
  board outline on import, fewer false decoupling warnings in `design_review`.
- **Easier to install.** New npm launcher: `npx -y copper-kicad` runs the server on KiCad's own Python, so any
  MCP client can start Copper without installing Python. The Claude Code / Codex plugin uses it too. The
  one-line installers now install the wheel from the GitHub release (checksum-verified). The project lives at
  `github.com/claynicholson/copper-kicad-mcp`; there is no PyPI package.
- **Setup speaks npx.** Started through `npx -y copper-kicad`, every hint in the terminal and on the setup page
  names `npx -y copper-kicad <command>` instead of a `copper` command that is not on PATH, and
  `npx -y copper-kicad setup --demo` keeps the launcher's own files in a temporary folder too. The autorouter
  download is given as about 120 MB everywhere (Java ~60 MB + Freerouting ~60 MB, measured).
- **Plainer look.** The README leads with the release video (`copper-release.mp4`, a release asset), the
  Windows installer's side panel and header are drawn from the RP2040 Macropad's own `.kicad_pcb` with no
  text, and the quick-start page, icons and share card are light and plain.

### Details

- `fab_export` (JLCPCB): removed a rotation rule that turned the HRO TYPE-C-31-M-12 USB-C receptacle 180° in the
  placement file, so JLC would have placed it facing into the board.

- `pcb_route_guided` / `pcb_route_plan`, **fixes after a second independent verification**:
  - **A board with existing copper routes the same whatever order KiCad saved its footprints in.** The board
    model renumbers KiCad's connectivity clusters and wrote the new numbers back into the board extract it was
    built from. The router builds several models from one extract, and from the second on, existing tracks and
    vias were matched to the wrong cluster or to none. Depending on the file order (KiCad saves by UUID, so it
    differs from build to build of the same design) a locked track then counted as the copper of the pad at its
    far end: the router joined the near pad to it with a useless loop, left the far pad open and reported 23/24
    with an empty `failed`. The extract is no longer altered; the same board in three file orders now routes to
    the same copper, 24/24.
  - **Measuring a routed board never proposes copper for a pad that is connected.** Same cause: on the routed
    4-layer bench board `cons_mixed` a second call saw a pad that hangs on the ground plane as cut off, proposed
    a dog-bone, discarded it and returned no `constraints` block under the summary "0/0 connections - no
    connection could be routed". It now answers "nothing to route" with the same figures as the routing call.
  - **A run that keeps none of its copper reports the board as it is.** When nothing was closed, or a rip-up
    bought nothing and was undone, the result used to drop the `constraints` block while `diff_pairs` still
    pointed at it. It now carries the block of the unchanged board (measured on the file; no KiCad verdict is
    claimed for it), and with nothing open to begin with the summary says so instead of "no connection could
    be routed".
  - **No silent loss when KiCad and the router disagree.** A net KiCad's ratsnest still shows open although the
    router had every connection of it laid is now listed in `failed` with the pads KiCad holds apart.

- `pcb_route_guided` (engine "v2"), electrical constraints, **fixes after an independent verification**:
  - **A length-group member boxed in by its neighbours is no longer left short on a board with room elsewhere.**
    When every meander amplitude on the net's own layers leaves it short, a stretch of one of its straight runs
    moves to another layer the net may use, through two vias: the run itself with its bumps, or on a short run
    two vias 1 mm apart with one loop between them. The vias' height counts as length (as in KiCad). Vias keep
    the clearance from the net's own pads and stay out of forbidden areas; `nets[..].max_vias: 0` (or a KiCad
    `via_count` rule, or `regions[].no_vias`) keeps a net on its layer; at most two such stretches per net. The
    result says it: `constraints.groups[].hops` and a note naming the nets and layers. If KiCad then reports an
    open connection or an error nobody can be blamed for, these stretches are taken out first. The bench board
    `cons_mixed` (QSPI group, 0.3 mm) now meets every rule by KiCad's own DRC; an explicit `groups[].len` a
    little above the natural length is met on `cons_bus_match`.
  - **A skew limit that cannot be met never leaves the pair worse than a looser one.** With `diff_pairs[].skew:
    0.005` every skew bump was taken out again and the pair ended at 0.39 mm (a limit of 0.15 gave 0.05 mm);
    now it ends at 0.003 mm. Lower bumps are tried where a high one does not fit.
  - **Per-layer widths reach every layer.** With `nets[..].widths` on some layers, pad escapes on an unlisted
    layer were laid at the widest listed width; they, and copper laid by the fallback search, are now at their
    own layer's width.
  - **One result, one story about a pair.** `diff_pairs[].coupling` no longer says "sequential ... not
    gap-controlled" about a pair that `constraints.pairs` reports as coupled lanes, and its lengths are the same
    figures (via height included).
  - **Measuring the same copper again gives the same figures.** A call on an already routed board reported 82 %
    coupled / 3.8 mm uncoupled / `lanes: false` for copper the routing call had reported as 84 % / 3.4 mm /
    `lanes: true` (KiCad: 3.4008 mm): the parallel test did not survive the 0.1 um rounding of coordinates read
    back from the board file, and `lanes` was a record of the run instead of a property of the copper.
  - Copper the length tuner adds stays out of the plan's `forbid` / `avoid` areas with its whole width, not
    only its centre line.

- `pcb_route_guided` (engine "v2") now **routes differential pairs as coupled lanes**, compensates their skew,
  lays per-layer widths and treats keep-short nets as such. A pair (from the plan, a KiCad rule, a net class or
  the net names `_P/_N`, `+/-`, `DP/DM`) whose pads are neighbours at both ends is routed as one object: both
  tracks leave their pads on a diagonal straight to their lanes, the lanes run `width + gap` apart from pad
  breakout to pad entry, and a layer change is two vias side by side. Every lane segment and via is checked as
  copper of its own net; the gap is the pair's but never below what KiCad allows between the two nets (for
  `USB_DP` / `USB_DM`, which KiCad does not read as a pair, that is the ordinary clearance — reported as
  `gap_seen`). Right after a pair is laid, the shorter net gets shallow bumps on its outer side until the pair is
  inside its skew limit (`diff_pairs[].skew` or a KiCad `skew` rule); bumps that would cost the pair KiCad's gap
  or uncoupled-length rule are taken out again. A pair is one object for rip-up too: repair never rips its lanes
  for another net, polish leaves them as laid, and when KiCad rejects one lane both are re-laid together. **A
  pair that cannot be coupled still routes, as two nets, and says why** (`constraints.pairs[].lanes: false` +
  `why`: pads swapped between the ends, no legal fan-in at a part, no path at the pair's width, connections that
  do not pair up end for end, low detection confidence; finding `PAIR_UNCOUPLED`). Completion comes first for
  pairs nobody declared: when a board does not end complete and clean with pairs detected from names or classes
  laid as lanes, it is routed once more with those pairs as two nets and the better result is kept and says so
  (a pair the plan declares with `coupled: true`, or a KiCad pair rule, always stays coupled). `nets[..].widths` (and a
  KiCad `track_width` rule with a layer) now reach the copper: the search runs at the widest layer's width, each
  layer's segments are laid at that layer's own, and such a net is never necked; a net-class width may neck at a
  pad that needs it and only there (`constraints.widths.necked` / `off`). Keep-short nets (plan `keep_short` /
  `max_length`, a KiCad `length (max ..)` rule, switch nodes, antenna feeds) are routed with the critical nets and
  report their length against the maximum, or their detour over the estimate. The plan's `max_length` is the
  contract its field text always promised: a net that comes out longer loses its longest-detour connection,
  which is reported as failed with the excess in mm (a KiCad max-length rule is reported, not enforced that
  way). `global.constraints: "off"` or `"report"` lays exactly the copper of before; boards without constraints
  route as before. Not yet: serpentines of a coupled pair as a pair, impedance computed from the stackup (`z`
  is a label), pairs on nets with a tee, per-layer widths for the two nets of a pair.

- `pcb_route_guided` (engine "v2") now **tunes length-matched groups**: after KiCad has judged the routed board,
  every member of a group that is shorter than its window gets serpentines on its own free straight runs until it
  is as long as the group's longest member (or `groups[].len`), within `tol`. The bumps are 45-degree chamfered,
  their spacing and smallest amplitude come from the track width and clearance (and the project's tuning-pattern
  settings), the largest amplitude from `groups[].amp` — without one the router starts at the project's value and
  grows it only when a member would otherwise stay short. Every bump is checked against all other copper, holes,
  rule areas, the board edge and the plan's forbid / avoid areas, keeps its distance to its own net, and the run
  that needs the fewest bumps is used. KiCad then judges the tuned board: a meander that would add a DRC error or
  open a connection is taken out again, net by net, and tried elsewhere; a net is never made longer than its
  window. What cannot be met is reported per group with the missing millimetres, the reason and how much the free
  runs could hold (`constraints.groups[].short_by`, `why`, `capacity`; finding `LENGTH_MISMATCH`) — never as a
  pass. Groups come from the plan or from a KiCad `skew` / `length` rule; a group guessed from net names is still
  only measured. The members of a tuned group are routed as one block, longest first, so the group's target is not
  inflated by a detour. `dry_run`, `compare` and rip-up behave as before (nothing is written on a dry run), and
  boards without such a group route exactly as before. Not yet: meanders on tracks that were on the board before
  the run, or of a coupled pair as a pair (skew inside a pair and coupled routing: the entry above).

- `pcb_route_guided` (engine "v2") knows electrical constraints and reports them: length-matched groups,
  differential pairs (skew, uncoupled length, gap), width / impedance classes and keep-short nets. The server calls
  no model: the plan declares them (`groups: [{nets, tol, len, amp, name, off}]`, `diff_pairs[]` + `skew`,
  `uncoupled`, `coupled`, `z`, `nets[..].widths` / `z`, `global.constraints: "auto" | "plan" | "report" | "off"`),
  and what the plan leaves out is detected from KiCad's custom rules (`.kicad_dru`: `length`, `skew`,
  `diff_pair_gap`, `diff_pair_uncoupled`, `via_count`, `track_width`), net classes and net names (`_P/_N`, `D+/D-`,
  `USB_DP/USB_DM`; SD, QSPI, RGMII, DDR, ULPI, video and clocked buses). The result gains `constraints`: per group
  the target, the spread and by how many mm the worst member is short or long; per pair both lengths, the skew, how
  much of it runs side by side at its gap; per keep-short net its length against the maximum — measured the way
  KiCad's DRC measures a net (tracks, the in-pad and in-via shortcut, via height from the stackup, pad-to-die) and
  with KiCad's own verdict where it checks the rule. `pcb_route_plan` lists what would be detected in
  `auto.constraints`. In this first step pairs, widths and keep-short nets were measured and reported only (coupled
  pair routing, width rules and keep-short handling: the first entry above; length tuning: the second) — a missed target is a finding with the amount (`LENGTH_MISMATCH`, `PAIR_SKEW`, `PAIR_UNCOUPLED`,
  `KEEP_SHORT_LONG`, `WIDTH_NOT_HELD`), never a silent pass. A group guessed from net names alone is measured,
  never enforced, and comes with the plan patch that adopts it (`CONSTRAINT_GUESSED`); a KiCad rule whose condition
  the router cannot read is named (`RULE_NOT_READ`). KiCad's length / skew / pair errors no longer make the router
  rip a connection up and remove it (a net is not made longer by removing it); they are counted in
  `drc.constraint_errors`. Boards without constraints route exactly as before. `copper_help("pcb_route_guided")`
  has the syntax and the report format.

- `pcb_route_guided` routes with the staged engine ("v2") by default: power reservations, fine-pitch fan-out, global
  corridors, detail search, repair, polish, and KiCad's DRC as the judge. `plan.global.engine: "guided"` selects the
  classic single-pass router; both read the same plan and keep the same safety rules. Under either engine a
  `regions[].forbid` area, a net's `avoid` rectangle and a strict corridor are never routed through (in v2 they are
  rules of the exact checker and every piece is checked against them again before KiCad sees it); `dry_run`,
  `compare` and a rejected plan never write; a run that closes no connection leaves the board file byte-identical —
  a rip-up is undone and reported as `ripped_up: 0` with `not_written`; a ground net with 6+ pads and no pour is
  left for `pcb_pour` and listed in `skipped` with its connection count. The default result is compact (counts,
  `failed` with reasons, findings with fixes, `suggest` patches); `detail=true` adds the engine's stage reports,
  judge rounds and every note. `pcb_route_plan` returns `auto` (what the engine would decide by itself) and `cuts`.
  For a ground net left for the pour the engine keeps the thermal-relief spokes that pour will need free (a track
  through one was a `starved_thermal` error after `pcb_pour`), fan-out escape vias the routes did not use are
  removed (KiCad reported them as `via_dangling`), and a run with nothing but pour pads to connect no longer
  repeats the whole pipeline for the via-frugal trials. `board_build` on a small board now takes about 10 s longer
  than with the classic router and may return `pending: ["verify"]` once at its 45 s time box.
- `verify`: `next` is a call also when the board is fully connected but DRC errors remain (the first error's own
  fix, or `render(target='pcb')`), instead of the prose "fix DRC errors (see findings[].fix)".

- Stock symbols first, and only when they are right. Placing or importing an LCSC part (`sch_apply` place `lcsc` / `spec`,
  `parts_import`) now uses KiCad's own symbol whenever one passes a pin-by-pin check against the supplier's pin data:
  symbols named after the MPN or its family (packaging suffixes, `x` wildcards, `LM358DR2G` → `LM358`, vendor prefixes),
  and generic symbols picked from the real pinout (`Q_NMOS_GSD` / `Q_NPN_BEC` by pin order, `Crystal_GND24`,
  `Conn_01xNN` / `Conn_02xNN_<numbering>`, `D_Bridge_+-AA`, `Device:L` / `D` / `LED` / `C_Polarized` with polarity).
  Checked: pin numbers cover the footprint pads exactly (stacked `[1,15,38,39]` numbers expanded), names and directions
  agree, multi-unit symbols match the supplier's channels, and a stock footprint is used only when its pads lie on
  the supplier's pads with the same pitch and numbering — otherwise the stock symbol sits on the converted footprint.
  A TO-92 symbol is no longer given to a SOT-23 transistor (S8050, S8550, 2SC1815), a reverse-pinout regulator
  (AP7361C-33ER) no longer gets the forward symbol, and a unidirectional TVS no longer gets the polarity-less `D_TVS`.
  Every result says what was chosen and why: `symbol_source`, `footprint_source`, `why`, `selection` (checks passed,
  candidates rejected); the converted symbol is an explicit fallback with its reason (`selection.fallback`).
  Measured (bench/parts/stock_coverage.py): 147-part corpus 50 % → 83 % stock symbols, picks its audit flags as wrong 5 → 0; bundled
  Basic/Preferred table 77 % → 89 %.

- `parts_search` finds long-tail parts by description ('alcohol gas sensor', 'wifi module', 'sd card socket'): words are
  matched as whole words against description + catalogue category, the live catalogue is asked in its own wording
  ('gas sensors') and by category, a result that confirms only some words is `match: partial` with `unconfirmed`, and
  a short family name ('MQ-3') no longer matches unrelated part numbers; out-of-stock hits are listed in `out_of_stock`.
- `design_review` no longer asks for decoupling on loads drawn like ICs: a gas-sensor heater (MQ-x `H` / `VH+` pins,
  which KiCad types as power inputs), a motor, fan, coil or LED. A supply pin now needs the right electrical type or
  name, a part with electronics (a signal pin or its own ground pin) and a real rail; a heater's switched node is
  not listed as a power rail.
- `fab_export` checks stock: with assembly it asks the parts provider for live stock of every BOM part (for `boards` boards, default 5) and
  reports parts with zero / too little stock or not listed as a `warnings` entry (code `stock`: affected references and a
  ready `parts_alternatives` fix per part). It never blocks; `waive=['stock']` acknowledges it. Offline or when the
  supplier cannot be reached the pack is still written and `stock.not_checked` plus the first order note say stock was
  NOT checked. `summary.assembly_fees` and one order note now spell out Basic / Preferred / Extended counts, the fee
  total and which references cause it.
- Locked footprints: `pcb_edit` ops `lock` / `unlock` (`refs` or `all`), and `lock` / `unlock` on `pcb_place` move items.
  An explicit move of a locked part is refused with `LOCKED` and a ready fix instead of being dropped silently;
  `"unlock": true` on the move (or `lock: false`) moves it, and `{"ref": "U2", "lock": false}` now really unlocks.
  `pcb_place(auto=true)` lists every part it left alone in `skipped` with the reason and a fix (`PARTS_SKIPPED`).
- Footprint-owned Edge.Cuts: footprints converted from EasyEDA no longer carry graphics on Edge.Cuts (e.g. a USB-C
  plug's "board edge here" line, which KiCad counts as board outline). The importer moves them to Dwgs.User and says
  so (`edge_cuts_moved` + a warning with where the board edge belongs). `verify` DRC adds `footprint_edge_cuts` for
  boards that already have such a footprint: an error when the graphics are open, a warning for a closed cut-out.
- `sch_tidy` now draws in style `pro2` by default: canonical drawings per idiom (LDO / boost line, op-amp loop,
  crystal, LED chain, divider), wires inside a block, frame columns in signal-flow order, generated design notes and a
  rails line in the title block. The guarantee is unchanged (nothing is written unless KiCad's netlist of the whole
  project is identical and ERC reports nothing new) and so is the fallback ladder `pro2` → `pro2-safe` → `pro` →
  `pro-plain` → `labels`: `style_used` names the style that was written, and when it is not the one asked for the new
  `fallback` field (also in the summary line) says why the better ones were refused; `fallbacks` lists each refused
  style. `style='pro'` and `style='labels'` stay selectable. The tool's listed description is shorter (drawing rules,
  ladder and symfix detail are in `copper_help(tool='sch_tidy')`). The re-layout `sch_apply` does on its own after a
  position-free batch still draws `pro`; the first `sch_tidy` on such a sheet may redraw it once in `pro2`, the next
  answers `unchanged`. `bench/sch/tool_e2e.py` runs the tool end to end on copies of the bench designs (and of any
  project given with `--project`) with an independent netlist / ERC witness. (docs/internal/SCHEMATIC_PRO_V2_DESIGN.md §19)

## [1.0.0] — 2026-11

### No vendor, fab or model is assumed
- **Config.** One layered settings loader: built-in defaults < `$COPPER_HOME/config.json` <
  `<project>/.copper/config.json` < call arguments. Keys: `parts.providers` (ordered), `parts.policy`,
  `parts.catalogue`, `parts.provider_paths`, `fab.profile`. A broken file gives `BAD_CONFIG` with file, line and fix.
  `copper_status`, `project_summary` and `copper doctor` show the active providers and fab profile. (docs/CONFIG.md)
- **Parts providers.** Tools talk to a provider interface. Built in: `lcsc` (the default; everything Copper did
  before: offline Basic table, live JLC stock, EasyEDA import), `local` (a CSV/JSON catalogue mapping MPN / value /
  package to a KiCad symbol + footprint and any supplier numbers; fully offline) and `kicad` (generic library parts).
  Third-party providers load from the entry-point group `copper_kicad.parts` or a path in the user config.
  `parts_search` / `parts_get` / `parts_import` / `parts_source_bom` / `parts_alternatives` take `provider=` and report
  which provider answered; `sch_apply` place and swap accept `part` (+ `provider`). Placed parts always carry `MPN`
  and `Manufacturer` when known. (docs/PROVIDERS.md, with a complete example provider that the tests run)
- **Fab profiles.** `fab_export(profile=…)` writes the order pack for a fab profile. A profile is JSON: design-rule minimums, Gerber and
  drill settings, file naming, zip layout, BOM and placement columns, rotation table, part-number field, what blocks
  an order. Built in: `jlcpcb` (default), `pcbway`,
  `oshpark`, `generic` (Gerber X2 + Excellon + KiCad position file + plain BOM). Users add profiles in
  `$COPPER_HOME/fabs/` or `<project>/.copper/fabs/`; `fab_export(profile='list')` shows them. Each profile's notes say
  which numbers were checked against the fab and which were not. (docs/FAB_PROFILES.md)
- `project_create(fab=…)` and `pcb_setup(rules='fab' | '<profile>' | '<profile>_advanced')` take their design rules
  from the profile; `jlc-2layer` / `jlc-4layer` / `rules='jlc'` name the JLCPCB profile. The waive code for unsourced parts is
  `parts`; the release prompt is `release_to_fab`; the sourcing and release skills are `parts-sourcing` and `fab-release`.
- Server instructions, tool descriptions, prompts and the guide no longer name a model or a client.

### Professional schematic layout with a netlist-identity guarantee
- `sch_tidy` re-draws a sheet as titled functional blocks in signal-flow order (power input, regulator, MCU, other
  ICs, connectors): pull-ups above and pull-downs / RC caps / switches below the pin wire they serve, series parts
  and LED chains in line, decoupling caps as a bank at their IC, neighbouring rail pins on one rail wire with one
  power symbol, labels only where a net leaves its block, PWR_FLAGs parked in the power block, smallest paper that
  fits, title and date filled in. New options: `style` (`pro` | `labels`), `route`, `blocks` (titles, notes, member
  hints), `frames`, `title_block`, `paper`, `force`.
- Nothing is written unless it is proven on staged copies of the whole project (never inside the project folder):
  KiCad's netlist of the root sheet identical (every component field, net name, net class, pin function and type),
  symbols unchanged except for their position, hierarchical / global labels, PWR_FLAGs and no-connect flags on the
  same nets, the same set of names on every net, and no new ERC violation. The file that is proven is the file
  that is written (KiCad's own re-save happens before the check). Refusals: `LAYOUT_REFUSED`, `LAYOUT_UNSUPPORTED`.
- A sheet somebody wired by hand, or that carries notes or graphics, is left alone (`style_used: "kept"`) unless
  `force=true`. Sheets with hierarchical sheet symbols or buses, and sheets used by several instances, are refused.
- `sch_apply(layout="auto")` re-lays a sheet after a batch only while the layout engine is the only one who has
  arranged it and the batch gave no explicit position; `layout="keep"` switches that off. This holds for every
  batch, not only the first one; `wire` between two pins and `label` on a pin count as position-free.
- A decoupling cap stays with the IC it was placed at (`near`, or the block it is already drawn in). A chain that
  starts on a supply rail (+5V - R - LED - GND) is drawn in line.
- With `force=true` the user's own text notes are stacked under the blocks instead of being left on top of the new
  drawing (`your_notes` in the result); lines, boxes and images stay where they were and are reported.
- `sch_tidy` drawing rules, second pass: PWR_FLAGs sit on the net they mark (beside the rail symbol / on the wire) instead
  of in a strip; decoupling caps stand at the supply pin on the pin's own rail wire (top and side pins); supply and
  ground symbols stay upright wherever a short wire makes that possible; a net wired in one piece carries its name on
  the wire; output caps hang at the end of the inductor; frames are packed on the smallest sheet (rows inside a
  column, connectors under the block they serve), share column edges and titles say what a block is for (`LDO  VBUS →
  +3V3`, `BATTERY CHARGER  TP4056`); the sheet title is written as a title. Readability floors moved with it: the
  score now also counts sideways supply symbols, vertical names and off-centre drawings; rp2040-min part distance
  45 → 49 mm (caps in one row at the IOVDD pins), li-ion-powerbank fits A4. `bench/sch/run.py` is the benchmark.
- `sch_tidy` drawing rules, third pass: a connector of up to six pins that only talks to one IC (motor terminals, a
  debug / programming header, an SPI header) is drawn in that IC's block, facing the pins it serves and wired row on
  row where the rows line up - no more near-empty connector frames; neighbouring pins of one signal on one side of a
  part (USB-C D+ / D- on A6 / B6, A7 / B7) get a short jumper at the pins and one name; a decoupling bank wraps into
  rows of at most six caps; a small block is no longer stretched into a mostly empty frame; drawings are centred in
  the area above the title block; the sheet only goes one paper size up when that really untangles the flow (frames
  lose a little inner air first). Fixed: a net name could be put on a point where a foreign wire crosses (KiCad then
  joins both nets; the candidate was refused by the pre-check and the sheet fell back to the plain style).
- Running `sch_tidy` again on a sheet it has already drawn answers `style_used: "unchanged"`: no write, no
  checkpoint.
- `sch_read(query="readability")`: overlaps, crossings, labels per net, wired share, paper fill and a 0-100 score.
- Labels are moved, never re-created (their fields, fonts and uuids survive); block frames are KiCad groups named
  `copper:block:<ref>`, so a later run replaces them instead of stacking them.

### Setup, linking and coming from KiCad
- `copper setup` opens a setup page in the browser, served from 127.0.0.1 in Copper's colours: KiCad found, what
  to bring along from it, AI apps to connect, GitHub (optional), the autorouter download and a real test call.
  The Windows installer opens it from its last page through a new windowless launcher (`copperw.exe`), and adds
  "Copper setup" to the Start menu. `copper setup --tty` (and any session without a desktop) keeps the terminal
  wizard.
- Coming from KiCad: setup lists existing KiCad installs and settings versions and asks, item by item with the
  default shown, whether to bring along symbol and footprint library tables (with your own libraries), path
  variables, colour themes, hotkeys, plugins, recent projects, a project's design rules and net classes, and
  whether to enable KiCad's IPC API. Settings of an older KiCad are copied into the new one and only read at the
  source. Every changed file is backed up and `copper setup --undo` puts everything back. `copper setup --yes`
  no longer changes anything in KiCad's own settings (it used to create library tables and enable the API);
  `copper setup --yes --import sym_libs,fp_libs,api` does so explicitly.
- `copper link`: every AI app on the machine with its real state (connected, broken, found, not found), one
  answer to connect them all, `--verify` (starts the registered command and performs the MCP handshake),
  `--list`, `--unlink`. `copper doctor` now fails a client whose registered command does not start.
- `copper link github` (optional): uses the GitHub CLI's login when `gh` is installed and then stores no token;
  otherwise GitHub's device sign-in with a client id from `COPPER_GITHUB_CLIENT_ID` (none is shipped). A token is
  kept only in the OS credential store (Windows Credential Manager, macOS Keychain, libsecret).
- `copper uninstall --accounts` and `--purge` (removes only the names Copper creates in its data folder).
- macOS and Linux: hardened `installer/install.sh` (https only, checksum check against the release's
  `SHA256SUMS.txt`, no root, private temp dir), a Homebrew formula, an AppImage recipe and pipx instructions
  under `installer/`. These are untested on real macOS/Linux machines.
- Finding running KiCad processes takes about 50 ms instead of 3 s (`tasklist` replaced by a process snapshot).
- A sandboxed server (`COPPER_CONFIG_HOME_OVERRIDE`) keeps its state in the sandbox: the test suite no longer
  writes its recent projects into the real `~/.copper/state.json`.
- Looking at KiCad no longer creates or re-saves its settings: the version check, the capability probe and
  `copper doctor` run `kicad-cli` with a throw-away config folder. Before, installing Copper ahead of the first
  start of a new KiCad created `<config>/10.0/`, which makes KiCad skip its own "import settings from a previous
  version" offer.
- KiCad import hardening: two imports in the same second no longer share (and overwrite) one backup folder; undo
  never rewrites a settings file it cannot parse; a library table in another layout keeps its entries instead of
  being replaced by the default table; a damaged table is reported and left alone; a file that cannot be
  replaced leaves no `.copper-tmp` file behind; a damaged journal is set aside, not overwritten; after KiCad or
  you saved a library table again, undo removes exactly the entries Copper added; undo removes files and folders
  Copper created; `copper uninstall --purge` keeps the backups of an import that was not undone.
- Setup tells you when an older KiCad still has libraries, themes or plugins of your own that the new one does
  not (`copper setup --from 9.0`).
- `copper link --all` connects every app found. It used to disconnect everything.
- The launch check scrubs token-shaped text from a failing server's last output and reports its exit code.

### KiCad compatibility
- Copper now knows which KiCad it is talking to. `copper doctor` lists every installed KiCad with its version,
  channel (stable, release candidate, nightly, old), the file formats it reads, whether it can edit boards and which
  one is active and why; it warns when a newer KiCad 10 release exists and what it fixes (10.0.7 fixes zone fills
  that can short pads). `copper_status` reports the same for the active install as `kicad.advisories`.
  See `docs/COMPATIBILITY.md`.
- A KiCad nightly installed next to a stable release no longer becomes the active KiCad, and board edits always
  run on the Python of the KiCad whose kicad-cli checks them (`ENGINE_MISMATCH` otherwise).
- A project saved by a newer KiCad than the active one is refused with `FORMAT_TOO_NEW` (naming the file and the
  version that saved it) instead of failing without a reason or, for a sub-sheet, being silently left out of the
  netlist and ERC. `copper_status`, `project_open` and `checkpoint` keep working on it.
- Designs saved by an older KiCad are checkpointed before their first edit, and the result says once that the file
  is now in the newer format (`format_upgraded`). A pre-release KiCad never upgrades a file without
  `project_open(path, allow_format_upgrade=true)`.
- Checkpoints now hold sub-sheets kept in sub-folders of the project and restore them; before, an edit (or the
  one-way format upgrade) of `sch/power.kicad_sch` had no backup. A format upgrade is reported only after the
  file has really been saved in the newer format.
- A kicad-cli that does not run is refused with `KICAD_CLI_BROKEN` before anything is written; `project_open`
  no longer reports "0 components" when KiCad could not read the schematic.
- kicad-cli flags are checked against the binary's own `--help`: a flag an older KiCad lacks is left out and the
  result says so, instead of the whole command failing.
- KiCad 9 is view/verify only (`KICAD_TOO_OLD` on edits). The README said "KiCad 9 or 10"; Copper writes KiCad 10
  files, which KiCad 9 cannot open.
- Board workers no longer hang for minutes on a board that uses a font that is not installed (pcbnew showed a
  modal dialog nobody could see).
- Board workers no longer create and use an empty `kicad/10.0/10.0` config folder; `copper doctor --fix` removes a
  leftover one when it is empty.
- ERC marker positions are scaled by measurement (KiCad up to 10.0.6 reports them 100 times too small, 10.0.7
  fixes it), so they are right on both.
- Symbol libraries stored as a folder of one-symbol files are searched and read; `api-<pid>.sock` live-API
  sockets are found.

### Fixed (pre-release hardening)
- Distribution and onboarding, from the fresh-user and dogfood passes:
  - A client config with an invalid JSON escape (a Windows path typed with single backslashes) crashed
    `copper doctor`, `status` and `setup` with a traceback. It is now reported as *not valid JSON* with the file's
    line and column and a hint to double the backslashes; the other checks keep running.
  - `copper doctor` showed EasyEDA as healthy on HTTP 403. It now probes with the headers the import uses, treats
    401/403/407/429 as warnings, and also probes the jlcsearch mirror that `parts_import` falls back to.
  - A default install no longer looks complete without the autorouter: Freerouting is listed under *PCB engine*,
    doctor ends with an explicit `copper freerouting --install` line, Setup ticks Freerouting by default and the
    wizard offers it with *Yes* as the default.
  - The Windows installer can register GitHub Copilot CLI, and lists AI apps that are not installed yet (unticked)
    instead of hiding them. The finish page and quick-start give the `copper install --client <id>` command for
    apps installed later.
  - `copper setup` no longer claims *Nothing is changed without asking* under `--yes`; the one-line installers run
    the interactive wizard when there is a terminal and use `--yes` only without one (CI).
  - Bare `copper` in Git Bash/mintty shows the help instead of silently becoming the MCP server; when it does
    serve, it says so on stderr.
  - `COPPER_CONFIG_HOME_OVERRIDE` (test mode) now also sandboxes KiCad's config (`KICAD_CONFIG_HOME`) and
    `COPPER_HOME`, so `copper setup` in test mode cannot touch the real KiCad settings.
  - `copper freerouting --install` with a custom `COPPER_HOME` reuses an existing `~/.copper/tools` install
    instead of downloading ~100 MB again; doctor shows which tools folder is used.
  - `copper uninstall` deletes config files that Copper itself created once nothing else is left in them, and
    lists the `*.copper-backup` files it keeps.
  - `copper --help` no longer lists the hidden `_winpath ==SUPPRESS==` command.
  - `copper config --client claude-code` prints separate PowerShell 7.3+ and 5.1 commands.
  - `copper doctor` warns when Claude Code has both the Copper plugin and a user-scope `copper` server.
  - The `.mcpb` `entry_point` (`src/copper_kicad/__main__.py`) runs as a plain script; `.mcpbignore` is no longer
    shipped inside the bundle.
  - Codex plugin manifest uses `interface.defaultPrompt`; the docs no longer mention a `codex plugin add` command.
  - `scripts/build_release.py` checks the wheel byte for byte against `src/`, clears old artifacts, writes
    `dist/BUILD-INFO.json` and has `--check` to fail CI when `dist/` is older than `src/`.
    `scripts/check_release_urls.py` checks every public URL and the PyPI package before announcing.
- Upgrading or uninstalling while an AI app was running Copper left a broken environment (`copper.exe` present,
  package deleted) and the installer still reported success. Setup, `install.ps1` and the portable `install.cmd`
  now stop Copper processes running from the install folder (Setup asks first). They also confirm that
  `copper version` runs before reporting success.
- `install.ps1` aborted before `copper setup` on Windows PowerShell 5.1 because `uv` writes to stderr.
- `install.sh` no longer fails in CI or Docker, where `/dev/tty` is readable but cannot be opened.
- Fixes to client config handling:
  - A UTF-16 config no longer crashes `doctor`/`status`. Non-UTF-8 bytes survive a round trip unchanged.
  - Duplicate `"copper"` keys are collapsed; JSON keeps the last one, so editing the first changed nothing.
  - Configs that are symlinks are written through rather than replaced.
  - A read-only config is reported clearly, and no `*.copper-tmp` file is left behind.
- Codex `config.toml` fixes:
  - Keys and subtables you added under `[mcp_servers.copper]` (`enabled`, `env_vars`, `[…env]`) are kept.
  - An inline `copper = {…}` or dotted definition is replaced instead of duplicated; the duplicate made the file
    invalid.
  - On Python 3.11+, the result is checked with `tomllib`, and an invalid file is never written.
- Fixes to install detection:
  - A repeat `copper install` is idempotent with entries written by `claude mcp add-json` (`"env": {}`).
  - `CLAUDE_CONFIG_DIR` is respected.
  - `uvx copper-kicad setup` registers `uvx`, not a path inside uv's cache.
- `copper setup` and `copper kicad-api enable` no longer create a new KiCad version's config folder before that
  KiCad has started once. Creating it early silently skipped KiCad's "Import settings from previous version"
  step, so custom libraries were lost.

### Added
- MCP server (stdio, protocol revisions 2024-11-05 → 2025-11-25) with tools for the schematic, parts (LCSC/JLCPCB),
  verification, rendering, PCB and fabrication. Standard library + Pillow only.
- `copper` CLI: `serve`, `setup` wizard, `install`/`uninstall` for Claude Desktop (including the Microsoft Store
  build), Claude Code, Codex, Cursor, VS Code, Windsurf/Devin, Zed, Gemini CLI and GitHub Copilot CLI, plus
  `doctor`, `status`, `config`, `render`, `kicad-api`, `freerouting`.
- Format-preserving config edits: comments, ordering and other servers are left untouched, and each file is backed
  up once to `*.copper-backup`.
- Windows installer (per-user, no admin) built with NSIS. Its page flow follows KiCad's installer, and it offers
  optional components for each detected AI app, the KiCad IPC API and Freerouting.
- One-line installers for PowerShell and macOS/Linux shells, a Claude Desktop `.mcpb` bundle, a Claude Code /
  Codex plugin marketplace with four skills (`kicad-design`, `parts-sourcing`, `design-review`, `fab-release`),
  and MCP Registry metadata (`server.json`).
