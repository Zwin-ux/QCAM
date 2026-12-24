# Connect your terminal to a slot

QCAM can let Claude Code or Codex inspect **one open slot**, change a draft and replay a geometry check. Use your own terminal account or provider key. QCAM has no key field. No provider is needed for the connection test.

## Try the plate

1. Install the [local geometry reader](open-files.md#local-setup) once. Open the **Sensor plate** sample. Keep **Slot 1** selected.
2. Drop [motion-library.json](../examples/motion-library.json) onto the plate. Select **T23**, then **Plan slot with this cutter**. Choose **Add box**. The gold box beside the left slot should read `-46,-1,16,-43,1,32`.
3. Choose **Agent…** in the planner. Leave fixture editing off. Choose **Copy test command**, then paste it into Terminal or PowerShell. The command prints the slot and setup in millimetres. Confirm the 8 mm width and selected tool 23.
4. Choose **Agent…** again, then **Copy Claude Code** or **Copy Codex**. Paste into a trusted terminal in an empty folder. This starts a new client with a session-specific MCP connection. If the client is missing, install the [Claude Code CLI](https://code.claude.com/docs/en/overview) or [Codex CLI](https://developers.openai.com/codex/cli/) and sign in there. Keep credentials out of chat, project files and QCAM.
5. Ask the client the following question. **More actions → Agent session → Copy example prompt** also puts a starting question on the clipboard.

> Use only the QCAM tools. Inspect the slot and check T23. If it hits, try T27 with the same fixture, holder and layer settings. Replay the second result. Where did the first check stop, and what is still unknown?

T23's holder contacts the fixture at approximately 2.54% of move 2. The engine reports a point at XYZ (−43, −1, 32) mm. T27 completes seven simulated moves on this example. This is a different setup from **Motion check** in the examples menu. No result authorizes machining.

## Stay in control

The header shows the most recent action and **Stop agent**. To undo the draft while connected, use **More actions → Agent session → Restore starting setup**. This reopens the planner and restores the original inputs. **Stop agent** ends access, cancels a pending agent check and leaves the current view available for inspection. Changing the setup yourself, leaving the part or reaching 15 minutes ends access. Start again to get a new command.

The fixture stays locked unless you explicitly allow edits when starting the session. That permission only covers the optional extra box. Moving workholding in a simulation cannot prove it can be moved in the shop. Independently verify stock, orientation, workholding, actual tool dimensions and machine limits.

## What the client can see

| MCP tool | Effect |
| --- | --- |
| `qcam_inspect` | Read slot dimensions and endpoints, stock and fixture bounds, selected tool number, up to 24 eligible tool summaries, planner settings, the last result and the current revision. |
| `qcam_preview` | Select an eligible library tool, set maximum layer depth, or change the extra box if allowed. Validate the draft and clear the old result. |
| `qcam_simulate` | Recompute from STEP bytes using the local worker, even on the default plate. Return completed moves, checked layers and first contact when present. |
| `qcam_replay` | Play the checked portion in QCAM. |
| `qcam_reset` | Restore the starting setup. |

Every call except inspection requires the current revision. Reinspect after a stale response. Changes to the draft or result advance the revision. The bridge has no tools for choosing files, importing another library, shell commands, machine control or exporting programs.

The [stdio bridge](../desktop/geometry/qcam_agent.py) runs in the existing local Python environment. It exchanges bounded JSON files with the desktop in a temporary per-session directory under QCAM user data. No network listener, background service or permanent MCP registration is required. Normal disconnect removes those files. A crash can leave files behind. Treat your account, session commands and other processes running as you as trusted.

**The terminal client has its own permissions.** The client may send tool results to its provider, retain history or use other enabled tools. QCAM's controls apply only to this bridge. Use synthetic or authorized data, review client permissions and follow your organization's data policy. [Claude Code authentication](https://code.claude.com/docs/en/authentication) and [Codex authentication](https://developers.openai.com/codex/auth/) are managed separately.

## Test without a model

With Godot 4.8 stable, run `godot --headless --path desktop --import` and then `python3 -B -m unittest discover -s tests -p 'test_agent.py' -v` from the source root. The end-to-end test needs the local reader. It runs a temporary desktop instance and an actual MCP subprocess with the synthetic Fusion library. The launcher tests intercept the client command. They never sign in, call a provider or spend credits.
