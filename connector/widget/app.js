const byId = id => document.getElementById(id);
const card = byId("card"), canvas = byId("model"), root = document.documentElement;
const parameter = byId("parameter"), amount = byId("amount"), apply = byId("apply");
const picker = byId("files");
const pending = new Map();
let serial = 0, ready = false, closed = false, host = {}, ctx = {}, reading = 0, cancelled = false;
let initial = null, latest = null, shown = null, camera = null, editing = false, lastHeight = 0;
const labels = {
  slot_length:"Slot length",slot_width:"Slot width",length:"Length",width:"Width",
  height:"Height",thickness:"Thickness",corner_radius:"Corner radius",diameter:"Diameter",
  bore_diameter:"Bore diameter",bolt_circle:"Bolt circle",bolt_count:"Bolt count",
  hole_diameter:"Hole diameter",inset_x:"Hole inset X",inset_y:"Hole inset Y"
};
const fixed = new Intl.NumberFormat("en-US",{maximumFractionDigits:3});
const clean = n => String(+n.toFixed(9));
const ruler = createRuler(byId("dimension-guide"),byId("ruler-note"),byId("ruler"),view=>camera.view(view),clean);
const unitTitle = p => p.kind === "plate" ? (p.slot_length ? "Slotted plate":"Plate") :
  (p.kind === "angle" ? "L-bracket" : p.bolt_count ? "Flange" : p.bore_diameter ? "Spacer ring" : "Disk");
const colors = matchMedia("(prefers-color-scheme: dark)");
const send = obj => {
  if (!closed && parent !== window) parent.postMessage({jsonrpc:"2.0", ...obj}, "*");
};
function rpc(method, params, timeout = 18000) {
  if (closed || parent === window) return Promise.reject(new Error("No host"));
  const id = ++serial;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(()=>{pending.delete(id);reject(new Error("No response"));}, timeout);
    pending.set(id, {resolve, reject, timer});
    send({id, method, params});
  });
}
function measure() {
  if (!ready || closed || root.dataset.mode === "fullscreen") return;
  const height = Math.ceil(card.getBoundingClientRect().height);
  if (height && height !== lastHeight) {
    lastHeight = height;
    send({method:"ui/notifications/size-changed",params:{height}});
  }
}
function context(values={}) {
  ctx = {...ctx, ...values};
  root.dataset.theme = ctx.theme || (colors.matches ? "dark" : "light");
  root.dataset.mode = ctx.displayMode === "fullscreen" ? "fullscreen" : "inline";
  const expand = byId("expand"), full = root.dataset.mode === "fullscreen";
  expand.hidden = !full && !(ctx.availableDisplayModes||[]).includes("fullscreen");
  expand.title = full ? "Exit full screen" : "Full screen";
  expand.setAttribute("aria-label", expand.title);
  if (!full) requestAnimationFrame(measure);
}
colors.addEventListener?.("change",()=>context());
const sizeObserver = new ResizeObserver(measure);
sizeObserver.observe(card);
context();

function inform(text="", error=false, updatedField="") {
  const item = byId(initial ? "message":"notice");
  if(shown) {
    const key=parameter.value, current=shown.spec[key];
    const draft=draftMessage(key,current,value());
    if(latest || draft || text || updatedField) {
      const title=latest ? (shown===initial ? "Original model" : "Revised model") : "Current model";
      const reading=labels[key]+(key===updatedField ? " updated to " : " ")+fieldAmount(key,current);
      text=title+" · "+reading+"."+(draft?" "+draft:"")+(text?" "+text:"");
    }
  }
  if(item.textContent!==text) item.textContent = text;
  item.dataset.error = String(error);
  item.hidden = !text;
  if (!initial && error) {
    byId("loading").querySelector(".spinner").hidden = true;
    card.setAttribute("aria-busy","false");
  }
}
function stop() {
  closed = true;
  ++reading;
  sizeObserver.disconnect();
  camera?.dispose();
  for (const task of pending.values()) {clearTimeout(task.timer);task.reject(new Error("Closed"));}
  pending.clear();
}

