"use strict";
const fields = ["depth","width","radius","wall","planJaw","jaw","margin"];
const valid = n => Number.isFinite(n) && n>=0.001 && n<=5000;
const rise = n => Number.isFinite(n) && Math.abs(n)<=5000;
const fmt = n => n == null ? "—" : Number(n.toFixed(9)).toString();
const clean = s => typeof s === "string" ? s.replace(/[\u0000-\u001F\u202A-\u202E\u2066-\u2069]/g," ").trim().slice(0,80) : "";
function parseLibrary(doc) {
  if(!Array.isArray(doc?.data) || !doc.data.length || doc.data.length>5000)
    throw Error("Select a Fusion JSON library with 1 to 5,000 tool rows.");
  return doc.data.map((row,index)=>{
    const g=row?.geometry, no=row?.["post-process"]?.number;
    const name=clean(row?.description)||clean(row?.["product-id"])||clean(row?.type)||"Unknown tool";
    const id="Row "+(index+1)+(Number.isSafeInteger(no)&&no>0?" · T"+no:"");
    const tool={name,id,index,stick:null,holder:null};
    function skip(issue){return {...tool,issue};}
    if(row?.type!=="flat end mill")return skip("Only flat end mills are modeled.");
    const scale=row.unit==="inches"?25.4:row.unit==="millimeters"?1:null;
    if(!scale)return skip("Missing or unsupported units.");
    for(const [key,field] of Object.entries({d:"DC",flute:"LCF",projection:"LB",shank:"SFDM",overall:"OAL"})){
      if(!Number.isFinite(g?.[field]) || !valid(g[field]*scale))return skip("Missing or invalid geometry."+field+".");
      tool[key]=Number((g[field]*scale).toFixed(9));
    }
    if(g.RE!==0 || g.TA!==0 || tool.shank!==tool.d || row.shaft?.segments?.length)
      return skip("Confirm a square tip, no taper, equal shank and cutter diameters, and no custom shaft.");
    if(tool.projection<tool.flute || tool.projection>=tool.overall)
      return skip("Check the library lengths. Cutting edges must be exposed and the tool must extend into the holder.");
    return tool;
  });
}
function checkPosition(t,j,projection,jaw){
  // Positive values mean separation. Require the requested gap along at least one axis.
  const top=projection-j.depth;
  const z=top-jaw, side=j.wall+(t.d-t.holder)/2;
  const gap=Math.max(z,side);
  const axis=z>=side?"vertical":"side";
  const issue=top<j.margin?"Holder too close to part":gap<j.margin?
    (gap<0?"Holder envelope overlaps jaw":gap===0?"Holder touches jaw":"Jaw clearance below requirement"):"";
  return {z,side,gap,axis,top,projection,jaw,issue};
}
function review(t,j){
  const result=(label,reason,style="wait",extra={})=>({label,reason,style,...extra});
  const block=why=>result("Excluded",why,"block");
  if(t.issue)return result("Unsupported",t.issue);
  if(!["depth","width","radius","wall","margin"].every(k=>valid(j[k])) || !rise(j.planJaw))
    return result("Setup needed","Enter the drawing, planned jaw rise and shop clearance. Dimensions must be positive, except for jaw rise.");
  if(j.radius*2>j.width)return result("Check drawing","Inside radius exceeds half the narrowest width.");
  if(t.d>=j.width)return block("Cutter needs room to move between the pocket walls.");
  if(t.d>2*j.radius)return block("Cutter radius exceeds the inside corner radius.");
  if(t.flute<j.depth)return block("Cutting edges cover "+fmt(t.flute)+" mm of the "+fmt(j.depth)+" mm wall. This study requires full coverage.");
  if(j.wall<j.margin)return block("Pocket edge is closer to the jaw than the shop allowance.");
  if(!valid(t.holder)||t.holder<=t.d)return result("Check holder","Enter the maximum holder diameter, larger than the cutter.");
  const plan=checkPosition(t,j,t.projection,j.planJaw);
  if(!valid(t.stick)||!rise(j.jaw))return result("Measure","Enter the actual jaw rise and tip-to-holder stickout.","wait",{plan});
  if(t.stick<t.flute||t.stick>=t.overall)return result("Check assembly","Stickout must expose all cutting edges and be less than the overall length.","wait",{plan});
  const real=checkPosition(t,j,t.stick,j.jaw), views={plan,real};
  const diff=[];
  if(j.planJaw!==j.jaw)diff.push("Jaw rise changes from "+fmt(j.planJaw)+" to "+fmt(j.jaw)+" mm.");
  if(t.projection!==t.stick)diff.push("Stickout changes from "+fmt(t.projection)+" to "+fmt(t.stick)+" mm.");
  const changes=diff.join(" ");
  if(real.issue || plan.issue){
    const why=[plan.issue?"Plan — "+plan.issue+".":"",real.issue?"Vise — "+real.issue+".":"",changes].filter(Boolean).join(" ");
    return result("Hold for review",why,"block",views);
  }
  if(changes)return result("Reconcile",changes+" Update and verify the model before relying on it.","wait",views);
  if(!clean(j.job)||!clean(j.material))return result("Identify job","Enter the drawing revision and material for traceability.","wait",views);
  return result("Candidate","Meets these geometry checks only. Verify the tool identity, holder, material, tolerances and full machine simulation.","ok",views);
}
function example(){
  const sample=(num,part,d,flute,overall)=>({type:"flat end mill",unit:"millimeters",description:"Haas "+part+" · Ø"+d,
    geometry:{DC:d,SFDM:d,RE:0,TA:0,LB:32,LCF:flute,OAL:overall},"post-process":{number:num}});
  const tools=parseLibrary({data:[sample(4,"03-0535",10,22,72),sample(7,"03-0535",10,22,72),sample(9,"03-0534",8,16,63)]});
  tools.forEach((t,i)=>{t.stick=i===0?24:32;t.holder=34;});
  return {tools,job:{job:"Camera nest B",material:"6061-T6",width:24,depth:18,radius:6,wall:7,planJaw:10,jaw:10,margin:2}};
}
if (typeof module !== "undefined") module.exports = {parseLibrary,review,example,checkPosition};
