import { execFile, execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { label } from './reviews.mjs';

const python = process.env.QCAM_PYTHON || 'python3.12';
const args = ['-IB', fileURLToPath(new URL('./model.py', import.meta.url))];
// Keep Discord credentials out of the model process. Only fixed executable arguments are used.
const workerOptions = { env: { PATH: process.env.PATH }, timeout: 15_000, maxBuffer: 7 * 1024 ** 2 };
export const command = JSON.parse(execFileSync(python, [...args, '--command'], workerOptions));

export function readCommand(data) {
  if (data?.name !== command.name || data.type !== 1 || !Array.isArray(data.options)
      || data.options.length !== 1) return null;
  const group = data.options[0];
  const family = command.options.find(item => item.name === group?.name);
  if (!family || group.type !== 1 || !Array.isArray(group.options ?? [])) return null;

  const values = new Map();
  for (const input of group.options ?? []) {
    const field = family.options.find(item => item.name === input?.name);
    if (!field || input.type !== field.type || values.has(input.name)) return null;
    let value = input.value;
    if (field.type === 5) {
      if (typeof value !== 'boolean') return null;
    } else if (field.type === 3) {
      if (typeof value !== 'string' || !/^[pfa][0-9]{2}$/i.test(value)) return null;
      value = value.toUpperCase();
    } else if (!Number.isFinite(value) || value < field.min_value || value > field.max_value
        || (field.type === 4 && !Number.isInteger(value))) return null;
    values.set(input.name, value);
  }
  if (family.options.some(f => f.required && !values.has(f.name))) return null;
  const share = values.get('share') === true;
  values.delete('share');
  const kind = group.name === 'bracket' ? 'angle' : group.name;
  return { share, spec: { kind, ...Object.fromEntries(values) } };
}

export function render(spec, { turn = 0, before } = {}) {
  return new Promise((resolve, reject) => {
    const worker = execFile(python, args, workerOptions, (error, stdout) => {
      if (error) return reject(new Error('Model worker failed.'));
      try {
        const result = JSON.parse(stdout);
        if (result.error) return resolve(result);
        result.png = Buffer.from(result.png, 'base64');
        if (!result.png.length || result.png.length > 1024 ** 2) throw new Error();
        for (const part of [result, result.before].filter(Boolean)) {
          part.stl = Buffer.from(part.stl, 'base64');
          if (!part.stl.length || part.stl.length > 2 * 1024 ** 2) throw new Error();
        }
        resolve(result);
      } catch {
        reject(new Error('Model output unavailable.'));
      }
    });
    worker.stdin.on('error', () => reject(new Error('Model input unavailable.')));
    worker.stdin.end(JSON.stringify({ spec, turn, before }));
  });
}

const template = readFileSync(new URL('./review.html', import.meta.url), 'utf8');
const viewport = readFileSync(new URL('../connector/widget/mesh.js', import.meta.url), 'utf8');

export function partFile({ spec }) {
  return JSON.stringify({ ...spec, units: 'mm' });
}

export function review(model) {
  const versions = [model.before, model].filter(Boolean).map(({ spec, title, size, volume, stl }) =>
    ({ spec, title, size, volume, stl: stl.toString('base64') }));
  const data = JSON.stringify(versions).replaceAll('<', '\\u003c');
  return template.replace('/* viewport */', () => viewport).replace('<!-- versions -->', () => data);
}

function comparison({ spec, volume, before }) {
  const rows = Object.keys(spec).filter(key => spec[key] !== before.spec[key]).map(key =>
    label(key) + '  ' + before.spec[key] + ' → ' + spec[key] + (key === 'bolt_count' ? '' : ' mm'));
  const delta = (volume - before.volume).toLocaleString('en-US', { maximumFractionDigits: 3, signDisplay: 'exceptZero' });
  return [...rows, 'Nominal volume  ' + delta + ' mm³'].join('\n');
}

export function message(model, components = [], turn = 0) {
  const payload = { allowed_mentions: { parse: [] } };
  if (model.error) {
    payload.content = model.error;
    return { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) };
  }
  const volume = model.volume.toLocaleString('en-US', { maximumFractionDigits: 3 });
  payload.components = components;
  payload.embeds = [{
    title: model.title + (turn ? ' · ' + (turn * 90) + '° view' : ''),
    description: ['**' + model.size + '**', model.details].filter(Boolean).join('\n'),
    color: 0x22987b,
    fields: [
      { name: 'Nominal volume', value: volume + ' mm³', inline: true },
      { name: 'Through features', value: String(model.openings), inline: true },
    ],
    image: { url: 'attachment://preview.png' },
    footer: { text: 'QCAM · Buttons last 15 min · Verify fit before fabrication' },
  }];
  if (model.before) {
    payload.embeds[0].fields.push({ name: 'Before → after', value: comparison(model) });
  }
  payload.embeds[0].fields.push({
    name: 'Continue on desktop',
    value: 'Open **review.html** for 3D. To edit, download **model.qpart** and choose **Create → Open part** in QCAM Create.',
  });
  payload.attachments = [
    { id: 0, filename: 'preview.png', description: model.title + ' · ' + model.size },
    { id: 1, filename: 'model.stl', description: 'Binary STL in millimetres' },
    { id: 2, filename: 'review.html', description: 'Download and open in a browser for interactive 3D' },
    { id: 3, filename: 'model.qpart', description: 'Editable dimensions for QCAM Create in millimetres' },
  ];
  const body = new FormData();
  body.set('payload_json', JSON.stringify(payload));
  body.set('files[0]', new Blob([model.png], { type: 'image/png' }), 'preview.png');
  body.set('files[1]', new Blob([model.stl], { type: 'model/stl' }), 'model.stl');
  body.set('files[2]', new Blob([review(model)], { type: 'text/html' }), 'review.html');
  body.set('files[3]', new Blob([partFile(model)], { type: 'application/json' }), 'model.qpart');
  return { body };
}