// The host sends the five files in the same fixed order as the engine's bundle.
// Read the checked STL and its small JSON records from that exact archive.
function check(value) { if (!value) throw new Error("Invalid model"); }
async function verify(data, expected) {
  check(/^[a-f0-9]{64}$/.test(expected));
  if (!globalThis.crypto?.subtle) return;
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
  check([...digest].map(x=>x.toString(16).padStart(2,"0")).join("") === expected);
}
function members(zip) {
  const header=new DataView(zip.buffer), u16=i=>header.getUint16(i,true), u32=i=>header.getUint32(i,true);
  const decoder=new TextDecoder("utf-8",{fatal:true}), names=["model.stl","model.scad","parameters.json","report.json","preview.png"];
  let offset=0;
  return names.map(name=>{
    check(offset+30<=zip.length && u32(offset)===0x04034b50 && u16(offset+6)===0 &&
      u16(offset+8)===8 && u16(offset+26)===name.length && u16(offset+28)===0);
    const start=offset+30+name.length, length=u32(offset+18), size=u32(offset+22);
    check(length>0 && start+length<=zip.length &&
      decoder.decode(zip.subarray(offset+30,start))===name);
    offset=start+length;
    return {compressed:zip.subarray(start,offset),size};
  });
}
async function inflate(member, limit) {
  const {compressed,size}=member;
  check(size>0 && size<=limit);
  const reader = new Blob([compressed]).stream()
    .pipeThrough(new DecompressionStream("deflate-raw")).getReader();
  const bytes = new Uint8Array(size);
  let offset=0;
  for (;;) {
    const {done,value} = await reader.read();
    if (done) break;
    if (value.length>size-offset) {await reader.cancel();throw new Error("Size mismatch");}
    bytes.set(value,offset);
    offset+=value.length;
  }
  check(offset===size);
  return bytes;
}
async function extract(file, data) {
  check(file?.version===1 && typeof file.zip==="string" && file.zip.length<1400000);
  const zip = Uint8Array.from(atob(file.zip), x=>x.charCodeAt(0));
  check(zip.length<=1048576);
  await verify(zip,file.sha256);
  const [stl,,paramsMember,reportMember]=members(zip);
  check(stl.size>=84 && stl.size===file.stl?.bytes && stl.compressed.length===file.stl.compressed);
  const decoder=new TextDecoder("utf-8",{fatal:true});
  const paramBytes=await inflate(paramsMember,8192);
  const spec=JSON.parse(decoder.decode(paramBytes));
  const fields=Object.keys(data.parameters);
  check(spec && Object.keys(spec).length===fields.length &&
    fields.every(key=>Object.hasOwn(spec,key) && spec[key]===data.parameters[key]));
  const report=JSON.parse(decoder.decode(await inflate(reportMember,32768)));
  check(report?.kind===spec.kind && report.units===spec.units && report.step===null &&
    report.stl?.closed_edges===true && report.stl.through_features===data.through_features &&
    report.sha256?.["model.stl"]===file.stl.sha256);
  const bounds=report.nominal?.bounds_mm, volume=report.nominal?.volume_mm3;
  check(Array.isArray(bounds) && bounds.length===6 && bounds.every(Number.isFinite) &&
    bounds.slice(3).map((max,i)=>clean(max-bounds[i])).join(" × ")+" mm"===data.size_mm &&
    Number.isFinite(volume) && Math.abs(volume-data.nominal_volume_mm3)<=0.0000005+Math.abs(volume)*Number.EPSILON);
  await verify(paramBytes,report.sha256["parameters.json"]);
  const bytes=await inflate(stl,2097152);
  await verify(bytes,file.stl.sha256);
  return {zip, bytes, paramBytes};
}
function triangles(bytes) {
  const view = new DataView(bytes.buffer), count = view.getUint32(80,true);
  check(count>0 && count*50+84===bytes.length);
  const ids = new Map(), vertices = [], indices = new Uint16Array(count*3);
  for(let i=0; i<count; ++i) {
    for(let k=0;k<3;++k) {
      const start=96+50*i+12*k;
      const xyz=[0,4,8].map(j=>view.getFloat32(start+j,true));
      check(xyz.every(n=>Number.isFinite(n) && Math.abs(n)<=501));
      const key=xyz.join(",");
      if (!ids.has(key)) {
        check(ids.size<65535);
        ids.set(key,ids.size);
        vertices.push(...xyz);
      }
      indices[3*i+k]=ids.get(key);
    }
  }
  return {positions:new Float32Array(vertices),indices};
}
function validate(data) {
  const spec=data?.parameters;
  check(spec?.units==="mm" && ["plate","flange","angle"].includes(spec?.kind) && data.stl_closed===true);
  check(typeof data.size_mm==="string" && data.size_mm.length<100 && Number.isFinite(data.nominal_volume_mm3));
  check(spec.thickness>=1 && (spec.diameter>0 || (spec.length>0 && spec.width>0)));
  for (const [key,n] of Object.entries(spec)) {
    if (key==="kind" || key==="units") continue;
    check(Object.hasOwn(labels,key) && Number.isFinite(n) && n>=0 && n<=500);
  }
  if (data.example_id) check(/^[PAF]\d\d$/.test(data.example_id));
}
async function unpack(result) {
  const data=result?.structuredContent, file=result?._meta?.["qcam/part"];
  validate(data);
  const {zip,bytes,paramBytes} = await extract(file,data);
  return {data, spec:data.parameters, zip, bytes, paramBytes, mesh:triangles(bytes), hash:file.sha256};
}

