"use strict";
const get=id=>document.getElementById(id);
const check=condition=>{ if(!condition)throw Error("Invalid plate set"); };
let data;
const base=36, last=44;
const fmt=new Intl.NumberFormat("en-US",{maximumFractionDigits:3});
let selected=44, mode="model", viewer;
const prepared={};
function bytes(b64){
  if(typeof Uint8Array.fromBase64==="function")return Uint8Array.fromBase64(b64);
  const raw=atob(b64), result=new Uint8Array(raw.length);
  for(let i=0;i<raw.length;i++)result[i]=raw.charCodeAt(i);
  return result;
}
async function verify(buf,hash){
  check(globalThis.crypto?.subtle);
  const digest=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",buf)),b=>b.toString(16).padStart(2,"0")).join("");
  check(digest===hash);
}
function focusPart(e){
  for(const item of document.querySelectorAll("[data-cam]"))
    item.setAttribute("aria-pressed",String(item.dataset.cam===e.view));
  get("fit").textContent=Math.round(e.zoom*100)+"%";
  get("model").dataset.engine=e.engine;
  const group=get("axes").firstElementChild, NS="http://www.w3.org/2000/svg";
  group.replaceChildren();
  e.axes.forEach(([x,y],i)=>{
    if(Math.hypot(x,y)<.18)return;
    const marker=document.createElementNS(NS,"text"),stroke=document.createElementNS(NS,"line");
    const fill=["#b54431","#0e725e","#204bb6"][i];
    stroke.setAttribute("x2",x*21);stroke.setAttribute("y2",y*21);
    stroke.setAttribute("stroke",fill);stroke.setAttribute("stroke-width","1.8");
    marker.setAttribute("x",x*30);marker.setAttribute("y",y*30+4);
    marker.setAttribute("text-anchor","middle");marker.setAttribute("fill",fill);
    marker.textContent="XYZ"[i];group.append(stroke,marker);
  });
}
function classify(length){
  // Same original 36 mm capsule on the sampled 400 x 240, 0.25 mm grid.
  // Values describe full-height cells at their centers. None are cutter commands.
  const field=get("section"),ctx=field.getContext("2d");
  const pixels=ctx.createImageData(400,240);
  const radius2=(x,y,end)=>Math.max(0,Math.abs(x)-end)**2+y*y;
  let extra=0, bores=0;
  for(let j=0;j<240;++j)for(let i=0;i<400;++i){
    const x=(i+.5)*.25-50,y=30-(j+.5)*.25;
    const done=radius2(x,y,13)<25;
    const intended=radius2(x,y,(length-10)*.5)<25;
    const bore=(Math.abs(x)-40)**2+(Math.abs(y)-20)**2<9;
    if(bore)bores++;
    else if(intended&&!done)extra++;
    const k=(j*400+i)*4;
    if(done){
      pixels.data[k]=pixels.data[k+1]=pixels.data[k+2]=255;
    } else if(bore||intended){
      pixels.data[k]=230;pixels.data[k+1]=149;pixels.data[k+2]=34;
    } else {
      pixels.data[k]=166;pixels.data[k+1]=191;pixels.data[k+2]=186;
    }
    pixels.data[k+3]=255;
  }
  // 0.25 x 0.25 x 8 mm per sample == 0.5 mm³.
  check(bores===1792 && extra===(length-36)*160);
  ctx.putImageData(pixels,0,0);
  field.setAttribute("aria-label","Old path, viewed from above. "+(extra/2)+" cubic millimetres left at the slot ends, "+(bores/2)+" in the four holes.");
  return {inSlot:extra/2,inHoles:bores/2};
}
function resizeMap(){
  if(mode!=="stock")return;
  const scene=get("scene");
  const w=Math.min(scene.clientWidth*.86,(scene.clientHeight-66)*5/3);
  get("section").style.width=Math.max(90,Math.floor(w))+"px";
}
function select(n,reset=false){
  if(!Number.isInteger(n)||n<base||n>last||!prepared[n])return;
  selected=n;
  get("feedback").textContent="";
  get("slot").value=String(n);
  get("slot").setAttribute("aria-valuetext",n+" millimetres");
  get("mm").firstChild.nodeValue=n+" ";
  get("less").disabled=n===base;
  get("more").disabled=n===last;
  get("orig").setAttribute("aria-pressed",String(n===base));
  get("rev").setAttribute("aria-pressed",String(n===last));
  get("saveLabel").textContent="Save "+n+" mm part";
  get("model").setAttribute("aria-label","100 by 60 by 8 millimetre plate with "+n+" millimetre slot. Interactive 3D model.");
  const delta=Number((data[base].volume-data[n].volume).toFixed(3));
  check(delta===80*(n-base));
  if(mode==="model"){
    viewer.setMesh(prepared[n],"plate",!reset,prepared[base]);
    get("quantity").textContent="Removed vs. 36 mm";
    get("change").textContent=fmt.format(delta);
    get("name1").textContent="Nominal volume";
    get("num1").textContent=fmt.format(data[n].volume)+" mm³";
    get("name2").textContent="Slot extension";
    get("num2").textContent=(n-base)+" mm";
    get("finding").textContent=n===base?"This is the original slot. Each extra millimetre removes 80 mm³ through the 8 mm plate.":
      "The slot extends "+fmt.format((n-base)/2)+" mm at each end. The four mounting holes stay in place.";
  }else{
    const grid=classify(n);
    get("quantity").textContent="Left at slot ends";
    get("change").textContent=fmt.format(grid.inSlot);
    get("name1").textContent="In four holes";
    get("num1").textContent=fmt.format(grid.inHoles)+" mm³";
    get("name2").textContent="Total remaining";
    get("num2").textContent=fmt.format(grid.inSlot+grid.inHoles)+" mm³";
    get("finding").textContent=(n===base?"The old path clears this slot. ":"The old path misses both slot ends. ")+"The four holes are untouched. Sampled total ≈ "+fmt.format(grid.inSlot+grid.inHoles)+" mm³.";
    resizeMap();
  }
}
function tab(name){
  if(name===mode)return;
  mode=name;
  const stock=name==="stock";
  document.body.classList.toggle("stock",stock);
  get("stock").setAttribute("aria-pressed",String(stock));
  get("design").setAttribute("aria-pressed",String(!stock));
  for(const key of ["model","views","zoom","axes","orbit"])get(key).hidden=stock;
  for(const key of ["map","baseline"])get(key).hidden=!stock;
  get("marker").textContent=stock?"0.25 mm grid":"100 × 60 × 8 mm";
  get("scope").textContent=stock?"Sampled estimate · No machine or clearance checks":"Offline beta · Nominal geometry only";
  select(selected);
}
function hideFilm(){
  const v=get("movie");v.pause();
  if(get("screen").open)get("screen").close();
}
const filmLibrary=new Map();
let selectedFilm=location.hash==="#slot"?"slot":"wide";
function loadMovie(key,shouldPlay){
  const v=get("movie"),wide=key==="wide";
  const captions=v.textTracks[0]?.mode==="showing";
  const rate=get("slow").getAttribute("aria-pressed")==="true" ? 0.5 : 1;
  const a=wide?"showreel":"filmBytes",b=wide?"showreelCC":"captions";
  if(!filmLibrary.has(key)){
    filmLibrary.set(key,{
      film:URL.createObjectURL(new Blob([bytes(get(a).textContent)],{type:"video/mp4"})),
      cc:URL.createObjectURL(new Blob([get(b).textContent.trim()+"\n"],{type:"text/vtt"}))
    });
  }
  const entry=filmLibrary.get(key);
  selectedFilm=key;
  get("wideFilm").setAttribute("aria-pressed",String(wide));
  get("slotFilm").setAttribute("aria-pressed",String(!wide));
  if(v.src!==entry.film){
    v.pause();
    const t=document.createElement("track");
    t.id="cc";t.label="English";t.kind="captions";t.srclang="en";t.src=entry.cc;
    v.replaceChildren(t);
    v.src=entry.film;
    v.setAttribute("aria-label",wide?"Create engineering showcase":"The 8 mm revision in Create");
    v.load();
    t.track.mode=captions?"showing":"hidden";
  }
  v.currentTime=0;
  v.defaultPlaybackRate=rate;v.playbackRate=rate;
  if(shouldPlay)v.play().catch(()=>{if(get("screen").open && selectedFilm===key)v.focus()});
}
function play(){
  get("screen").showModal();
  const reduced=matchMedia("(prefers-reduced-motion: reduce)").matches;
  loadMovie(selectedFilm,!reduced);
  if(reduced)get("movie").focus();
}
function switchMovie(key){
  if(selectedFilm!==key)loadMovie(key,!get("movie").paused && !get("movie").ended);
}
const formats = {
  step: ["STEP", "application/octet-stream"],
  qdesign: ["Create design", "application/octet-stream"],
  qcompare: ["Create comparison", "application/octet-stream"],
  zip: ["ZIP", "application/zip"]
};
function chooseFile(){
  const dialog = get("exports");
  get("feedback").textContent = "";
  get("exportSpec").textContent = selected+" mm slot · 100 × 60 × 8 mm plate";
  get("qcompare").disabled = selected === base;
  get("deltaNote").textContent = selected === base
    ? "Select a longer slot to compare it with this original."
    : "Inspect "+get("change").textContent+" mm³ removed in Create.";
  dialog.showModal();
  dialog.scrollTop = 0;
}
function download(ext){
  const dialog = get("exports");
  if (!dialog.open || get(ext).disabled) return;
  const model = data[selected];
  const [label, type] = formats[ext];
  const contents = bytes(ext === "zip" ? model.archive : model[ext]);
  const tag = model[ext+"_sha256"].slice(0,8);
  const slot = (ext === "qcompare" ? "36-to-" : "") + selected + "mm";
  const a = document.createElement("a");
  const url = URL.createObjectURL(new Blob([contents],{type}));
  a.href = url;
  a.download = "QCAM-Plate-"+slot+"-"+tag+"."+ext;
  a.hidden = true;
  document.body.append(a);
  try {
    a.click();
    dialog.close();
    get("feedback").textContent = "Requested the "+selected+" mm "+label+" file.";
  } finally {
    a.remove();
    setTimeout(()=>URL.revokeObjectURL(url),30000);
  }
}
async function run(){
  const samples = get("samples").textContent;
  await verify(new TextEncoder().encode(samples), samplesHash);
  data = JSON.parse(samples);
  for(let k=base;k<=last;k++){
    const d=data[k],mesh=bytes(d.mesh);
    check(mesh.length<=2000000 && d.volume>43000 && d.volume<45000);
    await verify(mesh,d.stl_sha256);await verify(bytes(d.archive),d.zip_sha256);
    await verify(bytes(d.step), d.step_sha256);
    await verify(bytes(d.qdesign), d.qdesign_sha256);
    if(k !== base) await verify(bytes(d.qcompare), d.qcompare_sha256);
    prepared[k]=triangles(mesh);
  }
  viewer=createViewport(get("model"),focusPart);
  get("stock").onclick=()=>tab("stock");get("design").onclick=()=>tab("model");
  get("less").onclick=()=>select(selected-1);get("more").onclick=()=>select(selected+1);
  get("orig").onclick=()=>select(base);get("rev").onclick=()=>select(last);
  get("slot").oninput=e=>select(e.target.valueAsNumber);
  get("watch").onclick=play;
  get("wideFilm").onclick=()=>switchMovie("wide");
  get("slotFilm").onclick=()=>switchMovie("slot");
  get("slow").onclick=()=>{
    const v=get("movie"),rate=v.playbackRate===0.5 ? 1 : 0.5;
    v.defaultPlaybackRate=rate;v.playbackRate=rate;
  };
  get("movie").onratechange=()=>get("slow").setAttribute("aria-pressed",String(get("movie").playbackRate===.5));
  get("movie").onended=()=>get("inspect").focus();
  get("screen").oncancel=()=>get("movie").pause();
  get("screen").onclose=()=>{if(!get("screen").open)get("movie").pause();};
  get("dismiss").onclick=hideFilm;
  get("inspect").onclick=()=>{hideFilm();tab("model");select(44);viewer.fit();viewer.view("top");get("slot").focus();};
  for(const b of document.querySelectorAll("[data-cam]"))b.onclick=()=>viewer.view(b.dataset.cam);
  get("minus").onclick=()=>viewer.zoom(1/1.15);
  get("plus").onclick=()=>viewer.zoom(1.15);
  get("fit").onclick=()=>viewer.fit();
  get("save").onclick = chooseFile;
  get("cancelSave").onclick = () => get("exports").close();
  for(const ext of Object.keys(formats)) get(ext).onclick = () => download(ext);
  new ResizeObserver(resizeMap).observe(get("scene"));
  select(last,true);
  get("watch").disabled=false;
  get("save").disabled=false;
  document.body.dataset.ready="yes";
}
run().catch(()=>{
  get("failure").hidden=false;
  for(const area of document.querySelectorAll("main,header,footer"))area.inert=true;
  document.body.dataset.ready="no";
});
