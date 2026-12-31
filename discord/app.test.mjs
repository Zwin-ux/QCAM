import { test } from 'node:test';
import assert from 'node:assert/strict';
import { generateKeyPairSync, sign } from 'node:crypto';
import { Readable } from 'node:stream';
import { interactions, server } from './app.mjs';
import { command, message, readCommand, render } from './parts.mjs';
import { register } from './register.mjs';

const { privateKey, publicKey } = generateKeyPairSync('ed25519');
const env = {
  DISCORD_APP_ID: '12345', DISCORD_GUILD_ID: '54321',
  DISCORD_PUBLIC_KEY: Buffer.from(publicKey.export({ format: 'jwk' }).x, 'base64url').toString('hex'),
};
const time = 1_800_000_000_000;
const now = () => time;
const option = (name, value, type = 10) => ({ name, value, type });
function event(family = 'example', options = []) {
  return {
    type: 2, id: '100', channel_id: '98765', application_id: '12345', guild_id: '54321',
    member: { user: { id: '321' } }, token: 'test-interaction',
    data: { type: 1, name: 'qcam', options: [{ type: 1, name: family, options }] },
  };
}
function signed(data, ms = time) {
  const stamp = String(Math.floor(ms / 1000));
  const body = Buffer.from(typeof data === 'string' ? data : JSON.stringify(data));
  return [{
    'content-type': 'application/json', 'x-signature-timestamp': stamp,
    'x-signature-ed25519': sign(null, Buffer.concat([Buffer.from(stamp), body]), privateKey).toString('hex'),
  }, body];
}

test('registers only /qcam on the configured guild, with all dimensions and bounded descriptions', async () => {
  const names = command.options.map(group => group.name);
  assert.deepEqual(names, ['plate', 'flange', 'bracket', 'example']);
  for (const group of command.options) {
    assert.ok(group.options.length < 26);
    for (const field of group.options) assert.ok(field.description.length <= 100);
  }
  await assert.rejects(register(env), /token/);
  await register({ ...env, DISCORD_BOT_TOKEN: 'synthetic' }, async (url, opts) => {
    assert.equal(url, 'https://discord.com/api/v10/applications/12345/guilds/54321/commands');
    assert.equal(opts.method, 'POST');
    assert.deepEqual(JSON.parse(opts.body), command);
    return Response.json({ application_id: '12345', guild_id: '54321', name: 'qcam' });
  });
});

test('requires a fresh Discord signature and the configured application and guild', () => {
  assert.throws(() => interactions({}), /DISCORD_APP_ID/);
  const handle = interactions(env, { now });
  const ping = signed({ type: 1 });
  assert.equal(handle(...ping).reply.type, 1);
  assert.equal(handle({}, ping[1]).status, 401);
  assert.equal(handle(ping[0], Buffer.from('{"type":1} ')).status, 401);
  assert.equal(handle(...signed(event(), time - 301_000)).status, 401);
  assert.equal(handle(...signed(event(), time + 20_000)).status, 401);
  assert.equal(handle(...signed('{')).status, 400);
  for (const wrong of [{ application_id: '19' }, { guild_id: '19' }, { member: null }]) {
    assert.equal(handle(...signed({ ...event(), ...wrong })).status, 403);
  }
});

test('rejects unknown, duplicated and mistyped fields without launching work', () => {
  const handle = interactions(env, { now });
  const id = option('id', 'A03', 3);
  for (const job of [
    event('plate'), event('other'), event('example', [id, id]),
    event('example', [option('share', 'true', 5)]), event('example', [option('id', '../', 3)]),
    event('example', [option('path', 'unsafe', 3)]),
    event('flange', [option('diameter', 501), option('thickness', 10)]),
    event('flange', [option('diameter', 50), option('thickness', 5), option('bolt_count', 3.5, 4)]),
  ]) {
    const out = handle(...signed(job));
    assert.equal(out.reply.type, 4);
    assert.equal(out.reply.data.flags, 64);
    assert.equal(out.run, undefined);
  }
});

