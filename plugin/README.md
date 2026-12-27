# KiChow plugin (Claude Code · Codex)

This folder is the plugin that the repository's marketplaces publish: `/.claude-plugin/marketplace.json` for Claude Code and
`/.agents/plugins/marketplace.json` for Codex (same entry; keep the two in step, `tests/test_distribution.py` checks it). It contains:

- `.mcp.json` — starts the KiChow MCP server with `uvx` from the wheel of the GitHub release (needs
  [uv](https://docs.astral.sh/uv/) and KiCad)
- `skills/` — `kicad-design`, `parts-sourcing`, `design-review`, `fab-release` (synced from
  `src/copper_kicad/skills` by `scripts/build_release.py`)
- `.claude-plugin/plugin.json` and `.codex-plugin/plugin.json` — the manifests

```bash
# Claude Code
claude plugin marketplace add Hydr0neFN/KiChow
claude plugin install kichow@kichow

# Codex: add the marketplace, then install "KiChow" from the
# Plugins directory in the Codex app (the CLI has no plugin install command)
codex plugin marketplace add Hydr0neFN/KiChow
```

**Already connected KiChow with `kichow link` or `kichow install`?** Then KiChow is registered twice
and every tool is listed twice. Keep one: `kichow uninstall --client claude-code` (the plugin's server and skills
stay), or skip the plugin. `kichow doctor` warns when both are present.
To remove all of KiChow, run `uvx kichow uninstall --all`, then
`claude plugin uninstall kichow@kichow && claude plugin marketplace remove kichow`.

`AGENTS.snippet.md` is a short block to paste into a project's `AGENTS.md` (Codex) or `CLAUDE.md`.