function onCamera(state) {
  canvas.dataset.engine = state.engine;
  canvas.dataset.view = state.view;
  for (const b of document.querySelectorAll("[data-view]")) {
    if (b!==canvas) b.setAttribute("aria-pressed",String(b.dataset.view===state.view));
  }
  byId("edges").setAttribute("aria-pressed",String(state.edges));
  byId("fit").textContent=Math.round(state.zoom*100)+"%";
  const axes=byId("axes");
  axes.replaceChildren();
  function paint(type,attrs,content="") {
    const e = document.createElementNS("http://www.w3.org/2000/svg",type);
    for(const [k,v] of Object.entries(attrs)) e.setAttribute(k,String(v));
    e.textContent=content;
    axes.append(e);
  }
  state.axes.forEach(([x,y],i)=>{
    if(Math.hypot(x,y)<.18) return;
    const color=["#d34d53","#168760","#367ce3"][i];
    paint("line",{x1:0,y1:0,x2:x*22,y2:y*22,stroke:color,"stroke-width":1.7});
    paint("text",{x:x*31,y:y*31+4,fill:color,"text-anchor":"middle"},"XYZ"[i]);
  });
  paint("circle",{cx:0,cy:0,r:2.5,fill:"currentColor"});
}
function setField() {
  const key=parameter.value;
  amount.value=clean(shown.spec[key]);
  amount.setAttribute("aria-label",labels[key]+(key==="bolt_count"?"":" in millimetres"));
  byId("unit").hidden=key==="bolt_count";
  byId("decrease").setAttribute("aria-label","Decrease "+labels[key].toLowerCase());
  byId("increase").setAttribute("aria-label","Increase "+labels[key].toLowerCase());
  controls();
}
function value() {
  const text=amount.value.trim().replace(",",".");
  return /^(?:\d+\.?\d*|\.\d+)$/.test(text) ? Number(text) : NaN;
}
function validValue(key,n) {
  return Number.isFinite(n) && n>=0 && n<=500 &&
    (key!=="bolt_count" || (Number.isInteger(n) && n<=16));
}
function fieldAmount(key,n) {
  return clean(n)+(key==="bolt_count"?"":" mm");
}
function draftMessage(key,current,draft) {
  if(draft===current) return "";
  const amount=validValue(key,draft) ? " "+fieldAmount(key,draft) : "";
  return "Draft"+amount+" is unapplied.";
}
function controls() {
  const n=value(), key=parameter.value, invalid=!validValue(key,n);
  amount.setAttribute("aria-invalid",String(invalid));
  const hostCanEdit = ready || typeof window.openai?.callTool==="function";
  apply.disabled=invalid || editing || shown.spec[key]===n || !hostCanEdit;
  for(const field of [parameter,amount,byId("decrease"),byId("increase"),byId("original"),byId("revision")])
    field.disabled=editing;
  card.setAttribute("aria-busy",String(editing));
  ruler.select(shown.spec,key,draftMessage(key,shown.spec[key],n));
}
function fieldOrder(p) {
  const first = p.kind==="plate" ? (p.slot_length?"slot_length":"length") :
    p.kind==="flange" ? (p.bore_diameter?"bore_diameter":"diameter") : "height";
  return [first, ...Object.keys(labels).filter(k=>k!==first && p[k]>0)];
}
function render(part, resetField=false) {
  const keep = !!shown && shown.spec.kind===part.spec.kind;
  const counterpart=latest && (part===initial ? latest : initial);
  if(!camera) camera=createViewport(canvas,onCamera,ruler.update);
  camera.setMesh(part.mesh,part.spec.kind,keep,counterpart?.mesh);
  shown=part;
  const p=part.spec, d=part.data, title=unitTitle(p);
  byId("title").textContent=title;
  byId("size").textContent=d.size_mm;
  canvas.setAttribute("aria-label",title+", "+d.size_mm+". Interactive 3D model");
  byId("example").textContent=d.example_id || "";
  byId("example").hidden=!d.example_id;
  byId("volume").textContent=fixed.format(d.nominal_volume_mm3)+" mm³";
  const details=byId("dimensions"), prior=parameter.value;
  details.replaceChildren();
  parameter.replaceChildren();
  for(const key of fieldOrder(p)) {
    parameter.add(new Option(labels[key],key));
    const term=document.createElement("dt"), item=document.createElement("dd");
    term.textContent=labels[key];item.textContent=clean(p[key]);
    details.append(term,item);
  }
  if(!resetField && [...parameter.options].some(o=>o.value===prior)) parameter.value=prior;
  byId("compare").hidden=!latest;
  if(latest) {
    byId("original").setAttribute("aria-pressed",String(part===initial));
    byId("revision").setAttribute("aria-pressed",String(part===latest));
    const diff=latest.data.nominal_volume_mm3-initial.data.nominal_volume_mm3;
    byId("delta").textContent=(diff<0?"−":diff>0?"+":"")+fixed.format(Math.abs(diff))+" mm³";
    byId("delta").title="Revised volume minus original volume";
  }
  byId("work").hidden=false;
  byId("loading").hidden=true;
  setField();
  requestAnimationFrame(measure);
}
function setContext(part) {
  // Send only the same public dimensions already used in the tool call.
  if(!ready || !host.updateModelContext) return;
  const summary={part:part.spec, nominal_volume_mm3:part.data.nominal_volume_mm3};
  rpc("ui/update-model-context",{content:[{type:"text",text:"Selected Create model "+JSON.stringify(summary)}]},4500)
    .catch(()=>{});
}
async function accept(result) {
  // This notification supplies the original part. Edits belong to the
  // matching tools/call response, so replay cannot replace this card's history.
  if (initial || cancelled || closed) return;
  const ticket=++reading;
  if (result?.isError) {
    inform(toolMessage(result,"Check the part dimensions."),true);
    return;
  }
  try {
    const part=await unpack(result);
    if(ticket!==reading || closed) return;
    initial=part;latest=null;
    render(part,true);
    inform();
  } catch {
    if(ticket===reading && !closed && !shown)
      inform("The 3D data could not be opened. Request the part again in this chat.",true);
  }
}

