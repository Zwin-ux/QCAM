"use strict"
const {chromium}=require("playwright"),assert=require("node:assert/strict")
const path=require("node:path"),fs=require("node:fs"),{pathToFileURL,fileURLToPath}=require("node:url")
;(async()=>{
 const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking','--disable-sync','--disable-component-update','--disable-notifications']})
 const dir=path.resolve(process.argv[2]), traces=path.resolve(process.argv[3])
 fs.mkdirSync(traces,{recursive:true})
 try{
  for(const [width,height] of [[1440,900],[1024,680],[768,960],[390,844],[320,680]]) {
   const page=await browser.newPage({offline:true,viewport:{width,height}})
   const errors=[]
   page.on("request",r=>{if(/^https?:/.test(r.url()))errors.push('network')})
   page.on("pageerror",()=>errors.push("error"))
   await page.goto(pathToFileURL(path.join(dir,"index.html")).href)
   assert.deepEqual(errors,[])
   const info=await page.evaluate(()=>({w:document.documentElement.scrollWidth,text:document.body.innerText.length,
    pics:[...document.images].map(i=>i.naturalWidth),links:[...document.links].map(a=>a.href),scripts:document.scripts.length,
    overflow:[...document.querySelectorAll("td,th,p,h1,h2,strong")].filter(d=>d.scrollWidth>d.clientWidth+1&&d.clientWidth).map(e=>e.tagName)}))
   await page.screenshot({path:path.join(traces,width+".png"),fullPage:true})
   assert.equal(info.scripts,0)
   assert(info.links.length>3&&info.pics.every(p=>p>0))
   for(const link of info.links){
     const f=fileURLToPath(link)
     assert(path.dirname(f)===dir&&fs.statSync(f).isFile())
   }
   const tabbed=[]
   for(let i=0; i<info.links.length+6; i++) {
     await page.keyboard.press("Tab")
     const link=await page.evaluate(()=>document.activeElement.href)
     if(link)tabbed.push(link)
     if(tabbed.length===info.links.length)break
   }
   assert.deepEqual(tabbed,info.links)
   console.log(width,"page",info.w,"links",info.links.length,"overflow",info.overflow)
   assert(info.w<=width+1)
   if(width===1440){
     await page.pdf({path:path.join(traces,"print.pdf"),printBackground:true, format:"A4",margin:{top:"11mm",bottom:"10mm",left:"13mm",right:"13mm"}})
   }
   await page.close()
  }
 }finally{await browser.close()}
})().catch(e=>{console.error(e.message);process.exit(1)})