test('defers privately, limits work, rejects replays, then releases a shared result', async () => {
  let clock = time;
  const replies = [];
  const handle = interactions(env, {
    now: () => clock,
    build: async () => ({ error: 'Example validation message.' }),
    send: async (url, options) => {
      assert.equal(url, 'https://discord.com/api/v10/webhooks/12345/test-interaction/messages/@original');
      assert.equal(options.method, 'PATCH');
      replies.push(JSON.parse(options.body));
      return new Response(null, { status: 204 });
    },
  });
  const invoke = (id, options = []) => handle(...signed({ ...event('example', options), id }, clock));
  const job = invoke('1');
  assert.deepEqual(job.reply, { type: 5, data: { flags: 64 } });
  assert.equal(replies.length, 0);
  assert.equal(invoke('1').status, 409);
  assert.equal(invoke('2').reply.type, 4);
  await job.run();
  const shared = invoke('2', [option('share', true, 5)]);
  assert.equal(shared.reply.data.flags, 0);
  await shared.run();
  await invoke('3').run();
  assert.equal(invoke('4').reply.type, 4);
  clock += 61_000;
  await invoke('5').run();
  assert.equal(replies.length, 4);
  assert.deepEqual(replies[0].allowed_mentions.parse, []);
});

test('limits total jobs across members and hides internal worker errors', async () => {
  let replies = 0;
  const handle = interactions(env, {
    now,
    build: async () => { throw new Error('Internal detail'); },
    send: async (_url, opts) => {
      const content = JSON.parse(opts.body).content;
      if (content.includes('could not check') && !content.includes('Internal detail')) replies++;
      return new Response(null, { status: 204 });
    },
  });
  const byMember = id => handle(...signed({ ...event(), id, member: { user: { id } } }));
  for (let i = 1; i <= 12; i++) await byMember(String(i)).run();
  assert.equal(replies, 12);
  assert.equal(byMember('13').reply.type, 4);
});

test('HTTP boundary handles a signed PING, limits bodies and delivers real files after deferral', async () => {
  const done = Promise.withResolvers();
  const app = server(env, {
    now, send: async (url, opts) => {
      done.resolve(opts);
      return new Response(null, { status: 204 });
    },
  });
  const request = ([headers, body], path = '/interactions', method = 'POST') => new Promise(resolve => {
    const req = Object.assign(Readable.from([body]), { headers, url: path, method });
    const res = {
      writeHead(code) { this.code = code; },
      end(data) { resolve([this.code, JSON.parse(data)]); },
    };
    app.emit('request', req, res);
  });
  const ping = signed({ type: 1 });
  assert.deepEqual(await request(ping), [200, { type: 1 }]);
  assert.equal((await request(ping, '/healthz', 'GET'))[0], 200);
  assert.equal((await request(ping, '/unknown'))[0], 404);
  assert.equal((await request(ping, '/interactions', 'GET'))[0], 405);
  assert.equal((await request([{}, Buffer.alloc(0)]))[0], 415);
  assert.equal((await request([ping[0], Buffer.alloc(65_537)]))[0], 413);
  assert.equal((await request([ping[0], Buffer.from('{}')]))[0], 401);
  const ack = await request(signed(event()));
  assert.deepEqual(ack, [200, { type: 5, data: { flags: 64 } }]);
  const { body } = await done.promise;
  const payload = JSON.parse(body.get('payload_json'));
  assert.match(payload.embeds[0].title, /^P08/);
  assert.match(payload.embeds[0].description, /126 × 70 × 8 mm/);
  assert.match(payload.embeds[0].description, /slot.*holes/);
  assert.equal(payload.embeds[0].image.url, 'attachment://preview.png');
  const image = Buffer.from(await body.get('files[0]').arrayBuffer());
  assert.equal(image.toString('hex', 0, 8), '89504e470d0a1a0a');
  assert.equal(image.readUInt32BE(16), 720);
  const mesh = Buffer.from(await body.get('files[1]').arrayBuffer());
  assert.equal(mesh.length, 84 + 50 * mesh.readUInt32LE(80));
  assert.equal(body.get('files[1]').name, 'model.stl');
});

