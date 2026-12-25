# Security

Please report vulnerabilities **privately** through GitHub:
[Report a vulnerability](https://github.com/Hydr0neFN/KiChow/security/advisories/new).
Do not open a public issue for them.

Useful to include: the KiChow version (`kichow --version`), how it was installed, and the steps or file that
trigger the problem. You will get an answer in the advisory thread.

In scope: the MCP server, the `kichow` CLI and setup page. KiChow runs locally, binds its setup page and canvas
to 127.0.0.1, never calls a language model (unless you opt in to the second look) and stores no credentials in
plain files.
