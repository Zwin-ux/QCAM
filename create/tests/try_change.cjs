'use strict';
// Run offline with a disposable browser profile:
// node tests/try_change.cjs STUDY_HTML NEW_CAPTURE_DIRECTORY
const assert = require('node:assert/strict');
const {createHash} = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {gunzipSync} = require('node:zlib');
const {chromium} = require('playwright');

const sum = bytes => createHash('sha256').update(bytes).digest('hex');

function geometry(file) {
  const page = fs.readFileSync(file, 'utf8');
  function data(id, type) {
    const match = page.match(new RegExp(`<script id="${id}" type="application/${type}">([^<]+)</script>`));
    assert.ok(match, id);
    return match[1];
  }
  const meta = JSON.parse(data('manifest', 'json'));
  const proof = meta.study;
  const raw = gunzipSync(Buffer.from(data('mesh', 'octet-stream'), 'base64'));
  const offset = 16 + raw.readUInt32LE(4) * 32;
  assert.equal(raw.toString('ascii', 0, 4), 'QCM1');
  assert.equal(raw.readUInt32LE(4), meta.bodies.length);
  assert.equal(raw.length, offset + meta.triangles * 3 * 32);
  assert.equal(proof.source_sha256, sum(fs.readFileSync(path.join(__dirname, '../studio/assemblies/robot.py'))));
  assert.equal(proof.base_count, 152);
  assert.equal(proof.shared_count, 4);
  assert.equal(meta.editable.id, 0);
  assert.equal(proof.bearing, 1);
  assert.equal(meta.bodies[proof.bearing].name, 'Keyed bearing seat');
  const variants = proof.revisions;
  const deltas = Object.fromEntries(Object.entries(variants).map(([name, record]) => {
    assert.equal(record.step_sha256, sum(Buffer.from(data('step-' + name, 'octet-stream'), 'base64')));
    return [name, record];
  }));
  assert.equal(deltas.original.spec.thickness, 8);
  assert.equal(deltas.thickness.spec.thickness, 10);
  assert.equal(deltas.bolts.spec.bolt_count, 8);
  assert.equal(deltas.original.overlap_mm3, 0);
  assert.equal(deltas.bolts.overlap_mm3, 0);
  assert.ok(Math.abs(deltas.thickness.overlap_mm3 - 2 * Math.PI * (37 ** 2 - 30 ** 2)) < 1e-6);
  assert.deepEqual(deltas.bolts.shared_centers, deltas.original.shared_centers);
  for (const [x, y, z] of deltas.bolts.shared_centers) {
    assert.equal(z, 8);
    assert.equal(Math.hypot(x, y), 47);
    assert.ok(x === 0 || y === 0);
  }

  function meshBody(id) {
    const [first, count] = proof.ranges[id];
    const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
    let sixVolume = 0;
    for (let vertex = first; vertex < first + count; vertex += 3) {
      const points = Array.from({length: 3}, (_, i) => {
        const at = offset + (vertex + i) * 32;
        assert.equal(raw.readFloatLE(at + 12), id, 'draw range belongs to one body');
        return [raw.readFloatLE(at), raw.readFloatLE(at + 4), raw.readFloatLE(at + 8)];
      });
      for (const point of points) for (let axis = 0; axis < 3; axis++) {
        min[axis] = Math.min(min[axis], point[axis]);
        max[axis] = Math.max(max[axis], point[axis]);
      }
      const [[x, y, z], [a, b, c], [p, q, r]] = points;
      sixVolume += x * (b * r - c * q) + y * (c * p - a * r) + z * (a * q - b * p);
    }
    return {min, max, volume: sixVolume / 6};
  }
  for (const key of Object.keys(deltas)) {
    const item = deltas[key], flange = meshBody(item.flange);
    assert.equal(flange.min[2], 0, 'flange remains seated at the base mounting plane');
    assert.equal(flange.max[2], item.spec.thickness);
  }
  const common = meshBody(deltas.thickness.overlap), half = meshBody(deltas.thickness.section_overlap);
  assert.equal(common.min[2], 8);
  assert.equal(common.max[2], 10);
  assert.ok(Math.abs(half.min[1]) < 1e-7);
  assert.ok(half.max[1] > 36.9);
  assert.ok(Math.abs(common.volume / deltas.thickness.overlap_mm3 - 1) < .005, `meshed overlap ${common.volume}`);
  assert.ok(Math.abs(half.volume / deltas.thickness.overlap_mm3 - .5) < .005, `meshed section ${half.volume}`);
  return {proof, deltas, common};
}

async function visit(browser, url, options = {}, fallback = false) {
  const context = await browser.newContext({offline: true, acceptDownloads: true, ...options});
  const failures = [];
  await context.route('**/*', route => {
    const target = route.request().url();
    if (target === url || target.startsWith('data:')) return route.continue();
    failures.push(target);
    return route.abort();
  });
  if (fallback) {
    await context.addInitScript(() => {
      const original = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function(type, ...args) {
        return type === 'webgl2' ? null : original.call(this, type, ...args);
      };
    });
  }
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(url);
  if (fallback) await page.locator('#fallback').waitFor({state: 'visible'});
  else await page.waitForFunction(() => Number(document.querySelector('#model').dataset.rendered) > 0);
  return {context, page, failures, errors};
}

