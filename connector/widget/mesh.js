/* QCAM Create interactive model viewport. The mesh and both renderers stay in the page. */
function createViewport(canvas, onChange, onFrame) {
  "use strict";
  const doc = canvas.ownerDocument;
  const env = doc.defaultView;
  const ctx = canvas.getContext("2d", { alpha: true });
  if (!ctx) throw new Error("A canvas drawing context is required.");

  const pad = 0.80;
  const crease = 0.82;
  const viewDuration = 360;
  const dot = (a, b) => a[0]*b[0] + a[1]*b[1] + a[2]*b[2];
  const unit = (x, y, z) => {
    const size = Math.hypot(x, y, z);
    return size ? [x/size, y/size, z/size] : [0, 0, 0];
  };
  const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
  const radians = Math.PI / 180;
  const wrap = value => ((value + 180) % 360 + 360) % 360 - 180;
  const trim = value => Math.abs(value) < 1e-9 ? 0 : value;
  const named = ["iso", "top", "front", "right"];
  const listenerCleanups = [];
  const pointers = new Map();
  const glCanvas = doc.createElement("canvas");
  const reducedMotion = env.matchMedia?.("(prefers-reduced-motion: reduce)");
  let gpu = null;
  let cpuCanvas = null;
  let cpuCtx = null;
  let raster = null;

  let prepared = null;
  let comparison = null;
  let currentView = "iso";
  let angles = [-54, 32];
  let transition = null;
  let kind = "plate";
  let scale = 1;
  let showEdges = true;
  let raf = 0;
  let disposed = false;
  let previous = "";

  function listen(target, name, handler, options) {
    target.addEventListener(name, handler, options);
    listenerCleanups.push(() => target.removeEventListener(name, handler, options));
  }

  function measure(points) {
    if (!(points instanceof Float32Array) || !points.length || points.length % 3 || points.length / 3 > 65536) {
      throw new TypeError("Expected indexed mesh positions.");
    }
    const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
    for (let k = 0; k < points.length; ++k) {
      const axis = k % 3, p = points[k];
      if (!Number.isFinite(p)) throw new RangeError("Mesh positions must be finite.");
      lo[axis] = Math.min(lo[axis], p);
      hi[axis] = Math.max(hi[axis], p);
    }
    const center = lo.map((v, axis) => (v + hi[axis]) / 2);
    const diameter = Math.hypot(...lo.map((v, axis) => hi[axis] - v));
    if (!(diameter > 0)) throw new RangeError("Mesh has no extent.");
    return { points: new Float32Array(points), center, diameter };
  }

  function prepare(mesh) {
    if (!mesh || !(mesh.indices instanceof Uint16Array) || !mesh.indices.length || mesh.indices.length % 3) {
      throw new TypeError("Expected an indexed triangle mesh.");
    }
    const model = measure(mesh.positions);
    const { points, center, diameter } = model;
    const positions = Float32Array.from(points, (v, i) => (v - center[i % 3]) / diameter);
    const count = positions.length / 3;
    const faceIndices = new Uint16Array(mesh.indices);
    const normals = [];
    const atVertex = new Array(count);
    const edgeMap = new Map();

    function edge(a, b, normal) {
      const key = Math.min(a,b)*65536 + Math.max(a,b);
      const found = edgeMap.get(key);
      if (!found) edgeMap.set(key, {a, b, normal, joined: false, visible: false});
      else {
        found.joined = true;
        found.visible ||= dot(normal, found.normal) < crease;
      }
    }

    for (let i = 0; i < faceIndices.length; i += 3) {
      const a = faceIndices[i], b = faceIndices[i+1], c = faceIndices[i+2];
      if (a >= count || b >= count || c >= count) throw new RangeError("Mesh index is out of bounds.");
      const ax = positions[a*3], ay = positions[a*3+1], az = positions[a*3+2];
      const ux = positions[b*3]-ax, uy = positions[b*3+1]-ay, uz = positions[b*3+2]-az;
      const vx = positions[c*3]-ax, vy = positions[c*3+1]-ay, vz = positions[c*3+2]-az;
      const n = unit(uy*vz-uz*vy, uz*vx-ux*vz, ux*vy-uy*vx);
      if (!dot(n,n)) throw new RangeError("Mesh contains a degenerate triangle.");
      normals.push(n);
      for (const vertex of [a, b, c]) {
        const list = atVertex[vertex] || (atVertex[vertex] = []);
        // Repeated coplanar triangles should not overweight that normal.
        if (!list.some(other => dot(other, n) > 0.999999)) list.push(n);
      }
      edge(a,b,n);
      edge(b,c,n);
      edge(c,a,n);
    }

    const surface = new Float32Array(faceIndices.length * 6);
    for (let i = 0; i < faceIndices.length; ++i) {
      const id = faceIndices[i], face = normals[Math.floor(i / 3)];
      const sum = [0, 0, 0];
      for (const n of atVertex[id]) {
        if (dot(face,n) > crease) for (let k = 0; k < 3; ++k) sum[k] += n[k];
      }
      surface.set(positions.subarray(id*3, id*3+3), i*6);
      surface.set(unit(...sum), i*6+3);
    }
    const edges = [];
    for (const segment of edgeMap.values()) {
      if (segment.visible || !segment.joined) edges.push(segment.a, segment.b);
    }
    const edgeIndices = Uint16Array.from(edges);
    const lines = new Float32Array(edgeIndices.length * 3);
    for (let i = 0; i < edgeIndices.length; ++i) {
      const id = edgeIndices[i];
      lines.set(positions.subarray(id*3, id*3+3), i*3);
    }
    return { ...model, positions, indices: faceIndices, surface, lines, edgeIndices };
  }

  function makeGPU() {
    const gl = glCanvas.getContext("webgl", { alpha: true, antialias: true, depth: true });
    if (!gl) return null;

    const objects = [];
    function dispose() {
      for (const [remove, item] of objects) gl[remove](item);
      objects.length = 0;
      if (!gl.isContextLost()) gl.getExtension("WEBGL_lose_context")?.loseContext();
    }
    function allocate(create, remove, ...args) {
      const item = gl[create](...args);
      if (!item) throw new Error("WebGL allocation failed.");
      objects.push([remove, item]);
      return item;
    }
    function program(vertex, fragment) {
      const p = allocate("createProgram", "deleteProgram");
      const shaders = [];
      for (const [type, text] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
        const shader = gl.createShader(type);
        if (!shader) throw new Error("WebGL shader allocation failed.");
        shaders.push(shader);
        gl.shaderSource(shader, text);
        gl.compileShader(shader);
        if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
          shaders.forEach(handle => gl.deleteShader(handle));
          throw new Error("WebGL shader compilation failed.");
        }
        gl.attachShader(p, shader);
      }
      gl.bindAttribLocation(p, 0, "point");
      gl.bindAttribLocation(p, 1, "normal");
      gl.linkProgram(p);
      for (const shader of shaders) {
        gl.detachShader(p, shader);
        gl.deleteShader(shader);
      }
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error("WebGL link failed.");
      return {
        p,
        rotation: gl.getUniformLocation(p, "rotation"),
        size: gl.getUniformLocation(p, "size"),
        offset: gl.getUniformLocation(p, "offset"),
      };
    }

    const projection = `
      attribute vec3 point;
      uniform mat3 rotation;
      uniform vec2 size;
      uniform vec2 offset;
      vec4 projectPoint() {
        vec3 p = rotation * point;
        return vec4(p.xy * size + offset, -p.z, 1.);
      }`;
    const material = `
      precision mediump float;
      varying vec3 vNormal;
      void main() {
        vec3 n = normalize(vNormal);
        vec3 key = normalize(vec3(-.36, .72, .59));
        vec3 fill = normalize(vec3(.77, -.20, .61));
        vec3 halfKey = normalize(key + vec3(0., 0., 1.));
        float rim = 1. - max(0., n.z);
        float v = .325 + .35*max(0., dot(n,key)) + .145*max(0.,dot(n,fill))
          + .055*max(0., n.y) + .105*pow(max(0.,dot(n,halfKey)),18.) + .035*rim*rim;
        gl_FragColor = vec4(vec3(v*.92+.018, v*.965+.036, v*1.018+.060), 1.);
      }`;

    try {
      const body = program(projection + `
        attribute vec3 normal;
        varying vec3 vNormal;
        void main() { vNormal = rotation * normal; gl_Position = projectPoint(); }
      `, material);
      const ink = program(projection + `void main() { gl_Position = projectPoint(); }`,
        `precision mediump float; void main() { gl_FragColor = vec4(.115,.181,.282,.76); }`);
      const triangles = allocate("createBuffer", "deleteBuffer");
      const lineBuffer = allocate("createBuffer", "deleteBuffer");
      let bodyCount = 0, edgeCount = 0;

      function upload(model) {
        gl.bindBuffer(gl.ARRAY_BUFFER, triangles);
        gl.bufferData(gl.ARRAY_BUFFER, model.surface, gl.STATIC_DRAW);
        gl.bindBuffer(gl.ARRAY_BUFFER, lineBuffer);
        gl.bufferData(gl.ARRAY_BUFFER, model.lines, gl.STATIC_DRAW);
        if (gl.getError() !== gl.NO_ERROR) throw new Error("WebGL mesh upload failed.");
        bodyCount = model.surface.length / 6;
        edgeCount = model.lines.length / 3;
      }

      function draw(basis, frame, width, height) {
        if (glCanvas.width !== width) glCanvas.width = width;
        if (glCanvas.height !== height) glCanvas.height = height;
        const matrix = [0, 1, 2].flatMap(i => basis.map(v => v[i]));
        const x = 2 * frame.pixels / width, y = 2 * frame.pixels / height;
        function use(shader, buffer, stride) {
          gl.useProgram(shader.p);
          gl.uniformMatrix3fv(shader.rotation, false, matrix);
          gl.uniform2f(shader.size, x, y);
          gl.uniform2f(shader.offset, -frame.cx*x, -frame.cy*y);
          gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
          gl.enableVertexAttribArray(0);
          gl.vertexAttribPointer(0, 3, gl.FLOAT, false, stride, 0);
        }

        gl.viewport(0, 0, width, height);
        gl.clearColor(0, 0, 0, 0);
        gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
        gl.enable(gl.DEPTH_TEST);
        gl.enable(gl.CULL_FACE);
        gl.depthFunc(gl.LEQUAL);
        use(body, triangles, 24);
        gl.enableVertexAttribArray(1);
        gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 24, 12);
        if (showEdges) {
          gl.enable(gl.POLYGON_OFFSET_FILL);
          gl.polygonOffset(1, 1);
        }
        gl.drawArrays(gl.TRIANGLES, 0, bodyCount);
        gl.disable(gl.POLYGON_OFFSET_FILL);
        gl.disableVertexAttribArray(1);
        if (showEdges && edgeCount) {
          use(ink, lineBuffer, 12);
          gl.enable(gl.BLEND);
          gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
          gl.drawArrays(gl.LINES, 0, edgeCount);
          gl.disable(gl.BLEND);
        }
        if (gl.isContextLost()) throw new Error("WebGL context unavailable.");
        ctx.drawImage(glCanvas, 0, 0);
      }
      return { upload, draw, dispose };
    } catch (_) {
      dispose();
      return null;
    }
  }

  const keyLight = unit(-.36, .72, .59);
  const fillLight = unit(.77, -.20, .61);
  const halfLight = unit(keyLight[0], keyLight[1], keyLight[2] + 1);
  const inkColor = [29, 46, 72];
  const side = (ax, ay, bx, by, x, y) => (bx-ax)*(y-ay) - (by-ay)*(x-ax);

  function software(basis, frame, width, height) {
    if (!cpuCanvas) {
      cpuCanvas = doc.createElement("canvas");
      cpuCtx = cpuCanvas.getContext("2d", { alpha: true });
    }
    if (!raster || raster.width !== width || raster.height !== height) {
      cpuCanvas.width = width;
      cpuCanvas.height = height;
      raster = {
        width, height, image: cpuCtx.createImageData(width, height),
        depth: new Float32Array(width * height),
      };
    }

    const { positions, indices, surface, edgeIndices } = prepared;
    const { image, depth } = raster, color = image.data;
    color.fill(0);
    depth.fill(-Infinity);
    const screen = new Float64Array(positions.length);
    const [right, up, eye] = basis;
    for (let i = 0; i < positions.length; i += 3) {
      const x = positions[i], y = positions[i+1], z = positions[i+2];
      screen[i] = width/2 + (right[0]*x + right[1]*y + right[2]*z - frame.cx)*frame.pixels;
      screen[i+1] = height/2 - (up[0]*x + up[1]*y + up[2]*z - frame.cy)*frame.pixels;
      screen[i+2] = eye[0]*x + eye[1]*y + eye[2]*z;
    }

    function shade(corner) {
      const i = corner*6+3;
      const nx = surface[i], ny = surface[i+1], nz = surface[i+2];
      const n = [right[0]*nx + right[1]*ny + right[2]*nz,
        up[0]*nx + up[1]*ny + up[2]*nz, eye[0]*nx + eye[1]*ny + eye[2]*nz];
      const rim = 1 - Math.max(0,n[2]);
      return .325 + .35*Math.max(0,dot(n,keyLight)) + .145*Math.max(0,dot(n,fillLight))
        + .055*Math.max(0,n[1]) + .105*Math.pow(Math.max(0,dot(n,halfLight)),18) + .035*rim*rim;
    }
    for (let i = 0; i < indices.length; i += 3) {
      const a = indices[i]*3, b = indices[i+1]*3, c = indices[i+2]*3;
      const ax=screen[a], ay=screen[a+1], bx=screen[b], by=screen[b+1], cx=screen[c], cy=screen[c+1];
      const area = side(bx,by,ax,ay,cx,cy);
      if (area <= 1e-9) continue;
      const left = Math.max(0,Math.ceil(Math.min(ax,bx,cx)-.5));
      const rightEdge = Math.min(width-1,Math.floor(Math.max(ax,bx,cx)-.5));
      const top = Math.max(0,Math.ceil(Math.min(ay,by,cy)-.5));
      const bottom = Math.min(height-1,Math.floor(Math.max(ay,by,cy)-.5));
      if (rightEdge < left || bottom < top) continue;

      const az=screen[a+2], bz=screen[b+2], cz=screen[c+2];
      const du=(by-cy)/area, dv=(cy-ay)/area, zu=az-cz, zv=bz-cz;
      const base=shade(i+2), vu=shade(i)-base, vv=shade(i+1)-base;
      for (let y = top; y <= bottom; ++y) {
        let u=side(cx,cy,bx,by,left+.5,y+.5)/area;
        let v=side(ax,ay,cx,cy,left+.5,y+.5)/area;
        let pixel=y*width+left;
        for (let x = left; x <= rightEdge; ++x, ++pixel, u-=du, v-=dv) {
          if (u < -1e-6 || v < -1e-6 || u+v > 1+1e-6) continue;
          const z=cz+u*zu+v*zv;
          if (z < depth[pixel]) continue;
          depth[pixel]=z;
          const t=base+u*vu+v*vv, offset=pixel*4;
          color[offset]=(t*.92+.018)*255;
          color[offset+1]=(t*.965+.036)*255;
          color[offset+2]=(t*1.018+.060)*255;
          color[offset+3]=255;
        }
      }
    }

    if (showEdges) {
      for (let i = 0; i < edgeIndices.length; i += 2) {
        const a=edgeIndices[i]*3, b=edgeIndices[i+1]*3;
        const ax=screen[a], ay=screen[a+1], az=screen[a+2];
        const dx=screen[b]-ax, dy=screen[b+1]-ay, dz=screen[b+2]-az;
        const steps=Math.ceil(Math.max(Math.abs(dx),Math.abs(dy)));
        if (!steps) continue;
        let last=-1;
        for (let k = 0; k <= steps; ++k) {
          const t=k/steps, x=Math.floor(ax+dx*t), y=Math.floor(ay+dy*t);
          if (x<0 || x>=width || y<0 || y>=height) continue;
          const pixel=y*width+x;
          if (pixel===last || az+dz*t+Math.abs(dz)/(steps*2)+1e-4 < depth[pixel]) continue;
          last=pixel;
          const j=pixel*4;
          if (color[j+3]<255) {
            color[j]=inkColor[0]; color[j+1]=inkColor[1]; color[j+2]=inkColor[2]; color[j+3]=185;
          } else {
            for (let component=0; component<3; ++component) {
              color[j+component]=color[j+component]*.30+inkColor[component]*.70;
            }
          }
        }
      }
    }

    cpuCtx.putImageData(image, 0, 0);
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(cpuCanvas, 0, 0, canvas.width, canvas.height);
  }

  function preset(name) {
    const lookup = {
      iso: kind === "angle" ? [126, 32] : [-54, 32],
      top: [-90, 90],
      front: [-90, 0],
      right: [0, 0],
    };
    return lookup[name];
  }

  function basisFor([azimuth, elevation]) {
    const a=azimuth*radians, e=elevation*radians;
    const ca=trim(Math.cos(a)), sa=trim(Math.sin(a)), ce=trim(Math.cos(e)), se=trim(Math.sin(e));
    return [[-sa,ca,0],[-se*ca,-se*sa,ce],[ca*ce,sa*ce,se]];
  }

  function extents(points, basis) {
    let lx=Infinity, ly=Infinity, hx=-Infinity, hy=-Infinity;
    const [right, up] = basis;
    for (let i = 0; i < points.length; i += 3) {
      const x=points[i], y=points[i+1], z=points[i+2];
      const u=right[0]*x+right[1]*y+right[2]*z;
      const v=up[0]*x+up[1]*y+up[2]*z;
      lx=Math.min(lx,u); hx=Math.max(hx,u);
      ly=Math.min(ly,v); hy=Math.max(hy,v);
    }
    return { x: (lx+hx)/2, y: (ly+hy)/2, width: hx-lx, height: hy-ly };
  }

  function framing(basis, width, height) {
    const { points, center, diameter } = prepared;
    const own = extents(points, basis);
    const peer = comparison ? extents(comparison, basis) : own;
    // Compare real millimetres before mapping into each model's normalized render space.
    // Center each part independently and keep only the supplied Original/Revised pair.
    const mmPerPixel = Math.max(Math.max(own.width, peer.width)/width, Math.max(own.height, peer.height)/height);
    return {
      cx: (own.x-dot(center,basis[0]))/diameter,
      cy: (own.y-dot(center,basis[1]))/diameter,
      pixels: pad*scale*diameter/mmPerPixel,
      width: own.width,
      height: own.height,
    };
  }

  function advance(time) {
    if (!transition) return;
    transition.start ??= time;
    const progress = clamp((time-transition.start)/viewDuration,0,1);
    if (progress === 1) {
      angles = transition.to;
      transition = null;
      return;
    }
    const eased = progress*progress*(3-2*progress);
    const [a,e] = transition.from;
    angles = [wrap(a+transition.turn*eased), e+(transition.to[1]-e)*eased];
  }

  function interrupt() {
    if (!transition) return;
    transition = null;
    currentView = "free";
    schedule();
  }

  function finish() {
    if (!transition) return;
    angles = transition.to;
    transition = null;
    schedule();
  }

  function schedule() {
    if (!disposed && !raf) raf = env.requestAnimationFrame(paint);
  }

  function announce(basis) {
    const state = {
      view: currentView, zoom: scale, edges: showEdges,
      engine: gpu ? "webgl" : "canvas",
      axes: [0,1,2].map(i => [trim(basis[0][i]), trim(-basis[1][i])]),
    };
    const serialized = JSON.stringify(state);
    if (serialized === previous) return;
    previous = serialized;
    if (typeof onChange === "function") onChange(state);
  }

  function paint(time) {
    raf = 0;
    if (disposed) return;
    advance(time);
    const basis = basisFor(angles);
    const w = canvas.clientWidth, h = canvas.clientHeight;
    let renderFrame, renderWidth, renderHeight;
    if (w && h) {
      const ratio = Math.min(2, env.devicePixelRatio || 1, Math.sqrt(1800000/(w*h)));
      const width = Math.max(1, Math.round(w*ratio));
      const height = Math.max(1, Math.round(h*ratio));
      if (canvas.width !== width) canvas.width = width;
      if (canvas.height !== height) canvas.height = height;
      ctx.clearRect(0,0,width,height);
      if (prepared) {
        if (gpu) {
          try {
            renderWidth = width;
            renderHeight = height;
            renderFrame = framing(basis,width,height);
            gpu.draw(basis, renderFrame, width, height);
          } catch (_) {
            gpu.dispose();
            gpu = null;
          }
        }
        if (!gpu) {
          // Avoid a second resampling step on small Retina previews. It can
          // shift otherwise identical comparison edges by a screen pixel.
          const cpuRatio=Math.min(ratio, Math.sqrt(650000/(w*h)));
          const cpuWidth=Math.max(1, Math.round(w*cpuRatio));
          const cpuHeight=Math.max(1, Math.round(h*cpuRatio));
          renderWidth = cpuWidth;
          renderHeight = cpuHeight;
          renderFrame = framing(basis,cpuWidth,cpuHeight);
          software(basis, renderFrame, cpuWidth, cpuHeight);
        }
      }
    }
    announce(basis);
    if (renderFrame && onFrame) {
      const {center,diameter} = prepared;
      const rx = w/renderWidth, ry = h/renderHeight;
      const pixelX = renderFrame.pixels*rx, pixelY = renderFrame.pixels*ry;
      const midX = renderFrame.cx+dot(center,basis[0])/diameter;
      const midY = renderFrame.cy+dot(center,basis[1])/diameter;
      const halfX = renderFrame.width/diameter*pixelX/2;
      const halfY = renderFrame.height/diameter*pixelY/2;
      onFrame({
        view:currentView, steady:!transition, width:w, height:h,
        bounds:[w/2-halfX,h/2-halfY,w/2+halfX,h/2+halfY],
        project:point=>[
          w/2+(dot(point,basis[0])/diameter-midX)*pixelX,
          h/2-(dot(point,basis[1])/diameter-midY)*pixelY,
        ],
      });
    }
    if (transition) schedule();
  }

  function setMesh(mesh, newKind, keepView = false, counterpartMesh = null) {
    if (disposed) return;
    if (!["plate","flange","angle"].includes(newKind)) throw new RangeError("Unknown part family.");
    const next = prepare(mesh);
    const other = counterpartMesh && counterpartMesh !== mesh ? measure(counterpartMesh.positions).points : null;
    interrupt();
    prepared = next;
    comparison = other;
    kind = newKind;
    if (!keepView) {
      currentView = "iso";
      angles = preset(currentView);
      scale = 1;
    }
    if (gpu) {
      try {
        gpu.upload(next);
      } catch (_) {
        gpu.dispose();
        gpu = null;
      }
    }
    schedule();
  }

  function view(name) {
    if (disposed || !named.includes(name)) return;
    const target = preset(name);
    currentView = name;
    const turn = wrap(target[0]-angles[0]);
    if (!prepared || reducedMotion?.matches || (!turn && angles[1] === target[1])) {
      transition = null;
      angles = target;
    } else {
      transition = {from: angles, to: target, turn, start: null};
    }
    schedule();
  }

  function fit() {
    if (disposed) return;
    finish();
    scale = 1;
    schedule();
  }

  function zoom(factor) {
    if (disposed || !Number.isFinite(factor) || factor <= 0) return;
    scale = clamp(scale*factor,.25,8);
    schedule();
  }

  function rotate(dx,dy) {
    interrupt();
    const a=wrap(angles[0]+dx), e=clamp(angles[1]+dy,-90,90);
    if (Math.abs(wrap(a-angles[0]))<1e-6 && Math.abs(e-angles[1])<1e-6) return;
    angles = [a,e];
    currentView = "free";
    schedule();
  }

  function toggleEdges() {
    if (disposed) return;
    showEdges = !showEdges;
    schedule();
  }

  function pointerDistance() {
    const [a,b] = pointers.values();
    return Math.max(1, Math.hypot(a[0]-b[0],a[1]-b[1]));
  }

  const touchAction = canvas.style.touchAction;
  const tabindex = canvas.getAttribute("tabindex");
  canvas.style.touchAction = "none";
  if (tabindex === null) canvas.tabIndex = 0;
  const observer = typeof env.ResizeObserver === "function" ? new env.ResizeObserver(schedule) : null;
  if (observer) observer.observe(canvas);
  listen(env, "resize", schedule);
  if (reducedMotion) listen(reducedMotion,"change",event=>{ if (event.matches) finish(); });
  listen(canvas, "pointerdown", event => {
    if ((event.pointerType !== "touch" && event.button !== 0) || pointers.size >= 2) return;
    interrupt();
    pointers.set(event.pointerId,[event.clientX,event.clientY]);
    try { canvas.setPointerCapture(event.pointerId); } catch (_) {}
    if (event.pointerType !== "touch") canvas.focus({ preventScroll: true });
  });
  listen(canvas, "pointermove", event => {
    const prior = pointers.get(event.pointerId);
    if (!prior) return;
    const before = pointers.size===2 ? pointerDistance() : 0;
    pointers.set(event.pointerId,[event.clientX,event.clientY]);
    if (before) zoom(pointerDistance()/before);
    else rotate((prior[0]-event.clientX)*.36, (event.clientY-prior[1])*.36);
  });
  for (const name of ["pointerup","pointercancel","lostpointercapture"]) {
    listen(canvas,name,event=>pointers.delete(event.pointerId));
  }
  listen(canvas,"wheel",event=>{
    if (event.metaKey) return;
    event.preventDefault();
    const unit = event.deltaMode===1 ? 16 : event.deltaMode===2 ? canvas.clientHeight : 1;
    zoom(Math.exp(clamp(-event.deltaY*unit*.0027,-.33,.33)));
  },{passive:false});
  listen(canvas,"keydown",event=>{
    if (event.altKey || event.metaKey || event.ctrlKey) return;
    const key=event.key, step=event.shiftKey?15:5;
    if (key==="Home") fit();
    else if (["1","2","3","4"].includes(key)) view(named[Number(key)-1]);
    else if (key==="ArrowLeft") rotate(step,0);
    else if (key==="ArrowRight") rotate(-step,0);
    else if (key==="ArrowUp") rotate(0,step);
    else if (key==="ArrowDown") rotate(0,-step);
    else if (key==="=" || key==="+") zoom(1.15);
    else if (key==="-" || key==="−") zoom(1/1.15);
    else if (key.toLowerCase()==="e") toggleEdges();
    else return;
    event.preventDefault();
  });
  listen(glCanvas,"webglcontextlost",()=>{
    gpu = null;
    schedule();
  });

  try {
    gpu = makeGPU();
  } catch (_) {}
  schedule();

  function dispose() {
    if (disposed) return;
    disposed = true;
    if (raf) env.cancelAnimationFrame(raf);
    if (observer) observer.disconnect();
    listenerCleanups.forEach(cleanup => cleanup());
    for (const id of pointers.keys()) {
      if (canvas.hasPointerCapture(id)) canvas.releasePointerCapture(id);
    }
    pointers.clear();
    if (gpu) gpu.dispose();
    glCanvas.width = glCanvas.height = 1;
    if (cpuCanvas) cpuCanvas.width = cpuCanvas.height = 1;
    gpu = cpuCanvas = cpuCtx = raster = prepared = comparison = transition = null;
    ctx.clearRect(0,0,canvas.width,canvas.height);
    canvas.style.touchAction = touchAction;
    if (tabindex === null) canvas.removeAttribute("tabindex");
  }

  return { setMesh, view, fit, zoom, toggleEdges, dispose };
}
