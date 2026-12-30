'use strict';
(() => {
  const byId = id => document.getElementById(id);
  const canvas = byId('model');
  const meta = JSON.parse(byId('manifest').textContent);
  const editable = meta.editable.id;
  const groupCounts = meta.groups.map(() => 0);
  for (const item of meta.bodies) groupCounts[item.group]++;
  byId('counts').textContent = `${meta.bodies.length} parts · ${meta.groups.length} groups`;
  byId('part-name').textContent = meta.bodies[editable].name;

  const dimensionLabels = {
    diameter: 'Outside diameter', bore_diameter: 'Center bore diameter',
    length: 'Length', width: 'Width', height: 'Height', thickness: 'Thickness',
    corner_radius: 'Corner radius', hole_diameter: 'Hole diameter', bolt_count: 'Bolt holes',
    bolt_circle: 'Pitch circle diameter', inset_x: 'X inset', inset_y: 'Y inset',
    slot_length: 'Overall slot length', slot_width: 'Slot width'
  };
  const spec = meta.editable.spec;
  const formatNumber = new Intl.NumberFormat('en', {maximumFractionDigits: 9});
  for (const [key, label] of Object.entries(dimensionLabels)) {
    if (!(spec[key] > 0)) continue;
    const dt = document.createElement('dt');
    const dd = document.createElement('dd');
    dt.textContent = label;
    dd.textContent = formatNumber.format(spec[key]) + (key === 'bolt_count' ? '' : ' mm');
    byId('dimensions').append(dt, dd);
  }

  function viewBasis(azimuth, elevation) {
    const az = azimuth * Math.PI / 180, el = elevation * Math.PI / 180;
    const a = Math.cos(az), b = Math.sin(az), c = Math.cos(el), d = Math.sin(el);
    return [[-b, a, 0], [-a * d, -b * d, c], [a * c, b * c, d]];
  }

  const vertexSource = `#version 300 es
  precision highp float;
  precision highp int;
  layout(location=0) in vec4 model;
  layout(location=1) in vec3 normalIn;
  uniform sampler2D parts;
  uniform int group, part;
  uniform float explode;
  uniform vec3 center, right, up, toward, scale;
  out vec3 normal;
  flat out vec4 surface;
  flat out int bodyId;
  void main() {
    int id=int(model.w);
    bodyId=id;
    vec4 placement=texelFetch(parts,ivec2(0,id),0);
    if ((group>=0 && int(placement.w)!=group+1) || (part>=0 && id!=part)) {
      gl_Position=vec4(2,2,2,1);
      return;
    }
    vec3 p=model.xyz+explode*placement.xyz-center;
    gl_Position=vec4(dot(p,right),dot(p,up),dot(p,toward),1);
    gl_Position.xyz*=scale;
    normal=normalIn;
    surface=texelFetch(parts,ivec2(1,id),0);
  }`;

  const fragmentSource = `#version 300 es
  precision highp float;
  precision highp int;
  in vec3 normal;
  flat in vec4 surface;
  flat in int bodyId;
  uniform int selected;
  uniform vec3 toward;
  out vec4 color;
  void main() {
    vec3 n=normalize(normal);
    vec3 key=normalize(vec3(-.42,-.72,1.0));
    vec3 fill=normalize(vec3(.85,.19,.48));
    float keySide=max(0.,dot(n,key));
    float fillSide=max(0.,dot(n,fill));
    float polish=mix(105.,20.,surface.a);
    float shine=pow(max(0.,dot(n,normalize(key+toward))),polish);
    float rim=pow(1.-clamp(dot(n,toward),0.,1.),3.5);
    vec3 tint=pow(surface.rgb,vec3(2.2));
    vec3 diffuse=tint*(.37+.54*keySide+.18*fillSide+.13*max(0.,n.z));
    vec3 reflection=shine*.16*(.4+.6*surface.rgb)+rim*.045*vec3(.53,.72,1.);
    vec3 rgb=pow(clamp(diffuse+reflection,0.,1.),vec3(1./2.2));
    if (bodyId==selected) rgb=mix(rgb,vec3(.18,.47,.94),.38+.10*rim);
    color=vec4(rgb,1);
  }`;

  const pickFragment = `#version 300 es
  precision highp float;
  precision highp int;
  flat in int bodyId;
  out vec4 color;
  void main() {
    int code=bodyId+1;
    color=vec4(float(code&255)/255.,float(code>>8)/255.,0,1);
  }`;

  const shadowVertex = `#version 300 es
  uniform vec3 center, right, up, toward, scale;
  uniform vec3 origin;
  uniform vec2 radius;
  out vec2 uv;
  void main() {
    uv=vec2((gl_VertexID&1)==0 ? -1. : 1.,gl_VertexID<2 ? -1. : 1.);
    vec3 p=origin-center+vec3(uv*radius,0);
    gl_Position=vec4(vec3(dot(p,right),dot(p,up),dot(p,toward))*scale,1);
  }`;

  const shadowFragment = `#version 300 es
  precision highp float;
  in vec2 uv;
  uniform float strength;
  out vec4 color;
  void main() {
    float d=dot(uv,uv);
    float opacity=exp(-3.6*d)*(1.-smoothstep(.55,1.,d))*strength;
    color=vec4(.23,.31,.44,opacity);
  }`;

  function binaryMesh() {
    const encoded = byId('mesh').textContent.trim();
    const padding = encoded.endsWith('==') ? 2 : encoded.endsWith('=') ? 1 : 0;
    const bytes = new Uint8Array(encoded.length / 4 * 3 - padding);
    let offset = 0;
    for (let first = 0; first < encoded.length; first += 65536) {
      const chars = atob(encoded.slice(first, first + 65536));
      for (let i = 0; i < chars.length; i++) bytes[offset++] = chars.charCodeAt(i);
    }
    const header = new DataView(bytes.buffer);
    const count = header.getUint32(4, true);
    const vertices = header.getUint32(8, true);
    const start = 16 + count * 32;
    if (header.getUint32(0, true) !== 0x314d4351 || count !== meta.bodies.length ||
        vertices !== meta.triangles * 3 || header.getUint32(12, true) !== meta.groups.length ||
        start + vertices * 32 !== bytes.length) throw Error('Invalid assembly mesh');
    if (new Uint8Array(new Uint32Array([1]).buffer)[0] !== 1) {
      for (let i = 16; i < bytes.length; i += 4) {
        [bytes[i], bytes[i + 1], bytes[i + 2], bytes[i + 3]] =
          [bytes[i + 3], bytes[i + 2], bytes[i + 1], bytes[i]];
      }
    }
    byId('mesh').remove();
    return {
      count, vertices, locations: new Float32Array(bytes.buffer, 16, count * 8),
      points: new Float32Array(bytes.buffer, start, vertices * 8)
    };
  }

  function program(gl, vertex, fragment, names) {
    const result = gl.createProgram();
    for (const [kind, code] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
      const stage = gl.createShader(kind);
      gl.shaderSource(stage, code);
      gl.compileShader(stage);
      if (!gl.getShaderParameter(stage, gl.COMPILE_STATUS)) throw Error('Assembly shader failed');
      gl.attachShader(result, stage);
      gl.deleteShader(stage);
    }
    gl.linkProgram(result);
    if (!gl.getProgramParameter(result, gl.LINK_STATUS)) throw Error('Assembly shader failed');
    return {result, uniforms: Object.fromEntries(names.map(name => [name, gl.getUniformLocation(result, name)]))};
  }

  function renderer(gl, mesh) {
    const common = ['center', 'right', 'up', 'toward', 'scale'];
    const bodyUniforms = [...common, 'group', 'part', 'explode'];
    const shaded = program(gl, vertexSource, fragmentSource, [...bodyUniforms, 'selected']);
    const picking = program(gl, vertexSource, pickFragment, bodyUniforms);
    const shadow = program(gl, shadowVertex, shadowFragment, [...common, 'origin', 'radius', 'strength']);
    const vertexArray = gl.createVertexArray();
    gl.bindVertexArray(vertexArray);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, mesh.points, gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 4, gl.FLOAT, false, 32, 0);
    gl.enableVertexAttribArray(1);
    gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 32, 16);
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA32F, 2, mesh.count, 0, gl.RGBA, gl.FLOAT, mesh.locations);
    if (gl.getError() !== gl.NO_ERROR) throw Error('Could not load assembly triangles');

    function setCamera(material, camera) {
      gl.useProgram(material.result);
      for (const name of common) gl.uniform3fv(material.uniforms[name], camera[name]);
      return material.uniforms;
    }

    function drawBodies(material, camera, state) {
      const u = setCamera(material, camera);
      gl.enable(gl.DEPTH_TEST);
      gl.bindVertexArray(vertexArray);
      gl.uniform1i(u.group, state.group);
      gl.uniform1i(u.part, state.part);
      gl.uniform1f(u.explode, state.explode);
      if (u.selected) gl.uniform1i(u.selected, state.selected);
      gl.drawArrays(gl.TRIANGLES, 0, mesh.vertices);
    }

    function draw(camera, state, bounds) {
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      if (camera.toward[2] > .02) {
        const [x, y, z, X, Y] = bounds;
        const u = setCamera(shadow, camera);
        gl.disable(gl.DEPTH_TEST);
        gl.enable(gl.BLEND);
        gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
        gl.bindVertexArray(null);
        gl.uniform3f(u.origin, (x + X) * .5 + (X - x) * .11, (y + Y) * .5 + (Y - y) * .07, z - 1);
        gl.uniform2f(u.radius, (X - x) * .78, (Y - y) * .82);
        gl.uniform1f(u.strength, .22 * (1 - state.explode * .53));
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
        gl.disable(gl.BLEND);
      }
      drawBodies(shaded, camera, state);
    }

    const target = gl.createFramebuffer();
    gl.bindFramebuffer(gl.FRAMEBUFFER, target);
    const color = gl.createRenderbuffer();
    gl.bindRenderbuffer(gl.RENDERBUFFER, color);
    gl.renderbufferStorage(gl.RENDERBUFFER, gl.RGBA8, 1, 1);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.RENDERBUFFER, color);
    const depth = gl.createRenderbuffer();
    gl.bindRenderbuffer(gl.RENDERBUFFER, depth);
    gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT24, 1, 1);
    gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, depth);
    const complete = gl.checkFramebufferStatus(gl.FRAMEBUFFER) === gl.FRAMEBUFFER_COMPLETE;
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    if (!complete) throw Error('Could not create the body selection buffer');
    const pixel = new Uint8Array(4);

    function pick(camera, state, x, y) {
      gl.bindFramebuffer(gl.FRAMEBUFFER, target);
      // Move the same viewport so its requested pixel falls inside the one-pixel buffer.
      gl.viewport(-x, -y, canvas.width, canvas.height);
      gl.disable(gl.DITHER);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      drawBodies(picking, camera, state);
      gl.readPixels(0, 0, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixel);
      gl.enable(gl.DITHER);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.viewport(0, 0, canvas.width, canvas.height);
      return pixel[0] + 256 * pixel[1] - 1;
    }
    return {draw, pick};
  }

  const gl = canvas.getContext('webgl2', {antialias: true, alpha: true});
  let show;
  function unavailable(message) {
    show = null;
    byId('fallback').textContent = message;
    byId('fallback').hidden = false;
    document.querySelectorAll('.toolbar button, .toolbar input, #focus-part, #isolate-body')
      .forEach(control => control.disabled = true);
    canvas.tabIndex = -1;
  }
  if (!gl) {
    unavailable('The 3D view needs WebGL 2. The part dimensions are available in the inspector.');
  } else {
    try {
      show = renderer(gl, binaryMesh());
    } catch {
      unavailable('The 3D view could not load. The part dimensions are available in the inspector.');
    }
  }
  canvas.addEventListener('webglcontextlost', () => unavailable('The 3D view stopped. Reload to reopen it.'));

  const state = {
    az: meta.view[0], el: meta.view[1], zoom: 1, explode: 0, group: -1,
    part: -1, selected: -1, previousGroup: -1, view: 'hero'
  };
  const axis = byId('axis'), axisContext = axis.getContext('2d');
  const toolbar = document.querySelector('.toolbar');
  const compact = window.matchMedia('(max-width: 760px)');
  const keys = ['right', 'up', 'toward'];
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const directors = [
    {axis: 'X', color: '#b74748'}, {axis: 'Y', color: '#28846c'}, {axis: 'Z', color: '#3269c8'}
  ];

  function includesBody(index) {
    return (state.group < 0 || meta.bodies[index].group === state.group) &&
      (state.part < 0 || index === state.part);
  }

  function projectedBounds(basis) {
    const projections = [Infinity, Infinity, Infinity, -Infinity, -Infinity, -Infinity];
    const bounds = [...projections];
    meta.bodies.forEach((item, index) => {
      if (!includesBody(index)) return;
      const box = item.box.map((x, i) => x + state.explode * item.explode[i % 3]);
      for (let i = 0; i < 3; i++) {
        bounds[i] = Math.min(bounds[i], box[i]);
        bounds[i + 3] = Math.max(bounds[i + 3], box[i + 3]);
      }
      for (let i = 0; i < 8; i++) {
        const corner = [box[i & 1 ? 3 : 0], box[i & 2 ? 4 : 1], box[i & 4 ? 5 : 2]];
        for (let j = 0; j < 3; j++) {
          const value = dot(corner, basis[j]);
          projections[j] = Math.min(projections[j], value);
          projections[j + 3] = Math.max(projections[j + 3], value);
        }
      }
    });
    return {projections, bounds};
  }

  function drawAxis(basis, dpr) {
    if (!axisContext) return;
    const size = axis.clientWidth;
    const pixels = Math.round(size * dpr);
    if (axis.width !== pixels || axis.height !== pixels) axis.width = axis.height = pixels;
    axisContext.setTransform(dpr, 0, 0, dpr, 0, 0);
    axisContext.clearRect(0, 0, size, size);
    const center = size * .51, r = size * .29;
    axisContext.font = '600 11px system-ui';
    axisContext.textAlign = 'center';
    axisContext.textBaseline = 'middle';
    directors.forEach(({axis: label, color}, i) => {
      const x = basis[0][i], y = -basis[1][i];
      if (Math.hypot(x, y) < .12) return;
      axisContext.strokeStyle = axisContext.fillStyle = color;
      axisContext.lineWidth = 1.4;
      axisContext.beginPath();
      axisContext.moveTo(center, center);
      axisContext.lineTo(center + r * x, center + r * y);
      axisContext.stroke();
      axisContext.fillText(label, center + (r + 8) * x, center + (r + 8) * y);
    });
  }

  let pending = false, frame = 0, drawnCamera = null;
  function draw() {
    pending = false;
    const w = canvas.clientWidth, h = canvas.clientHeight;
    if (!w || !h || !show || gl.isContextLost()) return;
    const ratio = Math.min(window.devicePixelRatio || 1, 1.7, 2200 / Math.max(w, h));
    const width = Math.round(w * ratio), height = Math.round(h * ratio);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    const basis = viewBasis(state.az, state.el);
    const {projections: p, bounds} = projectedBounds(basis);
    const projectedCenter = p.slice(0, 3).map((lo, i) => (lo + p[i + 3]) / 2);
    const top = compact.matches ? toolbar.offsetTop + toolbar.offsetHeight + 8 : 0;
    const bottom = compact.matches ? 34 : 0;
    const scale = Math.min(.82 * w / Math.max(p[3] - p[0], 1),
                           .79 * Math.max(h - top - bottom, 1) / Math.max(p[4] - p[1], 1)) * state.zoom;
    // Center the compact view between the wrapped toolbar and the readout.
    projectedCenter[1] += (top - bottom) / (2 * scale);
    const center = projectedCenter.map((_, i) => basis.reduce((v, dir, j) => v + dir[i] * projectedCenter[j], 0));
    const camera = {
      center, scale: [2 * scale / w, 2 * scale / h, -1 / Math.max(1, Math.hypot(
        bounds[3] - bounds[0], bounds[4] - bounds[1], bounds[5] - bounds[2]))]
    };
    keys.forEach((key, i) => { camera[key] = basis[i]; });
    show.draw(camera, state, bounds);
    drawnCamera = camera;
    drawAxis(basis, ratio);
    canvas.dataset.rendered = String(++frame);
  }
  function schedule() {
    if (!show || pending) return;
    pending = true;
    requestAnimationFrame(draw);
  }
  new ResizeObserver(schedule).observe(canvas);

  const groups = ['All groups', ...meta.groups].map((name, index) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.append(document.createTextNode(name));
    const total = document.createElement('small');
    total.textContent = String(index ? groupCounts[index - 1] : meta.bodies.length);
    total.setAttribute('aria-hidden', 'true');
    button.append(total);
    button.addEventListener('click', () => isolate(index - 1, -1));
    byId('groups').append(button);
    return button;
  });
  const bodyPicker = byId('body-picker');
  const bodyDetails = byId('body-details');
  const isolateBody = byId('isolate-body');
  const bodyKey = index => String(meta.bom[index].key).padStart(3, '0');
  let lastScope = '';

  function syncBody() {
    const scope = `${state.group}/${state.part}`;
    if (scope !== lastScope) {
      lastScope = scope;
      bodyPicker.replaceChildren(new Option('Select a visible body', ''));
      meta.bodies.forEach((item, index) => {
        if (includesBody(index)) bodyPicker.add(new Option(`#${bodyKey(index)} · ${item.name}`, index));
      });
    }
    bodyPicker.value = state.selected < 0 ? '' : String(state.selected);
    bodyDetails.hidden = state.selected < 0;
    if (state.selected < 0) {
      delete bodyDetails.dataset.key;
      return;
    }
    const item = meta.bodies[state.selected], row = meta.bom[state.selected];
    bodyDetails.dataset.key = row.key;
    byId('body-heading').textContent = `#${bodyKey(state.selected)} · ${item.name}`;
    byId('body-group').textContent = meta.groups[item.group];
    byId('body-envelope').textContent = row.envelope_mm.join(' × ') + ' mm';
    isolateBody.textContent = state.part !== state.selected ? 'Isolate part' :
      state.previousGroup < 0 ? 'Show all parts' : 'Restore group';
    isolateBody.disabled = !show;
    isolateBody.setAttribute('aria-pressed', state.part === state.selected);
  }

  function sync() {
    groups.forEach((button, i) => button.setAttribute('aria-pressed', state.part < 0 && state.group === i - 1));
    byId('focus-part').setAttribute('aria-pressed', state.part === editable);
    byId('hero').setAttribute('aria-pressed', state.view === 'hero');
    byId('top').setAttribute('aria-pressed', state.view === 'top');
    const percent = Math.round(state.explode * 100);
    byId('explode').value = percent;
    byId('explode').setAttribute('aria-valuetext', `${percent} percent`);
    byId('percentage').value = `${percent}%`;
    byId('view-status').textContent = `${Math.round(state.zoom * 100)}% · mm`;
    syncBody();
    schedule();
  }
  function select(index, announce = true) {
    state.selected = index >= 0 && index < meta.bodies.length && includesBody(index) ? index : -1;
    if (announce) {
      byId('announcement').textContent = state.selected < 0 ? 'No body selected' :
        `#${bodyKey(index)} · ${meta.bodies[index].name} · ${meta.groups[meta.bodies[index].group]}`;
    }
    sync();
  }
  function isolate(group, part) {
    if (part >= 0 && state.part < 0) state.previousGroup = state.group;
    state.group = group;
    state.part = part;
    state.zoom = 1;
    byId('announcement').textContent = part >= 0 ? meta.bodies[part].name :
      group >= 0 ? `Showing ${meta.groups[group]}` : 'Showing all groups';
    select(part >= 0 ? part : state.selected, false);
  }
  function chooseView(name) {
    [state.az, state.el] = name === 'hero' ? meta.view : [-90, 90];
    state.zoom = 1;
    state.view = name;
    sync();
  }
  function orbit(dx, dy) {
    state.az = (state.az + dx + 540) % 360 - 180;
    state.el = Math.max(-89.8, Math.min(89.8, state.el + dy));
    state.view = '';
  }
  function zoom(factor) {
    state.zoom = Math.max(.5, Math.min(5, state.zoom * factor));
    sync();
  }
  byId('hero').addEventListener('click', () => chooseView('hero'));
  byId('top').addEventListener('click', () => chooseView('top'));
  byId('fit').addEventListener('click', () => { state.zoom = 1; sync(); });
  byId('zoom-in').addEventListener('click', () => zoom(1.15));
  byId('zoom-out').addEventListener('click', () => zoom(1 / 1.15));
  byId('focus-part').addEventListener('click', () => isolate(-1, state.part === editable ? -1 : editable));
  byId('explode').addEventListener('input', e => { state.explode = e.currentTarget.valueAsNumber / 100; sync(); });
  bodyPicker.addEventListener('change', e => select(e.currentTarget.value === '' ? -1 : Number(e.currentTarget.value)));
  bodyPicker.addEventListener('keydown', event => {
    if (event.altKey || event.ctrlKey || event.metaKey || bodyPicker.options.length <= 1) return;
    if (event.key !== 'Home' && event.key !== 'End') return;
    event.preventDefault();
    const option = bodyPicker.options[event.key === 'Home' ? 1 : bodyPicker.options.length - 1];
    select(Number(option.value));
  });
  isolateBody.addEventListener('click', () => {
    if (state.selected < 0) return;
    if (state.part === state.selected) isolate(state.previousGroup, -1);
    else isolate(-1, state.selected);
  });
  canvas.addEventListener('keydown', event => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    switch (event.key) {
      case '1': chooseView('hero'); break;
      case '2': chooseView('top'); break;
      case 'Home': state.zoom = 1; break;
      case '+': case '=': zoom(1.15); break;
      case '-': zoom(1 / 1.15); break;
      case 'e': case 'E': state.explode = state.explode > 0 ? 0 : 1; break;
      case 'Escape': isolate(-1, -1); break;
      case 'ArrowLeft': orbit(-9, 0); break;
      case 'ArrowRight': orbit(9, 0); break;
      case 'ArrowUp': orbit(0, 9); break;
      case 'ArrowDown': orbit(0, -9); break;
      default: return;
    }
    event.preventDefault();
    sync();
  });
  canvas.addEventListener('wheel', event => {
    event.preventDefault();
    const delta = event.deltaY * (event.deltaMode ? 16 : 1);
    zoom(Math.exp(-Math.max(-180, Math.min(180, delta)) * .002));
  }, {passive: false});
  const pointers = new Map();
  let tap = null;
  const position = e => [e.clientX, e.clientY];
  const spread = () => {
    const [a, b] = pointers.values();
    return Math.max(8, Math.hypot(a[0] - b[0], a[1] - b[1]));
  };
  canvas.addEventListener('pointerdown', event => {
    if (!show || event.button !== 0 || pointers.size >= 2) return;
    canvas.setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, position(event));
    tap = pointers.size === 1 ? event.pointerId : null;
    if (event.pointerType === 'mouse') canvas.focus({preventScroll: true});
  });
  canvas.addEventListener('pointermove', event => {
    const before = pointers.get(event.pointerId);
    if (!before) return;
    const distance = pointers.size === 2 ? spread() : null;
    const next = position(event);
    if (tap !== null && Math.hypot(next[0] - before[0], next[1] - before[1]) <= 5) return;
    tap = null;
    pointers.set(event.pointerId, next);
    if (distance !== null) zoom(spread() / distance);
    else orbit((next[0] - before[0]) * -.45, (next[1] - before[1]) * .45);
    sync();
  });
  canvas.addEventListener('pointerup', event => {
    const before = pointers.get(event.pointerId);
    const isTap = tap === event.pointerId && before &&
      Math.hypot(event.clientX - before[0], event.clientY - before[1]) <= 5;
    pointers.delete(event.pointerId);
    tap = null;
    if (!isTap || !show || !drawnCamera) return;
    if (pending) draw();
    const rect = canvas.getBoundingClientRect();
    const x = Math.floor((event.clientX - rect.left) * canvas.width / rect.width);
    const y = canvas.height - 1 - Math.floor((event.clientY - rect.top) * canvas.height / rect.height);
    if (x >= 0 && y >= 0 && x < canvas.width && y < canvas.height) select(show.pick(drawnCamera, state, x, y));
  });
  for (const type of ['pointercancel', 'lostpointercapture']) {
    canvas.addEventListener(type, event => {
      pointers.delete(event.pointerId);
      if (tap === event.pointerId) tap = null;
    });
  }
  sync();
})();