function toolMessage(result, fallback) {
  const block=Array.isArray(result.content) && result.content.find(item=>item?.type==="text" && typeof item.text==="string");
  return block?.text?.slice(0,240) || fallback;
}
async function revise(event) {
  event.preventDefault();
  if(!shown || editing || apply.disabled) return;
  const key=parameter.value, n=value(), args={...shown.spec,[key]:n};
  const returnToAmount=document.activeElement===amount || document.activeElement===apply;
  if (shown.data.example_id) args.example_id=shown.data.example_id;
  editing=true;
  apply.textContent="Building…";
  controls();
  inform("Checking the new dimensions…");
  try {
    const result=ready ? await rpc("tools/call",{name:"qcam_create",arguments:args},45000)
      : await window.openai.callTool("qcam_create",args);
    if(closed) return;
    if(result?.isError) {
      inform(toolMessage(result,"Check the new value. The current model is unchanged."),true);
      return;
    }
    const part=await unpack(result);
    // Do not replace a good model with a stale or unrelated tool result.
    for (const [field,expected] of Object.entries(args)) {
      if(field==="example_id") check(part.data.example_id===expected);
      else if(typeof expected==="number") check(Math.abs(expected-part.spec[field])<1e-8);
      else check(part.spec[field]===expected);
    }
    if(closed) return;
    latest=part.hash===initial.hash ? null:part;
    render(latest || initial);
    setContext(shown);
    inform("",false,key);
  } catch {
    if(!closed) inform("The update didn’t finish. The current model is unchanged. Try again or ask in chat.",true);
  } finally {
    editing=false;
    apply.textContent="Update";
    if(!closed) {
      controls();
      if(returnToAmount && document.hasFocus() && document.activeElement===document.body)
        amount.focus({preventScroll:true});
    }
  }
}

