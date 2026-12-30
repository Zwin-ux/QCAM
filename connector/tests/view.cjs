"use strict";
// A minimal MCP Apps test host. All resources, results and edits come from the configured server.
const fs = require("node:fs");
const path = require("node:path");
const {createHash} = require("node:crypto");
const assert = require("node:assert/strict");
const {chromium} = require("playwright");
const origin = new URL(process.argv[2]).origin;
const dir = path.resolve(process.argv[3]);
const sha = bytes=>createHash("sha256").update(bytes).digest("hex");
let serial = 0;

async function call(method,params) {
  const response=await fetch(origin+"/mcp",{
    method:"POST",
    headers:{"Content-Type":"application/json","MCP-Protocol-Version":"2025-11-25",Accept:"application/json, text/event-stream"},
    body:JSON.stringify({jsonrpc:"2.0",id:++serial,method,params})
  });
  assert.equal(response.status,200);
  const result=(await response.json()).result;
  assert(result,"RPC error");
  return result;
}
const generate=args=>call("tools/call",{name:"qcam_create",arguments:args});
async function fits(host) {
  const [display,extent]=await host.locator("html").evaluate(e=>[e.clientWidth,e.scrollWidth]);
  assert(extent<=display+1,"Page overflow "+[display,extent]);
}
async function test(browser,resource,first,width,theme,edit) {
  const page=await browser.newPage({viewport:{width,height:940},colorScheme:theme,reducedMotion:"reduce",acceptDownloads:true});
  const errors=[],network=[],updates=[],downloads=[],contexts=[];
  const inches=!first.structuredContent.example_id;
  let latestModel, nextArchive;
  const shell=origin+"/_host_for_test_only";
  page.on("pageerror",err=>errors.push(err.message.substring(0,130)));
  page.on("console",msg=>{if(msg.type()==="error")errors.push(msg.text().slice(0,120));});
  await page.route("**/*",route=>{
    if(route.request().url()===shell) return route.fulfill({status:200,contentType:"text/html",
      body:'<!doctype html><meta charset=utf-8><style>*{margin:0}iframe{vertical-align:top;border:0;width:100%;height:480px}</style><iframe sandbox="allow-scripts allow-downloads" title="QCAM"></iframe>'});
    const u=new URL(route.request().url());
    if(u.origin!==origin || !["/","/qcam.css","/qcam.js","/assets/icon.png","/assets/p08.png","/privacy","/terms","/support"].includes(u.pathname)){
      network.push(u.pathname);return route.abort();
    }
    return route.continue();
  });
  if(width===320 || width===1024 || width===1440) {
    for(const endpoint of ["/","/support","/privacy","/terms"]){
      await page.goto(origin+endpoint);await fits(page);
      if(endpoint==="/"){
        assert.equal(await page.locator("#mcp-address").textContent(),origin+"/mcp");
        await page.screenshot({path:path.join(dir,"landing-"+width+".png"),fullPage:true});
      }
    }
  }
  await page.goto(shell);
  await page.exposeFunction("runTool",async params=>{
    assert.equal(params.name,"qcam_create");
    const produced=await generate(params.arguments);
    const result=nextArchive ? {...produced,_meta:nextArchive._meta} : produced;
    nextArchive=null;
    if(!result.isError) latestModel=result;
    updates.push({args:params.arguments,error:result.isError,hash:result._meta?.["qcam/part"]?.sha256});
    return result;
  });
  await page.exposeFunction("saveFile",payload=>{
    const r=payload.contents[0].resource;
    downloads.push([r.mimeType,sha(Buffer.from(r.blob,"base64"))]);
  });
  await page.exposeFunction("selection",d=>contexts.push(d.content[0].text));
  await page.evaluate(({html,first,theme,width})=>{
    const f=document.querySelector("iframe");
    const send=payload=>f.contentWindow.postMessage({jsonrpc:"2.0",...payload},"*");
    window.testResult=result=>send({method:"ui/notifications/tool-result",params:result});
    let cancel=width===320;
    window.addEventListener("message",async e=>{
      if(e.source!==f.contentWindow || e.data?.jsonrpc!=="2.0")return;
      const {id,method,params}=e.data;
      if(method==="ui/initialize") {
        send({id,result:{protocolVersion:params.protocolVersion,hostInfo:{name:"qcam-test",version:"1"},
          hostCapabilities:{serverTools:{},downloadFile:{},updateModelContext:{text:{}}},
          hostContext:{theme,displayMode:"inline",availableDisplayModes:["inline","fullscreen"]}}});
      } else if(method==="ui/notifications/initialized"){
        if(cancel) {
          cancel=false;
          send({method:"ui/notifications/tool-cancelled",params:{}});
        } else window.testResult(first);
      } else if(method==="ui/notifications/size-changed"){
        f.style.height=params.height+"px";
      } else if(method==="tools/call"){
        send({id,result:await window.runTool(params)});
      } else if(method==="ui/update-model-context"){
        await window.selection(params);send({id,result:{}});
      } else if(method==="ui/download-file"){
        await window.saveFile(params);send({id,result:{}});
      } else if(method==="ui/request-display-mode"){
        f.style.height=(params.mode==="fullscreen"?910:480)+"px";send({id,result:{mode:params.mode}});
      }
    });
    const csp='<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; script-src \'unsafe-inline\'; style-src \'unsafe-inline\'; connect-src \'none\'; frame-src \'none\'">';
    window.mountTestCard=()=>{f.srcdoc=html.replace("<head>","<head>"+csp);};
    window.mountTestCard();
  },{html:resource.text,first,theme,width});
  const frame=page.frameLocator("iframe"), stage=frame.locator("#model");
  const screen=async name=>page.locator("iframe").screenshot({path:path.join(dir,(inches?"inch-":"")+name+"-"+width+".png")});
  const grab=()=>stage.evaluate(e=>e.toDataURL());
  const next=()=>stage.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r()))));
  const button=name=>frame.getByRole("button",{name,exact:true});
  try{
    if(width===320) {
      await frame.locator("#notice").filter({hasText:"Model generation canceled."}).waitFor();
      assert.equal(await frame.locator("#card").getAttribute("aria-busy"),"false");
      assert.equal(await frame.locator(".spinner").isVisible(),false);
      await page.evaluate(part=>window.testResult(part),first);
      await next();
      await page.waitForTimeout(150);
      assert.equal(await frame.locator("#work").isVisible(),false);
      await page.evaluate(()=>window.mountTestCard());
    }
    await frame.locator("#model[data-engine]").waitFor({timeout:7000});
    await next();
    await fits(frame);
    if(inches) {
      assert.equal(await frame.locator("#size").textContent(),"79.33580018 × 79.33580018 × 7.9375 mm");
      assert.equal(await frame.locator("#amount").inputValue(),"7.699375");
      assert.equal(await frame.locator("#unit").textContent(),"mm");
      const visible=await frame.locator("#amount").evaluate(amount=>{
        const style=getComputedStyle(amount), ruler=document.createElement("canvas").getContext("2d");
        ruler.font=[style.fontWeight,style.fontSize,style.fontFamily].join(" ");
        return amount.clientWidth>=ruler.measureText(amount.value).width;
      });
      assert.equal(visible,true,"Normalized decimal should fit its field");
    } else {
      assert.equal(await frame.locator("#size").textContent(),"126 × 70 × 8 mm");
      assert.equal(await frame.locator("#amount").inputValue(),"62");
    }
    await screen("original");
    const before=await grab(),engine=await stage.getAttribute("data-engine");
    await stage.focus();await page.keyboard.press("ArrowRight");await next();
    assert.notEqual(before===await grab(),true,"camera did not turn");
    assert.equal(await stage.getAttribute("data-view"),"free");
    await button("Top").click();await next();
    assert.equal(await stage.getAttribute("data-view"),"top");
    await button("Zoom in").click();await next();
    assert.equal(await frame.locator("#fit").textContent(),"118%");
    await button("Fit part").click();await next();
    const overhead=await grab();
    await button("Save").click();await frame.locator('[data-file=stl]').click();
    await frame.locator("#message").filter({hasText:/Download requested . .*\.stl$/}).waitFor({timeout:4000});
    assert.equal(downloads[0]?.[1],first._meta["qcam/part"].stl.sha256);
    assert.equal(updates.length,0);
    if(edit) {
      await frame.locator("#amount").fill("66");
      await page.keyboard.press("Enter");
      await frame.locator("#compare").waitFor({timeout:11000});await next();
      assert.equal(await frame.locator("#amount").evaluate(input=>document.activeElement===input),true);
      assert.equal(await frame.locator("#delta").textContent(),"−480 mm³");
      assert.equal(await stage.getAttribute("data-view"),"top");
      const revised=await grab();
      assert.notEqual(overhead===revised,true,"geometry did not change");
      await screen("revision");await fits(frame);
      await button("Original").click();await next();
      assert.equal(overhead===await grab(),true,"original geometry did not return");
      await button("Revised").click();await next();
      assert.equal(revised===await grab(),true,"revised geometry did not return");
      assert.equal(updates.length,1);
      assert.equal(updates[0].args.slot_length,66);
      await button("Save").click();await frame.locator('[data-file=zip]').click();
      await frame.locator("#message").filter({hasText:/Download requested . .*\.zip$/}).waitFor({timeout:4000});
      assert.equal(downloads[1]?.[1],updates[0].hash);
      await frame.locator("#amount").fill("14");await button("Update").click();
      await frame.locator('#message[data-error=true]').waitFor({timeout:9000});
      assert((await frame.locator("#message").textContent()).includes("0.5 mm"));
      assert.equal(revised===await grab(),true,"bad edit changed the part");
      assert.equal(updates[1].error,true);
      assert(contexts.length>=2);
      await screen("refusal");
      if(width===390) {
        const earlier=latestModel;
        await frame.locator("#amount").fill("70");
        await page.keyboard.press("Enter");
        await frame.locator("#message").filter({hasText:"updated to 70 mm"}).waitFor({timeout:11000});
        const current=latestModel;
        await next();
        const currentModel=await grab();
        await button("Full screen").click();await next();
        const stageHeight=()=>stage.evaluate(el=>el.getBoundingClientRect().height);
        const revisedHeight=await stageHeight();
        await button("Original").click();await next();
        assert.equal(await stageHeight(),revisedHeight);
        await button("Revised").click();await next();
        assert.equal(await stageHeight(),revisedHeight);
        await button("Exit full screen").click();await next();
        await page.evaluate(part=>window.testResult(part),earlier);
        await page.waitForTimeout(150);
        assert.equal(await frame.locator("#amount").inputValue(),"70");
        assert.equal(await frame.locator("#delta").textContent(),"−960 mm³");
        assert.equal(await grab(),currentModel);
        nextArchive=earlier;
        await frame.locator("#amount").fill("72");
        await page.keyboard.press("Enter");
        await frame.locator("#message").filter({hasText:"current model is unchanged"}).waitFor({timeout:11000});
        assert.equal(await frame.locator("#delta").textContent(),"−960 mm³");
        assert.equal(await grab(),currentModel);
        assert.equal(await frame.locator("#amount").evaluate(input=>document.activeElement===input),true);
        await button("Save").click();await frame.locator('[data-file=zip]').click();
        await frame.locator("#message").filter({hasText:/Download requested . .*\.zip$/}).waitFor({timeout:4000});
        assert.equal(downloads.at(-1)[1],current._meta["qcam/part"].sha256);
      }
    }
    await button("Full screen").click();
    await button("Exit full screen").click();await next();
    await frame.locator("summary").click();await next();
    await fits(frame);
    assert.equal(await frame.locator("a[href]").count(),0);
    assert.deepEqual(network,[]);
    assert.deepEqual(errors,[]);
    return {width,theme,engine,edits:updates.length,saved:downloads.map(r=>r[0])};
  }catch(err){
    console.error({width,errors,network,updates:updates.length,notice:await frame.locator("#notice").textContent({timeout:900}).catch(()=>"missing")});
    await screen("failure");throw err;
  }finally{await page.close();}
}
(async()=>{
  const listing=await call("tools/list",{});
  const uri=listing.tools[0]._meta.ui.resourceUri;
  const resource=(await call("resources/read",{uri})).contents[0];
  const first=await generate({example_id:"P08"});
  assert.equal(first.isError,false);
  const inch=await generate({kind:"flange",units:"in",diameter:3.1234567,thickness:0.3125,bore_diameter:0.303125});
  assert.equal(inch.isError,false);
  const results=[];
  for(const software of [false,true]) {
    const browser=await chromium.launch({channel:"chrome",headless:true,args:[
      "--disable-background-networking","--disable-sync","--disable-notifications","--no-first-run",
      software?"--disable-webgl":"--enable-unsafe-swiftshader"
    ]});
    try {
      for(const [width,theme,edit,model=first] of software?[[530,"dark",true]]:[
        [320,"light",false],[390,"dark",true],[390,"light",false,inch],[680,"light",true],[1024,"dark",false],[1440,"light",false]
      ]){
        const result=await test(browser,resource,model,width,theme,edit);
        if(software)assert.equal(result.engine,"canvas");
        console.log("PASS",result);
        results.push(result);
      }
    }finally{await browser.close();}
  }
  fs.writeFileSync(path.join(dir,"views.json"),JSON.stringify({uri,results},null,2)+"\n",{flag:"wx"});
})().catch(e=>{console.error(String(e.stack).slice(0,410));process.exitCode=1});
