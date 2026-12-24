"use strict";
const {test}=require("node:test");
const assert=require("node:assert/strict");
const {example,parseLibrary,review}=require("../geometry.js");
const {data}=require("../examples/library.json");

test("fixture comparison separates modeled and measured tools",()=>{
  const {tools,job}=example();
  const [a,b,c]=tools.map(t=>review(t,job));
  assert.deepEqual([a.plan.gap,a.real.gap,a.style],[4,-4,"block"]);
  assert.deepEqual([b.plan.gap,b.real.gap,b.style],[4,4,"ok"]);
  assert.match(c.reason,/16 mm/);
  assert.equal(review(tools[2],{...job,depth:14}).style,"ok");
});

test("a changed setup always needs review, even with adequate clearance",()=>{
  const {tools:[,t],job}=example();
  assert.equal(review({...t,stick:30},job).label,"Reconcile");
  assert.equal(review(t,{...job,jaw:12}).label,"Reconcile");
  assert.equal(review(t,{...job,jaw:13}).style,"block");
  assert.match(review(t,{...job,jaw:14}).reason,/touches/);
  assert.match(review(t,{...job,jaw:15}).reason,/overlaps/);
  assert.equal(review(t,{...job,planJaw:16}).style,"block");
});

test("vertical and lateral separation both count, but contact never does",()=>{
  const {tools:[,t],job}=example();
  const high={...job,planJaw:16,jaw:16};
  assert.equal(review({...t,holder:20},high).style,"ok");
  assert.equal(review({...t,holder:20.01},high).style,"block");
  assert.equal(review({...t,holder:24},high).real.gap,0);
  assert.equal(review(t,{...job,wall:1}).style,"block");
});

test("all 19 example jaw heights and both projections",()=>{
  const {tools:[,t],job}=example();
  for(let h=0;h<=18;h++)for(const stick of [24,32]){
    const result=review({...t,projection:stick,stick},{...job,planJaw:h,jaw:h});
    assert.equal(result.style==="ok",h<=(stick===24?4:12));
    assert.equal(result.real.z,stick-18-h);
  }
});

test("reject invalid drawing data, incomplete measurements and inconsistent lengths",()=>{
  const {tools:[,t],job}=example();
  for(const key of Object.keys(job))for(const value of [undefined,null,"",NaN,Infinity]){
    assert.notEqual(review(t,{...job,[key]:value}).style,"ok",key);
  }
  for(const [key,values] of Object.entries({stick:[null,0,21,72,90,NaN],holder:[0,10,NaN,Infinity]})){
    for(const val of values)assert.notEqual(review({...t,[key]:val},job).style,"ok");
  }
  for(const partial of [{depth:0},{margin:0},{width:10,radius:5},{radius:13},{radius:4.99}]){
    assert.notEqual(review(t,{...job,...partial}).style,"ok");
  }
});

test("Fusion rows convert inches, preserve duplicate tool numbers and never invent measurements",()=>{
  const [a,b,c,d]=parseLibrary({data:[...data,data[0]]});
  assert.equal(b.d,9.525);
  assert.equal(b.projection,31.75);
  assert.equal(b.flute,19.05);
  assert.equal(a.stick,null);
  assert.notEqual(a.id,d.id);
  assert.ok(c.issue);
  assert.equal(review(a,example().job).label,"Check holder");
  assert.equal(review({...a,holder:34},example().job).label,"Measure");
});

test("fail closed on unsupported library data",()=>{
  for(const doc of [null,{},[],{data:[]},{data:Array(5001).fill(null)}])assert.throws(()=>parseLibrary(doc));
  const invalid=[null,{}, {unit:"unknown"},{geometry:null},{shaft:{segments:[{}]}}];
  for(const entry of [{DC:"10"},{LB:null},{LCF:-1},{SFDM:12},{TA:5},{RE:1},{LB:72},{TA:undefined}]){
    invalid.push({geometry:{...data[0].geometry,...entry}});
  }
  for(const change of invalid){
    const row=change&&Object.keys(change).length?{...data[0],...change}:change;
    assert.ok(parseLibrary({data:[row]})[0].issue);
  }
});
