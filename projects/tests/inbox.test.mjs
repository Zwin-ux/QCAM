import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import test from 'node:test';
import { openInbox, parsePart } from '../inbox.mjs';
import { mount } from '../view.mjs';
import { fixture, session } from './test-client.mjs';
import { settings } from '../server.mjs';

const { JSDOM } = createRequire(import.meta.url)('jsdom');
const html = readFileSync(new URL('../index.html', import.meta.url), 'utf8');
const plate = JSON.parse(readFileSync(new URL('../../create/docs/plate.json', import.meta.url)))[7].spec;
const body = JSON.stringify(plate);
test('signed-out, sign-in change and stale confirmations cannot write', async () => {
  const state = fixture(assert);
  state.session = null;
  assert.equal(await openInbox(state.client), null);
  assert.equal(state.requests.length, 0);
  for (const target of [null, session('bob', 'second'), session('alice', 'second')]) {
    state.session = session('alice', 'first');
    const box = await openInbox(state.client);
    const pending = box.prepare(body);
    state.session = target;
    await assert.rejects(pending.save(), /changed/);
    assert.equal(state.rows.length, 0);
  }
  state.session = session('alice', 'first');
  const box = await openInbox(state.client);
  const draft = box.prepare(body);
  box.close();
  await assert.rejects(draft.save());
  state.afterRead = () => { state.session = null; };
  await assert.rejects(openInbox(state.client), /changed/);
});

test('copies are explicit, immutable, retry-safe and checked again before download', async () => {
  const state = fixture(assert);
  const box = await openInbox(state.client);
  for (const wrong of [body + body, body.replace('{', '{"kind":"plate",'),
    JSON.stringify({ ...plate, extra: 12 }), 'null', JSON.stringify({ ...plate, units: 'in' }),
    ' '.repeat(8193), JSON.stringify({ ...plate, length: '15' })]) {
    assert.throws(() => parsePart(wrong));
  }
  const pending = box.prepare(body);
  assert.throws(() => { pending.part.width = 300; });
  assert.equal(state.rows.length, 0);
  await pending.save();
  await assert.rejects(pending.save());
  assert.equal(state.rows.length, 1);
  assert.deepEqual(Object.keys(state.requests[1]).sort(), ['item_id', 'owner_id', 'part', 'slot']);
  const live = await openInbox(state.client);
  const item = live.items[0];
  assert.deepEqual(JSON.parse(await live.download(item)), plate);
  await assert.rejects(live.remove({ ...item }));
  state.rows[0].saved_at = new Date(1).toISOString();
  await assert.rejects(live.download(item));
  await assert.rejects(live.remove(item));
  state.rows[0].saved_at = item.saved_at;
  await live.remove(item);
  assert.equal(state.rows.length, 0);
  state.rows = Array.from({ length: 100 }, (_, i) => ({ ...item, slot: i + 1 }));
  const full = await openInbox(state.client);
  assert.equal(full.full, true);
  assert.throws(() => full.prepare(body));
});

test('preview requires public, paired HTTPS endpoints and a known provider', () => {
  const base = 'https://ep-demo.neonauth.c-11.us-east-2.aws.neon.tech/neondb/auth';
  assert.equal(settings(base).data, base.replace('.neonauth.', '.apirest.').replace('/auth', '/rest/v1'));
  for (const bad of [base + '?foo=1', base.replace('https:', 'http:'), 'https://example.com/a/auth',
    base.replace('ep-demo', 'owner@ep-demo'), base.replace('neon.tech', 'neon.tech.example.org')]) {
    assert.throws(() => settings(bad));
  }
  assert.throws(() => settings(base, 'other'));
});

test('choose, review, cancel, save, confirm removal, sign out, sign in', async t => {
  const state = fixture(assert);
  const { window } = new JSDOM(html, { url: 'http://localhost:5173/' });
  t.after(() => window.close());
  const doc = window.document;
  const click = async name => {
    const b = [...doc.querySelectorAll('button')].find(el => el.textContent === name);
    assert.ok(b, name);
    await b.onclick();
  };
  const choose = async () => {
    const input = doc.querySelector('input');
    Object.defineProperty(input, 'files', { configurable: true,
      value: [{ name: 'sample.qpart', size: body.length, text: async () => body }] });
    await input.onchange();
  };
  await mount(state.client, ['google'], window);
  await choose();
  assert.match(doc.querySelector('section').textContent, /Slot length62 mm/);
  await click('Cancel');
  assert.equal(state.rows.length, 0);
  await choose();
  await click('Save to my inbox');
  assert.equal(state.rows.length, 1);
  window.confirm = () => false;
  await click('Remove');
  assert.equal(state.rows.length, 1);
  window.confirm = () => true;
  await click('Remove');
  assert.equal(state.rows.length, 0);
  await click('Sign out');
  assert.doesNotMatch(doc.body.textContent, /alice|Save to my inbox/);
  await click('Continue with Google');
  assert.deepEqual(state.provider, { provider: 'google', callbackURL: 'http://localhost:5173/' });
});