test('builds and checks all three part families with real engine geometry', async () => {
  const cases = [
    ['plate', { length: 100, width: 60, thickness: 8, slot_length: 44, slot_width: 10 }, 1],
    ['bracket', { length: 80, width: 35, height: 50, thickness: 6, hole_diameter: 5, inset_x: 12 }, 4],
    ['flange', { diameter: 90, thickness: 7, bore_diameter: 25, bolt_circle: 65,
      bolt_count: 6, hole_diameter: 5 }, 7],
  ];
  for (const [family, fields, openings] of cases) {
    const options = Object.entries(fields).map(([k, v]) => option(k, v, k === 'bolt_count' ? 4 : 10));
    const model = await render(readCommand(event(family, options).data).spec);
    assert.equal(model.openings, openings);
    if (family === 'flange') assert.match(model.details, /6 × Ø5 holes on Ø65 PCD/);
    assert.ok(model.volume > 0 && model.png.length > 500 && model.stl.length > 84);
    assert.equal(model.stl.subarray(0, 80).toString('ascii'), 'Create   /   units mm'.padEnd(80));
  }
  const invalid = await render({ kind: 'flange', diameter: 40, thickness: 8, bore_diameter: 41 });
  assert.match(invalid.error, /bore/);
  assert.equal(JSON.parse(message(invalid).body).attachments, undefined);
  assert.match((await render({ kind: 'example', id: 'F99' })).error, /sample/);
});

test('checks all 100 sample previews and attachments', { skip: !process.env.QCAM_CHECK_CATALOG }, async () => {
  for (const [prefix, count] of [['P', 40], ['F', 30], ['A', 30]]) {
    for (let i = 1; i <= count; i++) {
      const id = prefix + String(i).padStart(2, '0');
      const data = event('example', [option('id', id, 3)]).data;
      const model = await render(readCommand(data).spec);
      assert.ok(model.title.startsWith(id), id);
      const form = await new Response(message(model).body).formData();
      const embed = JSON.parse(form.get('payload_json')).embeds[0];
      assert.equal(embed.image.url, 'attachment://' + form.get('files[0]').name);
      assert.deepEqual(Buffer.from(await form.get('files[0]').arrayBuffer()), model.png);
      assert.deepEqual(Buffer.from(await form.get('files[1]').arrayBuffer()), model.stl);
      const [version] = embedded(await form.get('files[2]').text());
      assert.deepEqual(Buffer.from(version.stl, 'base64'), model.stl);
      assert.deepEqual(version.spec, model.spec);
      assert.equal(form.get('files[3]').name, 'model.qpart');
      assert.deepEqual(JSON.parse(await form.get('files[3]').text()), { ...version.spec, units: 'mm' });
      assert.equal(model.stl.length, 84 + 50 * model.stl.readUInt32LE(80));
    }
  }
});