function showFiles(open) {
  picker.hidden=!open;
  byId("export").setAttribute("aria-expanded",String(open));
  if(open) picker.querySelector("button").focus({preventScroll:true});
}
async function save(type) {
  const part=shown;
  const name="create-"+(part.data.example_id || part.spec.kind).toLowerCase()+"-"+part.hash.slice(0,8)+"."+type;
  if(!["stl","zip","qpart"].includes(type))return;
  const [bytes,mime]=type==="zip" ? [part.zip,"application/zip"] :
    type==="qpart" ? [part.paramBytes,"application/json"] : [part.bytes,"model/stl"];
  showFiles(false);
  byId("export").focus({preventScroll:true});
  if(ready && host.downloadFile) {
    let raw="";
    for(let i=0;i<bytes.length;i+=8192) raw+=String.fromCharCode(...bytes.subarray(i,i+8192));
    const resource={uri:"file:///"+name,mimeType:mime,blob:btoa(raw)};
    try {
      const response=await rpc("ui/download-file",{contents:[{type:"resource",resource}]},45000);
      if(closed || shown!==part || editing) return;
      if(response?.isError) inform("The host declined the download.",true);
      else inform("Download requested · "+name);
    } catch {
      if(!closed && shown===part && !editing) inform("The host could not save that file.",true);
    }
    return;
  }
  // Browser fallback uses a local memory blob. No navigation or external origin.
  try {
    const a=document.createElement("a");
    check("download" in a);
    const url=URL.createObjectURL(new Blob([bytes],{type:mime}));
    a.href=url;a.download=name;a.hidden=true;
    document.body.append(a);a.click();a.remove();
    setTimeout(()=>URL.revokeObjectURL(url),30000);
    inform("Save requested. Your chat app controls whether downloads are allowed.");
  } catch {inform("Saving is unavailable in this chat app.",true);}
}
byId("export").onclick=()=>showFiles(picker.hidden);
for(const b of picker.querySelectorAll("button")) b.onclick=()=>save(b.dataset.file);
document.addEventListener("keydown",e=>{
  if(e.key==="Escape" && !picker.hidden) {
    showFiles(false);byId("export").focus({preventScroll:true});
  }
});
document.addEventListener("click",e=>{if(!e.target.closest(".exports"))showFiles(false);});
byId("export").parentElement.addEventListener("focusout",e=>{
  if(e.relatedTarget && !byId("export").parentElement.contains(e.relatedTarget))showFiles(false);
});
for(const b of document.querySelectorAll("button[data-view]")) b.onclick=()=>camera.view(b.dataset.view);
byId("plus").onclick=()=>camera.zoom(1.18);
byId("minus").onclick=()=>camera.zoom(1/1.18);
byId("fit").onclick=()=>camera.fit();
byId("edges").onclick=()=>camera.toggleEdges();
byId("expand").onclick=async ()=>{
  const mode=root.dataset.mode==="fullscreen" ? "inline":"fullscreen";
  try {
    const result=await rpc("ui/request-display-mode",{mode},5000);
    context({displayMode:result.mode});
  } catch {
    if(typeof window.openai?.requestDisplayMode==="function") {
      try {await window.openai.requestDisplayMode({mode});return;} catch {}
    }
    inform("This chat app only supports the inline view.");
  }
};
function choose(part) {
  if(!part || editing) return;
  render(part);
  inform();
  setContext(part);
}
byId("original").onclick=()=>choose(initial);
byId("revision").onclick=()=>choose(latest);
parameter.onchange=()=>{setField();ruler.align();inform();};
amount.oninput=()=>{controls();inform();};
amount.onfocus=()=>amount.select();
for(const [id,sign] of [["decrease",-1],["increase",1]]) {
  byId(id).onclick=()=>{
    const n=value(), key=parameter.value, step=key==="hole_diameter" || key==="corner_radius" ? .5:1;
    const next=(Number.isFinite(n) ? n:shown.spec[key])+sign*step;
    amount.value=clean(Math.min(key==="bolt_count"?16:500,Math.max(0,next)));
    controls();inform();
  };
}
// A sandbox can deny native form submission, even for a handler that prevents it.
apply.addEventListener("click",revise);
amount.addEventListener("keydown",event=>{
  if(event.key==="Enter" && !event.isComposing) void revise(event);
});

