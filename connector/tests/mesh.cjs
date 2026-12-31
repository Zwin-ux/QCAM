"use strict";
// Isolated renderer regression. No service, account, user profile or generated model required.
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const renderer = fs.readFileSync(path.join(__dirname, "../widget/mesh.js"), "utf8");

function verify(rendererName) {
  const canvas = document.querySelector("canvas");
  const report = document.querySelector("pre");
  function check(ok, message) { if (!ok) throw new Error(message); }
  const equivalent = (a,b) => JSON.stringify(a) === JSON.stringify(b);
  const close = (a,b,eps) => Math.abs(a-b)<eps;
  let time = 0, frameId = 0, state;
  const frames = new Map();
  window.requestAnimationFrame = callback => { frames.set(++frameId, callback); return frameId; };
  window.cancelAnimationFrame = id => frames.delete(id);
  const motion = new EventTarget();
  motion.matches = true;
  window.matchMedia = () => motion;
  if (rendererName === "canvas") {
    const getContext = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = function(type,...options) {
      return type==="webgl" ? null : getContext.call(this,type,...options);
    };
  }
  function tick(elapsed=0) {
    time += elapsed;
    const callbacks = [...frames.values()];
    frames.clear();
    for (const callback of callbacks) callback(time);
  }
  function idle() { check(frames.size===0,"unexpected rendering after idle"); }
  function bounds() {
    const w=canvas.width,h=canvas.height;
    const pixels=canvas.getContext("2d").getImageData(0,0,w,h).data;
    let minX=w,minY=h,maxX=-1,maxY=-1;
    for (let y=0;y<h;++y) for (let x=0;x<w;++x) {
      if (pixels[(y*w+x)*4+3]<200) continue;
      minX=Math.min(minX,x); maxX=Math.max(maxX,x); minY=Math.min(minY,y); maxY=Math.max(maxY,y);
    }
    check(maxX>minX && maxY>minY,"model pixels missing");
    return {minX,minY,maxX,maxY,width:maxX-minX+1,height:maxY-minY+1};
  }
  function inside(box) {
    const {width,height}=canvas;
    check(box.minX>.08*width && box.maxX<.92*width && box.minY>.08*height && box.maxY<.92*height,
      "fit clipped a model or lost its padding");
  }
  function extrude(length, profile, cap) {
    const n=profile.length, points=[], indices=[];
    for (const x of [-length/2,length/2]) for (const [y,z] of profile) points.push(x,y,z);
    for (let i=0;i<cap.length;i+=3) {
      const [a,b,c]=cap.slice(i,i+3);
      indices.push(a,c,b,a+n,b+n,c+n);
    }
    for (let a=0;a<n;++a) {
      const b=(a+1)%n;
      indices.push(a,b,b+n,a,b+n,a+n);
    }
    return {positions:Float32Array.from(points),indices:Uint16Array.from(indices)};
  }
  function plate(length,width=60) {
    return extrude(length,[[-width/2,0],[width/2,0],[width/2,8],[-width/2,8]],[0,1,2,0,2,3]);
  }
  function key(name) {
    canvas.dispatchEvent(new KeyboardEvent("keydown",{key:name,cancelable:true,bubbles:true}));
  }
  function pointer(action,x,y,id=1,pointerType="mouse") {
    canvas.dispatchEvent(new PointerEvent(action,{clientX:x,clientY:y,pointerId:id,pointerType,button:0}));
  }

  const camera=createViewport(canvas,current=>{state=current;});
  const original=plate(100), wider=plate(140), latest=plate(110), taller=plate(100,90);
  const exact = {
    top:[[1,0],[0,-1],[0,0]],
    front:[[1,0],[0,0],[0,-1]],
    right:[[0,0],[1,0],[0,-1]],
  };
  try {
    camera.setMesh(original,"plate");
    camera.view("top"); tick();
    check(state.engine===rendererName,"unexpected rendering backend");
    check(equivalent(state.axes,exact.top),"top has a perspective or axial error");
    idle();
    const solo=bounds();
    camera.setMesh(wider,"plate",true,original); tick();
    const revision=bounds();
    camera.setMesh(original,"plate",true,wider); tick();
    const baseline=bounds();
    check(close(baseline.height,revision.height,2),"unchanged width shrank when choosing Original");
    check(close(revision.width/baseline.width,1.4,.013),"length edit has the wrong pixel ratio");
    check(close(revision.width,solo.width,2),"larger member should fill the previous physical limit");
    inside(baseline); inside(revision);
    camera.setMesh(wider,"plate",true,original); tick();
    check(equivalent(bounds(),revision),"a second toggle changed the identical geometry framing");

    camera.setMesh(latest,"plate",true,original); tick();
    const newer=bounds();
    camera.setMesh(original,"plate",true,latest); tick();
    check(close(newer.height,bounds().height,2) && newer.height>revision.height+6,
      "superseded revision still controls framing");
    camera.setMesh(original,"plate",true); tick();
    check(equivalent(bounds(),solo),"revert without a revision did not clear the comparison fit");

    canvas.style.width="310px";
    canvas.style.height="210px";
    window.dispatchEvent(new Event("resize"));
    camera.setMesh(taller,"plate",true,original); tick();
    const tall=bounds();
    camera.setMesh(original,"plate",true,taller); tick();
    const short=bounds();
    inside(tall); inside(short);
    check(close(tall.width,short.width,2) && close(tall.height/short.height,1.5,.024),
      "new viewport lost the common physical scale");
    check(state.zoom===1,"comparison changed commanded zoom");
    camera.zoom(1.3); tick();
    camera.setMesh(taller,"plate",true,original); tick();
    check(close(state.zoom,1.3,1e-10),"revision lost manual zoom");

    const bracket=extrude(100,[[0,0],[50,0],[50,8],[8,8],[8,65],[0,65]],
      [0,1,2,0,2,3,0,3,4,0,4,5]);
    camera.setMesh(bracket,"angle"); tick();
    const iso=state.axes;
    check(iso[0][0]<0 && iso[1][0]<0,"bracket default iso lost the interior faces");
    motion.matches=false;
    camera.zoom(1.3); tick();
    camera.view("right"); tick();
    check(state.view==="right" && equivalent(state.axes,iso),"named transition did not start at the visible pose");
    tick(90);
    const roughAzimuth = (126+(0-126)*0.15625)*Math.PI/180;
    check(close(state.axes[0][0],-Math.sin(roughAzimuth),1e-7),"quarter-time easing is wrong");
    tick(270);
    check(equivalent(state.axes,exact.right) && state.zoom===1.3,"right did not finish exactly or retained wrong zoom");
    idle();
    camera.fit(); tick(); inside(bounds());

    camera.view("top"); tick();
    tick(125);
    const visible=state.axes;
    pointer("pointerdown",20,20);
    tick(400);
    check(state.view==="free" && equivalent(state.axes,visible),"pointer down did not freeze the running view");
    pointer("pointermove",44,20);
    pointer("pointerup",44,20);
    tick();
    check(!equivalent(state.axes,visible),"pointer orbit failed after interruption");
    idle();

    camera.view("front"); tick(); tick(80);
    const midway=state.axes;
    camera.view("top"); tick();
    check(equivalent(state.axes,midway),"new preset jumped away from the drawn view");
    tick(360);
    check(equivalent(state.axes,exact.top),"retarget did not finish at exact top");

    camera.view("front"); tick(); tick(95);
    const beforeRevision=state.axes;
    camera.setMesh(bracket,"angle",true); tick();
    check(state.view==="free" && equivalent(state.axes,beforeRevision),"model update animated the camera");
    idle();

    camera.view("front"); tick(); tick(60);
    motion.matches=true;
    motion.dispatchEvent(Object.assign(new Event("change"),{matches:true}));
    tick();
    check(state.view==="front" && equivalent(state.axes,exact.front),"reduced motion did not settle to the endpoint");
    idle();
    key("4"); tick();
    check(state.view==="right" && equivalent(state.axes,exact.right),"reduced motion shortcut was not immediate");
    idle();
    camera.dispose();
    report.textContent=JSON.stringify({renderer:rendererName,
      physicalScale:{baseline,revision,tall,short},preservedZoom:true,namedTransitionMs:360,
      interrupt:true,retarget:true,reducedMotion:true,exactBracketViews:true});
    document.documentElement.dataset.status="passed";
  } catch (error) {
    report.textContent=error.message;
    document.documentElement.dataset.status="failed";
  }
}

