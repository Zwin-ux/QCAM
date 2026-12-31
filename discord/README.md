# QCAM for Discord

Type `/qcam example` for a slotted plate, or choose **plate**, **flange** or **bracket**. Each result includes a PNG preview, a checked binary STL, an offline 3D viewer and an editable **model.qpart**.

To keep editing, download **model.qpart** and choose **Create → Open part…** in [QCAM Create](../create/#desktop). For a comparison, **model.qpart** contains the latest version. To take either side, select **Before** or **After** in the viewer and download the editable part. The file contains only dimensions in millimetres and the part type. On older builds, paste the JSON into Local chat.

- **Edit size** or **Edit features** opens a form with the current values. Use zero to omit optional features. A valid edit makes a private copy and compares it with the version you edited. The original stays available.
- **Turn 90°** makes a private PNG preview from a different angle. The STL stays in its original coordinates.
- Download **review.html** and open it in a browser. Drag or use the arrow keys to rotate, pinch or scroll to zoom. **Before** and **After** keep the same camera and scale, centering each part separately. In a comparison, **Download Before STL** or **Download After STL** shows the selected version and either the changed value or the number of changes. The viewer works offline.
- **Share for review** posts to this channel. **Share both versions** includes both designs and their dimensions. Each member can vote **Looks good** or **Needs changes** and change their vote. A new shared copy starts a fresh tally.

Replies start private unless you choose `share:True`. Discord receives the dimensions and attachments either way. Use non-confidential parts only. Buttons expire after 15 minutes or a service restart. This does not delete messages or downloads. Check fit, tolerances and safety separately.

## Try these in chat

```text
/qcam example id:P08
/qcam plate length:100 width:60 thickness:8 slot_length:44 slot_width:10
/qcam flange diameter:90 thickness:7 bore_diameter:25 bolt_count:6 bolt_circle:65 hole_diameter:5
/qcam bracket length:80 width:35 height:50 thickness:6 hole_diameter:5 inset_x:12
```

The 100 examples are P01–P40, F01–F30 and A01–A30. Use the slash command picker to enter options. For a plate with four mounting holes, give the hole diameter and both insets. Leave the entire hole pattern blank to omit it.

## Run without a Discord account

From the project root, use Node 26 and Python 3.12.16. Set `QCAM_PYTHON` to the interpreter path if it is not named `python3.12`. No npm or pip packages are required.

```sh
(cd connector && shasum -a 256 -c source/SHA256SUMS)
node --test discord/app.test.mjs
node discord/register.mjs
node discord/sample.mjs P08 ../qcam-sample
node discord/check-review.mjs ../qcam-review-check.html
node discord/sample.mjs "/qcam plate length:100 width:60 thickness:8 slot_length:36 slot_width:10" ../qcam-plate "slot_length:64"
```

The registration preview prints the command definition offline. The sample command creates `preview.png`, `model.stl`, `model.qpart` and `review.html` in a new directory. The optional last argument supplies edits for comparison. Use a fresh destination outside the checkout for personal work. Run `QCAM_CHECK_CATALOG=1 node --test discord/app.test.mjs` to render and check all 100 examples, including the outgoing file attachments.

To verify an actual transfer with the [desktop environment](../create/#desktop), run these from the project root. The check compares the rebuilt STL with the attachment, changes the slot to 70 mm and checks both desktop layouts.

```sh
node discord/sample.mjs P08 ../qcam-edited slot_length:66
create/.venv/bin/python -IB create/tests/studio_ui.py --software --part-sample ../qcam-edited
```

Open `qcam-review-check.html` in a browser to verify the download label, filename, STL data and layout at 320, 390 and 1024 pixels. The check runs offline.

## Deploy for user and server installs

Use the steps below with these changes for a public release. Enable both **User Install** and **Guild Install** in the Discord portal. Keep the scope at `applications.commands` only. Set `DISCORD_SCOPE=global` on the service and the registration machine and leave `DISCORD_GUILD_ID` unset. The default without an explicit global flag still requires one server ID. Never give the running service a bot token.

The service exposes the install page at `/`, usage help at `/support`, and Discord-specific terms and privacy notices at `/terms` and `/privacy`. The notices describe the QCAM deployment on Railway. If you run your own copy, update the contact, provider and policy text for your deployment before publishing. Enter the HTTPS policy links and `/interactions` URL in the portal. Use `/healthz` for the host health check.

Run `node discord/register.mjs` to preview the global command, then use the same one-time registration step below. Global registration only creates or updates `/qcam`. It enables servers, bot DMs and private channels. Test a user installation first, including a private edit. Global registration, installation and App Directory verification are separate steps. Disconnect the endpoint and stop the service to take the handler offline.

## Connect one test server

1. Create a dedicated application in the [Discord Developer Portal](https://discord.com/developers/applications). Install it in a test server you manage with the `applications.commands` scope. The app does not need message content, privileged intents or administrator access.
2. Set the application ID, server ID and application public key as `DISCORD_APP_ID`, `DISCORD_GUILD_ID` and `DISCORD_PUBLIC_KEY`. Keep the bot token out of the running service. The application public key is the 64-character hex value from General Information.
3. Run `node discord/app.mjs`. It binds to loopback on port 8080 by default. Use an HTTPS reverse proxy or a container host for Discord. Set `QCAM_BIND=public` only behind the host's ingress. The optional container is built from the repository root with `docker build -f discord/Dockerfile -t qcam-discord .`. Use one always-on replica. Health check `GET /healthz`.
4. In General Information, set the Interactions Endpoint URL to `https://YOUR-HOST/interactions`. Saving it should pass Discord's signed PING check.
5. On a trusted machine, set the same app and server IDs. Supply `DISCORD_BOT_TOKEN` to the registration process through your secret manager, then run `node discord/register.mjs --apply`. This creates or updates just the guild command named `qcam`. Remove the token from the setup environment. Never paste tokens in chat or commit them.
6. Run `/qcam example` from a channel. Check that a second member cannot see the private reply. Repeat with `share:True` using a public sample. Confirm the PNG appears inline, the HTML downloads and the STL opens at the displayed dimensions. Check a rejected edit, then a private revision. Share the comparison and have a second member change their vote. Uninstall the app from the test server and stop its host to roll back.

## Operating limits

- The HTTP endpoint verifies Discord signatures with Node's built-in Ed25519 support. It checks the application ID and either the configured server or the installation owners and context supplied by Discord. Discord gets an immediate deferred acknowledgement before the worker starts.
- One job at a time, three jobs per member and twelve total per rolling minute. Creating, editing, rotating and sharing each cost one job. Opening a form and voting do not run the model. Per-process replay and rate information expires after about five minutes and is discarded on restart. Limit requests at the hosting edge as well. These controls do not cap hosting charges.
- In-memory review state lasts 15 minutes per message. It contains the most recent two sets of dimensions, orientation, channel and member IDs, interaction IDs and up to 100 members’ votes. Only the creator can use a private card. A shared card can be reviewed or copied only in its original channel.
- The renderer calls the existing checked-in portable engine with numeric fields or an example ID. There are no uploads, paid model calls, machine commands or persistent model storage. Disable request-body and webhook URL logging at the proxy. Interaction tokens are sensitive.
- The worker has a 15-second timeout. The input limit is 64 KiB. The PNG limit is 1 MiB and each STL is capped at 2 MiB. The viewer embeds one or two STLs. Check service health and Discord permissions if a deferred reply fails.

[Buttons and forms](https://docs.discord.com/developers/components/reference) · [Discord interactions](https://docs.discord.com/developers/interactions/overview) · [Command registration](https://docs.discord.com/developers/interactions/application-commands) · [Responses and attachments](https://docs.discord.com/developers/interactions/receiving-and-responding)
