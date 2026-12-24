"use strict";
const el=id=>document.getElementById(id);
let tools=[], active=0, source="", sampleMode=false, loadID=0;
const batch=6;
function readJob(){
  const j={job:el("job").value,material:el("material").value};
  for(const key of fields) j[key]=el(key).valueAsNumber;
  return j;
}
function drawSection(id,t,j,v,scale){
  const figure=el(id), svg=figure.querySelector("svg"), caption=figure.querySelector("figcaption");
  figure.className="";
  caption.replaceChildren();
  svg.replaceChildren();
  const node=(tag,attrs,text)=>{
    const n=document.createElementNS("http://www.w3.org/2000/svg",tag);
    for(const [a,b] of Object.entries(attrs)) n.setAttribute(a,b);
    if(text)n.textContent=text;
    svg.append(n);
    return n;
  };
  const ink="#28424a";
  if(!v){
    node("text",{x:160,y:110,"text-anchor":"middle",fill:"#51686e","font-size":15},"No section to compare");
    svg.setAttribute("aria-label","No section to compare");
    caption.textContent="Check inputs below";
    return;
  }
  const {z,side,gap,axis,projection,jaw,top}=v;
  const color=v.issue?"#ab382a":"#00715c";
  const note=gap===0?"Contact at jaw":fmt(Math.abs(gap))+" mm "+(gap<0?"overlap":"gap");
  const detail=document.createElement("small");
  detail.textContent="Stickout "+fmt(projection)+" · Jaw rise "+fmt(jaw)+" · "+axis+" check";
  caption.append(note,detail);
  svg.setAttribute("aria-label",note+". "+detail.textContent);
  figure.className=v.issue?"block":"ok";
  const s=scale.k, x=scale.x, y=scale.y;
  const right=x+t.d*s/2, left=right-j.width*s, tip=y+j.depth*s;
  const jawX=right+j.wall*s, jawY=y-jaw*s, nose=y-top*s, half=t.holder*s/2;
  function path(d,fill,stroke=ink,w=1){node("path",{d,fill,stroke,"stroke-width":w,"stroke-linejoin":"round"});}
  function rect(x,y,w,h,fill,stroke=ink){node("rect",{x,y,width:w,height:h,fill,stroke});}
  const line=(x,y,X,Y,color,w=1)=>node("line",{x1:x,y1:y,x2:X,y2:Y,stroke:color,"stroke-width":w});
  for(let i=0;i<=320;i+=16)line(i,0,i,224,"#e3eae9",0.7);
  for(let i=0;i<=224;i+=16)line(0,i,320,i,"#e3eae9",0.7);
  // Section of the pocket and jaw, with a common scale for both diagrams.
  path("M-2 "+y+"H"+left+"V"+tip+"H"+right+"V"+y+"H"+jawX+"V226H-2Z","#c9dbde");
  rect(jawX,jawY,322-jawX,226-jawY,"#f3cd8e","#825720");
  for(let k=jawY+10;k<224;k+=9)line(jawX+1,k,320,k-7,"#d6ad70");
  rect(x-t.d*s/2,nose,t.d*s,tip-nose,"#f8fcfa");
  const count=6, step=t.flute*s/count;
  for(let k=0;k<count;k++){
    const h=tip-step*k;
    path("M"+(x-t.d*s/2)+" "+h+"L"+right+" "+(h-step*.55)+"v"+(-step*.45)+"L"+(x-t.d*s/2)+" "+(h-step*.45)+"Z",
      "#4b8688","none");
  }
  line(x-t.d*s/2,tip,right,tip,ink,1.6);
  rect(x-half,-2,2*half,nose+2,"#415960");
  rect(x-half,nose*.68,2*half,nose*.32,"#738a8d");
  for(const a of [-.72,-.5,.5,.72])line(x+a*half,nose*.68,x+a*half,nose,ink,1.2);
  line(x,-2,x,tip,"#7aada4").setAttribute("stroke-dasharray","5 4");
  if(z<=0 && side<=0){
    rect(jawX,jawY,Math.max(1,-side*s),Math.max(1,-z*s),"#e25234","#97281d");
    node("circle",{cx:jawX-side*s/2,cy:jawY-z*s/2,r:Math.max(11,Math.hypot(side,z)*s*.5+5),fill:"none",stroke:color,"stroke-width":2,"stroke-dasharray":"4 3"});
  } else if(axis==="vertical"){
    const at=(jawX+x+half)/2;
    line(at,nose,at,jawY,color,2);
    for(const Y of [nose,jawY])line(at-5,Y,at+5,Y,color,2);
  } else {
    const at=(jawY+nose)/2;
    line(x+half,at,jawX,at,color,2);
    for(const X of [x+half,jawX])line(X,at-5,X,at+5,color,2);
  }
  if(half>32 && nose>33)node("text",{x,y:Math.min(24,nose*.48),"text-anchor":"middle",fill:"white","font-size":14,"font-weight":600},"Holder");
  if(jawX<279 && jawY<201)node("text",{x:(jawX+320)/2,y:jawY+(222-jawY)*.72,"text-anchor":"middle",fill:"#452b0c","font-size":14,"font-weight":600},"Jaw");
}
function sectionScale(t,j,result){
  if(!result.plan)return null;
  const views=[result.plan,result.real].filter(Boolean);
  const above=Math.max(0,...views.flatMap(p=>[p.top,p.jaw]));
  const below=Math.max(j.depth,...views.map(p=>-p.jaw));
  const left=Math.max(j.width-t.d/2,t.holder/2);
  const right=Math.max(t.d/2+j.wall,t.holder/2);
  const k=Math.min(156/Math.max(.001,above+below),225/(left+right));
  return {k,x:46+(225-k*(left+right))/2+left*k,y:45+above*k};
}
function display(){
  const t=tools[active], j=readJob(), results=tools.map(tool=>review(tool,j)), r=results[active];
  el("title").textContent=sampleMode?"Camera test fixture":clean(j.job)||"Pocket review";
  el("selected").textContent=t.id+" · "+t.name;
  el("spec").textContent=t.issue?"Check tool definition":"Ø"+fmt(t.d)+" cutter · "+fmt(t.flute)+" cutting length · "+fmt(t.projection)+" planned stickout";
  el("verdict").textContent=r.label;
  el("reason").textContent=r.reason;
  el("result").className="result "+r.style;
  const scale=sectionScale(t,j,r);
  drawSection("planned",t,j,r.plan,scale);
  drawSection("actual",t,j,r.real,scale);
  const possible=tools.filter((_,i)=>results[i].style==="ok");
  el("count").textContent=possible.length+" of "+tools.length+" candidates";
  el("shortlist").textContent=possible.length?"Inspect each shortlisted assembly before choosing.":"No confirmed geometry match. Check missing data and exclusions.";
  const alt=possible.find(candidate=>candidate!==t);
  el("try").hidden=!alt;
  if(alt){
    el("try").textContent="Compare "+alt.id.replace("Row","row");
    el("try").onclick=()=>select(alt.index);
  }
  const begin=Math.floor(active/batch)*batch,end=Math.min(begin+batch,tools.length);
  const buttons=el("tools");
  if(buttons.dataset.begin!==String(begin)){
    buttons.replaceChildren();
    buttons.dataset.begin=String(begin);
    for(const item of tools.slice(begin,end)){
      const b=document.createElement("button");
      b.className="tool";
      b.onclick=()=>select(item.index);
      const title=document.createElement("span");
      title.textContent=item.id+" · "+item.name;
      b.append(title,document.createElement("strong"),document.createElement("small"));
      buttons.append(b);
    }
  }
  [...buttons.children].forEach((b,n)=>{
    const i=begin+n, info=results[i];
    b.className="tool "+info.style;
    b.setAttribute("aria-pressed",String(active===i));
    b.querySelector("strong").textContent=info.label;
    b.querySelector("small").textContent=info.reason;
  });
  el("prev").disabled=!begin;
  el("next").disabled=end===tools.length;
  el("pagination").hidden=tools.length<=batch;
  el("page").textContent=(begin+1)+"–"+end+" of "+tools.length;
  el("printedNotes").textContent=el("notes").value||"No review recorded.";
}
function select(i){
  active=i;
  el("catalog").value=String(i);
  for(const key of ["stick","holder"]){
    el(key).value=tools[i][key]??"";
    el(key).disabled=Boolean(tools[i].issue);
  }
  display();
}
function setLibrary(list,name,job=null){
  tools=list;
  sampleMode=!!job;
  source=name;
  el("photo").hidden=!sampleMode;
  el("story").hidden=!sampleMode;
  el("source").textContent=name;
  el("notice").hidden=true;
  for(const key of [...fields,"job","material","notes"])el(key).value=job?.[key]??"";
  el("catalog").replaceChildren(...list.map(t=>new Option(t.id+" · "+t.name,t.index)));
  delete el("tools").dataset.begin;
  const first=tools.findIndex(t=>!t.issue);
  select(Math.max(0,first));
}
function demo(){
  loadID++;
  const data=example();
  setLibrary(data.tools,"Example · Simulated shop measurements",data.job);
}
el("catalog").onchange=e=>select(Number(e.target.value));
el("demo").onclick=demo;
el("print").onclick=()=>window.print();
el("prev").onclick=()=>select(Math.max(0,active-active%batch-batch));
el("next").onclick=()=>select(active-active%batch+batch);
for(const key of [...fields,"job","material","notes"])el(key).oninput=display;
for(const key of ["stick","holder"]){
  el(key).oninput=()=>{
    tools[active][key]=el(key).valueAsNumber;
    display();
  };
}
el("file").onchange=async e=>{
  const file=e.target.files[0];
  if(!file)return;
  e.target.value="";
  const id=++loadID;
  try{
    if(file.size>16*1024*1024||!file.name.toLowerCase().endsWith(".json"))
      throw Error("Use a Fusion .json export up to 16 MiB.");
    const list=parseLibrary(JSON.parse((await file.text()).replace(/^\uFEFF/,"")));
    if(id===loadID)setLibrary(list,"Local library · "+clean(file.name));
  } catch(error){
    if(id!==loadID)return;
    const detail=error instanceof SyntaxError?"Invalid JSON. Choose a Fusion JSON export.":error.message;
    el("notice").textContent="Import failed. "+detail+" Still showing "+source+".";
    el("notice").hidden=false;
  }
};
demo();