window.addEventListener("message",event=>{
  if (closed || parent===window || event.source!==parent) return;
  const m=event.data;
  if(!m || m.jsonrpc!=="2.0")return;
  if(m.method==="ui/resource-teardown" && m.id!=null) {
    send({id:m.id,result:{}});stop();return;
  }
  if(m.id!=null && !m.method) {
    const task=pending.get(m.id);
    if(!task)return;
    pending.delete(m.id);
    clearTimeout(task.timer);
    if(m.error) task.reject(new Error("Host rejected the action"));
    else task.resolve(m.result);
    return;
  }
  if(m.method==="ui/notifications/tool-result")void accept(m.params);
  if(m.method==="ui/notifications/host-context-changed")context(m.params);
  if(m.method==="ui/notifications/tool-cancelled" && !initial && !cancelled) {
    cancelled=true;
    ++reading;
    inform("Model generation canceled. Ask for the part again in Create.",true);
  }
});
function legacy(globals) {
  if(closed || ready || !globals) return;
  context({theme:globals.theme || ctx.theme,displayMode:globals.displayMode || ctx.displayMode});
  const output=globals.toolOutput || window.openai?.toolOutput;
  const meta=globals.toolResponseMetadata || window.openai?.toolResponseMetadata;
  if(output && meta?.["qcam/part"])void accept({structuredContent:output,_meta:meta});
}
window.addEventListener("openai:set_globals",e=>legacy(e.detail?.globals));
window.addEventListener("pagehide",event=>{if(!event.persisted)stop();});
async function initialize() {
  try {
    const response=await rpc("ui/initialize",{
      appInfo:{name:"qcam-create",version:"0.2.1"},
      appCapabilities:{availableDisplayModes:["inline","fullscreen"]},
      protocolVersion:"2026-01-26"
    },8000);
    if(closed)return;
    host=response.hostCapabilities || {};
    context(response.hostContext);
    ready=true;
    send({method:"ui/notifications/initialized",params:{}});
    if(initial)controls();
    measure();
  } catch {
    legacy(window.openai);
    if(!initial && !closed && byId("notice").dataset.error!=="true")
      inform("Waiting for the part from your chat…");
  }
}
void initialize();
legacy(window.openai);
setTimeout(()=>{
  if(!initial && !closed && byId("notice").dataset.error!=="true")
    inform("The chat hasn’t supplied a model. Ask for the part again in Create.",true);
},35000);
