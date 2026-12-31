// Fixed response bodies. No request headers, Discord messages or saved projects in these pages.
const contact = '<a href="https://www.mazenzwin.com/contact">Contact the maintainer</a>';
const project = '<a href="https://github.com/Zwin-ux/QCAM">Create on GitHub</a>';

function page(title, body) {
  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>${title} · Create for Discord</title>
<style>
  * { box-sizing:border-box }
  body { margin:0 auto; max-width:730px; padding:0 22px; color:#172433; background:#fafbfc;
    font:17px/1.6 system-ui,sans-serif; overflow-wrap:anywhere }
  header,footer { display:flex; align-items:baseline; flex-wrap:wrap; gap:8px 22px; font-size:15px; padding:24px 0 }
  header { border-bottom:1px solid #d5dee6 }
  header a:first-child { font-weight:800; color:inherit; letter-spacing:-.03em; margin-right:auto; text-decoration:none }
  footer { border-top:1px solid #d5dee6; margin-top:48px }
  h1,h2 { line-height:1.16; letter-spacing:-.035em; text-wrap:balance }
  h1 { font-size:clamp(2.1rem,6vw,3.4rem); margin:48px 0 20px }
  h2 { font-size:1.3rem; margin:34px 0 8px }
  p { margin:8px 0 16px }
  a { color:#006953; text-underline-offset:3px }
  a:focus-visible { outline:3px solid #1e96d0; outline-offset:4px }
  .install { display:inline-block; font-weight:600; text-decoration:none; color:white;
    background:#006953; padding:11px 18px; border-radius:8px; margin-top:8px }
  code { background:#e1eeeb; padding:3px 6px; border-radius:4px }
  @media (prefers-color-scheme:dark) {
    body { color:#e5ebf2; background:#101922 }
    a { color:#77e2c1 } code { background:#19382f } header,footer { border-color:#345 }
  }
</style>
</head>
<body>
<header><a href="/">Create for Discord</a><a href="/privacy">Privacy</a><a href="/terms">Terms</a><a href="/support">Help</a></header>
<main><h1>${title}</h1>${body}</main>
<footer>${project}${contact}</footer>
</body>
</html>`;
}

export function publicPages(app) {
  return new Map([
    ['/', page('Make a part in Discord', `
<p>Start with <code>/qcam example</code> or enter dimensions for a plate, flange or bracket. Create replies with a preview, an STL in millimetres and a 3D viewer you can open offline.</p>
<p><a class="install" href="https://discord.com/oauth2/authorize?client_id=${app}">Add to Discord</a></p>
<h2>Try a design change</h2>
<p>Choose <strong>Edit features</strong> on example P08. Change the slot length from 62 to 66 mm and open <strong>review.html</strong>. Compare both versions at the same scale. The longer slot removes 480 mm³ of material.</p>
<p>Download <strong>model.qpart</strong> to keep editing. In Create choose <strong>File → Open part</strong>. The model rebuilds locally from its dimensions.</p>
<h2>Review together</h2>
<p>Replies start private. Share a comparison to let people in the channel vote. Discord receives the dimensions and files either way. Use only non-confidential designs.</p>`)],
    ['/privacy', page('Privacy policy', `
<p>Create for Discord · Effective 30 December 2026</p>
<p>Use public examples or non-confidential dimensions only. Discord receives the inputs and files even for replies visible only to you.</p>
<h2>Data used to answer you</h2>
<p>Discord sends signed interaction data to Create. This can include the command, dimensions, example ID, button, vote, attached message context, profile and permissions data, user, server, channel and interaction IDs, and a temporary reply token. Create uses it to check access, build and compare models, count votes, respond through Discord and limit abuse. It does not request access to read channel history.</p>
<h2>What stays on the service</h2>
<p>Create builds files in memory and has no project database. It keeps request IDs, user IDs and times in memory for about five minutes to limit requests and reject repeats. Each interactive result holds up to two dimension sets, orientation, channel, member and interaction IDs and votes in memory for up to 15 minutes or until restart. The app does not store tokens for later use or log request bodies or model files.</p>
<h2>Where data goes</h2>
<p>Railway hosts Create and may keep operational metadata such as network addresses, paths, response times and status codes. Discord delivers and retains interactions, messages and attachments under its own policies. Sharing a comparison makes both versions available in the channel. Other people may save copies. The downloaded 3D viewer runs locally.</p>
<p>Create does not sell data, use advertising trackers or send your designs to an AI provider. See the <a href="https://discord.com/privacy">Discord privacy policy</a> and <a href="https://railway.com/legal/privacy">Railway privacy policy</a>.</p>
<h2>Access and deletion</h2>
<p>Remove Create from your account or server to stop that installation. Manage messages and attachments in Discord and delete local downloads on your device. Expiring the controls does not delete those copies.</p>
<p>${contact} for data access, correction or deletion requests. Include “Create Discord privacy” and the approximate time of the interaction. Do not send tokens or designs. Copies held by other people or providers are outside Create’s control.</p>`)],
    ['/terms', page('Terms of use', `
<p>Create for Discord · Effective 30 December 2026</p>
<p>QCAM contributors provide this free early-access tool for non-confidential design exploration. By using it you agree to these terms and to follow <a href="https://discord.com/terms">Discord’s terms</a> and the rules of your server.</p>
<h2>Use and sharing</h2>
<p>Only enter information you have permission to share. Keep confidential measurements, personal information and regulated technical data out of the app. Do not disrupt the service, bypass rate limits or use it for unlawful activity. Create may restrict access to prevent abuse.</p>
<p>You retain your rights in your inputs and designs. You allow Create to process them and return results through Discord to the audience you select. A shared comparison includes both revisions. Read the <a href="/privacy">privacy policy</a> before using the app.</p>
<h2>Model limitations</h2>
<p>The preview and STL represent nominal geometry. A closed mesh or a vote does not establish safety or suitability for manufacturing. Independently check dimensions, tolerances, materials, loads and the manufacturing process before using any part. Create cannot operate equipment.</p>
<h2>Availability</h2>
<p>Features and limits may change. The service is provided as is, without warranties of availability or fitness for a particular use to the extent permitted by law. You may stop using it at any time. ${contact} with questions.</p>`)],
    ['/support', page('Using Create', `
<p>Choose <code>/qcam example</code> in Discord. Try P01–P40 for plates, F01–F30 for flanges or A01–A30 for brackets.</p>
<h2>Edit and compare</h2>
<p>Use <strong>Edit size</strong> or <strong>Edit features</strong> for a private copy. Enter millimetres and use zero for omitted features. Use <strong>Turn 90°</strong> for a different preview. Download <strong>review.html</strong> and open it in a browser for interactive rotation and comparison.</p>
<h2>When a button stops working</h2>
<p>Download <strong>model.qpart</strong> for the latest version. For an earlier version, choose <strong>Before</strong> in the viewer and download the editable part. Open it with <strong>File → Open part</strong> in Create. On older versions, paste the file contents into Local chat.</p>
<p>Run the command again after 15 minutes or after a service restart. If Create is busy, wait a minute. The service accepts three model jobs per user per minute and twelve in total.</p>
<h2>Get help</h2>
<p>${contact} privately for account, privacy or security questions. Report reproducible bugs on ${project} with a public sample ID. Leave out personal information, private designs and credentials.</p>`)],
  ]);
}
