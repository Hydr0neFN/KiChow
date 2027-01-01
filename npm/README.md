Not published yet.

# kichow

**Note:** This package is not published on npm yet. Install KiChow with
`uv tool install kichow` (see the
[install guide](https://github.com/Hydr0neFN/KiChow/blob/main/docs/INSTALL.md)).

An MCP server that connects your AI app to KiCad, so it can draw readable schematics and lay out
boards from the same design intent.

From a clone of the repository, run `node scripts/vendor.js` in this folder one time. It copies the Python sources into the package.

This npm package is a small launcher inherited from Copper for KiCad. It runs KiChow (pure Python) <!-- old name: Copper for KiCad -->
on the Python that comes with KiCad, so you need **KiCad 10** and **Node.js 18+**.

Connect your AI apps. Run this command one time, from your home folder:

```bash
npx -y kichow setup
```

`npx -y kichow link` only connects the apps. Always run `npx` from your home folder: `npx` first runs a `kichow` of the
current folder, and that folder can be a project of another person. For the same reason, do not put `npx` in the entry
of an AI app. The two commands write an entry that starts the copy of KiChow in `~/.kichow/runtime`.

Every other argument goes to the `kichow` command line: `npx -y kichow doctor`, `... link --verify`, `... --help`.

| Variable | Use |
|---|---|
| `COPPER_PYTHON` | Run KiChow on this Python (3.10+) instead of KiCad's |
| `COPPER_KICAD_CLI` | Path to `kicad-cli` if KiCad is somewhere unusual |
| `COPPER_HOME` | KiChow's data folder (default `~/.kichow`) |

If the chosen Python has no Pillow, the launcher installs it once from PyPI into `~/.kichow/runtime` (never into
KiCad's or the system Python). `setup`, `install`, `link` and `config` run from a copy in `~/.kichow/runtime/npm-<version>`,
so the AI apps they connect keep working after npm clears its cache. To remove KiChow from those apps, run
`npx -y kichow uninstall` before deleting `~/.kichow`. `setup --demo` keeps everything in a temporary folder.

Docs and source: <https://github.com/Hydr0neFN/KiChow>

Apache-2.0 licensed; the code from Copper stays under its MIT license. <!-- old name: Copper -->
