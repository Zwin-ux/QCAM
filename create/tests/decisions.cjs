"use strict";
const {chromium} = require("playwright");
const fs=require("node:fs"), path=require("node:path"), assert=require("node:assert/strict");
const {pathToFileURL,fileURLToPath}=require("node:url");
(async()=>{
 const root=path.resolve(process.argv[2]), output=path.resolve(process.argv[3]);
 fs.mkdirSync(output,{recursive:true});
 const url=pathToFileURL(path.join(root,"index.html")).href;
 const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking','--disable-sync','--disable-component-update','--disable-notifications']});
 try{
  for(const [width,height] of [[1440,900],[1024,680],[900,850],[768,960],[390,844],[320,700]]) {
   const page=await browser.newPage({offline:true,viewport:{width,height}});
   const errors=[];
   page.setDefaultTimeout(4500);
   page.on('console',m=>{if(m.type()==='error')errors.push(m.text().slice(0,180))});
   page.on('pageerror',e=>errors.push(e.message));
   page.on('request',r=>{if(/^https?:/.test(r.url()))errors.push('network')});
   await page.addInitScript(()=>{
     // Never touch system clipboard in automated checks.
     window.__copy=[];
     Object.defineProperty(navigator,'clipboard',{value:{writeText:async s=>window.__copy.push(s)}});
   });
   const l=id=>page.locator('#'+id);
   const click=async id=>l(id).click();
   const ref=()=>l("ref").innerText();
   const settled=()=>page.evaluate(()=>document.getElementById("render").decode());
   await page.goto(url);
   assert.deepEqual(errors,[]);
   assert.equal(await ref(),"P08");
   assert.equal(await page.locator('.row').count(),100);
   await settled();
   await page.screenshot({path:path.join(output,'entry-'+width+'.png')});
   const fits=()=>page.evaluate(()=>[document.documentElement,document.querySelector("article"),document.querySelector(".inside")].every(e=>e.scrollWidth<=e.clientWidth+1));
   assert.ok(await fits(),"entry overflow "+width);
   await click("clipboard");
   await l("prd").focus();await page.keyboard.press("ArrowRight");
   assert.equal(await l("make").getAttribute("aria-selected"),"true");
   await click("clipboard");
   const copied=await page.evaluate(()=>window.__copy);
   assert.equal(copied.length,2);assert.ok(copied[1].includes("126 × 70"));assert.ok(!copied[0].startsWith("Use QCAM Create"));
   await click("next");assert.equal(await ref(),"P09");
   await click("prev");assert.equal(await ref(),"P08");
   await page.keyboard.press('Control+k');
   assert.ok(await l("query").evaluate(e=>e===document.activeElement));
   await l("query").fill("F07");assert.equal(await l("count").innerText(),"1");
   await page.keyboard.press("Enter");
   assert.equal(await ref(),"F07");
   assert.ok(await l("brief").isVisible());
   assert.equal(await l("make").getAttribute("aria-selected"),"true");
   await settled();
   await page.screenshot({path:path.join(output,'flange-'+width+'.png')});
   await page.reload();await settled();
   assert.equal(await ref(),"F07");
   if(width<=900) await click("open");
   await l("family").selectOption("angle");
   assert.equal(await l("count").innerText(),"30");
   await l("stage").selectOption("Discovery");
   assert.equal(await l("count").innerText(),"5");
   await l("query").fill('nothingmatches001X');
   assert.ok(await l("empty").isVisible());
   await click("reset");
   assert.equal(await l("count").innerText(),"100");
   for(const [term, count] of [['all',100],['plates',40],['flange',30],['L-brackets',30],
                       ['brackets discovery',5],['brackets slotted',0],['bracket',30]]){
     await l("query").fill(term);
     assert.equal(await l("count").innerText(),String(count),term);
   }
   await page.keyboard.press("ArrowDown");await page.keyboard.press('End');
   assert.ok(await page.locator(".row:focus").isVisible());
   await page.keyboard.press('Enter');
   assert.equal(await ref(),"A30");
   await settled();assert.ok(await fits(),"angle overflow "+width);
   if (width<=900) {
     await click("open");await page.screenshot({path:path.join(output,"search-"+width+".png")});
     await page.keyboard.press("Escape");await page.keyboard.press("Escape");
     assert.equal(await l("drawer").isVisible(),false);
   }
   if(width===1440) {
    await click("clear");
    const table=await page.evaluate(async()=>{
     const records=[];
     for (const row of document.querySelectorAll('.row')) {
       row.click();
       const $=s=>document.getElementById(s);
       await $('render').decode();
       $('prd').click();const prd=$('prompt').textContent;
       $('make').click();const build=$('prompt').textContent;
       records.push({id:$('ref').textContent,prompt:prd,build,
         links:['art','step','kit','recipe','report','export'].map(k=>$(k).href),
         size:$('dims').textContent,image:$('render').naturalWidth,
         selected:row.hasAttribute('aria-current')});
     }
     return records;
    });
    assert.equal(new Set(table.map(t=>t.id)).size,100);
    for(const test of table){
      const brief=fs.readFileSync(path.join(root,"Briefs",test.id+".md"),'utf8');
      for(const value of [test.prompt,test.build,test.size])assert.ok(brief.includes(value));
      assert.equal(test.image,960);assert.ok(test.selected);
      for(const href of test.links){
       const pathOnDisk=fileURLToPath(href);
       assert.ok(pathOnDisk.includes(test.id)&&fs.statSync(pathOnDisk).isFile());
      }
    }
    console.log('PASS 100 previews, prompts, selections, 600 links');
   }
   assert.deepEqual(errors,[]);
   console.log("PASS library",width,height,"search tabs copy filters navigation reload");
   await page.close();
  }
 }finally{await browser.close()}
})().catch(e=>{console.error(e.stack.slice(0,650));process.exitCode=1});
