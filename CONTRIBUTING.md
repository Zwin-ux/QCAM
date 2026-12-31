# Contributing to Create

Fork the repository and create a branch from `main`. Keep each pull request focused on one change. Include a public example, the result you expected, what changed and the checks you ran.

| Area | Setup and checks |
| --- | --- |
| CAD editor | [Create tests](create/README.md#reproduce-the-checks) |
| Inspection and milling | [Native setup](native/README.md#run-from-source) and [checks](native/CONTRIBUTING.md) |
| MCP tools | [Run and verify](connector/README.md#run-and-verify) |
| Viewer | [Build the offline demo](demo/) |

Use the [sample plates](demo/parts/) to reproduce geometry issues. Include units and dimensions. For interface changes, test keyboard navigation and a small window.

Keep customer files, machine programs, credentials and local paths out of commits and reports. Follow the [security reporting instructions](SECURITY.md) for sensitive issues.
