import { createPublicKey, verify } from 'node:crypto';
import { createServer } from 'node:http';
import { message, readCommand, render } from './parts.mjs';
import { publicPages } from './pages.mjs';
import { reviews } from './reviews.mjs';

const maxBody = 64 * 1024;
const ephemeral = 64;
const isId = value => typeof value === 'string' && /^[1-9]\d{0,19}$/.test(value);

export function ids(env) {
  const { DISCORD_APP_ID: app, DISCORD_GUILD_ID: guild } = env;
  if (!isId(app)) throw new Error('Set DISCORD_APP_ID.');
  if (env.DISCORD_SCOPE === 'global' && guild === undefined) return { app };
  if (!isId(guild) || (env.DISCORD_SCOPE && env.DISCORD_SCOPE !== 'guild')) {
    throw new Error('Set DISCORD_GUILD_ID or explicitly select global scope, never both.');
  }
  return { app, guild };
}

function privateReply(content) {
  return { type: 4, data: { content, flags: ephemeral, allowed_mentions: { parse: [] } } };
}

function readKey(hex) {
  if (!/^[a-f0-9]{64}$/i.test(hex)) throw new Error('Set the Discord application public key.');
  return createPublicKey({
    format: 'jwk',
    key: { kty: 'OKP', crv: 'Ed25519', x: Buffer.from(hex, 'hex').toString('base64url') },
  });
}

// Global installs are opt-in. Require Discord's signed authorization for this interaction.
// A shared button may be clicked by a different user than the one who installed the app.
function actor(event, guild) {
  const inServer = isId(event.guild_id);
  const user = inServer ? event.member?.user?.id : event.user?.id;
  if (!isId(user)) return null;
  if (guild) return guild === event.guild_id ? user : null;
  const owners = event.authorizing_integration_owners;
  if (!owners || Array.isArray(owners) || typeof owners !== 'object') return null;
  const personal = isId(owners['1']) && (event.type !== 2 || owners['1'] === user);
  if (inServer && event.context === 0 && (owners['0'] === event.guild_id || personal)) return user;
  if (event.guild_id != null || event.member != null) return null;
  if (event.context === 1 && (owners['0'] === '0' || personal)) return user;
  return event.context === 2 && personal ? user : null;
}

// Validate the exact bytes before decoding JSON.
export function interactions(env, { now = Date.now, build = render, send = fetch } = {}) {
  const { app, guild } = ids(env);
  const key = readKey(env.DISCORD_PUBLIC_KEY);
  const seen = new Map();
  const cards = reviews(now);
  let active = false;

  async function deliver(token, job) {
    let result;
    try {
      result = await build(job.spec, job);
    } catch {
      result = { error: 'Create could not check this part. Try simpler dimensions.' };
    }
    const controls = result.error ? [] : cards.save(job, result);
    const target = 'https://discord.com/api/v10/webhooks/' + app + '/' + encodeURIComponent(token)
      + '/messages/@original';
    const response = await send(target, {
      method: 'PATCH', ...message(result, controls, job.turn), redirect: 'error', signal: AbortSignal.timeout(12_000),
    });
    await response.body?.cancel();
    if (!response.ok) throw new Error('Reply rejected.');
  }

  return function handle(headers, raw) {
    const timestamp = headers['x-signature-timestamp'];
    const signature = headers['x-signature-ed25519'];
    const time = now();
    const age = time - Number(timestamp) * 1000;
    if (!/^\d{10}$/.test(timestamp) || age > 300_000 || age < -5_000
        || !/^[a-f0-9]{128}$/i.test(signature)
        || !verify(null, Buffer.concat([Buffer.from(timestamp), raw]), key, Buffer.from(signature, 'hex'))) {
      return { status: 401 };
    }
    let event;
    try { event = JSON.parse(raw); } catch { return { status: 400 }; }
    if (event?.type === 1) return { reply: { type: 1 } };
    if (event?.application_id !== app) return { status: 403 };
    const user = actor(event, guild);
    if (!user) return { status: 403 };
    if (![2, 3, 5].includes(event.type) || !isId(event.channel_id)
        || !isId(event.id) || typeof event.token !== 'string'
        || !/^[A-Za-z0-9_+.=\/-]{1,512}$/.test(event.token) || event.token === '.' || event.token === '..') {
      return { status: 400 };
    }
    if (seen.has(event.id)) return { status: 409 };
    const request = event.type === 2 ? readCommand(event.data) : cards.action(event, user);
    if (request?.reply) return { reply: request.reply };
    if (request?.error) return { reply: privateReply(request.error) };
    if (!request) return { reply: privateReply('Check the /qcam options. Use millimetres from 0 to 500.') };

    // Retain only accepted job IDs, member IDs and times for the replay window.
    let mine = 0, total = 0;
    for (const [id, entry] of seen) {
      if (time - entry.time > 305_000) seen.delete(id);
      else if (time - entry.time < 60_000) {
        total++;
        if (entry.user === user) mine++;
      }
    }
    if (active || total >= 12 || mine >= 3) {
      return { reply: privateReply('Create is busy. Try again in a minute.') };
    }
    const id = event.id;
    seen.set(id, { time, user });
    setTimeout(() => seen.delete(id), 305_001).unref();
    active = true;
    return {
      reply: { type: 5, data: { flags: request.share ? 0 : ephemeral } },
      run: async () => {
        try {
          await deliver(event.token, { ...request, id, owner: user, channel: event.channel_id });
        } catch {
          // Network errors can contain the webhook token. Never log request data or exceptions.
          console.error('Create could not deliver a reply to Discord.');
        } finally {
          active = false;
        }
      },
    };
  };
}

export function server(env, dependencies) {
  const handle = interactions(env, dependencies);
  const pages = publicPages(ids(env).app);
  const service = createServer({ requestTimeout: 10_000, headersTimeout: 8_000 }, async (req, res) => {
    function finish(status, data) {
      res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
      res.end(JSON.stringify(data ?? {}));
    }
    if (req.url === '/healthz' && req.method === 'GET') return finish(200, { ok: true });
    if (pages.has(req.url) && (req.method === 'GET' || req.method === 'HEAD')) {
      res.writeHead(200, {
        'Content-Type': 'text/html; charset=utf-8',
        'Cache-Control': 'public, max-age=300',
        'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
        'X-Content-Type-Options': 'nosniff',
        'Referrer-Policy': 'no-referrer',
      });
      return res.end(req.method === 'HEAD' ? undefined : pages.get(req.url));
    }
    if (req.url !== '/interactions') return finish(404);
    if (req.method !== 'POST') return finish(405);
    if (!/^application\/json(?:\s*;|$)/i.test(req.headers['content-type'] ?? '')) return finish(415);
    if (Number(req.headers['content-length']) > maxBody) return finish(413);
    const chunks = [];
    let size = 0;
    try {
      for await (const chunk of req) {
        size += chunk.length;
        if (size > maxBody) return finish(413);
        chunks.push(chunk);
      }
      const { status, reply, run } = handle(req.headers, Buffer.concat(chunks));
      finish(status ?? 200, reply);
      // Defer immediately. The model runs outside Node's event loop.
      if (run) void run();
    } catch {
      if (!res.headersSent) finish(400);
    }
  });
  service.maxConnections = 32;
  return service;
}

if (import.meta.main) {
  const host = process.env.QCAM_BIND === 'public' ? '0.0.0.0' : '127.0.0.1';
  server(process.env).listen(Number(process.env.PORT || 8080), host);
}