function session() {
  let clock = time;
  let seq = 100, delivery;
  const handle = interactions(env, {
    now: () => clock,
    send: async (_url, { body }) => {
      delivery = body;
      return new Response(null, { status: 204 });
    },
  });
  const invoke = (interaction, user = '321', channel = '98765') => handle(...signed({
    ...event(), ...interaction, id: String(++seq), member: { user: { id: user } }, channel_id: channel,
  }, clock));
  const click = (card, action, ...who) => {
    const button = card.components.flatMap(row => row.components).find(b => b.custom_id.endsWith(':' + action));
    assert.ok(button);
    return invoke({ type: 3, data: { component_type: 2, custom_id: button.custom_id } }, ...who);
  };
  const submit = (modal, changes, ...who) => invoke({ type: 5, data: {
    custom_id: modal.custom_id,
    components: modal.components.map(({ component: input }) => ({
      type: 18, component: {
        type: 4, custom_id: input.custom_id, value: changes[input.custom_id] ?? input.value,
      },
    })),
  } }, ...who);
  async function finish(job, flags = 64) {
    assert.deepEqual(job.reply, { type: 5, data: { flags } });
    delivery = null;
    await job.run();
    if (typeof delivery === 'string') return JSON.parse(delivery);
    const card = JSON.parse(delivery.get('payload_json'));
    assert.equal(delivery.get('files[2]').name, 'review.html');
    const html = await delivery.get('files[2]').text();
    assert.doesNotMatch(html, /test-interaction|<script src=|<iframe/);
    assert.match(html, /default-src 'none'/);
    const versions = embedded(html);
    const mesh = Buffer.from(await delivery.get('files[1]').arrayBuffer());
    const png = Buffer.from(await delivery.get('files[0]').arrayBuffer());
    assert.deepEqual(Buffer.from(versions.at(-1).stl, 'base64'), mesh);
    const file = delivery.get('files[3]');
    assert.equal(file.name, 'model.qpart');
    assert.equal(card.attachments[3].filename, file.name);
    assert.deepEqual(JSON.parse(await file.text()), { ...versions.at(-1).spec, units: 'mm' });
    assert.match(card.embeds[0].fields.at(-1).value, /File → Open part/);
    return { ...card, versions, mesh, png };
  }
  return { invoke, click, submit, finish, advance: ms => { clock += ms; } };
}

function embedded(html) {
  return JSON.parse(/<script type="application\/json" id="models">([^<]+)<\/script>/.exec(html)[1]);
}

function privateError(job) {
  assert.equal(job.run, undefined);
  assert.equal(job.reply.type, 4);
  assert.equal(job.reply.data.flags, 64);
}

test('edits a private plate, compares real STLs and shares both only on request', async () => {
  const { invoke, click, submit, finish, advance } = session();
  const plate = await finish(invoke(event('plate', [
    option('length', 100), option('width', 60), option('thickness', 8),
    option('slot_length', 36), option('slot_width', 10),
  ])));
  assert.equal(plate.versions.length, 1);
  assert.equal(plate.components.length, 1);
  privateError(click(plate, 'share', '222'));
  privateError(click(plate, 'features', '321', '444'));
  const { reply } = click(plate, 'features');
  assert.equal(reply.type, 9);
  const modal = reply.data;
  assert.equal(modal.components.length, 5);
  assert.ok(modal.components.every(row => row.type === 18 && row.component.type === 4));
  assert.equal(modal.components[0].component.value, '36');
  privateError(submit(modal, { slot_length: '64' }, '222'));
  privateError(submit(modal, {}));
  for (const length of ['501', '1e-8', '1;ls', 'NaN', ' ', '-1']) {
    privateError(submit(modal, { slot_length: length }));
  }
  const duplicate = structuredClone(modal);
  duplicate.components[1] = duplicate.components[0];
  privateError(submit(duplicate, { slot_length: '64' }));
  const extra = structuredClone(modal);
  extra.components[0].component.custom_id = 'share';
  privateError(submit(extra, { share: '1' }));
  const edited = await finish(submit(modal, { slot_length: '64' }));
  const comparison = edited.embeds[0].fields.find(field => field.name === 'Before → after');
  assert.match(comparison.value, /36 → 64 mm\nNominal volume  -2,240 mm³/);
  assert.deepEqual(edited.versions[0], plate.versions[0]);
  assert.notDeepEqual(edited.mesh, plate.mesh);
  assert.equal(edited.components[0].components.at(-1).label, 'Share both versions');
  const shared = await finish(click(edited, 'share'), 0);
  assert.deepEqual(shared.versions, edited.versions);
  assert.equal(shared.components.length, 2);
  privateError(click(edited, 'turn')); // Existing three-job limit includes shares and edits.
  advance(61_000);
  const turned = await finish(click(shared, 'turn', '222'));
  assert.deepEqual(turned.versions, edited.versions);
  assert.notDeepEqual(turned.png, edited.png);
  assert.match(turned.embeds[0].title, /90°/);
  assert.equal(turned.components.length, 1);
  advance(15 * 60_000);
  privateError(click(shared, 'yes'));
  privateError(submit(modal, { slot_length: '72' }));
});

