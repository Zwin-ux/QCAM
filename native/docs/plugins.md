# Create Mill for Claude, ChatGPT and Codex

Open **Code → Share review** in Create Mill. Check the table for the part, opening study or virtual program you have open. **Show data** reveals the exact fields. **Show feature** or **Show line** jumps to the first coverage issue or working program blocker, when available. That action is local and starts no share.

**The shortest route works without installing anything.** Choose **Copy summary**. Paste it into a chat you trust and ask “What should I check first in this Create Mill review?” Copying replaces the current clipboard. A chat or clipboard manager can keep a copy.

## Install one optional package

In the Mac preview, use **Code → Plugins**, select your client and choose **Show plugin files**. A source build can create the same folder with `"$QCAM_PYTHON" -IB tools/build_plugins.py "../Create Mill plugins"`. Choose a new folder outside the source checkout. Keep a local marketplace in a stable folder that you control.

| Client | Package | How to add it |
| --- | --- | --- |
| Claude Desktop | `Create-Mill.mcpb` | Open the file in Claude Desktop and review the extension. Alternatively open Settings, then Desktop app, manage Extensions and use **Install Extension** in Advanced settings. [Claude's desktop guide](https://support.claude.com/en/articles/10949351-getting-started-with-local-mcp-servers-on-claude-desktop) |
| ChatGPT Desktop | `Create-Mill-Desktop.zip` | If your [workspace permits importing a ZIP](https://help.openai.com/en/articles/20001256-plugins-in-chatgpt), choose **Plugins → Add ZIP file** on the web. Install Create Mill in the desktop app. Start a local chat on the same computer as Create Mill. You can also use the local marketplace below. |
| ChatGPT in a browser | `Create-Mill-Chat.zip` | Import this skill-only ZIP where uploads are enabled. Paste a copied summary. Browser, cloud and mobile chats cannot read the local review. |
| Claude Code or Codex | `Create-Mill-Marketplace` | Use this folder or extract `Create-Mill-Marketplace.zip` into a new folder named `Create-Mill-Marketplace`. Keep the hidden catalog files. Use the instructions below for your client. |

These are private test packages. They have no directory listing or publisher signature. Client versions, workspace rules and operating system restrictions can limit installation. Keep those protections on. If importing is unavailable, use **Copy summary**. Only install code you trust.

### Local marketplace

In a terminal, start in the folder **containing** `Create-Mill-Marketplace`. With [Claude Code](https://code.claude.com/docs/en/plugin-marketplaces) run

```sh
claude plugin marketplace add ./Create-Mill-Marketplace
claude plugin install qcam@qcam-local
```

With [Codex](https://developers.openai.com/plugins/build/plugins) run

```sh
codex plugin marketplace add ./Create-Mill-Marketplace
codex plugin add qcam@qcam-local
```

Alternatively, after adding the marketplace, use [`/plugins`](https://learn.chatgpt.com/docs/plugins) in Codex or select **qcam-local** in the ChatGPT desktop plugin directory and install **Create Mill**. Start a fresh local session after installing. Remove it through the same client's plugin settings. Disconnect a local marketplace before moving its folder.

The local commands below remove this plugin and then its marketplace. Use only the pair for the client where you added Create Mill. Keep a marketplace that other installed plugins still use.

**Codex** · [CLI reference](https://developers.openai.com/codex/cli/reference)

```sh
codex plugin remove qcam@qcam-local
codex plugin marketplace remove qcam-local
```

**Claude Code** · [Plugin management](https://code.claude.com/docs/en/discover-plugins)

```sh
claude plugin uninstall qcam@qcam-local
claude plugin marketplace remove qcam-local
```

The local integration runs a bundled JavaScript server over standard input and output. Use a maintained Node.js release that supports Node 18 or later APIs. Some desktop clients supply their own runtime. No npm install, API key, account connection in Create Mill or hosted endpoint is required. Each client handles its own account.

## Ask about a review

1. Open a single STEP solid in Design, show its automatic CAM study, or assess a program in Virtual Mill. Pause on the result you want to discuss. **Code** pauses playback.
2. In **Share review**, check the counts. Choose **Share for 10 minutes** only if other applications on the same local account may read that summary. For a single paste use **Copy summary** instead.
3. Ask the installed plugin “What should I check first in my shared Create Mill review?” A supported host shows an interactive table. **Where to look in Create Mill** explains the next inspection. Other hosts receive text and the summary fields.
4. Return to the original view to check the answer. **Stop sharing counts** under the header ends new reads of this summary. Changing the reviewed part or study, editing the program, closing the view or reaching the time limit also ends access.

To compare revisions, copy the first summary, make the change, reassess and copy the second. Provide both summaries, labeled **before** and **after**, to the chat. Compare the source and settings yourself. Counts alone cannot identify a particular revision.

## What leaves Create Mill

- **Design** shares primary face and recognized feature counts by kind. It excludes measurements and model files.
- **CAM** shares coverage totals, unclassified faces and the first opening without full nominal coverage. A full result describes that opening study only.
- **Virtual Mill** shares the original and working totals, last assessed line, events, motions, warnings, end marker, first blocker and number of unassessed lines. The blocking line is unassessed. The summary excludes program text.
- All summaries carry a version and kind. They exclude names, notes, paths, hashes, credentials, geometry and source bytes. Counts and line numbers can still be sensitive. An assistant may send them to its provider. Stopping access cannot recall copies.

`qcam_review` takes no arguments. It reads one frozen summary from the current local grant. `qcam_compare` uses two supplied `qcam.review/1` summaries of the same kind without contacting Create Mill. Neither tool can open a part, edit a model, drive playback or control equipment. The separate CAM **Link** command can expose detailed study results and playback controls. Choose **Stop link** in CAM to end that access. Create Mill prevents a new local grant of one type while the other endpoint exists. Copying a summary leaves existing permissions unchanged. A client itself can have additional permissions. The plugin is independent of any shell or file access you grant to that client.

## If no result appears

- Check the active view and the sharing countdown. A pending edit or a stale assessment needs attention in Create Mill first. Use a new local session and check that the plugin is enabled.
- Local access uses a single private Unix socket, `~/.qcam-link/review.sock`, on a shared local account. A sandboxed client, an unusual home location or an existing share can prevent access. Any app on that account can read or imitate a grant. Verify results in Create Mill.
- Only one review can be shared at once. Stop other shares or CAM links in their own Create Mill windows. After an interruption a stale socket may remain. Create Mill preserves existing entries to protect other windows. Keep the folder private and use Copy summary while the owner of the local session checks it.

Every result is for design and simulation review. Physical tooling, stock, fixturing and machine behavior remain unverified.
