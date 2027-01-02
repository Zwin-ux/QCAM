'use strict';
// Run with Playwright and Chrome: node tests/browser_compare.cjs [--step]
// Set CREATE_PYTHON to the CAD environment for --step. --fixture-only skips Chrome.
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {pathToFileURL} = require('node:url');

const sha = (data, encoding = 'hex') => createHash('sha256').update(data).digest(encoding);
function fixture(dir, env, step) {
  const plate = {kind: 'plate', units: 'mm', length: 126, width: 70, thickness: 8,
    corner_radius: 6, hole_diameter: 4.5, inset_x: 12, inset_y: 14, slot_width: 15};
  const parts = [66, 70].map(slot_length => ({...plate, slot_length}));
  const args = ['-IB', path.resolve(__dirname, '../engine/create.py'), '--compare', '--chat',
    step ? '--step' : '--portable'];
  const result = execFileSync(process.env.CREATE_PYTHON || 'python3', args, {
    cwd: dir, env, encoding: 'utf8', timeout: 180000,
    input: parts.map(part => JSON.stringify(part)).join('\n'),
  });
  const file = path.join(JSON.parse(result).exports.folder, 'compare.html');
  const html = fs.readFileSync(file, 'utf8');
  const script = html.match(/<script>([\s\S]*)<\/script>/)[1];
  assert.ok(html.includes("script-src 'sha256-" + sha(script, 'base64') + "'"));
  const pair = JSON.parse(script.match(/const pair = (.+);/)[1]);
  assert.equal(pair.delta, -480);
  assert.equal(pair.versions.length, 2);
  const files = new Map();
  for (const [i, version] of pair.versions.entries()) {
    assert.equal(version.revision, i + 1);
    assert.equal(Boolean(version.step), step);
    const part = Buffer.from(pair.downloads[version.part], 'base64');
    assert.deepEqual(JSON.parse(part), parts[i]);
    files.set(version.part, version.part_sha256);
    if (step) files.set(version.step, version.step_sha256);
  }
  assert.equal(files.size, step ? 4 : 2);
  assert.equal(Object.keys(pair.downloads).length, files.size);
  for (const [name, digest] of files) {
    assert.equal(sha(Buffer.from(pair.downloads[name], 'base64')), digest, name);
  }
  console.log('Verified comparison payload and', files.size, 'embedded files');
  return {file, files};
}

// The longer slot removes material at the centre. Nothing else should move.
async function pixels(page) {
  return page.evaluate(() => {
    const [a, b] = ['parent', 'selected'].map(id => document.getElementById(id));
    if (a.width !== b.width || a.height !== b.height) throw Error('Canvas sizes differ');
    const [p, q] = [a, b].map(c => c.getContext('2d').getImageData(0, 0, c.width, c.height).data);
    let removed = 0, outside = 0;
    // Compare coverage at every pixel. Repeated Chrome readbacks can round
    // RGB channels differently at the same edge without changing its alpha.
    const filled = [0, 0], hashes = [0, 0];
    for (let i = 3; i < p.length; i += 4) {
      filled[0] += p[i] > 0;
      filled[1] += q[i] > 0;
      hashes[0] = (hashes[0] * 31 + p[i]) >>> 0;
      hashes[1] = (hashes[1] * 31 + q[i]) >>> 0;
      if (p[i] !== q[i]) {
        removed += p[i] - q[i];
        if (Math.abs(Math.floor(i / (4 * a.width)) - a.height / 2) > a.height * .2) outside++;
      }
    }
    return {filled, hashes, removed, outside};
  });
}

async function verify(context, {file, files}, width) {
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('console', msg => { if (msg.type() === 'error') errors.push(msg.text()); });
  page.on('request', req => { if (/^https?:/.test(req.url())) errors.push('Network request'); });
  if (width === 1024 || width === 390) {
    await page.addInitScript(() => {
      const original = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function (name, ...args) {
        return name.startsWith('webgl') ? null : original.call(this, name, ...args);
      };
    });
  }
  await page.goto(pathToFileURL(file).href);
  await page.waitForFunction(() => document.querySelector('#status').textContent === '100%');
  assert.deepEqual(errors, []);
  assert.equal(await page.locator('#problem').isVisible(), false);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  const iso = await pixels(page);
  assert.ok(iso.filled.every(count => count > 500));
  const slider = page.locator('#slider');
  const box = await page.locator('#scene').boundingBox();
  for (const [key, value] of [['Home', '0'], ['ArrowRight', '1'], ['End', '100'], ['ArrowLeft', '99']]) {
    await slider.press(key);
    assert.equal(await slider.inputValue(), value);
    const grip = await page.locator('#divider span').boundingBox();
    assert.ok(grip.x >= box.x && grip.x + grip.width <= box.x + box.width);
  }
  await page.locator('[data-position="50"]').click();
  const drag = async (x, y, end) => {
    await page.mouse.move(box.x + x * box.width, box.y + y * box.height);
    await page.mouse.down();
    await page.mouse.move(box.x + end * box.width, box.y + y * box.height, {steps: 5});
    await page.mouse.up();
  };
  await drag(.5, .4, .73);
  assert.equal(await slider.inputValue(), '73');
  assert.deepEqual((await pixels(page)).hashes, iso.hashes);
  await page.locator('[data-view="top"]').click();
  await page.locator('[data-view="top"][aria-pressed="true"]').waitFor();
  const top = await pixels(page);
  assert.ok(top.hashes.every((h, i) => h !== iso.hashes[i]));
  assert.ok(top.removed > 0 && top.outside === 0, 'Visible change outside the slot');
  await drag(.2, .81, .43);
  await page.locator('[data-view][aria-pressed="true"]').waitFor({state: 'detached'});
  assert.equal(await slider.inputValue(), '73');
  assert.ok((await pixels(page)).hashes.every((h, i) => h !== top.hashes[i]));
  if (width < 500) await page.locator('#in').tap();
  else await page.locator('#selected').press('=');
  await page.waitForFunction(() => document.querySelector('#status').textContent !== '100%');
  await page.locator('#selected').press('Home');
  await page.waitForFunction(() => document.querySelector('#status').textContent === '100%');
  const remaining = new Map(files);
  for (const link of await page.locator('.files a').all()) {
    const [download] = await Promise.all([page.waitForEvent('download'), link.click()]);
    const name = download.suggestedFilename();
    assert.equal(sha(fs.readFileSync(await download.path())), remaining.get(name), name);
    remaining.delete(name);
  }
  assert.equal(remaining.size, 0);
  assert.deepEqual(errors, []);
  console.log(width, 'passed rendering, controls and download checks');
}

async function run() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'create-compare-'));
  const env = {HOME: dir, TMPDIR: dir, PATH: process.env.PATH, LANG: 'en_US.UTF-8'};
  try {
    const sample = fixture(dir, env, process.argv.includes('--step'));
    if (process.argv.includes('--fixture-only')) return;
    const {chromium} = require('playwright');
    const browser = await chromium.launch({channel: 'chrome', chromiumSandbox: true, headless: true, env});
    try {
      for (const [width, height] of [[1440, 900], [1024, 680], [390, 844], [320, 620]]) {
        const context = await browser.newContext({viewport: {width, height}, offline: true,
          acceptDownloads: true, reducedMotion: 'reduce', hasTouch: width < 500, isMobile: width < 500});
        try { await verify(context, sample, width); }
        finally { await context.close(); }
      }
    } finally { await browser.close(); }
  } finally { fs.rmSync(dir, {recursive: true, force: true}); }
}

run().catch(error => { console.error(error); process.exitCode = 1; });