async function frame(page, expected, scope, prior = 0) {
  await page.waitForFunction(({expected, scope, prior}) => {
    const {revision, scope: shown, rendered} = document.querySelector('#model').dataset;
    return revision === expected && shown === scope && Number(rendered) > prior;
  }, {expected, scope, prior});
}

async function buttonDraw(page, selector, expected, scope, tap = false) {
  const before = Number(await page.locator('#model').getAttribute('data-rendered'));
  await page.locator(selector)[tap ? 'tap' : 'click']();
  await frame(page, expected, scope, before);
}

async function visible(page, ids) {
  const actual = (await page.locator('#model').getAttribute('data-visible')).split(',').filter(Boolean).map(Number);
  assert.deepEqual(actual, ids);
}

async function inspectViewport(page, width) {
  const dimensions = await page.evaluate(() => ({
    window: innerWidth, document: document.documentElement.scrollWidth,
    viewport: document.querySelector('#model').getBoundingClientRect().width,
    twoEdits: Array.from(document.querySelectorAll('[data-edit]'), button => button.getBoundingClientRect().bottom),
    header: document.querySelector('#download').getBoundingClientRect().right
  }));
  assert.equal(dimensions.window, width);
  assert.ok(dimensions.document <= width, `horizontal scrollbar at ${width}`);
  assert.ok(dimensions.viewport >= (width < 800 ? width - 1 : width * .65));
  assert.ok(dimensions.header <= width);
  if (width === 390) assert.ok(dimensions.twoEdits.every(bottom => bottom <= 844), JSON.stringify(dimensions));
}

async function saveDownload(page, folder, filename, sha) {
  const [download] = await Promise.all([page.waitForEvent('download'), page.locator('#download').click()]);
  assert.equal(download.suggestedFilename(), filename);
  const destination = path.join(folder, filename);
  await download.saveAs(destination);
  const bytes = fs.readFileSync(destination);
  assert.match(bytes.subarray(0, 30).toString(), /^ISO-10303-21;/);
  assert.equal(sum(bytes), sha);
}

async function desktop(browser, url, folder, asset) {
  const session = await visit(browser, url, {viewport: {width: 1440, height: 900}});
  try {
    const {page} = session;
    const {original, thickness, bolts} = asset.deltas;
    await inspectViewport(page, 1440);
    await frame(page, 'original', 'assembly');
    await page.screenshot({path: path.join(folder, '1440-original.png')});
    const originalFrame = Number(await page.locator('#model').getAttribute('data-rendered'));
    await page.mouse.move(400, 478);
    await page.mouse.down();
    await page.mouse.move(435, 507, {steps: 5});
    await page.mouse.up();
    await frame(page, 'original', 'assembly', originalFrame);
    assert.equal(await page.locator('#hero').getAttribute('aria-pressed'), 'false');
    await buttonDraw(page, '[data-edit="thickness"]', 'thickness', 'section');
    assert.equal(await page.locator('#result-number').innerText(), '2,946.814 mm³');
    assert.equal(await page.locator('#view-label').innerText(), 'Section at Y = 0 mm');
    await visible(page, [thickness.section_flange, thickness.section_bearing, thickness.section_overlap]);
    await page.screenshot({path: path.join(folder, '1440-thickness-section.png')});
    await saveDownload(page, folder, 'handling-arm-flange-10mm-12-holes.step', thickness.step_sha256);
    await buttonDraw(page, '[data-scope="pair"]', 'thickness', 'pair');
    await visible(page, [thickness.flange, asset.proof.bearing]);
    await buttonDraw(page, '[data-scope="overlap"]', 'thickness', 'overlap');
    await visible(page, [thickness.overlap]);
    await page.screenshot({path: path.join(folder, '1440-overlap.png')});
    const compare = page.locator('#compare');
    const overlapFrame = Number(await page.locator('#model').getAttribute('data-rendered'));
    await compare.focus();
    await page.keyboard.press('Enter');
    await frame(page, 'original', 'overlap', overlapFrame);
    await visible(page, []);
    assert.ok(await page.locator('#empty-view').isVisible());
    assert.equal(await page.locator('#result-number').innerText(), '0 mm³');
    await buttonDraw(page, '[data-scope="section"]', 'original', 'section');
    await visible(page, [original.section_flange, original.section_bearing]);
    await page.screenshot({path: path.join(folder, '1440-original-comparison.png')});
    await saveDownload(page, folder, 'handling-arm-flange-8mm-12-holes.step', original.step_sha256);
    await buttonDraw(page, '#undo', 'original', 'assembly');
    await buttonDraw(page, '[data-edit="bolts"]', 'bolts', 'flange');
    await visible(page, [bolts.flange]);
    assert.equal(await page.locator('#result-number').innerText(), '4 shared centers');
    assert.equal(await page.locator('.marker:visible').count(), 4);
    assert.equal(await page.locator('#top').getAttribute('aria-pressed'), 'true');
    await page.screenshot({path: path.join(folder, '1440-bolt-centers.png')});
    await saveDownload(page, folder, 'handling-arm-flange-8mm-8-holes.step', bolts.step_sha256);
    await buttonDraw(page, '#compare', 'original', 'flange');
    assert.equal(await page.locator('#bolts').innerText(), '12');
    assert.equal(await page.locator('.marker:visible').count(), 4);
    const before = Number(await page.locator('#model').getAttribute('data-rendered'));
    await page.locator('#model').focus();
    await page.keyboard.press('ArrowDown');
    await frame(page, 'original', 'flange', before);
    assert.deepEqual(session.failures, []);
    assert.deepEqual(session.errors, []);
  } finally {
    await session.context.close();
  }
}