test('a shared review has one changeable vote per member and edits branch privately', async () => {
  const { invoke, click, submit, finish } = session();
  const card = await finish(invoke(event('example', [option('share', true, 5)])), 0);
  const counts = response => {
    assert.equal(response.reply.type, 7);
    assert.equal(response.reply.data.attachments, undefined);
    return response.reply.data.components[1].components.map(button => button.label);
  };
  assert.deepEqual(counts(click(card, 'yes', '111')), ['Looks good · 1', 'Needs changes · 0']);
  assert.deepEqual(counts(click(card, 'yes', '111')), ['Looks good · 1', 'Needs changes · 0']);
  assert.deepEqual(counts(click(card, 'yes', '222')), ['Looks good · 2', 'Needs changes · 0']);
  assert.deepEqual(counts(click(card, 'no', '111')), ['Looks good · 1', 'Needs changes · 1']);
  privateError(click(card, 'yes', '333', '444'));
  const modal = click(card, 'size', '222').reply.data;
  privateError(submit(modal, { thickness: '9' }, '111'));
  const edited = await finish(submit(modal, { thickness: '9' }, '222'));
  assert.equal(edited.components.length, 1);
  assert.equal(edited.versions[0].spec.thickness, 8);
  assert.equal(edited.versions[1].spec.thickness, 9);
  privateError(click(edited, 'share', '321'));
  const revised = await finish(click(edited, 'share', '222'), 0);
  assert.deepEqual(counts(click(revised, 'no', '222')), ['Looks good · 0', 'Needs changes · 1']);
  assert.deepEqual(counts(click(card, 'yes', '222')), ['Looks good · 1', 'Needs changes · 1']);
});

test('invalid flange and bracket edits leave the original usable and private', async () => {
  for (const [id, key, bad, good] of [['F01', 'bore_diameter', '499', '12'], ['A01', 'thickness', '500', '5.5']]) {
    const { invoke, click, submit, finish } = session();
    const card = await finish(invoke(event('example', [option('id', id, 3)])));
    const modal = click(card, 'size').reply.data;
    if (id === 'F01') {
      const features = click(card, 'features').reply.data;
      privateError(submit(features, { bolt_count: '3.5' }));
      privateError(submit(features, { bolt_count: '17' }));
    }
    const invalid = await finish(submit(modal, { [key]: bad }));
    assert.ok(invalid.content && !invalid.attachments);
    const valid = await finish(submit(modal, { [key]: good }));
    assert.equal(valid.versions[1].spec[key], Number(good));
    assert.deepEqual(valid.versions[0].spec, card.versions[0].spec);
  }
});

test('caps distinct reviewers and refuses to replay an old vote over a newer one', async () => {
  let card;
  const handle = interactions(env, {
    now, send: async (_url, { body }) => {
      card = JSON.parse(body.get('payload_json'));
      return new Response(null, { status: 204 });
    },
  });
  await handle(...signed(event('example', [option('share', true, 5)]))).run();
  const vote = (user, id, index) => handle(...signed({
    ...event(), type: 3, id: String(id), member: { user: { id: String(user) } },
    data: { component_type: 2, custom_id: card.components[1].components[index].custom_id },
  }));
  for (let i = 1; i <= 100; i++) assert.equal(vote(i, 100 + i, 0).reply.type, 7);
  privateError(vote(101, 201, 0));
  assert.equal(vote(1, 202, 1).reply.data.components[1].components[0].label, 'Looks good · 99');
  privateError(vote(1, 101, 0));
  assert.equal(vote(2, 203, 1).reply.data.components[1].components[1].label, 'Needs changes · 2');
});

