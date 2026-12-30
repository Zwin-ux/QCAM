'use strict';
const rows = @ROWS@;
const filters = new Map(Object.entries(@FILTERS@));
const $ = id => document.getElementById(id);
const small = matchMedia('(max-width:900px)');
const partNames = {plate:'Plate',angle:'Bracket',flange:'Flange'};
const options = ['Discovery','Interface','Trade study','Prototype','Verification','Change','Handoff'];
options.forEach(name=>$('stage').add(new Option(name,name)));
const walk = ['query','family','stage'];
const find = key=>rows.find(r=>r.id===key);
const clean = str=>str.toLowerCase().replace(/[’']/g,'').replace(/[^a-z0-9.]+/g,' ').trim();
const links = new Map();
const searchable = new Map();
let matches = rows, active, mode='prd', copied;
const idInUrl = ()=>find(location.hash.slice(1).toUpperCase());
function showList(open, focus=true) {
  $('drawer').classList.toggle('shown',open);
  $('brief').inert = open && small.matches;
  $('open').setAttribute('aria-expanded',String(open && small.matches));
  if (open && focus) {
    $('query').focus();
    $('query').select();
    links.get(active.id)?.scrollIntoView({block:'nearest'});
  } else if (!open && focus && small.matches) $('open').focus();
}
function updateMode(next, focus=false) {
  mode=next;
  ['prd','make'].forEach(key=>{
    const tab=$(key);
    tab.setAttribute('aria-selected',String(mode===key));
    tab.tabIndex=mode===key?0:-1;
  });
  if (focus) $(mode).focus();
  const building=mode==='make';
  $('prompt').setAttribute('aria-labelledby',mode);
  $('prompt').textContent=building?active.build:active.prompt;
  $('clipboard').querySelector('span').textContent=building?'Copy model prompt':'Copy PRD prompt';
  $('where').textContent=building?'Use with QCAM Create to generate a new model. The part files here are ready to inspect.':'Paste this in your assistant to draft product requirements.';
  $('feedback').textContent='';
  clearTimeout(copied);
}
function navState(){
  const i=matches.indexOf(active);
  $('prev').disabled=i<=0;
  $('next').disabled=i<0||i>=matches.length-1;
}
function display(row, options={}) {
  if (!row) return;
  if (active) links.get(active.id).removeAttribute('aria-current');
  active=row;
  const current=links.get(row.id);
  current.setAttribute('aria-current','page');
  if (!current.hidden) current.scrollIntoView({block:'nearest'});
  document.title=row.id+' · '+row.title+' · QCAM Create';
  $('ref').textContent=row.id;
  $('phase').textContent=row.stage;
  ['role','title','need','decision','alternative'].forEach(key=>$(key).textContent=row[key]);
  $('checktext').textContent=row.check;
  $('dims').textContent=row.size;
  $('volume').textContent=row.mm3.toLocaleString('en-US',{maximumFractionDigits:2})+' mm³';
  const base='Parts/'+row.id+'/';
  $('render').src=base+'preview.png';
  $('render').alt=row.id+' · '+row.title+' · '+row.size;
  $('art').setAttribute('aria-label','Inspect '+row.id+' in 3D, opens a new tab');
  $('art').href=$('inspect').href=base+'model.html';
  for (const [tag,key] of [['step','model.step'],['kit','part.zip'],['recipe','parameters.json'],['report','report.json']]) {
    $(tag).href=base+key;
    $(tag).download=row.id+'-'+key;
  }
  $('export').href='Briefs/'+row.id+'.md';
  $('export').download=row.id+'.md';
  $('kit').title='Download '+row.id+' with STEP, STL, editable OpenSCAD, 3D viewer, PNG and measurements';
  updateMode(mode);
  navState();
  $('brief').scrollTop=0;
  if (options.url && location.hash!=='#'+row.id) history.replaceState(null,'','#'+row.id);
}
function pick(row, fromDrawer=false){
  display(row,{url:true});
  if (fromDrawer && small.matches) {
    showList(false,false);
    $('title').focus({preventScroll:true});
  }
}
function optionRecord(row) {
  const entry=document.createElement('a');
  entry.className='row';
  entry.href='#'+row.id;
  for (const [tag,value] of [['code',row.id],['span',row.title],['small',partNames[row.spec.kind]+' · '+row.stage]]) {
    const child=document.createElement(tag);
    child.textContent=value;entry.append(child);
  }
  entry.addEventListener('click',e=>{
    if (e.ctrlKey||e.metaKey||e.shiftKey||e.altKey) return;
    e.preventDefault();pick(row,true);
  });
  entry.addEventListener('keydown',e=>{
    if (e.altKey||e.ctrlKey||e.metaKey) return;
    const i=matches.indexOf(row);
    const next=({ArrowUp:i-1,ArrowDown:i+1,Home:0,End:matches.length-1})[e.key];
    if (typeof next!=='number')return;
    e.preventDefault();
    if (matches[next]) links.get(matches[next].id).focus();
  });
  links.set(row.id,entry);
  searchable.set(row.id,clean([row.id,row.title,row.need,row.role,row.stage,row.spec.kind,
    partNames[row.spec.kind],row.prompt,row.build,row.decision,row.alternative,row.check].join(' ')));
  return entry;
}
function filter(){
  const terms=clean($('query').value).replace(/\bl bracket/g,'bracket').split(' ');
  const group=$('family').value, stage=$('stage').value;
  matches=rows.filter(r=>{
    const hit=(!group||group===r.spec.kind)&&(!stage||stage===r.stage)
                &&terms.every(term=>filters.has(term) ? r.tags.includes(filters.get(term)) : searchable.get(r.id).includes(term));
    links.get(r.id).hidden=!hit;
    return hit;
  });
  $('results').hidden=matches.length===0;
  $('empty').hidden=matches.length!==0;
  $('count').textContent=matches.length;
  $('clear').hidden=!walk.some(key=>$(key).value);
  if (matches.length&&!matches.includes(active)) display(matches[0],{url:true});
  else if(matches.length) links.get(active.id).scrollIntoView({block:'nearest'});
  navState();
}
function reset(){
  walk.forEach(id=>$(id).value='');
  filter();
  $('query').focus();
}
async function copyText(){
  const text=$('prompt').textContent;
  let saved=false;
  try { await navigator.clipboard.writeText(text);saved=true; } catch (_) {}
  if ($('prompt').textContent!==text) return;
  if (!saved) {
    const range=document.createRange(), selection=window.getSelection();
    range.selectNodeContents($('prompt'));
    selection.removeAllRanges();selection.addRange(range);
    try {saved=document.execCommand('copy')}catch (_) {}
    if (saved) selection.removeAllRanges();
  }
  $('feedback').textContent=saved?'Copied':'Selected. Use Copy.';
  clearTimeout(copied);
  if (saved) copied=setTimeout(()=>{$('feedback').textContent=''},2600);
}
$('open').setAttribute('aria-controls','drawer');
$('open').addEventListener('click',()=>showList(true));
$('close').addEventListener('click',()=>showList(false));
small.addEventListener('change',()=>showList(false,false));
$('results').append(...rows.map(optionRecord));
$('query').addEventListener('input',filter);
$('query').addEventListener('keydown',e=>{
  if (!matches.length) return;
  if (e.key==='Enter') { e.preventDefault();pick(matches[0],true);if (!small.matches) links.get(active.id).focus(); }
  if (e.key==='ArrowDown') { e.preventDefault();links.get(matches[0].id).focus(); }
});
['stage','family'].forEach(id=>$(id).addEventListener('change',filter));
['reset','clear'].forEach(id=>$(id).addEventListener('click',reset));
['prd','make'].forEach(id=>{
  $(id).addEventListener('click',()=>updateMode(id));
  $(id).addEventListener('keydown',e=>{
    if (e.key==='ArrowLeft'||e.key==='ArrowRight') {
      e.preventDefault();updateMode(mode==='make'?'prd':'make',true);
    }
  });
});
document.addEventListener('keydown',e=>{
  if ((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){
    e.preventDefault();showList(true);
  } else if (e.key==='Escape') {
    if ($('query').value) {e.preventDefault();$('query').value='';filter();}
    else if(small.matches&&$('drawer').classList.contains('shown'))showList(false);
    else if($('drawer').contains(document.activeElement)) $('title').focus();
  }
});
$('prev').addEventListener('click',()=>pick(matches[matches.indexOf(active)-1]));
$('next').addEventListener('click',()=>pick(matches[matches.indexOf(active)+1]));
$('clipboard').addEventListener('click',copyText);
window.addEventListener('hashchange',()=>{
  const selected=idInUrl();
  if (selected) {if(!matches.includes(selected))reset();pick(selected,true);}
});
if (!/Mac|iPhone|iPad/.test(navigator.platform))$('hint').textContent='Ctrl K';
display(idInUrl()||find('P08'));
showList(false,false);
filter();