async function mobile(browser, url, folder, asset) {
  const session = await visit(browser, url, {
    viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true, deviceScaleFactor: 2
  });
  try {
    const {page} = session;
    await inspectViewport(page, 390);
    await page.screenshot({path: path.join(folder, '390-original.png')});
    const originalFrame = Number(await page.locator('#model').getAttribute('data-rendered'));
    const input = await session.context.newCDPSession(page);
    await input.send('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [{x: 190, y: 290}]});
    await input.send('Input.dispatchTouchEvent', {type: 'touchMove', touchPoints: [{x: 227, y: 314}]});
    await input.send('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []});
    await frame(page, 'original', 'assembly', originalFrame);
    assert.equal(await page.locator('#hero').getAttribute('aria-pressed'), 'false');
    await buttonDraw(page, '[data-edit="thickness"]', 'thickness', 'section', true);
    await visible(page, [asset.deltas.thickness.section_flange, asset.deltas.thickness.section_bearing,
      asset.deltas.thickness.section_overlap]);
    assert.equal(await page.locator('#model-note').innerText(), '2,946.814 mm³ overlap');
    assert.ok(await page.locator('#model-note').evaluate(element => element.getBoundingClientRect().bottom < innerHeight));
    await page.screenshot({path: path.join(folder, '390-thickness-section.png')});
    await buttonDraw(page, '[data-scope="overlap"]', 'thickness', 'overlap', true);
    await visible(page, [asset.deltas.thickness.overlap]);
    await buttonDraw(page, '#undo', 'original', 'assembly', true);
    await buttonDraw(page, '[data-edit="bolts"]', 'bolts', 'flange', true);
    assert.equal(await page.locator('.marker:visible').count(), 4);
    assert.equal(await page.locator('#model-note').innerText(), '4 shared centers');
    await page.screenshot({path: path.join(folder, '390-bolt-centers.png')});
    await buttonDraw(page, '#compare', 'original', 'flange', true);
    assert.equal(await page.locator('#bolts').innerText(), '12');
    assert.deepEqual(session.failures, []);
    assert.deepEqual(session.errors, []);
  } finally {
    await session.context.close();
  }
}

(async () => {
  const [, , file, output] = process.argv;
  assert.ok(file && output, 'Provide a study HTML and a fresh capture directory');
  const url = pathToFileURL(path.resolve(file)).href;
  const asset = geometry(file);
  fs.mkdirSync(output, {mode: 0o700});
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'qcam-study-browser-'));
  let browser;
  try {
    browser = await chromium.launch({
      channel: 'chrome', headless: true,
      env: {HOME: profile, TMPDIR: profile, PATH: '/usr/bin:/bin:/usr/sbin:/sbin', LANG: 'en_US.UTF-8'},
      args: ['--disable-background-networking', '--disable-sync', '--disable-component-update',
        '--disable-notifications', '--enable-unsafe-swiftshader', '--host-resolver-rules=MAP * ~NOTFOUND']
    });
    await desktop(browser, url, output, asset);
    console.log('PASS 1440 × 900 offline assembly, exact section, actual overlap, comparison, keyboard and STEP downloads');
    await mobile(browser, url, output, asset);
    console.log('PASS 390 × 844 first-screen controls, touch edits, isolation, undo and four center markers');
    const compact = await visit(browser, url, {viewport: {width: 1024, height: 680}});
    try {
      await inspectViewport(compact.page, 1024);
      await compact.page.screenshot({path: path.join(output, '1024-original.png')});
      assert.deepEqual(compact.failures, []);
      assert.deepEqual(compact.errors, []);
    } finally {
      await compact.context.close();
    }
    const fallback = await visit(browser, url, {viewport: {width: 390, height: 844}}, true);
    try {
      await fallback.page.locator('[data-edit="thickness"]').click();
      assert.equal(await fallback.page.locator('#result-number').innerText(), '2,946.814 mm³');
      assert.equal(await fallback.page.locator('#download').getAttribute('download'), 'handling-arm-flange-10mm-12-holes.step');
      assert.deepEqual(fallback.failures, []);
      assert.deepEqual(fallback.errors, []);
    } finally {
      await fallback.context.close();
    }
    console.log(`PASS 1024 × 680 and fallback; tessellated full intersection ${asset.common.volume.toFixed(3)} mm³`);
  } finally {
    if (browser) await browser.close();
    fs.rmSync(profile, {recursive: true, force: true});
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
