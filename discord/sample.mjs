import { mkdir, writeFile } from 'node:fs/promises';
import { command, partFile, readCommand, render, review } from './parts.mjs';
import { edit } from './reviews.mjs';

// Accept the same slash-command examples locally. Never contact Discord.
function localRequest(text) {
  if (/^[pfa]\d{2}$/i.test(text)) text = '/qcam example id:' + text;
  const [name, family, ...fields] = text.trim().split(/\s+/);
  const group = command.options.find(item => item.name === family);
  if (name !== '/qcam' || !group) return null;
  const options = [];
  for (const field of fields) {
    const [key, raw, ...extra] = field.split(':');
    const definition = group.options.find(item => item.name === key);
    if (!raw || extra.length || !definition || key === 'share') return null;
    const type = definition.type;
    options.push({ name: key, type, value: type === 3 ? raw : Number(raw) });
  }
  return readCommand({ name: command.name, type: 1, options: [{ name: family, type: 1, options }] });
}

async function sample(text, target, changes) {
  const request = localRequest(text || '');
  if (!request || !target) {
    console.error('Usage: node discord/sample.mjs "/qcam example id:P08" NEW_DIRECTORY ["thickness:10"]');
    return false;
  }
  let result = await render(request.spec);
  if (!result.error && changes !== undefined) {
    const fields = changes.trim().split(/\s+/).map(field => {
      const [custom_id, value, ...extra] = field.split(':');
      return extra.length ? {} : { custom_id, value };
    });
    const spec = edit(result.spec, fields);
    if (!spec) {
      console.error('Use numeric edits from this part family, such as thickness:10.');
      return false;
    }
    result = await render(spec, { before: result.spec });
  }
  if (result.error) {
    console.error(result.error);
    return false;
  }
  await mkdir(target, { mode: 0o700 });
  const files = [
    ['preview.png', result.png], ['model.stl', result.stl],
    ['review.html', review(result)], ['model.qpart', partFile(result)],
  ];
  for (const [name, data] of files) {
    await writeFile(target + '/' + name, data, { mode: 0o600, flag: 'wx' });
  }
  console.log(result.title, result.size, '·', result.volume, 'mm³');
  if (result.details) console.log(result.details);
  return true;
}

if (!await sample(process.argv[2], process.argv[3], process.argv[4])) process.exitCode = 1;
