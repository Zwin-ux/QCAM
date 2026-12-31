// Generate a private, offline browser check from the same HTML and STL files sent in chat.
import { writeFile } from 'node:fs/promises';
import { render, review } from './parts.mjs';

const destination = process.argv[2];
if (!destination) throw Error('Pass a new HTML path outside the checkout.');
const plate = await render({ kind: 'example', id: 'P08' });
const flange = await render({ kind: 'example', id: 'F07' });
const cases = [
  [plate, []],
  [await render({ ...plate.spec, slot_length: 66 }, { before: plate.spec }),
    ['Slot length 62 mm', 'Slot length 66 mm']],
  [await render({ ...plate.spec, slot_length: 66, thickness: 9 }, { before: plate.spec }),
    ['2 changes', '2 changes']],
  [await render({ ...flange.spec, bolt_count: 6 }, { before: flange.spec }),
    ['Bolt count 5', 'Bolt count 6']],
];

async function verify(cases) {
  const output = document.querySelector('pre');
  const frame = document.querySelector('iframe');
  const check = (pass, what) => { if (!pass) throw Error(what); };
  for (const [html, details] of cases) {
    await new Promise(resolve => { frame.onload = resolve; frame.srcdoc = html; });
    const doc = frame.contentDocument;
    await doc.fonts.ready;
    const get = id => doc.getElementById(id);
    const models = JSON.parse(get('models').textContent);
    const file = get('download');
    for (const width of [1024, 390, 320]) {
      frame.width = width;
      for (const i of details.length ? [1, 0, 1] : [0]) {
        const side = i ? 'After' : 'Before';
        if (details.length) get('revisions').children[i].click();
        const name = details.length ? side.toLowerCase() : 'model';
        check(file.download === name + '.stl', 'Incorrect filename');
        check(file.href === 'data:model/stl;base64,' + models[i].stl, 'Incorrect STL bytes');
        check(get('file-label').textContent === (details.length ? 'Download ' + side + ' STL' : 'Download STL'),
          'Incorrect download label');
        check(get('file-detail').textContent === (details[i] || ''), 'Incorrect dimension');
        const editable = get('editable');
        check(editable.download === name + '.qpart', 'Incorrect editable filename');
        check(decodeURIComponent(editable.href.split(',')[1]) === JSON.stringify({ ...models[i].spec, units: 'mm' }),
          'Editable part is out of sync');
        const box = editable.getBoundingClientRect();
        check(box.left >= 0 && box.right <= width && box.height > 0, 'Clipped editable link at ' + width);
        const bounds = file.getBoundingClientRect();
        check(bounds.left >= 0 && bounds.right <= width && bounds.top >= 0 &&
          bounds.bottom <= doc.querySelector('header').getBoundingClientRect().bottom, 'Clipped download at ' + width);
      }
    }
    output.textContent += 'PASS · ' + (details.join(' → ') || 'Single model') + '\n';
  }
  output.textContent += 'PASS · STL, editable part, filename, label and fit at 320, 390 and 1024 px';
}

const fixtures = cases.map(([part, details]) => {
  if (part.error) throw Error(part.error);
  return [review(part), details];
});
const data = JSON.stringify(fixtures).replaceAll('<', '\\u003c');
await writeFile(destination, `<!doctype html><meta charset="utf-8"><title>QCAM download checks</title>
<pre></pre><iframe title="Offline attachment" height="680"></iframe>
<script>(${verify})(${data}).catch(error => document.querySelector('pre').textContent += 'FAIL · ' + error.message)</script>`,
{ flag: 'wx', mode: 0o600 });
