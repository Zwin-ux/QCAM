'use strict';
(() => {
  const $ = id => document.getElementById(id);
  const video = document.querySelector('video');
  const films = JSON.parse($('films').textContent);
  const lengths = Array.from(document.querySelectorAll('[data-cut]'));
  const tabs = [];
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const limit = (n,lo,hi) => Math.max(lo,Math.min(hi,n));
  const padded = n => String(n).padStart(2,'0');
  const stamp = n => Math.floor(n/60) + ':' + padded(Math.floor(n%60));
  let film, cut, frames, chapters, pending, active, running;
  let startOnReady=false;
  let magnify = false, cx = 0.5, cy = 0.5, token = 0;
  const index = () => pending ?? limit(Math.floor(video.currentTime*60+1e-4),0,frames.length-1);
  function lower(list,key,value){
    let a=0,b=list.length;
    while(a<b){
      const mid=(a+b)>>1;
      if(key(list[mid]) < value) a=mid+1;
      else b=mid;
    }
    return a;
  }
  const lowerFrame = (map,i) => lower(map,x=>x,i);
  // Sync on the recorded image index. Keep relative position within a still
  // hold, so switching between lengths midway through a rebuild feels stable.
  function translate(map,length){
    const old=index(), image=frames[old];
    // A long hold can contain two chapter openings. Preserve an exact
    // chapter stop across cuts when both openings show the same grab.
    const chapter=film.chapters[cut].findIndex(([frame])=>frame===old);
    if(chapter!==-1){
      const start=film.chapters[length][chapter][0];
      if(map[start]===image) return start;
    }
    const lo=lowerFrame(frames,image), stop=lowerFrame(frames,image+1);
    const next=lowerFrame(map,image), end=lowerFrame(map,image+1);
    return Math.min(map.length-1,next+Math.floor((old-lo)*(end-next)/(stop-lo)));
  }
  function labelState(){
    const paused=video.paused || video.ended, name=paused?(video.ended?'Replay':'Play'):'Pause';
    $('play').setAttribute('aria-label',name);
    $('play').querySelector('path').setAttribute('d',paused?'M7 4l13 8L7 20Z':'M6 4h4v16H6zM14 4h4v16h-4z');
    $('start').hidden=!paused || !!video.error || (video.currentTime>0 && !video.ended);
  }
  function focusCursor(frame,snap){
    if(!magnify) return;
    const track=film.positions;
    const at=lower(track,pt=>pt[0],frames[frame]+1);
    const point=at ? track[at-1] : [0,960,540];
    const a=snap || reduced.matches || video.paused ? 1 : 0.25;
    const [left,top,width]=cut==='Zoom'?film.crops[frame]:[0,0,1920];
    cx+=(limit((point[1]-left)/width,0,1)-cx)*a;
    cy+=(limit((point[2]-top)/(width*9/16),0,1)-cy)*a;
    const z=1.85;
    const offset=c=>limit(0.5-z*c,1-z,0)*100;
    video.style.transform='translate('+offset(cx)+'%,'+offset(cy)+'%) scale('+z+')';
  }
  // A change of speed or crop can repeat the same grab for a different duration.
  // Jump to the first retained image inside this down/up interval in this cut.
  let pressed;
  function updatePress(f){
    const row=lower(film.inputs,item=>item.frames[cut],f+1)-1;
    if(pressed===row) return;
    pressed=row;
    $('inputList').value=String(row);
    $('previousInput').setAttribute('aria-disabled',String(row<=0));
    $('nextInput').setAttribute('aria-disabled',String(row===film.inputs.length-1));
    const event=film.inputs[row];
    const centis=event?Math.round(event.time*100):0;
    const clock=event?stamp(centis/100)+'.'+padded(centis%100):'—';
    $('recordTime').textContent='Source '+clock;
    $('pressDetail').textContent=event?padded(row+1)+' / '+padded(film.inputs.length)+' · Source '+clock:'Recorded input';
    $('pressName').textContent=event?event.label:'Jump to a press…';
  }
  function inspectPress(row){
    const input=film.inputs[row];
    if(!input) return;
    startOnReady=false;
    $('invalidPress').hidden=true;
    video.pause();
    openFrame(input.frames[cut]);
    updatePress(input.frames[cut]);
  }
  function loadInputs(){
    pressed=null;
    const start=new Option('Jump to a press…','-1');
    start.disabled=true;
    $('inputList').replaceChildren(start);
    film.inputs.forEach((item,i)=>{
      const choice=new Option(padded(i+1)+' / '+padded(film.inputs.length)+'   ·   '+item.label,String(i));
      $('inputList').append(choice);
    });
  }
  $('previousInput').onclick=()=>inspectPress(pressed-1);
  $('nextInput').onclick=()=>inspectPress(pressed+1);
  function pausePicker(){
    startOnReady=false;
    video.pause();
  }
  $('inputList').addEventListener('pointerdown',pausePicker);
  $('inputList').addEventListener('keydown',e=>{if(e.key!=='Tab') pausePicker();});
  $('inputList').onchange=()=>inspectPress(Number($('inputList').value));
  function tick(snap=false){
    const f=index(), end=Math.round(frames.length/60), elapsed=video.ended?end:f/60;
    const i=Math.max(0,lower(chapters,c=>c.frame,f+1)-1);
    if(i!==active){
      active=i;
      $('position').textContent=padded(i+1)+' / '+padded(chapters.length);
      chapters.forEach((item,j)=>item.button.setAttribute('aria-current',String(i===j)));
    }
    $('seek').value=f;
    const text=stamp(elapsed)+' / '+stamp(end);
    if($('clock').textContent!==text){
      $('clock').textContent=text;
      $('seek').setAttribute('aria-valuetext',text);
    }
    updatePress(f);
    focusCursor(f,snap);
  }
  function openFrame(f){
    f=limit(f,0,frames.length-1);
    if(video.readyState<1 || pending!=null) pending=f;
    else video.currentTime=(f+0.1)/60;
    tick(true);
  }
  function play(){
    video.play().catch(e=>{ if(e.name!=='AbortError') labelState(); });
  }
  function toggle(){if(video.paused) play(); else video.pause();}
  function info(text){
    const node=document.createElement('span');
    node.textContent=text;
    return node;
  }
  function show(id,length,autoplay,reset=false){
    const mark=++token, next=films[id];
    if(!next.cuts[length]) length='18s';
    const map=next.cuts[length];
    const target=(!reset && next===film && !video.ended)?translate(map,length):0;
    video.pause();
    film=next; cut=length; frames=map;
    active=-1; pending=target; startOnReady=autoplay;
    loadInputs();
    const stem='Speedpaints/'+film.name+'/'+film.name;
    const prefix='Speedpaints/'+film.name+'/Proof/';
    $('error').hidden=true;
    $('invalidPress').hidden=true;
    const mill=film.name==='Mill', bearing=film.name==='Bearing';
    const counterpart=mill?'Plate44':film.name==='Plate44'?'Mill':null;
    const downloads=films.find(item=>item.name===film.model).documents;
    function documentLink(id,ext){
      const link=$(id);
      link.hidden=!downloads[ext];
      if(link.hidden){
        link.removeAttribute('href');
        link.removeAttribute('download');
        return;
      }
      link.download=film.model+'.'+ext;
      link.href='data:application/octet-stream;base64,'+downloads[ext];
    }
    const pair=films.findIndex(other=>
      other.name===counterpart && other.model===film.model && other.step===film.step);
    $('paired').hidden=pair<0;
    $('paired').textContent=mill?'Watch this plate being drawn →':'Check this plate in Virtual Mill →';
    $('paired').onclick=pair<0?null:()=>{
      show(pair,cut,true,true);
      tabs[pair].focus({preventScroll:true});
      $('player').scrollIntoView({block:'nearest'});
    };
    $('source').textContent=mill?'Recorded in QCAM Native.':
      'Recorded in QCAM Create'+(film.version?' '+film.version:'')+'.';
    $('sequence').textContent=mill?'Mill sequence':'Build sequence';
    $('name').textContent=film.title;
    document.title=film.title+' · QCAM';
    $('story').textContent=film.story;
    const close=cut==='Zoom';
    video.setAttribute('aria-label',film.title+', '+(close?'19.8 second close-up':cut==='Full'?'real time':cut));
    $('meta').replaceChildren(info(film.dimensions),info(mill?'0.25 mm grid':film.features+' features'),info(film.presses+' presses'));
    documentLink('design','qdesign');
    documentLink('step','step');
    documentLink('comparison','qcompare');
    $('original').href=stem+'-Full.mp4';
    $('direct').href=close?'QCAM-Bearing.mp4':stem+'-'+cut+'.mp4';
    $('digest').textContent=film.step;
    $('comparison-check').hidden=!bearing;
    $('comparison-digest').textContent=film.comparison??'';
    $('proof').textContent='The 18 and 54 second edits vary the speed. The 54 second and real-time films retain all '+(film.cuts.Full.at(-1)+1).toLocaleString('en-US')+' distinct capture events. Open the editable file in QCAM Create or use the STEP file in another CAD package.'+
      (film.name==='Plate44'?' The opening preview uses nominal geometry. No machine ran.':'');
    if(mill) $('proof').textContent+=' This separate app reads the identical STEP bytes. The input is an offline QA path. It estimates final stock at sample centres and leaves the paused event unchanged. No machine was connected.';
    if(bearing) $('proof').textContent+=' The recording reopens the saved comparison with both seven-feature histories. The corrected side matches the downloadable editable design and STEP.';
    $('proof').textContent+=' Each numbered press pauses on the recorded control. The source time is measured from the start of the original recording. With focus on the video use [ or ] to move by one press.';
    if(close) $('proof').textContent+=' This 19.8 second edit zooms in on the original controls. Every recorded mouse press stays visible. Switch to Real time for the full view.';
    $('evidence').replaceChildren();
    const links=[['Recording log', 'Session.json'],['Frame map',close?'../../../Proof/Bearing/Edit.json':film.name+'-'+cut+'.json'],['Input script','Record.py']];
    if(mill) links.push(['Gestures','plate44_gestures.py']);
    if(film.name==='Plate44') links.push(['Stock study','../Plate-stock.json']);
    if(bearing) links.push(['Bundle version','Info.plist']);
    for(const [title,url] of links){
      const a=document.createElement('a');
      a.href=prefix+url; a.textContent=title; a.target='_blank'; a.rel='noopener';
      $('evidence').append(a);
    }
    tabs.forEach((btn,i)=>btn.setAttribute('aria-pressed',String(id===i)));
    lengths.forEach(btn=>{
      btn.hidden=!film.cuts[btn.dataset.cut];
      btn.setAttribute('aria-pressed',String(cut===btn.dataset.cut));
    });
    $('seek').max=frames.length-1;
    $('chapterList').replaceChildren();
    chapters=film.chapters[cut].map(([frame,title])=>{
      const button=document.createElement('button');
      button.className='row';
      const time=info((cut==='18s'||close)?(frame/60).toFixed(1)+'s':stamp(frame/60));
      time.className='t';
      button.append(time,info(title));
      button.addEventListener('click',()=>{openFrame(frame);play();});
      $('chapterList').append(button);
      return {frame,button};
    });
    video.onloadedmetadata=()=>{
      if(mark!==token) return;
      const part=pending ?? 0;
      pending=null;
      if(part) openFrame(part);
      else tick(true);
      if(startOnReady) play();
    };
    video.src=$('direct').href;
    video.load();
    tick(true);
    labelState();
  }
  $('parts').classList.toggle('six',films.length===6);
  films.forEach((item,i)=>{
    const button=document.createElement('button');
    button.textContent=item.name==='Plate44'?'Plate':item.name;
    button.title=item.title;
    button.addEventListener('click',()=>show(i,cut,true,true));
    $('parts').append(button);
    tabs.push(button);
  });
  lengths.forEach(button=>button.addEventListener('click',()=>{
    if(cut!==button.dataset.cut) show(films.indexOf(film),button.dataset.cut,!video.paused);
  }));
  $('play').onclick=toggle;
  $('screen').onclick=toggle;
  $('seek').oninput=()=>openFrame(Number($('seek').value));
  $('lens').onclick=()=>{
    magnify=!magnify;
    $('lens').setAttribute('aria-pressed',String(magnify));
    if(!magnify) video.style.transform='none';
    tick(true);
  };
  $('full').onclick=async()=>{
    try{
      if(document.fullscreenElement) await document.exitFullscreen();
      else if($('player').requestFullscreen) await $('player').requestFullscreen();
      else if(video.webkitEnterFullscreen) video.webkitEnterFullscreen();
    } catch { $('full').hidden=true; }
  };
  if(!document.fullscreenEnabled && !video.webkitEnterFullscreen) $('full').hidden=true;
  document.addEventListener('fullscreenchange',()=>{
    $('full').setAttribute('aria-label',document.fullscreenElement?'Exit full screen':'Full screen');
  });
  function clock(){
    tick();
    if(!video.paused && !video.ended) running=requestAnimationFrame(clock);
  }
  video.addEventListener('play',()=>{
    labelState();
    cancelAnimationFrame(running);
    clock();
  });
  for(const key of ['pause','ended','seeked','loadeddata']){
    video.addEventListener(key,()=>{tick(true);labelState();});
  }
  video.addEventListener('error',()=>{ $('error').hidden=false;labelState(); });
  document.addEventListener('keydown',e=>{
    if(e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
    if(e.target.closest('button, input, a, summary, select')) return;
    if(e.key===' ' || e.key.toLowerCase()==='k') toggle();
    else if(e.key==='ArrowLeft' || e.key==='ArrowRight') openFrame(index()+(e.key==='ArrowRight'?1:-1)*(e.shiftKey?1:60));
    else if(e.key==='[' || e.key===']') inspectPress(pressed+(e.key===']'?1:-1));
    else if(e.key.toLowerCase()==='z') $('lens').click();
    else if(e.key.toLowerCase()==='f') $('full').click();
    else return;
    e.preventDefault();
  });
  // Links can point to a specific captured mouse-down event, in any edit.
  // Use the control's ordinal in this recording, never an arbitrary timestamp.
  function route(){
    const code=location.hash.slice(1).toLowerCase();
    const take=films.findIndex(f=>f.name==='Bearing' && ['0.4.0','0.4.1'].includes(f.version) && f.cuts.Zoom);
    if(!code && take>=0){
      show(take,'Zoom',!reduced.matches);
      return;
    }
    // Keep a malformed ordinal on the requested recording when possible.
    // An invalid deep link must not autoplay a different demonstration.
    const match=/^([a-z0-9]+)(?:-(zoom|18s|54s|full))?(?:\/(.*))?$/.exec(code);
    const id=match?films.findIndex(f=>f.name.toLowerCase()===match[1]):-1;
    if(id<0){
      show(0,'18s',!code && !reduced.matches,true);
      $('invalidPress').hidden=!code;
      return;
    }
    const length={'zoom':'Zoom','full':'Full','54s':'54s','18s':'18s'}[match[2]]??'18s';
    const selected=match[3]!==undefined;
    const ordinal=selected && /^[1-9]\d{0,3}$/.test(match[3])?Number(match[3])-1:-1;
    const valid=!!films[id].cuts[length] && (!selected || !!films[id].inputs[ordinal]);
    show(id,length,valid && !selected && !reduced.matches,true);
    if(!valid) $('invalidPress').hidden=false;
    else if(selected) inspectPress(ordinal);
  }
  window.addEventListener('hashchange',route);
  route();
})();
