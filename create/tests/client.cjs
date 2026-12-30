// Offline MCP interoperability with legacy and stateless clients.
"use strict";
const fs=require("node:fs"), os=require("node:os"), path=require("node:path");
const assert=require("node:assert/strict");
const sdk=require("@modelcontextprotocol/sdk/client/index.js");
const stdio=require("@modelcontextprotocol/sdk/client/stdio.js");
const modernSDK=require("@modelcontextprotocol/client");
const modernIO=require("@modelcontextprotocol/client/stdio");
const entry=path.resolve(process.argv[2]||path.join(__dirname,"../engine/desktop.py"));
async function test(modern) {
 const root=fs.mkdtempSync(path.join(fs.realpathSync(os.tmpdir()),"qcam-mcp-"));
 const {Client}=modern?modernSDK:sdk;
 const {StdioClientTransport}=modern?modernIO:stdio;
 const client=new Client({name:"qcam-create-qa",version:"1.0.0"},{
   capabilities:{}, ...(modern?{versionNegotiation:{mode:{pin:"2026-07-28"}}}:{})
 });
 const transport=new StdioClientTransport({command:process.env.TEST_PYTHON||"python3",args:["-IB",entry],
   cwd:root,env:{HOME:root,PATH:"/usr/bin:/bin",TMPDIR:root},stderr:"pipe"});
 const errors=[];
 client.onerror=e=>errors.push(e.message);
 try {
   await client.connect(transport);
   assert.equal(client.getServerVersion().name,"qcam-create");
   if (modern) assert.equal(client.getNegotiatedProtocolVersion(),"2026-07-28");
   const {tools}=await client.listTools();
   assert.deepEqual(tools.map(t=>t.name),["qcam_create","qcam_prd"]);
   assert.deepEqual(tools.map(t=>t.annotations.readOnlyHint),[false,true]);
   const call=(name,args)=>client.callTool({name,arguments:args});
   const final=await call("qcam_prd",{query:"brackets",page:5});
   assert.equal(final.isError,false);
   const page=JSON.parse(final.content[0].text);
   assert.equal(page.total,30);
   assert.equal(page.page,5);
   assert.equal(page.matches.at(-1).id,"A30");
   assert.equal(page.next_page,null);
   assert.equal((await call("qcam_prd",{query:"brackets",page:6})).isError,true);
   const find=await call("qcam_prd",{query:"P08"});
   assert.equal(find.isError,false);
   const {example}=JSON.parse(find.content[0].text);
   assert.equal(example.id,"P08");
   assert.equal((await call("qcam_create",{...example.spec,path:"bad"})).isError,true);
   assert.equal((await call("qcam_create",{...example.spec,slot_length:125.5})).isError,true);
   assert.ok(!fs.existsSync(path.join(root,"QCAM Models")));
   const result=await call("qcam_create",example.spec);
   assert.equal(result.isError,false);
   const summary=JSON.parse(result.content[0].text);
   assert.equal(summary.size_mm,"126 × 70 × 8 mm");
   assert.equal(summary.through_features,5);
   assert.ok(summary.stl_closed);
   assert.match(summary.folder,/^~\/QCAM Models\/plate-[a-z0-9_]{8}$/);
   const dir=path.join(root,summary.folder.slice(2));
   const png=result.content[1];
   assert.equal(png.mimeType,"image/png");
   assert.ok(Buffer.from(png.data,"base64").equals(fs.readFileSync(path.join(dir,"preview.png"))));
   const report=JSON.parse(fs.readFileSync(path.join(dir,"report.json")));
   assert.equal(Boolean(report.step),summary.step_reopened);
   assert.deepEqual(fs.readdirSync(dir).sort(),summary.files.sort());
   assert.deepEqual(errors,[]);
   console.log("PASS",modern?"stateless 2026-07-28":"legacy","P08 lookup, refusal, model, preview, files");
 } finally {
   await client.close();
   fs.rmSync(root,{recursive:true,force:true});
 }
}
(async()=>{await test(false);await test(true)})().catch(e=>{console.error(e.message.slice(0,400));process.exitCode=1});