const globalEnv = { DISCORD_APP_ID: env.DISCORD_APP_ID, DISCORD_PUBLIC_KEY: env.DISCORD_PUBLIC_KEY, DISCORD_SCOPE: 'global' };

test('global registration is explicit and covers both install types and all chat contexts', async () => {
  assert.throws(() => interactions({ ...env, DISCORD_SCOPE: 'global' }), /never both/);
  assert.throws(() => interactions({ ...globalEnv, DISCORD_SCOPE: 'unknown' }), /explicitly/);
  await register({ ...globalEnv, DISCORD_BOT_TOKEN: 'synthetic' }, async (target, options) => {
    assert.equal(target, 'https://discord.com/api/v10/applications/12345/commands');
    assert.equal(options.method, 'POST');
    assert.equal(options.redirect, 'error');
    const definition = JSON.parse(options.body);
    assert.deepEqual(definition, { ...command, integration_types: [0, 1], contexts: [0, 1, 2] });
    return Response.json({ ...definition, application_id: '12345' });
  });
  await assert.rejects(register({ ...globalEnv, DISCORD_BOT_TOKEN: 'synthetic' },
    async () => Response.json({ application_id: '12345', name: 'qcam' })), /Unexpected/);
});

test('global interactions must belong to an authorized server or the invoking user', () => {
  const guild = { ...event(), context: 0, authorizing_integration_owners: { 0: env.DISCORD_GUILD_ID } };
  const mine = { 1: '321' };
  const dm = { ...event(), user: { id: '321' }, member: undefined, guild_id: undefined, context: 2,
    authorizing_integration_owners: mine };
  const check = input => interactions(globalEnv, { now })(...signed(input));
  for (const valid of [guild, { ...guild, authorizing_integration_owners: mine }, dm,
    { ...dm, context: 1 }, { ...dm, context: 1, authorizing_integration_owners: { 0: '0' } }]) {
    assert.deepEqual(check(valid).reply, { type: 5, data: { flags: 64 } });
  }
  for (const wrong of [event(), { ...guild, guild_id: '1000' }, { ...guild, context: 1 },
    { ...dm, context: 0 }, { ...dm, member: event().member }, { ...dm, user: { id: '999' } },
    { ...dm, authorizing_integration_owners: { 0: '0' } }, { ...dm, application_id: '5' }]) {
    assert.equal(check(wrong).status, 403);
  }
  assert.equal(interactions(env, { now })(...signed(dm)).status, 403);
});

test('only fixed public pages are served, with no active scripts or host header reflection', async () => {
  const app = server(globalEnv, { now });
  const request = (url, method = 'GET') => new Promise(resolve => {
    const req = Object.assign(Readable.from([]), { headers: { host: 'example.invalid' }, url, method });
    app.emit('request', req, {
      writeHead(status, headers) { this.status = status; this.headers = headers; },
      end(content) { resolve({ status: this.status, headers: this.headers, content }); },
    });
  });
  for (const path of ['/', '/terms', '/privacy', '/support']) {
    const { status, headers, content } = await request(path);
    assert.equal(status, 200);
    assert.match(headers['Content-Security-Policy'], /default-src 'none'/);
    assert.doesNotMatch(content, /example.invalid|<script|test-interaction/i);
    if (path === '/') assert.match(content, /authorize\?client_id=12345"/);
    if (path === '/privacy') assert.match(content, /deletion requests/);
    assert.equal((await request(path, 'HEAD')).content, undefined);
  }
  assert.equal((await request('/privacy', 'POST')).status, 404);
  assert.equal((await request('/../discord/model.py')).status, 404);
  assert.equal((await request('/interactions')).status, 405);
});