const html = mode => `<!doctype html><meta charset="utf-8"><style>
canvas{display:block;width:480px;height:320px}
</style><canvas></canvas><pre id=receipt></pre><script>
${renderer}\n(${verify.toString()})(${JSON.stringify(mode)});
</script>`;

async function main() {
  const [, , flag, dir] = process.argv;
  if (flag === "--write-html" && dir) {
    for (const mode of ["webgl","canvas"]) fs.writeFileSync(path.join(dir,"scale-"+mode+".html"),html(mode));
    return;
  }
  const {chromium}=require("playwright");
  const browser=await chromium.launch({channel:"chrome",headless:true,args:[
    "--disable-background-networking", "--disable-sync", "--disable-notifications",
    "--disable-component-update", "--enable-unsafe-swiftshader", "--no-first-run",
  ]});
  try {
    for (const [mode,deviceScaleFactor] of [["webgl",1],["canvas",1],["canvas",2]]) {
      const page=await browser.newPage({viewport:{width:660,height:620},deviceScaleFactor});
      await page.route("**/*",request=>request.abort());
      await page.setContent(html(mode));
      const status=await page.locator("html").getAttribute("data-status");
      const text=await page.locator("pre").textContent();
      assert.equal(status,"passed",text);
      console.log("PASS", mode, deviceScaleFactor, text);
      await page.close();
    }
  } finally {
    await browser.close();
  }
}
main().catch(error=>{console.error(error.message);process.exitCode=1;});
