'use strict';
const {chromium}=require('playwright');
const assert=require('node:assert/strict'), fs=require('node:fs'), path=require('node:path');
const {pathToFileURL}=require('node:url');
(async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking','--disable-sync','--disable-component-update','--disable-notifications','--enable-unsafe-swiftshader']});
 const folder=process.argv[2], files=process.argv.slice(3);
 fs.mkdirSync(folder,{recursive:true});
 assert.ok(files.length);
 let n=0;
 try {
  for (const item of files) {
   const page=await browser.newPage({offline:true,viewport:{width:1290,height:806}});
   const errors=[];
   page.on('console',m=>{ if(m.type()==='error')errors.push(m.text().slice(0,180)); });
   page.on('pageerror',e=>errors.push(e.message));
   page.on('request',r=>{ if(/^https?:/.test(r.url()))errors.push('network'); });
   page.setDefaultTimeout(5000);
   const url=pathToFileURL(path.resolve(item,'model.html')).href;
   await page.goto(url);
   const fit=page.locator('#fit'), canvas=page.locator('canvas');
   await page.waitForFunction(()=>document.querySelector('canvas').dataset.rendered||document.querySelector('nav').hidden);
   assert.ok(await canvas.isVisible(),JSON.stringify(errors));
   const draw=()=>page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done()))));
   await draw();
   await page.screenshot({path:path.join(folder,n+'-iso.png'),fullPage:true});
   await canvas.focus();
   await page.keyboard.press('1');
   await draw();
   const original=await canvas.screenshot();
   for (const key of ['2','3','4','1']) {
    await page.keyboard.press(key);
    await draw();
    assert.equal(await page.locator('[data-view][aria-pressed=true]').getAttribute('data-view'),String(Number(key)-1));
    const snap=await canvas.screenshot();
    if (key==='1') assert.ok(original.equals(snap));
    else assert.ok(!original.equals(snap));
   }
   await page.keyboard.press('ArrowRight');
   assert.equal(await page.locator('[data-view][aria-pressed=true]').count(),0);
   await page.keyboard.press('Equal');
   await draw();
   assert.equal(await page.locator('#readout').innerText(),'115%');
   await page.keyboard.press('Home');
   await draw();
   assert.equal(await page.locator('#readout').innerText(),'100%');
   await page.keyboard.press('e');
   assert.equal(await page.locator('#edges').getAttribute('aria-pressed'),'false');
   const bb=await canvas.boundingBox();
   await page.mouse.move(bb.x+160,bb.y+130);
   await page.mouse.down();
   await page.mouse.move(bb.x+240,bb.y+150,{steps:5});
   await page.mouse.up();
   await page.locator('[data-view="0"]').click();
   await page.locator('#edges').click();
   await draw();
   for (const w of [1440,1024,800,768,390,320]) {
    await page.setViewportSize({width:w,height:w>=800?768:800});
    await draw();
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    if ([1024,390].includes(w)) await page.screenshot({path:path.join(folder,n+'-'+w+'.png'),fullPage:true});
   }
   const names=fs.readdirSync(item).filter(f=>!['model.html','part.zip'].includes(f)).sort();
   assert.deepEqual((await page.locator('a').evaluateAll(nodes=>nodes.map(a=>a.download))).sort(),names);
   for (const name of names) {
    const link=page.locator('a[download="'+name+'"]');
    const file=Buffer.from((await link.getAttribute('href')).split(',')[1],'base64');
    assert.ok(file.equals(fs.readFileSync(path.join(item,name))));
   }
   const got=page.waitForEvent('download');
   await page.locator('#stl').click();
   const download=await got;
   assert.equal(download.suggestedFilename(),'model.stl');
   assert.ok(fs.readFileSync(await download.path()).equals(fs.readFileSync(path.join(item,'model.stl'))));
   const extra=await browser.newPage({offline:true});
   await extra.addInitScript(()=>{HTMLCanvasElement.prototype.getContext=()=>null});
   await extra.goto(url);
   assert.equal(await extra.locator('nav').isVisible(),false);
   assert.ok(await extra.locator('#frame img').evaluate(i=>i.naturalWidth===960));
   assert.deepEqual(errors,[]);
   console.log('PASS viewer',n, names.length,'downloads, 6 widths, offline, 4 views, orbit, zoom, fallback');
   await page.close();await extra.close(); n++;
  }
 } finally {await browser.close()}
})().catch(e=>{console.error(e.message.slice(0,380));process.exitCode=1});
