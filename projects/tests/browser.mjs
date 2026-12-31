// Use an isolated browser, a synthetic account and a disposable in-memory inbox.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import { once } from 'node:events';
import { build } from 'esbuild';
import { preview, settings } from '../server.mjs';

const { chromium } = createRequire(import.meta.url)('playwright');
const config = settings('https://ep-demo.neonauth.c-11.us-east-2.aws.neon.tech/neondb/auth');
const plate = JSON.parse(readFileSync(new URL('../../create/docs/plate.json', import.meta.url)))[7].spec;
const mock = await build({ stdin: {
  contents: `import { mount } from './view.mjs';
import { fixture } from './tests/test-client.mjs';
const state = fixture({ equal(a,b) { if (a !== b) throw Error('Unexpected request'); } });
mount(state.client, ['google']);`, resolveDir: process.cwd(),
}, bundle: true, write: false, platform: 'browser', format: 'esm' });
const browser = await chromium.launch({ channel: 'chrome', chromiumSandbox: true });
// Exercise the built SDK entry point too, with no OAuth provider, cookie or real account.
async function signedOut() {
  const server = preview(config, readFileSync(new URL('../dist/app.js', import.meta.url)));
  const page = await browser.newPage();
  const errors = [];
  const requests = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin === 'http://localhost:5173') return route.continue();
    requests.push(url.pathname);
    if (url.origin + url.pathname !== config.auth + '/get-session') return route.abort();
    if (route.request().method() === 'OPTIONS') {
      return route.fulfill({ status: 204, headers: {
        'Access-Control-Allow-Origin': 'http://localhost:5173', 'Access-Control-Allow-Credentials': 'true',
        'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
        'Access-Control-Allow-Headers': route.request().headers()['access-control-request-headers'] || 'content-type',
      } });
    }
    await route.fulfill({ status: 200, body: 'null', contentType: 'application/json',
      headers: { 'Access-Control-Allow-Origin': 'http://localhost:5173', 'Access-Control-Allow-Credentials': 'true',
        'Access-Control-Allow-Headers': route.request().headers()['access-control-request-headers'] || 'content-type' } });
  });
  try {
    server.listen(5173, 'localhost');
    await once(server, 'listening');
    page.on('console', msg => {
      if (msg.type() === 'error') console.log('SDK browser error', msg.text().slice(0, 220));
    });
    await page.goto('http://localhost:5173/');
    await page.waitForFunction(() => document.querySelector('#status').textContent !== 'Opening your inbox…',
      undefined, { timeout: 12000 });
    assert.deepEqual(errors, []);
    assert.equal(await page.getByRole('button', { name: 'Continue with Google' }).count(), 1,
      JSON.stringify({ requests, status: await page.locator('#status').textContent() }));
    assert.ok(requests.some(path => path.endsWith('/get-session')));
    assert.deepEqual(errors, []);
    assert.equal(await page.locator('input').count(), 0);
    for (const [path, expected] of [['/settings.json', 200], ['/001_inbox.sql', 404], ['/server.mjs', 404]]) {
      const r = await page.request.get('http://localhost:5173' + path);
      assert.equal(r.status(), expected);
      if (expected === 200) assert.equal(r.headers()['cache-control'], 'no-store');
    }
    console.log('Bundled Neon client reached signed-out screen');
  } finally {
    await page.close();
    server.close();
  }
}

const app = preview(config, mock.outputFiles[0].contents);
try {
  await signedOut();
  app.listen(5173, 'localhost');
  await once(app, 'listening');
  for (const width of [320, 1024, 1440]) {
    const page = await browser.newPage({ viewport: { width, height: 800 }, acceptDownloads: true });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', req => { if (!req.url().startsWith('http://localhost:5173/')) errors.push('Network'); });
    page.setDefaultTimeout(9000);
    await page.goto('http://localhost:5173/');
    const press = name => page.getByRole('button', { name, exact: true }).press('Enter');
    const choose = () => page.locator('input').setInputFiles({
      name: 'P08.qpart', mimeType: 'application/json', buffer: Buffer.from(JSON.stringify(plate)),
    });
    await choose();
    await page.getByText('62 mm', { exact: true }).waitFor();
    await press('Cancel');
    await choose();
    await press('Save to my inbox');
    await page.getByText('Part saved.').waitFor();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    const [file] = await Promise.all([page.waitForEvent('download'), press('Download')]);
    assert.deepEqual(JSON.parse(readFileSync(await file.path())), plate);
    page.once('dialog', d => d.accept());
    await press('Remove');
    await page.getByText('Copy removed.').waitFor();
    await press('Sign out');
    await page.getByText('Continue with Google').waitFor();
    assert.deepEqual(errors, []);
    console.log('Projects preview passed at', width);
    await page.close();
  }
} finally {
  app.close();
  await browser.close();
}
