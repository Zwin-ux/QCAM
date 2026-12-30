// Create a self-contained, local browser regression page. No server, clients or user files.
"use strict";
const fs = require("node:fs"), path = require("node:path");
const [input, dest] = process.argv.slice(2);
const page = fs.readFileSync(path.join(input, "index.html"));
const {files} = JSON.parse(fs.readFileSync(path.join(input, "Checks.json")));

async function test(html, files) {
  const log = line => document.querySelector("pre").textContent += line + "\n";
  const check = (ok, detail) => { if (!ok) throw Error(detail); };
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  let fallbacks = 0;
  function supportBackgroundFrames(win) {
    const raf = win.requestAnimationFrame.bind(win), cancel = win.cancelAnimationFrame.bind(win);
    const timers = new Map();
    win.requestAnimationFrame = callback => {
      const id = raf(time => {
        clearTimeout(timers.get(id)); timers.delete(id);
        callback(time);
      });
      timers.set(id, setTimeout(() => {
        cancel(id); timers.delete(id); ++fallbacks; callback(win.performance.now());
      },120));
      return id;
    };
    win.cancelAnimationFrame = id => { clearTimeout(timers.get(id));timers.delete(id);cancel(id); };
  }
  async function until(ready, detail) {
    const start = performance.now();
    while (!ready()) {
      if (performance.now()-start>30000) throw Error(detail);
      await pause(50);
    }
  }
  const hash = async blob => Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",
    await blob.arrayBuffer())), x => x.toString(16).padStart(2,"0")).join("");
  async function load(text) {
    const frame = document.querySelector("iframe");
    const ready = new Promise(resolve => frame.onload = resolve);
    frame.srcdoc = text;
    await ready;
    const doc = frame.contentDocument;
    supportBackgroundFrames(frame.contentWindow);
    if (!doc.body.dataset.ready) await new Promise(resolve => {
      const state = new MutationObserver(()=>{ state.disconnect();resolve(); });
      state.observe(doc.body, {attributes:true,attributeFilter:["data-ready"]});
    });
    return {doc, frame, win:frame.contentWindow, get:key=>doc.getElementById(key)};
  }
  try {
    const damaged=html.replace(/"step":"./,'"step":"!');
    check(damaged!==html, "damaged sample fixture");
    const broken=await load(damaged);
    check(broken.doc.body.dataset.ready==="no" && !broken.get("failure").hidden &&
      broken.get("save").disabled, "reject changed payload");
    log("Damaged STEP blocked before export");
    const {doc,frame,win,get} = await load(html);
    check(doc.body.dataset.ready==="yes", "model initialization");
    log("Model integrity verified");
    const press = id => get(id).click();
    function pick(n) {
      get("slot").value = n;
      get("slot").dispatchEvent(new win.Event("input"));
      check(get("change").textContent===String(80*(n-36)), "slot volume");
    }
    const captured = [];
    // Inspect the real blob and filename, but do not trigger 35 Finder downloads.
    const urls = new Map(), make = win.URL.createObjectURL.bind(win.URL);
    win.URL.createObjectURL = blob => { const url=make(blob);urls.set(url,blob);return url; };
    win.HTMLAnchorElement.prototype.click = function() {
      captured.push({blob:urls.get(this.href), name:this.download});
    };
    for (const [w,h] of [[1440,900],[1024,680],[768,840],[390,844],[320,740],[844,390]]) {
      frame.width = w;frame.height = h;
      check(win.innerWidth===w && win.innerHeight===h, "viewport "+w);
      check(doc.documentElement.scrollWidth <= w+1, "page overflow "+w);
      check(get("save").scrollWidth<=get("save").clientWidth+1, "save overflow "+w);
      pick(41);
      get("save").focus();
      press("save");
      const box = get("exports");
      check(box.open && doc.activeElement===get("step"), "keyboard focus "+w);
      check(box.scrollWidth<=box.clientWidth+1 && box.getBoundingClientRect().width<=w, "dialog overflow "+w);
      check(box.getBoundingClientRect().height<=h+1, "dialog height "+w);
      for(const id of ["step","qdesign","qcompare","zip"]) {
        const row = get(id);
        check(row.scrollWidth<=row.clientWidth+1 && row.clientHeight>=44, "format overflow "+w+" "+id);
      }
      press("cancelSave");
      check(!box.open && doc.activeElement===get("save") && !captured.length,"cancel "+w);
      log(w+" × "+h+"   fits, focus, cancel");
    }
    for(let n=36; n<=44; n++){
      press(n%2===1 ? "stock" : "design");
      pick(n);
      check(!get("feedback").textContent, "stale feedback");
      for(const ext of ["step","qdesign","qcompare","zip"]){
        press("save");
        check(get("exportSpec").textContent.startsWith(n+" mm slot"),"stale selection");
        check(get("qcompare").disabled === (n===36),"comparison state");
        if(n===36 && ext==="qcompare"){
          const count=captured.length;
          press(ext);
          check(captured.length===count && get("exports").open,"self comparison");
          press("cancelSave");
          continue;
        }
        press(ext);
        const {name,blob} = captured.at(-1);
        const sum = files["Plate"+n+"."+ext];
        const length = (ext==="qcompare"?"36-to-":"")+n;
        check(name==="QCAM-Plate-"+length+"mm-"+sum.slice(0,8)+"."+ext,"name "+name);
        check(await hash(blob)===sum,"blob "+name);
        check(!get("exports").open && get("feedback").textContent.includes(n+" mm"),"feedback");
      }
    }
    check(captured.length===35, "export count");
    log("35 of 35 file names and SHA-256 digests match");
    await until(()=>get("model").dataset.engine, "renderer");
    log(get("model").dataset.engine+" rendering · "+fallbacks+" timer fallbacks");
    const video=get("movie");
    const event = (target, name) => new Promise((resolve,reject)=>{
      target.addEventListener(name, resolve, {once:true});
      target.addEventListener("error", ()=>reject(Error("Media failed at "+name)), {once:true});
    });
    async function choose(id, count) {
      const loaded = event(video,"loadeddata");
      press(id);
      const track = get("cc");
      await Promise.all([loaded, event(track,"load")]);
      check(video.textTracks[0].cues.length===count,"cue count");
      check(Math.abs(video.duration-19.8)<.002, "duration");
      log(id+" · "+count+" captions and 19.8 s");
    }
    video.muted=true;
    await choose("watch",8);
    video.pause();video.textTracks[0].mode="showing";
    const changed = event(video,"ratechange");
    press("slow");
    await changed;
    check(get("slow").getAttribute("aria-pressed")==="true","half speed");
    await choose("slotFilm",6);
    check(video.textTracks[0].mode==="showing" && video.paused && video.playbackRate===.5,"switch state");
    press("inspect");
    check(doc.activeElement===get("slot") && get("slot").value==="44", "return to model");
    log("Both films, captions, half speed, return to 44 mm");
    frame.remove();
    log(fallbacks+" animation timer fallbacks in total");
    document.title="PASS · QCAM files";
    log("PASS");
  } catch(error) { log("FAIL  "+error.message);document.title="FAIL · QCAM files"; }
}
const doc = `<!doctype html><meta charset="utf-8"><title>QCAM offline check</title>
<style>body{font:16px system-ui;padding:18px}pre{line-height:1.6}iframe{border:1px solid #ccd2de}</style>
<h2>QCAM · Offline preview checks</h2><pre></pre>
<iframe title="Local preview under test" width="1024" height="680"></iframe>
<script>const html=new TextDecoder().decode(Uint8Array.from(atob("${page.toString("base64")}"),x=>x.charCodeAt(0)));
(${test.toString()})(html,${JSON.stringify(files)});</script>`;
fs.writeFileSync(dest,doc,{flag:"wx",mode:0o600});
