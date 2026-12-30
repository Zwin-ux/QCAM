'use strict';
// All geometry is embedded. The viewer performs no filesystem reads or network requests.
(function () {
  const $ = selector => document.querySelector(selector);
  const stage = $('canvas');
  const guide = $('#help');
  const axis = $('#axis');
  const fallback = () => {
    stage.hidden = true;
    axis.setAttribute('hidden','');
    $('#frame img').hidden = false;
    $('nav').hidden = true;
    guide.textContent = 'Static preview · Open in a WebGL browser to orbit.';
    $('#readout').textContent = '';
  };
  try {
    const gl = stage.getContext('webgl', {alpha:true, antialias:true, depth:true});
    if (!gl) return fallback();
    stage.addEventListener('webglcontextlost', fallback);
    const model = __DATA__;
    const {box} = model;
    const raw = atob($('#stl').href.split(',')[1]);
    const mesh = new DataView(Uint8Array.from(raw, c=>c.charCodeAt(0)).buffer);
    const dot = (a,b) => a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
    const normalize = v => {
      const n = Math.hypot(...v);
      return v.map(x=>x/n);
    };
    const vertices = [], facets = [], segment = [], coords = new Map(), seam = new Map();
    const middle = [0,1,2].map(i=>(box[i]+box[i+3])/2);
    const diameter = Math.hypot(...middle.map((x,i)=>box[i+3]-box[i]));
    function vertex(p,n) {
      const key = p.join(',');
      if (!coords.has(key)) {
        coords.set(key,vertices.length);
        vertices.push({point:p.map((x,i)=>(x-middle[i])/diameter), norms:new Map()});
      }
      const id = coords.get(key);
      vertices[id].norms.set(n.join(','),n);
      return id;
    }
    for (let i=84; i<mesh.byteLength; i+=50) {
      const xyz = j => [0,4,8].map(offset=>mesh.getFloat32(i+j+offset,true));
      const n = xyz(0), ids = [12,24,36].map(j=>vertex(xyz(j),n));
      facets.push([ids,n]);
      ids.forEach((a,k)=>{
        const b = ids[(k+1)%3], key = Math.min(a,b)+','+Math.max(a,b);
        const other = seam.get(key);
        if (other && dot(other,n)<.82) segment.push(...vertices[a].point,...vertices[b].point);
        else seam.set(key,n);
      });
    }
    const surface = [];
    for (const [ids,n] of facets) {
      for (const id of ids) {
        const entry = vertices[id], sum = [0,0,0];
        for (const u of entry.norms.values()) {
          if (dot(n,u)>.82) for (let i=0;i<3;++i) sum[i]+=u[i];
        }
        surface.push(...entry.point,...normalize(sum));
      }
    }
    function program(v,f) {
      const prog = gl.createProgram();
      for (const [kind,source] of [[gl.VERTEX_SHADER,v],[gl.FRAGMENT_SHADER,f]]) {
        const shader = gl.createShader(kind);
        gl.shaderSource(shader,source);
        gl.compileShader(shader);
        if (!gl.getShaderParameter(shader,gl.COMPILE_STATUS)) throw new Error('Shader unavailable');
        gl.attachShader(prog,shader);
      }
      gl.bindAttribLocation(prog,0,'p');
      gl.bindAttribLocation(prog,1,'n');
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog,gl.LINK_STATUS)) throw new Error('Shader unavailable');
      return prog;
    }
    const vs = 'attribute vec3 p; uniform mat3 r; uniform vec2 scale; uniform vec2 offset; '+
      'vec4 project(){vec3 v=r*p;return vec4(v.xy*scale+offset,-v.z*.48,1.);}';
    const solid = program(vs+' attribute vec3 n; varying vec3 N; varying float H;'+
      'void main(){N=r*n; H=p.z; gl_Position=project();}',
      'precision mediump float; varying vec3 N; varying float H;'+
      'void main(){vec3 n=normalize(N);vec3 key=normalize(vec3(-.6,.95,.64));'+
      'float spec=pow(max(0.,dot(n,normalize(key+vec3(0.,0.,1.)))),18.);'+
      'float v=.43+.26*dot(n,key)+.11*n.z+.08*H+.10*spec;'+
      'v+=.10*max(0.,dot(n,normalize(vec3(.95,.75,.5))));'+
      'vec3 c=vec3(v*.92,v*.98+.035,v*1.03+.086);gl_FragColor=vec4(c,1.);}');
    const ink = program(vs+'void main(){gl_Position=project();}',
      'precision mediump float;void main(){gl_FragColor=vec4(.14,.22,.34,1.);}');
    function upload(data) {
      const buffer=gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
      gl.bufferData(gl.ARRAY_BUFFER,new Float32Array(data),gl.STATIC_DRAW);
      return buffer;
    }
    const body = upload(surface), lines = upload(segment);
    gl.enable(gl.DEPTH_TEST);
    gl.depthFunc(gl.LEQUAL);
    gl.enableVertexAttribArray(0);
    stage.hidden = false;
    axis.removeAttribute('hidden');
    $('#frame img').hidden = true;
    guide.textContent = 'Drag or use arrows to orbit · + / − zoom · 1–4 views · Home fits';
    const presets = [[model.kind==='angle'?126:-54,32],[-90,90],[-90,0],[0,0]];
    const buttons = Array.from(document.querySelectorAll('[data-view]'));
    let [az,el] = presets[0], zoom = 1, outline = true;
    let basis = null, fit = null, ratio = 1, queued = false;
    const radians = d=>d*Math.PI/180;
    const wrap = d=>((d+180)%360+360)%360-180;
    const setCamera = () => {
      const a = radians(az), e = radians(el);
      const ca=Math.cos(a),sa=Math.sin(a),ce=Math.cos(e),se=Math.sin(e);
      basis = [[-sa,ca,0],[-se*ca,-se*sa,ce],[ca*ce,sa*ce,se]];
      buttons.forEach((b,i)=>{
        const [x,y] = presets[i];
        b.setAttribute('aria-pressed',String(Math.abs(wrap(az-x))<.001 && Math.abs(el-y)<.001));
      });
    };
    function rotate(dx,dy) {
      az = wrap(az+dx);
      el = Math.max(-90,Math.min(90,el+dy));
      setCamera();
      measure();
      request();
    }
    function measure() {
      const lo = [Infinity,Infinity], hi = [-Infinity,-Infinity];
      for (const v of vertices) for (let j=0;j<2;j++) {
        const u = dot(v.point,basis[j]);
        lo[j]=Math.min(lo[j],u);
        hi[j]=Math.max(hi[j],u);
      }
      fit = {half: Math.max((hi[0]-lo[0])/ratio,hi[1]-lo[1])/.8/2,
        middle:[(lo[0]+hi[0])/2,(lo[1]+hi[1])/2]};
    }
    function reset(preset) {
      if (preset !== undefined) [az,el] = presets[preset];
      setCamera();
      zoom=1;
      measure();
      request();
    }
    function change(factor) {
      zoom = Math.min(8,Math.max(.25,zoom*factor));
      request();
    }
    function edges() {
      outline = !outline;
      $('#edges').setAttribute('aria-pressed',String(outline));
      request();
    }
    function request() {
      if (queued) return;
      queued = true;
      requestAnimationFrame(draw);
    }
    function draw() {
      queued = false;
      const dpr=Math.min(2,window.devicePixelRatio||1);
      const w=Math.max(1,Math.round(stage.clientWidth*dpr));
      const h=Math.max(1,Math.round(stage.clientHeight*dpr));
      if (stage.width!==w || stage.height!==h || ratio!==w/h) {
        stage.width = w;
        stage.height = h;
        ratio = w/h;
        measure();
      }
      const s=zoom/fit.half;
      const matrix = [0,1,2].flatMap(i=>basis.map(v=>v[i]));
      function use(prog,buffer,stride) {
        gl.useProgram(prog);
        gl.uniformMatrix3fv(gl.getUniformLocation(prog,'r'),false,matrix);
        gl.uniform2f(gl.getUniformLocation(prog,'scale'),s/ratio,s);
        gl.uniform2f(gl.getUniformLocation(prog,'offset'),-fit.middle[0]*s/ratio,-fit.middle[1]*s);
        gl.bindBuffer(gl.ARRAY_BUFFER,buffer);
        gl.vertexAttribPointer(0,3,gl.FLOAT,false,stride,0);
      }
      gl.viewport(0,0,w,h);
      gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);
      use(solid,body,24);
      gl.enableVertexAttribArray(1);
      gl.vertexAttribPointer(1,3,gl.FLOAT,false,24,12);
      gl.enable(gl.POLYGON_OFFSET_FILL);
      gl.polygonOffset(1,1);
      gl.drawArrays(gl.TRIANGLES,0,surface.length/6);
      gl.disable(gl.POLYGON_OFFSET_FILL);
      gl.disableVertexAttribArray(1);
      if (outline) {
        use(ink,lines,12);
        gl.drawArrays(gl.LINES,0,segment.length/3);
      }
      $('#readout').textContent = Math.round(zoom*100)+'%';
      const svg = (tag,attrs) => {
        const elem=document.createElementNS('http://www.w3.org/2000/svg',tag);
        for (const key in attrs) elem.setAttribute(key,attrs[key]);
        axis.append(elem);
        return elem;
      };
      axis.replaceChildren();
      ['X','Y','Z'].forEach((name,i)=>{
        const x=basis[0][i],y=-basis[1][i],color=['#aa3e4c','#16704d','#164cd5'][i];
        if (Math.hypot(x,y)<.22) return;
        svg('line',{x1:0,y1:0,x2:x*26,y2:y*26,stroke:color,'stroke-width':2});
        svg('text',{x:x*36,y:y*36+4,fill:color,'text-anchor':'middle'}).textContent=name;
      });
      svg('circle',{cx:0,cy:0,r:3,fill:'#18283f'});
      stage.dataset.rendered = 'true';
    }
    buttons.forEach((b,i)=>b.addEventListener('click',()=>reset(i)));
    $('#fit').addEventListener('click',()=>reset());
    $('#edges').addEventListener('click',edges);
    stage.addEventListener('keydown',event=>{
      if (event.altKey||event.metaKey||event.ctrlKey) return;
      const k = event.key, step=event.shiftKey?15:5;
      if (k==='Home') reset();
      else if (['1','2','3','4'].includes(k)) reset(Number(k)-1);
      else if (k==='ArrowLeft') rotate(step,0);
      else if (k==='ArrowRight') rotate(-step,0);
      else if (k==='ArrowUp') rotate(0,step);
      else if (k==='ArrowDown') rotate(0,-step);
      else if (k==='='||k==='+') change(1.15);
      else if (k==='-') change(1/1.15);
      else if (k.toLowerCase()==='e') edges();
      else return;
      event.preventDefault();
    });
    stage.addEventListener('wheel',event=>{
      if (event.ctrlKey||event.metaKey) return;
      event.preventDefault();
      change(Math.exp(Math.min(.3,Math.max(-.3,-event.deltaY*.003))));
    },{passive:false});
    const points = new Map(), distance = () => {
      const [a,b]=points.values();
      return Math.max(1,Math.hypot(a[0]-b[0],a[1]-b[1]));
    };
    stage.addEventListener('pointerdown',event=>{
      if (event.button!==0) return;
      points.set(event.pointerId,[event.clientX,event.clientY]);
      stage.setPointerCapture(event.pointerId);
      stage.focus({preventScroll:true});
    });
    stage.addEventListener('pointermove',event=>{
      if (!points.has(event.pointerId)) return;
      const prev = points.get(event.pointerId);
      const d = points.size===2?distance():0;
      points.set(event.pointerId,[event.clientX,event.clientY]);
      if (d) change(distance()/d);
      else if (points.size===1) rotate((prev[0]-event.clientX)*.4,(event.clientY-prev[1])*.4);
    });
    for (const event of ['pointerup','pointercancel','lostpointercapture'])
      stage.addEventListener(event,e=>points.delete(e.pointerId));
    stage.addEventListener('dblclick',()=>reset(0));
    new ResizeObserver(request).observe(stage);
    reset(0);
  } catch (_) {
    fallback();
  }
}());
