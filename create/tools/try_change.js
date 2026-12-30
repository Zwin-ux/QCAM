'use strict';
(async () => {
  const byId = id => document.getElementById(id);
  const canvas = byId('model');
  const meta = JSON.parse(byId('manifest').textContent);
  const study = meta.study;
  const versions = study.revisions;
  const mass = new Intl.NumberFormat('en', {maximumFractionDigits: 3});

__VIEWER__

  const edits = Array.from(document.querySelectorAll('[data-edit]'));
  const scopes = Array.from(document.querySelectorAll('[data-scope]'));
  const cameraButtons = ['hero', 'top', 'fit', 'zoom-out', 'zoom-in'].map(byId);
  const download = byId('download');
  const axis = byId('axis'), axisPaint = axis.getContext('2d');
  const compass = ['#ab4748', '#33826e', '#2564c6'];
  const markers = Array.from({length: study.shared_count}, () => {
    const mark = document.createElement('span');
    mark.className = 'marker';
    mark.hidden = true;
    byId('marks').append(mark);
    return mark;
  });
  const mobile = matchMedia('(max-width: 800px)');
  const groups = {group: -1, part: -1, explode: 0};
  const state = {
    edit: 'original', original: false, scope: 'assembly', camera: 'hero',
    az: meta.view[0], el: meta.view[1], zoom: 1, selected: meta.editable.id
  };
  const gl = canvas.getContext('webgl2', {antialias: true, alpha: true});
  let scene = null, points = null, frame = 0, pending = false, lastFrame = null;
  function unavailable(message) {
    scene = null;
    points = null;
    byId('fallback').textContent = message;
    byId('fallback').hidden = false;
    cameraButtons.forEach(button => { button.disabled = true; });
    canvas.tabIndex = -1;
    lastFrame = null;
  }
  if (gl) {
    try {
      const mesh = await binaryMesh();
      points = mesh.points;
      scene = renderer(gl, mesh);
    } catch {
      unavailable('The 3D view could not open. The measured results and STEP files are available.');
    }
  } else {
    unavailable('WebGL 2 is needed for the drawing. The measured results and STEP files are available.');
  }
  canvas.addEventListener('webglcontextlost', () => {
    unavailable('The 3D view stopped. Reload the file to reopen the drawing.');
  });

  const revision = () => state.original ? 'original' : state.edit;
  function scopeIds(rev) {
    const item = versions[rev];
    switch (state.scope) {
      case 'flange': return [item.flange];
      case 'pair': return [item.flange, study.bearing];
      case 'section': return [item.section_flange, item.section_bearing, item.section_overlap].filter(Number.isInteger);
      case 'overlap': return item.overlap === null ? [] : [item.overlap];
      default: return [item.flange, ...Array.from({length: study.base_count - 1}, (_, index) => index + 1)];
    }
  }
  function drawRanges(ids) {
    const spans = [];
    for (const [first, count] of ids.map(id => study.ranges[id]).sort((a, b) => a[0] - b[0])) {
      const last = spans[spans.length - 1];
      if (last && last[0] + last[1] === first) last[1] += count;
      else spans.push([first, count]);
    }
    return spans;
  }
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];

  function cameraFor(basis, ids, w, h) {
    const bounds = [Infinity, Infinity, Infinity, -Infinity, -Infinity, -Infinity];
    const projected = [...bounds];
    for (const id of ids) {
      const box = meta.bodies[id].box;
      for (let i = 0; i < 3; i++) {
        bounds[i] = Math.min(bounds[i], box[i]);
        bounds[i + 3] = Math.max(bounds[i + 3], box[i + 3]);
      }
      function extend(x, y, z) {
        basis.forEach(([a, b, c], axis) => {
          const k = a * x + b * y + c * z;
          projected[axis] = Math.min(k, projected[axis]);
          projected[axis + 3] = Math.max(k, projected[axis + 3]);
        });
      }
      if (state.scope === 'assembly') {
        for (let i = 0; i < 8; i++) extend(box[i & 1 ? 3 : 0], box[i & 2 ? 4 : 1], box[i & 4 ? 5 : 2]);
      } else {
        const [first, count] = study.ranges[id];
        for (let i = first * 8; i < (first + count) * 8; i += 8) extend(points[i], points[i + 1], points[i + 2]);
      }
    }
    const top = mobile.matches ? 119 : 99, bottom = mobile.matches ? 61 : 70;
    const px = Math.min(
      (mobile.matches ? .9 : .82) * w / Math.max(1, projected[3] - projected[0]),
      .92 * Math.max(90, h - top - bottom) / Math.max(1, projected[4] - projected[1])
    ) * state.zoom;
    const middle = projected.slice(0, 3).map((value, i) => (value + projected[i + 3]) / 2);
    middle[1] += (top - bottom) / (2 * px);
    const center = middle.map((_, i) => basis.reduce((sum, coord, n) => sum + coord[i] * middle[n], 0));
    const [right, up, toward] = basis;
    return {
      camera: {center, right, up, toward, scale: [2 * px / w, 2 * px / h, -1 / Math.max(1, Math.hypot(
        bounds[3] - bounds[0], bounds[4] - bounds[1], bounds[5] - bounds[2]
      ))]},
      bounds, px
    };
  }

  function drawAxis(basis, ratio) {
    if (!axisPaint) return;
    const size = axis.clientWidth, samples = Math.round(size * ratio), mid = size * .51;
    if (axis.width !== samples || axis.height !== samples) axis.width = axis.height = samples;
    axisPaint.setTransform(ratio, 0, 0, ratio, 0, 0);
    axisPaint.clearRect(0, 0, size, size);
    axisPaint.font = '600 11px system-ui';
    axisPaint.textAlign = 'center';
    axisPaint.textBaseline = 'middle';
    compass.forEach((color, i) => {
      const x = basis[0][i], y = -basis[1][i], radius = size * .28;
      if (Math.hypot(x, y) < .12) return;
      axisPaint.strokeStyle = axisPaint.fillStyle = color;
      axisPaint.lineWidth = 1.4;
      axisPaint.beginPath();
      axisPaint.moveTo(mid, mid);
      axisPaint.lineTo(mid + radius * x, mid + radius * y);
      axisPaint.stroke();
      axisPaint.fillText('XYZ'[i], mid + (radius + 8) * x, mid + (radius + 8) * y);
    });
  }

  function draw() {
    pending = false;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!scene || !w || !h || gl.isContextLost()) return;
    const ratio = Math.min(devicePixelRatio || 1, 1.65, 2000 / Math.max(w, h));
    const width = Math.round(w * ratio), height = Math.round(h * ratio);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    const shown = scopeIds(revision());
    const basis = viewBasis(state.az, state.el);
    const framing = [...new Set([...shown, ...scopeIds('original'), ...scopeIds(state.edit)])];
    const {camera, bounds, px} = cameraFor(basis, framing, w, h);
    const selected = meta.bodies[state.selected]?.role === 'overlap' ? -1 : state.selected;
    const active = {...groups, spans: drawRanges(shown), selected};
    if (shown.length) scene.draw(camera, active, bounds);
    else gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    lastFrame = {camera, active, shown};
    drawAxis(basis, ratio);
    const showMarks = state.edit === 'bolts' && state.scope === 'flange' && camera.toward[2] > .72;
    const positions = versions[revision()].shared_centers;
    markers.forEach((marker, i) => {
      marker.hidden = !showMarks;
      if (!showMarks) return;
      const fromCenter = positions[i].map((value, axis) => value - camera.center[axis]);
      marker.style.left = (w / 2 + px * dot(fromCenter, camera.right)) + 'px';
      marker.style.top = (h / 2 - px * dot(fromCenter, camera.up)) + 'px';
    });
    canvas.dataset.visible = shown.join(',');
    canvas.dataset.rendered = String(++frame);
  }

  function schedule() {
    if (!scene || pending) return;
    pending = true;
    requestAnimationFrame(draw);
  }
  new ResizeObserver(schedule).observe(canvas);

  let linkRevision;
  function refreshDownload(rev, spec) {
    if (rev === linkRevision) return;
    download.href = 'data:application/step;base64,' + byId('step-' + rev).textContent.trim();
    download.download = `handling-arm-flange-${spec.thickness}mm-${spec.bolt_count}-holes.step`;
    download.setAttribute('aria-label', `Download ${spec.thickness} mm flange with ${spec.bolt_count} bolt holes as STEP`);
    linkRevision = rev;
  }

  function sync() {
    const rev = revision(), item = versions[rev], spec = item.spec;
    canvas.dataset.revision = rev;
    canvas.dataset.scope = state.scope;
    canvas.setAttribute('aria-label', `${state.scope} view of ${spec.thickness} mm flange and Handling arm`);
    byId('drawing-state').textContent = state.original ? 'Original comparison' :
      rev === 'original' ? 'Original assembly' : rev === 'thickness' ? '10 mm flange' : 'Eight-hole flange';
    byId('thickness').textContent = spec.thickness + ' mm';
    byId('bolts').textContent = spec.bolt_count;
    byId('part-spec').textContent = `Ø${spec.diameter} flange · Ø${spec.bore_diameter} bore · Ø${spec.bolt_circle} pitch circle`;
    refreshDownload(rev, spec);
    edits.forEach(button => button.setAttribute('aria-pressed', state.edit === button.dataset.edit));
    scopes.forEach(button => {
      const name = button.dataset.scope;
      button.hidden = (name === 'section' || name === 'overlap') && state.edit !== 'thickness';
      button.setAttribute('aria-pressed', name === state.scope);
    });
    byId('hero').setAttribute('aria-pressed', state.camera === 'hero');
    byId('top').setAttribute('aria-pressed', state.camera === 'top');
    byId('compare').disabled = byId('undo').disabled = state.edit === 'original';
    byId('compare').setAttribute('aria-pressed', state.original);
    byId('compare').textContent = state.original ? 'Show changed part' : 'Compare original';
    byId('empty-view').hidden = !(scene && state.scope === 'overlap' && item.overlap === null);
    const tag = ({
      pair: 'Solid #001 + #002', section: 'Section at Y = 0 mm',
      overlap: 'Full geometric intersection', flange: state.edit === 'bolts' && !mobile.matches ? 'Shared bolt centers' : ''
    })[state.scope];
    byId('view-label').textContent = tag || '';
    byId('view-label').hidden = !tag || !scene || (state.scope === 'overlap' && item.overlap === null);
    const name = meta.bodies[state.selected]?.name;
    const modelNote = byId('model-note');
    let noteOnDrawing = name && scopeIds(rev).includes(state.selected) ? name : 'Drag to orbit';
    let drawingTone = '';
    if (state.edit === 'thickness' && (mobile.matches || state.scope === 'section' || state.scope === 'overlap')) {
      if (mobile.matches && item.overlap_mm3 === 0) noteOnDrawing = '0 mm³ overlap';
      else if (item.overlap_mm3 > 0) {
        noteOnDrawing = mobile.matches ? mass.format(item.overlap_mm3) + ' mm³ overlap' : 'Orange · common volume';
        drawingTone = 'overlap';
      }
    } else if (mobile.matches && state.edit === 'bolts') {
      noteOnDrawing = state.original ? '12 original bolt holes' : study.shared_count + ' shared centers';
      drawingTone = 'centers';
    }
    modelNote.textContent = noteOnDrawing;
    modelNote.dataset.tone = drawingTone;
    modelNote.hidden = !scene;

    let tone = '', kind = 'Static fit · keyed bearing seat', number = mass.format(item.overlap_mm3) + ' mm³';
    let note = 'The original flange and bearing meet at Z = 8 mm.';
    if (rev === 'thickness') {
      tone = 'overlap';
      kind = 'Overlap · keyed bearing seat';
      note = 'The fixed base datum leaves 2 mm of penetration into solid #002.';
    } else if (state.edit === 'bolts') {
      tone = 'centers';
      kind = state.original ? 'Original pitch pattern' : 'Bolt centers shared with the original';
      number = state.original ? '12 bolt holes' : study.shared_count + ' shared centers';
      note = state.original ? 'Four of these positions match the eight-hole version.' :
        'The eight-hole pattern retains the four quarter-turn positions on Ø94 mm.';
    }
    byId('result').dataset.tone = tone;
    for (const [field, text] of Object.entries({kind, number, note})) {
      const output = byId('result-' + field);
      if (output.textContent !== text) output.textContent = text;
    }
    schedule();
  }

  function camera(name) {
    [state.az, state.el] = name === 'top' ? [-90, 90] : meta.view;
    state.zoom = 1;
    state.camera = name;
    sync();
  }
  function orbit(dx, dy) {
    state.az = (state.az + dx + 540) % 360 - 180;
    state.el = Math.min(89.8, Math.max(-89.8, state.el + dy));
    state.camera = '';
    schedule();
  }
  function zoom(factor) {
    state.zoom = Math.max(.55, Math.min(3.5, state.zoom * factor));
    schedule();
  }
  function change(edit) {
    state.edit = edit;
    state.original = false;
    state.scope = edit === 'thickness' ? 'section' : edit === 'bolts' ? 'flange' : 'assembly';
    state.selected = edit === 'original' ? versions.original.flange : -1;
    camera(edit === 'bolts' ? 'top' : 'hero');
  }
  edits.forEach(button => button.addEventListener('click', () => change(button.dataset.edit)));
  scopes.forEach(button => button.addEventListener('click', () => {
    state.scope = button.dataset.scope;
    state.zoom = 1;
    state.selected = -1;
    sync();
  }));
  byId('compare').addEventListener('click', () => {
    state.original = !state.original;
    if (state.selected >= study.base_count) state.selected = -1;
    sync();
  });
  byId('undo').addEventListener('click', () => change('original'));
  byId('hero').addEventListener('click', () => camera('hero'));
  byId('top').addEventListener('click', () => camera('top'));
  byId('fit').addEventListener('click', () => { state.zoom = 1; schedule(); });
  byId('zoom-in').addEventListener('click', () => zoom(1.17));
  byId('zoom-out').addEventListener('click', () => zoom(1 / 1.17));

  canvas.addEventListener('keydown', event => {
    if (!scene || event.altKey || event.ctrlKey || event.metaKey) return;
    switch (event.key) {
      case '1': camera('hero'); break;
      case '2': camera('top'); break;
      case 'Home': state.zoom = 1; break;
      case '=': case '+': zoom(1.15); break;
      case '-': zoom(1 / 1.15); break;
      case 'ArrowLeft': orbit(-9, 0); break;
      case 'ArrowRight': orbit(9, 0); break;
      case 'ArrowUp': orbit(0, 9); break;
      case 'ArrowDown': orbit(0, -9); break;
      case 'Escape': state.scope = 'assembly'; state.selected = -1; state.zoom = 1; break;
      default: return;
    }
    event.preventDefault();
    sync();
  });
  canvas.addEventListener('wheel', event => {
    if (!scene) return;
    event.preventDefault();
    zoom(Math.exp(-Math.max(-180, Math.min(180, event.deltaY * (event.deltaMode ? 16 : 1))) * .002));
  }, {passive: false});

  const pointers = new Map();
  let tap = null;
  const distance = () => {
    const [a, b] = pointers.values();
    return Math.max(7, Math.hypot(a[0] - b[0], a[1] - b[1]));
  };
  canvas.addEventListener('pointerdown', event => {
    if (!scene || event.button !== 0 || pointers.size === 2) return;
    canvas.setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, [event.clientX, event.clientY]);
    tap = pointers.size === 1 ? event.pointerId : null;
    if (event.pointerType === 'mouse') canvas.focus({preventScroll: true});
  });
  canvas.addEventListener('pointermove', event => {
    const previous = pointers.get(event.pointerId);
    if (!previous) return;
    const dx = event.clientX - previous[0], dy = event.clientY - previous[1];
    if (tap !== null && Math.hypot(dx, dy) < 5) return;
    tap = null;
    const before = pointers.size === 2 ? distance() : 0;
    pointers.set(event.pointerId, [event.clientX, event.clientY]);
    if (before) zoom(distance() / before);
    else { orbit(dx * -.46, dy * .46); sync(); }
  });
  canvas.addEventListener('pointerup', event => {
    const previous = pointers.get(event.pointerId);
    const picked = previous && tap === event.pointerId &&
      Math.hypot(event.clientX - previous[0], event.clientY - previous[1]) < 5;
    pointers.delete(event.pointerId);
    tap = null;
    if (!picked || !lastFrame) return;
    const bounds = canvas.getBoundingClientRect();
    const x = Math.floor((event.clientX - bounds.left) * canvas.width / bounds.width);
    const y = canvas.height - 1 - Math.floor((event.clientY - bounds.top) * canvas.height / bounds.height);
    if (x < 0 || y < 0 || x >= canvas.width || y >= canvas.height) return;
    const hit = scene.pick(lastFrame.camera, lastFrame.active, x, y);
    state.selected = lastFrame.shown.includes(hit) ? hit : -1;
    sync();
  });
  canvas.addEventListener('pointercancel', event => { pointers.delete(event.pointerId); tap = null; });
  canvas.addEventListener('lostpointercapture', event => { pointers.delete(event.pointerId); tap = null; });
  mobile.addEventListener('change', sync);
  sync();
})();
