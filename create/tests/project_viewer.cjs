'use strict';
// Run with an existing Playwright install and Chrome:
// node tests/project_viewer.cjs VIEWERS_DIR NEW_CAPTURES_DIR [robot inspection field orbital]
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright');

const ids = ['robot', 'inspection', 'field', 'orbital'];

function geometry(file) {
  const html = fs.readFileSync(file, 'utf8');
  const encoded = html.match(/<script id="mesh" type="application\/octet-stream">([A-Za-z0-9+/=]+)<\/script>/)[1];
  const raw = Buffer.from(encoded, 'base64');
  const offset = raw.byteOffset + 16 + raw.readUInt32LE(4) * 32;
  assert.equal(os.endianness(), 'LE', 'The browser check expects a little-endian test host');
  const csv = html.match(/data:text\/csv;charset=utf-8;base64,([A-Za-z0-9+/=]+)"/)[1];
  return {points: new Float32Array(raw.buffer, offset, raw.readUInt32LE(8) * 8),
    csv: Buffer.from(csv, 'base64').toString('utf8').replace(/^\uFEFF/, '')};
}

// An independent projected-triangle oracle for visible pick locations. It uses
// the assembly positions, not the renderer's color or selection buffer.
async function oracle(page, meta, vertices, view) {
  const layout = await page.locator('#model').evaluate(canvas => {
    const toolbar = document.querySelector('.toolbar');
    const compact = matchMedia('(max-width: 760px)').matches;
    return {w: canvas.clientWidth, h: canvas.clientHeight, px: canvas.width, py: canvas.height,
      top: compact ? toolbar.offsetTop + toolbar.offsetHeight + 8 : 0, bottom: compact ? 34 : 0};
  });
  const {w, h, px, py, top, bottom} = layout;
  const {az, el, explode = 0, group = -1, part = -1, zoom = 1} = view;
  const a = az * Math.PI / 180, e = el * Math.PI / 180;
  const basis = [[-Math.sin(a), Math.cos(a), 0],
    [-Math.cos(a) * Math.sin(e), -Math.sin(a) * Math.sin(e), Math.cos(e)],
    [Math.cos(a) * Math.cos(e), Math.sin(a) * Math.cos(e), Math.sin(e)]];
  const dot = (u, v) => u[0] * v[0] + u[1] * v[1] + u[2] * v[2];
  const active = index => (group < 0 || meta.bodies[index].group === group) && (part < 0 || index === part);
  const placements = meta.bodies.map(body => body.explode.map(value => value * explode));
  const centers = meta.bodies.map(({box}, index) => box.slice(0, 3)
    .map((value, axis) => (value + box[axis + 3]) / 2 + placements[index][axis]));
  const lower = [Infinity, Infinity], upper = [-Infinity, -Infinity];
  meta.bodies.forEach(({box}, index) => {
    if (!active(index)) return;
    const half = box.slice(0, 3).map((value, axis) => (box[axis + 3] - value) / 2);
    for (let axis = 0; axis < 2; axis++) {
      const middle = dot(centers[index], basis[axis]);
      const reach = dot(half, basis[axis].map(Math.abs));
      lower[axis] = Math.min(lower[axis], middle - reach);
      upper[axis] = Math.max(upper[axis], middle + reach);
    }
  });
  const scale = Math.min(.82 * w / Math.max(upper[0] - lower[0], 1),
    .79 * Math.max(h - top - bottom, 1) / Math.max(upper[1] - lower[1], 1)) * zoom;
  const xBias = w / 2 - (upper[0] + lower[0]) * scale / 2;
  const yBias = (h + top - bottom) / 2 + (upper[1] + lower[1]) * scale / 2;
  const project = point => [xBias + scale * dot(point, basis[0]), yBias - scale * dot(point, basis[1])];
  const projected = new Float32Array(vertices.length / 2);
  for (let i = 0, j = 0; i < vertices.length; i += 8, j += 4) {
    const index = vertices[i + 3], offset = placements[index];
    const point = [vertices[i] + offset[0], vertices[i + 1] + offset[1], vertices[i + 2] + offset[2]];
    const [x, y] = project(point);
    projected[j] = x;
    projected[j + 1] = y;
    projected[j + 2] = dot(point, basis[2]);
    projected[j + 3] = index;
  }
  function hit(x, y, includeHidden = false) {
    const sx = (Math.floor(x * px / w) + .5) * w / px;
    const sy = (Math.floor(y * py / h) + .5) * h / py;
    let nearest = -Infinity, choice = -1;
    for (let i = 0; i < projected.length; i += 12) {
      const index = projected[i + 3];
      if (!includeHidden && !active(index)) continue;
      const ax = projected[i], ay = projected[i + 1];
      const bx = projected[i + 4], by = projected[i + 5];
      const cx = projected[i + 8], cy = projected[i + 9];
      if (sx < Math.min(ax, bx, cx) || sx > Math.max(ax, bx, cx) ||
          sy < Math.min(ay, by, cy) || sy > Math.max(ay, by, cy)) continue;
      const det = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
      if (Math.abs(det) < 1e-8) continue;
      const b = ((sx - ax) * (cy - ay) - (sy - ay) * (cx - ax)) / det;
      const c = ((bx - ax) * (sy - ay) - (by - ay) * (sx - ax)) / det;
      if (b < 0 || c < 0 || b + c > 1) continue;
      const depth = (1 - b - c) * projected[i + 2] + b * projected[i + 6] + c * projected[i + 10];
      if (depth > nearest) {
        nearest = depth;
        choice = index;
      }
    }
    return choice;
  }
  function find(indices, check) {
    for (const index of indices) {
      const [cx, cy] = project(centers[index]);
      for (const [dx, dy] of [[0, 0], [2, 0], [-2, 0], [0, 2], [0, -2], [4, 4], [-4, 4], [4, -4], [-4, -4]]) {
        const x = Math.round(cx + dx), y = Math.round(cy + dy);
        if (x >= 2 && y > top + 2 && x < w - 2 && y < h - bottom - 2 && check(index, x, y)) {
          return {index, position: {x, y}};
        }
      }
    }
    throw Error('No unambiguous geometry point for the selected test view');
  }
  return {find, hit};
}

async function bodyDetails(page, meta, index) {
  const {name, group, box} = meta.bodies[index];
  assert.equal(Number(await page.locator('#body-details').getAttribute('data-key')), index + 1, name);
  assert.ok(await page.locator('#body-details').isVisible());
  assert.ok((await page.locator('#body-heading').textContent()).endsWith(name));
  assert.equal(await page.locator('#body-group').textContent(), meta.groups[group]);
  assert.match(await page.locator('#body-envelope-label').textContent(), /Approximate display mesh/);
  const text = await page.locator('#body-envelope').innerText();
  const dims = text.replace(/ mm$/, '').split(' × ').map(Number);
  assert.equal(dims.length, 3);
  dims.forEach((extent, i) => assert.ok(Math.abs(extent - (box[i + 3] - box[i])) < .051));
}

function checkBOM(meta, csv) {
  const lines = csv.trimEnd().split(/\r?\n/);
  assert.match(lines.shift(), /^part_key,body,group,display_material,approx_mesh_x_mm,/);
  assert.equal(lines.length, meta.bodies.length);
  const quote = value => /[",]/.test(value) ? '"' + value.replaceAll('"', '""') + '"' : value;
  for (const [index, body] of meta.bodies.entries()) {
    const prefix = [index + 1, body.name, meta.groups[body.group], body.material].map(
      value => quote(String(value))).join(',') + ',';
    assert.ok(lines[index].startsWith(prefix), `BOM identity ${index + 1}`);
    const envelope = lines[index].slice(prefix.length).split(',').map(Number);
    assert.equal(envelope.length, 3);
    envelope.forEach((extent, axis) => assert.ok(Math.abs(extent - (body.box[axis + 3] - body.box[axis])) < .051));
  }
}

async function desktopPicking(page, meta, mesh, captures, id) {
  const canvas = page.locator('#model');
  const [az, el] = meta.view;
  await canvas.focus();
  await redraw(page, () => page.keyboard.press('1'));
  await redraw(page, () => page.keyboard.press('e'));
  await redraw(page, () => page.keyboard.press('ArrowRight'));
  assert.equal(await page.locator('#percentage').textContent(), '100%');

  const scene = await oracle(page, meta, mesh, {az: az + 9, el, explode: 1});
  // Some projects suffix identical hardware with an occurrence number.
  const family = body => body.name.replace(/\s+\d+$/, '');
  const byName = new Map();
  meta.bodies.forEach(body => byName.set(family(body), (byName.get(family(body)) || 0) + 1));
  const repeated = meta.bodies.map((_, index) => index).filter(index => byName.get(family(meta.bodies[index])) > 1);
  const {index, position} = scene.find(repeated, (body, x, y) =>
    scene.hit(x, y) === body && scene.hit(x + 1, y) === body && scene.hit(x, y + 1) === body);
  await redraw(page, () => canvas.click({position}));
  await bodyDetails(page, meta, index);
  await page.screenshot({path: path.join(captures, `${id}-body.png`)});

  await redraw(page, () => page.locator('#isolate-body').click());
  assert.equal(await page.locator('#body-picker option').count(), 2);
  assert.equal(await page.locator('#isolate-body').getAttribute('aria-pressed'), 'true');
  await redraw(page, () => page.locator('#isolate-body').click());
  assert.equal(await page.locator('#body-picker option').count(), meta.bodies.length + 1);
  await page.locator('#body-picker').focus();
  await redraw(page, () => page.keyboard.press('End'));
  await bodyDetails(page, meta, meta.bodies.length - 1);

  await canvas.focus();
  await redraw(page, () => page.keyboard.press('e'));
  await redraw(page, () => page.keyboard.press('1'));
  const group = meta.bodies.reduce((biggest, body) => {
    const span = item => Math.hypot(...item.box.slice(0, 3).map((lo, axis) => item.box[axis + 3] - lo));
    return span(body) > span(biggest) ? body : biggest;
  }).group;
  await redraw(page, () => page.getByRole('button', {name: meta.groups[group], exact: true}).click());
  const isolated = await oracle(page, meta, mesh, {az, el, group});
  const hidden = meta.bodies.map((_, i) => i).filter(i => meta.bodies[i].group !== group);
  const hiddenPoint = isolated.find(hidden, (body, x, y) =>
    isolated.hit(x, y, true) === body && isolated.hit(x, y) < 0);
  const visible = meta.bodies.findIndex(body => body.group === group);
  await redraw(page, () => page.locator('#body-picker').selectOption(String(visible)));
  await bodyDetails(page, meta, visible);
  await redraw(page, () => canvas.click({position: hiddenPoint.position}));
  assert.equal(await page.locator('#body-details').isVisible(), false, 'Hidden geometry returned a pick');
}

async function redraw(page, action) {
  const previous = await page.locator('#model').getAttribute('data-rendered');
  await action();
  await page.waitForFunction(n => Number(document.getElementById('model').dataset.rendered) > Number(n),
    previous, {timeout: 12000});
}

async function open(browser, url, options) {
  const context = await browser.newContext({offline: true, ...options});
  const page = await context.newPage();
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('console', message => {
    if (message.type() === 'error') errors.push(message.text());
  });
  page.on('request', request => {
    if (/^https?:/.test(request.url())) errors.push('Network request');
  });
  try {
    await page.goto(url);
    await page.waitForFunction(() => document.getElementById('model').dataset.rendered ||
      !document.getElementById('fallback').hidden);
    assert.equal(await page.locator('#fallback').isVisible(), false, await page.locator('#fallback').textContent());
    assert.ok(await page.locator('#model').isVisible());
    const meta = await page.locator('#manifest').evaluate(el => JSON.parse(el.textContent));
    assert.equal(await page.locator('h1').textContent(), meta.title);
    assert.equal(await page.locator('#part-name').textContent(), meta.bodies[meta.editable.id].name);
    assert.equal(await page.locator('#groups button').count(), meta.groups.length + 1);
    assert.ok((await page.locator('#dimensions').innerText()).includes('mm'));
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    return {context, page, meta, errors};
  } catch (error) {
    await context.close();
    throw error;
  }
}

async function desktop(browser, url, captures, id, asset) {
  const {context, page, meta, errors} = await open(browser, url, {viewport: {width: 1440, height: 900}});
  try {
    checkBOM(meta, asset.csv);
    const canvas = page.locator('#model');
    await page.screenshot({path: path.join(captures, `${id}-1440.png`)});
    const original = await canvas.screenshot();
    await redraw(page, () => page.locator('#top').click());
    assert.equal(await page.locator('#top').getAttribute('aria-pressed'), 'true');
    const top = await canvas.screenshot();
    assert.ok(!original.equals(top), 'Top view changed rendered geometry');
    await canvas.focus();
    await redraw(page, () => page.keyboard.press('1'));
    assert.equal(await page.locator('#hero').getAttribute('aria-pressed'), 'true');
    assert.ok(!top.equals(await canvas.screenshot()), 'Hero changes the top projection');
    if (id === 'robot') {
      await redraw(page, () => page.keyboard.press('ArrowRight'));
      assert.equal(await page.locator('#hero').getAttribute('aria-pressed'), 'false');
      await redraw(page, () => page.keyboard.press('Equal'));
      assert.match(await page.locator('#view-status').innerText(), /115%/);
      await redraw(page, () => page.keyboard.press('Home'));
      assert.match(await page.locator('#view-status').innerText(), /100%/);
      await redraw(page, () => page.keyboard.press('1'));
      const frame = await canvas.boundingBox();
      await redraw(page, async () => {
        await page.mouse.move(frame.x + frame.width / 2, frame.y + frame.height / 2);
        await page.mouse.down();
        await page.mouse.move(frame.x + frame.width / 2 + 90, frame.y + frame.height / 2 + 22, {steps: 4});
        await page.mouse.up();
      });
      assert.equal(await page.locator('#hero').getAttribute('aria-pressed'), 'false');
      await redraw(page, () => page.locator('#hero').click());
      await page.locator('#explode').focus();
      await redraw(page, () => page.keyboard.press('End'));
      assert.equal(await page.locator('#percentage').textContent(), '100%');
      assert.ok(!original.equals(await canvas.screenshot()), 'Explode changed rendered geometry');
      await page.screenshot({path: path.join(captures, `${id}-exploded.png`)});
      await redraw(page, () => page.keyboard.press('Home'));
      assert.equal(await page.locator('#percentage').textContent(), '0%');
      await redraw(page, () => page.getByRole('button', {name: meta.groups[0], exact: true}).click());
      assert.equal(await page.getByRole('button', {name: meta.groups[0], exact: true}).getAttribute('aria-pressed'), 'true');
      assert.ok(!original.equals(await canvas.screenshot()), 'Group isolation changed rendered geometry');
      await redraw(page, () => page.locator('#focus-part').click());
      assert.equal(await page.locator('#focus-part').getAttribute('aria-pressed'), 'true');
      await canvas.focus();
      await redraw(page, () => page.keyboard.press('Escape'));
      assert.equal(await page.getByRole('button', {name: 'All groups'}).getAttribute('aria-pressed'), 'true');
      await redraw(page, () => page.setViewportSize({width: 1024, height: 680}));
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
      await page.screenshot({path: path.join(captures, `${id}-1024.png`)});
    }
    await desktopPicking(page, meta, asset.points, captures, id);
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

async function mobile(browser, url, captures, id, vertices) {
  const {context, page, meta, errors} = await open(browser, url, {
    viewport: {width: 390, height: 844}, isMobile: true, hasTouch: true, deviceScaleFactor: 1
  });
  try {
    await page.screenshot({path: path.join(captures, `${id}-390.png`), fullPage: true});
    const touchScene = await oracle(page, meta, vertices, {az: meta.view[0], el: meta.view[1]});
    const {index, position} = touchScene.find(meta.bodies.map((_, i) => i), (body, x, y) =>
      touchScene.hit(x, y) === body && touchScene.hit(x + 1, y) === body);
    await redraw(page, () => page.locator('#model').tap({position}));
    await bodyDetails(page, meta, index);
    await page.screenshot({path: path.join(captures, `${id}-body-390.png`), fullPage: true});
    if (id === 'robot') {
      const input = await context.newCDPSession(page);
      const stage = await page.locator('#model').boundingBox();
      const x = stage.x + stage.width / 2, y = stage.y + stage.height / 2;
      await redraw(page, async () => {
        await input.send('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [{x, y}]});
        await input.send('Input.dispatchTouchEvent', {type: 'touchMove', touchPoints: [{x: x + 60, y: y + 22}]});
        await input.send('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []});
      });
      assert.equal(await page.locator('#hero').getAttribute('aria-pressed'), 'false');
      await input.detach();
    }
    await redraw(page, () => page.locator('#focus-part').tap());
    assert.equal(await page.locator('#focus-part').getAttribute('aria-pressed'), 'true');
    assert.equal(await page.getByRole('button', {name: 'All groups'}).getAttribute('aria-pressed'), 'false');
    await redraw(page, () => page.getByRole('button', {name: 'All groups'}).tap());
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    if (id === 'robot') {
      await redraw(page, () => page.setViewportSize({width: 320, height: 720}));
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    }
    assert.deepEqual(errors, []);
  } finally {
    await context.close();
  }
}

async function fallback(browser, url) {
  const context = await browser.newContext({offline: true});
  try {
    await context.addInitScript(() => {
      const get = HTMLCanvasElement.prototype.getContext;
      HTMLCanvasElement.prototype.getContext = function (type, ...args) {
        return type === 'webgl2' ? null : get.call(this, type, ...args);
      };
    });
    const page = await context.newPage();
    await page.goto(url);
    assert.match(await page.locator('#fallback').textContent(), /WebGL 2/);
    assert.equal(await page.locator('#fit').isEnabled(), false);
    assert.ok((await page.locator('#dimensions').innerText()).includes('mm'));
    await page.locator('#body-picker').selectOption('0');
    assert.equal(await page.locator('#body-details').getAttribute('data-key'), '1');
    assert.equal(await page.locator('#isolate-body').isEnabled(), false);
  } finally {
    await context.close();
  }
}

(async () => {
  const [, , directory, captures, ...requested] = process.argv;
  assert.ok(directory && captures, 'Provide a viewer directory and a new capture directory');
  const selected = requested.length ? requested : ids;
  assert.ok(selected.every(id => ids.includes(id)));
  fs.mkdirSync(captures, {mode: 0o700});
  const temporary = fs.mkdtempSync(path.join(os.tmpdir(), 'qcam-project-browser-'));
  const env = {HOME: temporary, TMPDIR: temporary, PATH: '/usr/bin:/bin:/usr/sbin:/sbin', LANG: 'en_US.UTF-8'};
  let browser;
  try {
    browser = await chromium.launch({
      channel: 'chrome', headless: true, env,
      args: ['--disable-background-networking', '--disable-sync', '--disable-component-update',
        '--disable-notifications', '--enable-unsafe-swiftshader']
    });
    for (const id of selected) {
      const file = path.resolve(directory, `${id}.html`);
      const url = pathToFileURL(file).href;
      const asset = geometry(file);
      await desktop(browser, url, captures, id, asset);
      await mobile(browser, url, captures, id, asset.points);
      console.log(`PASS ${id}: verified BOM, visible body picking, hidden body refusal, desktop and touch`);
    }
    await fallback(browser, pathToFileURL(path.resolve(directory, `${selected[0]}.html`)).href);
    console.log('PASS non-WebGL fallback');
  } finally {
    if (browser) await browser.close();
    fs.rmSync(temporary, {recursive: true, force: true});
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
