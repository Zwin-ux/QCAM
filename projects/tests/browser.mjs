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
const app = preview(config, mock.outputFiles[0].contents);
try {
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
