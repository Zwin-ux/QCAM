import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';
import test from 'node:test';
import { partFile } from '../../discord/parts.mjs';

const { PGlite } = createRequire(import.meta.url)('@electric-sql/pglite');
const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');
const examples = ['plate', 'flange', 'angle'].flatMap(kind =>
  JSON.parse(read('../../create/docs/' + kind + '.json')).map(example => example.spec)
);
const sample = examples[7];

test('private inbox in a fresh Postgres database', async t => {
  const db = new PGlite();
  t.after(() => db.close());
  // Test fixture only. The live Data API provides verified subjects and roles.
  await db.exec(`
    CREATE ROLE anonymous;
    CREATE ROLE authenticated;
    CREATE SCHEMA neon_auth;
    CREATE TABLE neon_auth."user" (id uuid PRIMARY KEY);
    CREATE SCHEMA auth;
    GRANT USAGE ON SCHEMA auth TO authenticated;
    CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE
      AS $$ SELECT current_setting('fixture.subject', true)::uuid $$;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO authenticated;
  `);
  await db.exec(read('../001_inbox.sql'));
  const users = Object.fromEntries(['a', 'b', 'catalog', 'invalid'].map(key => [key, crypto.randomUUID()]));
  for (const id of Object.values(users)) {
    await db.query('insert into neon_auth."user" (id) values ($1)', [id]);
  }
  const as = async subject => {
    await db.exec('RESET ROLE; SET ROLE authenticated');
    await db.query("select set_config('fixture.subject', $1, false)", [users[subject]]);
  };
  const list = async () => (await db.query('select * from create_inbox order by slot')).rows;
  const insert = (owner, slot, part = sample, id = crypto.randomUUID()) =>
    db.query('insert into create_inbox (owner_id, item_id, slot, part) values ($1, $2, $3, $4) returning *',
      [users[owner], id, slot, JSON.stringify(part)]);
  const id = crypto.randomUUID();
  await t.test('signed-out clients have no permissions', async () => {
    await db.exec('SET ROLE anonymous');
    await assert.rejects(list(), { code: '42501' });
    await assert.rejects(insert('a', 1), { code: '42501' });
    await db.exec('RESET ROLE; SET ROLE authenticated');
    await assert.rejects(insert('a', 1), { code: '42501' });
  });
  await t.test('identity, timestamps, updates and ownership stay protected', async () => {
    await as('a');
    await assert.rejects(insert('b', 1), { code: '42501' });
    const [saved] = (await insert('a', 1, sample, id)).rows;
    assert.deepEqual(saved.part, sample);
    assert.ok(saved.saved_at);
    await assert.rejects(db.exec('update create_inbox set slot = 2'), { code: '42501' });
    await assert.rejects(db.exec('insert into create_inbox (saved_at) values (now())'), { code: '42501' });
    await as('b');
    assert.deepEqual(await list(), []);
    await db.exec('delete from create_inbox');
    await insert('b', 1, examples[0], id);
    assert.deepEqual((await list()).map(row => row.part), [examples[0]]);
    await as('a');
    assert.deepEqual((await list()).map(row => row.part), [sample]);
    await assert.rejects(insert('a', 2, examples[1], id), { code: '23505' });
    await assert.rejects(insert('a', 1), { code: '23505' });
    await db.exec('delete from create_inbox');
    assert.deepEqual(await list(), []);
    await as('b');
    assert.equal((await list()).length, 1);
  });
  await t.test('all 100 catalog files from the Discord writer round-trip', async () => {
    await as('catalog');
    assert.equal(examples.length, 100);
    for (const [index, spec] of examples.entries()) {
      await insert('catalog', index + 1, JSON.parse(partFile({ spec })));
    }
    const saved = (await list()).map(row => row.part);
    assert.deepEqual(saved, examples);
    const reopened = execFileSync(process.env.QCAM_PYTHON || 'python3.12', ['-IB', '-c', `
import json, sys
from pathlib import Path
base = Path(sys.argv[1])
sys.path[:0] = [str(base), str(base / 'engine')]
from studio.language import part_file
print(json.dumps([part_file(json.dumps(part)) for part in json.load(sys.stdin)]))
`, fileURLToPath(new URL('../../create/', import.meta.url))], {
      input: JSON.stringify(saved), encoding: 'utf8', env: { PATH: process.env.PATH }, timeout: 30000,
    });
    assert.deepEqual(JSON.parse(reopened), examples);
    for (const slot of [0, 101]) await assert.rejects(insert('catalog', slot), { code: '23514' });
  });
  await t.test('reject unrelated data, impossible dimensions and partial records', async () => {
    await as('invalid');
    const bad = [
      {}, [], null, 'plate', { ...sample, units: 'in' }, { ...sample, prompt: 'extra' },
      { ...sample, kind: 'other' }, { ...sample, slot_width: '15' }, { ...sample, slot_width: null },
      { ...sample, slot_length: 200 }, { ...sample, inset_x: 0 }, { ...sample, thickness: 501 },
      { ...sample, slot_length: 0.0000000001 }, { ...sample, hole_diameter: 0 },
      { ...sample, corner_radius: 0.1 }, { ...sample, width: 0 }, { ...sample, inset_y: 34, inset_x: 40 },
      { ...examples[45], bolt_count: 1 }, { ...examples[45], bolt_count: 4.5 },
      { ...examples[45], bore_diameter: examples[45].diameter }, { ...examples[45], bolt_circle: 0.1 },
      { ...examples[91], height: 1 }, { ...examples[91], inset_x: 500 },
    ];
    for (const part of bad) {
      await assert.rejects(insert('invalid', 1, part), { code: '23514' });
    }
    assert.deepEqual(await list(), []);
  });
  await t.test('account removal clears only that inbox and blocks stale saves', async () => {
    await db.exec('RESET ROLE');
    await db.query('delete from neon_auth."user" where id = $1', [users.b]);
    await as('b');
    assert.deepEqual(await list(), []);
    await assert.rejects(insert('b', 1), { code: '23503' });
    await as('catalog');
    assert.equal((await list()).length, 100);
  });
});
