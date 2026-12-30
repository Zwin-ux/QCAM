'use strict';
// node tests/watch.cjs /path/to/Watch.html NEW_DIRECTORY
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const assert = require('node:assert/strict');
const {pathToFileURL} = require('node:url');
const {createHash} = require('node:crypto');
const {chromium} = require('playwright');

(async () => {
  const [, , file, output] = process.argv;
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'qcam-film-'));
  fs.mkdirSync(output,{mode:0o700});
  let browser;
  try {
    browser=await chromium.launch({
      channel:'chrome', headless:true,
      env:{HOME:profile, TMPDIR:profile, PATH:'/usr/bin:/bin:/usr/sbin:/sbin',LANG:'en_US.UTF-8'},
      args:['--disable-background-networking','--disable-sync','--disable-component-update',
        '--disable-notifications','--host-resolver-rules=MAP * ~NOTFOUND']
    });
    const url=pathToFileURL(path.resolve(file)).href;
    const context=await browser.newContext({offline:true, reducedMotion:'reduce'});
    const page=await context.newPage();
    const errors=[];
    const hash=file=>createHash('sha256').update(fs.readFileSync(file)).digest('hex');
    page.on('console',m=>{if(m.type()==='error'){errors.push(m.text());console.error(m.text());}});
    page.on('pageerror',e=>{errors.push(String(e));console.error(e);});
    page.on('request',r=>{if(!r.url().startsWith('file:')) errors.push(r.url());});
    const $=id=>page.locator(id);
    const v=$('video');
    page.setDefaultTimeout(8000);
    const ready=async suffix=>page.waitForFunction(name=>{
      const m=document.querySelector('video');
      return m.currentSrc.endsWith(name+'.mp4') && m.readyState>=2 && !m.seeking && !m.error;
    },suffix);
    async function shot(tag,surface=page){
      const {width,height}=surface.viewportSize();
      const settle=async()=>surface.evaluate(async()=>{
        await document.fonts.ready;
        await new Promise(ok=>requestAnimationFrame(()=>requestAnimationFrame(ok)));
      });
      await surface.evaluate(()=>window.scrollTo(0,0));
      await settle();
      assert.equal(await surface.locator('header').count(),1);
      assert.equal(await surface.locator('#player').count(),1);
      const pixels=await surface.evaluate(()=>document.documentElement.scrollHeight);
      const snap=suffix=>surface.screenshot({path:path.join(output,tag+suffix+'.png')});
      if(pixels>height){
        // Check real scrolling first. A stitched Chrome capture of a paused
        // hardware video can repeat the first viewport in subsequent tiles.
        await snap('-top');
        await surface.evaluate(()=>window.scrollTo(0,document.documentElement.scrollHeight));
        await settle();
        assert.ok(await surface.evaluate(()=>scrollY>0 &&
          document.querySelector('summary').getBoundingClientRect().bottom<=innerHeight+1));
        await snap('-bottom');
        await surface.evaluate(()=>window.scrollTo(0,0));
        await surface.setViewportSize({width,height:pixels});
        await settle();
      }
      await snap('');
      if(pixels>height){
        await surface.setViewportSize({width,height});
        await settle();
      }
    }
    async function visible(){
      assert.equal(await $('#error').isVisible(),false);
      assert.deepEqual(await page.evaluate(()=>[...document.querySelectorAll('button, .toolbar, .inputs, h1, #meta, .bar, main, aside, #documents a')].filter(el=>
        el.offsetWidth>0 && (el.scrollWidth>el.clientWidth+1 || el.getBoundingClientRect().right>innerWidth+1))
        .map(el=>el.id||el.textContent)),[]);
    }
    const session = name=>JSON.parse(fs.readFileSync(path.join(path.dirname(file),'Speedpaints',name,'Proof','Session.json'),'utf-8'));
    const shown = () => v.evaluate(o=>Math.floor(o.currentTime*60+.0001));
    async function inspectInputs(name,cut){
      const m=session(name), presses=m.events.filter(e=>e[1]==='down');
      const film=await page.evaluate(key=>JSON.parse(document.querySelector('#films').textContent).find(item=>item.name===key),name);
      const suffix=cut==='Zoom'?'QCAM-Bearing':name+'-'+cut;
      assert.equal(await $('#inputList option').count(),presses.length+1);
      const ups=m.events.filter(e=>e[1]==='up');
      for(const [k,item] of film.inputs.entries()){
        assert.equal(item.time,presses[k][0]);
        for(const [length,offset] of Object.entries(item.frames)){
          const ids=film.cuts[length];
          const time=m.frames[ids[offset]][0];
          assert.ok(time>=item.time && time<ups[k][0]);
          if(offset>0) assert.ok(m.frames[ids[offset-1]][0]<item.time);
        }
      }
      const confirm=async i=>{
        await ready(suffix);
        assert.equal(await v.evaluate(o=>o.paused),true);
        const frame=await shown();
        assert.equal(frame,film.inputs[i].frames[cut]);
        const capture=film.cuts[cut][frame];
        const up=m.events.find(e=>e[1]==='up'&&e[0]>presses[i][0]);
        assert.ok(m.frames[capture][0]>=presses[i][0]&&m.frames[capture][0]<up[0]);
        assert.equal(await $('#inputList').inputValue(),String(i));
        assert.equal(await $('#pressName').textContent(),film.inputs[i].label);
        assert.ok((await $('#pressDetail').textContent()).endsWith(await $('#recordTime').textContent()));
      };
      const j=name==='Bearing'&&m.measurement?presses.findIndex(e=>e[4]==='Signed U position in mm'):4;
      await $('#inputList').selectOption(String(j));
      await confirm(j);
      await v.press(']');
      await confirm(j+1);
      await $('#previousInput').click();
      await confirm(j);
      await v.press('[');
      await confirm(j-1);
      await $('#nextInput').click();
      await confirm(j);
      await visible();
      assert.match(await $('#recordTime').textContent(),/^Source \d+:\d\d\.\d\d$/);
      await $('#inputList').selectOption('0');
      assert.equal(await $('#previousInput').isDisabled(),true);
      await v.press('[');
      await confirm(0);
      await $('#inputList').selectOption(String(presses.length-1));
      assert.equal(await $('#nextInput').isDisabled(),true);
      await v.press(']');
      await confirm(presses.length-1);
      await $('#seek').fill('0');
      await ready(suffix);
      assert.equal(await $('#inputList').inputValue(),'-1');
      await $('#nextInput').click();
      await confirm(0);
      if(name==='Bearing' && cut==='Zoom'){
        await $('#inputList').selectOption(String(j));
        await confirm(j);
        const i=film.cuts.Zoom[await shown()];
        await $('[data-cut="Full"]').click();
        await ready('Bearing-Full');
        assert.equal(film.cuts.Full[await shown()],i);
        assert.equal(await $('#inputList').inputValue(),String(j));
        await $('[data-cut="Zoom"]').click();
        await ready('QCAM-Bearing');
        assert.equal(film.cuts.Zoom[await shown()],i);
      }
      console.log('PASS press controls',name,cut,presses.length);
    }
    await page.setViewportSize({width:1440,height:900});
    await page.goto(url);
    const hasSeat=fs.existsSync(path.join(path.dirname(file),'Speedpaints','Bearing'));
    const measured=hasSeat && !!session('Bearing').measurement;
    const pocketEdit=measured && session('Bearing').events.some(e=>e[1]==='down' && e[4]==='Edit pocket start in revision B · Step 04');
    if(measured && fs.existsSync(path.join(path.dirname(file),'QCAM-Bearing.mp4'))){
      await ready('QCAM-Bearing');
      assert.equal(await v.evaluate(el=>el.paused),true);
    }
    if(hasSeat){
      for(const bad of ['0','0003','','1/2','10000','-1']){
        await page.goto(url+'#Bearing-full/'+bad);
        await ready('Bearing-Full');
        assert.ok(await $('#invalidPress').isVisible());
        assert.ok(await v.evaluate(el=>el.paused));
      }
      await page.goto(url+'#Bearing-full/9999');
      await ready('Bearing-Full');
      assert.ok(await $('#invalidPress').isVisible());
      if(pocketEdit && fs.existsSync(path.join(path.dirname(file),'QCAM-Bearing.mp4'))){
        for(const [ordinal,caption] of [[45,'Edit pocket start'],[46,'Keep depth at 5 mm']]){
          await page.goto(url+'#Bearing-zoom/'+ordinal);
          await ready('QCAM-Bearing');
          await page.waitForFunction(n=>document.querySelector('#inputList').value===String(n-1) &&
            !document.querySelector('video').seeking,ordinal);
          assert.ok((await $('#inputList option:checked').textContent()).includes(caption));
          assert.ok((await $('#story').textContent()).includes('At X = +22.5 mm in the XZ section'));
          assert.equal(await v.evaluate(el=>el.paused),true);
          assert.equal(await $('#invalidPress').isVisible(),false);
        }
      }
      await page.goto(url+'#Bearing-full/46');
      await ready('Bearing-Full');
      await page.waitForFunction(()=>document.querySelector('#inputList').value==='45' && !document.querySelector('video').seeking);
      assert.equal(await v.evaluate(el=>el.paused),true);
      assert.equal(await $('#invalidPress').isVisible(),false);
      assert.match(await $('#inputList option:checked').textContent(),pocketEdit?/Keep depth at 5 mm/:/Start Z/);
      if(measured){
        await page.goto(url+'#Bearing-full/51');
        await page.waitForFunction(()=>document.querySelector('#inputList').value==='50' && !document.querySelector('video').seeking);
        assert.match(await $('#inputList option:checked').textContent(),/Signed U/);
        assert.equal(await v.evaluate(el=>el.paused),true);
      }
    }
    await page.goto(url+'#Carrier');
    await ready('Carrier-18s');
    assert.equal(await v.evaluate(el=>el.paused),true);
    const names=['Carrier','Clevis','Optics','Plate44'];
    const extended=fs.existsSync(path.join(path.dirname(file),'Speedpaints','Mill'));
    if(extended) names.push('Mill');
    const bearing=fs.existsSync(path.join(path.dirname(file),'Speedpaints','Bearing'));
    if(bearing) names.push('Bearing');
    const closeup=bearing && fs.existsSync(path.join(path.dirname(file),'QCAM-Bearing.mp4'));
    assert.equal(await $('#parts button').count(),names.length);
    for(const name of names){
      await $('#parts button').nth(names.indexOf(name)).click();
      await ready(name+'-18s');
      await page.waitForFunction(()=>document.querySelector('video').currentTime>.1);
      await $('#play').click();
      assert.equal(await v.evaluate(el=>el.paused),true);
      const capture=()=>page.evaluate(()=>{
        const film=JSON.parse(document.querySelector('#films').textContent).find(f=>f.title===document.querySelector('h1').textContent);
        const f=document.querySelector('video').currentTime;
        const cut=document.querySelector('.cuts button[aria-pressed=true]').dataset.cut;
        return film.cuts[cut][Math.floor(f*60+0.0001)];
      });
      await inspectInputs(name,'18s');
      await $('#seek').fill('716');
      await ready(name+'-18s');
      const image=await capture();
      const hasCloseup=name==='Bearing'&&closeup;
      assert.equal(await $('[data-cut="Zoom"]').isVisible(),hasCloseup);
      for(const length of hasCloseup?['Zoom','54s','Full','18s']:['54s','Full','18s']){
        await $('[data-cut="'+length+'"]').click();
        await ready(length==='Zoom'?'QCAM-Bearing':name+'-'+length);
        assert.equal(await v.evaluate(el=>el.paused),true);
        assert.equal(await capture(),image);
        await visible();
      }
      const model=name==='Mill'?'Plate44':name;
      const documents=path.join(path.dirname(file),'Speedpaints',model);
      const original=await $('#original').getAttribute('href');
      assert.ok(original.endsWith(name+'-Full.mp4'));
      assert.ok(fs.statSync(path.resolve(path.dirname(file),original)).isFile());
      assert.equal(await $('#original').getAttribute('target'),'_blank');
      const downloadFile=async(id,ext,keyboard)=>{
        const source=page.url();
        const button=$('#'+id);
        const filename=model+ext;
        assert.equal(await button.getAttribute('download'),filename);
        const [download]=await Promise.all([page.waitForEvent('download'),
          keyboard?button.press('Enter'):button.click()]);
        assert.equal(download.suggestedFilename(),filename);
        assert.equal(hash(await download.path()),hash(path.join(documents,filename)));
        assert.equal(page.url(),source);
        assert.equal(await capture(),image);
      };
      await downloadFile('design','.qdesign',true);
      await downloadFile('step','.step',false);
      assert.equal(await $('#paired').isVisible(),extended && ['Plate44','Mill'].includes(name));
      assert.equal(await $('#comparison').isVisible(),name==='Bearing');
      if(name==='Bearing'){
        const measured=Boolean(session(name).measurement);
        assert.equal(await $('#source').textContent(),'Recorded in QCAM Create '+(pocketEdit?'0.4.1.':measured?'0.4.0.':'0.3.0.'));
        assert.equal((await $('#chapterList').textContent()).includes('+22.5 mm'),measured);
        assert.match(await $('#story').textContent(),/Z22 to Z23.*706\.858 mm³/);
        assert.match(await $('#chapterList').textContent(),pocketEdit? /Edit pocket start.*Reopen the saved comparison/ : /Edit step 04.*Reopen the saved comparison/);
        const pairPath=path.join(documents,'Bearing.qcompare');
        assert.equal(await $('#comparison-digest').textContent(),hash(pairPath));
        const pair=JSON.parse(fs.readFileSync(pairPath,'utf8'));
        assert.equal(pair.before.design.features[3].z,22);
        assert.equal(pair.after.design.features[3].z,23);
        assert.equal(pair.after.step_sha256,await $('#digest').textContent());
        assert.equal(pair.after.design_sha256,hash(path.join(documents,'Bearing.qdesign')));
        await downloadFile('comparison','.qcompare',true);
        await $('summary').click();
        const proof=$('#evidence a').filter({hasText:'Bundle version'});
        assert.equal(await proof.getAttribute('href'),'Speedpaints/Bearing/Proof/Info.plist');
        await $('summary').click();
      } else {
        assert.equal(await $('#comparison').getAttribute('href'),null);
        assert.equal(await $('#comparison-digest').textContent(),'');
      }
      if(name==='Mill'){
        assert.match(await $('#source').textContent(),/QCAM Native/);
        assert.match(await $('#story').textContent(),/640 mm³.*896 mm³.*no missing stock/);
        assert.match(await $('#chapterList').textContent(),/Locate uncut slot ends/);
        assert.equal(await $('#digest').textContent(),
          hash(path.join(path.dirname(file),'Speedpaints','Plate44','Plate44.step')));
      }
      const chapter=$('#chapterList button').nth(4);
      await chapter.click();
      await page.waitForFunction(()=>!document.querySelector('video').seeking && !document.querySelector('video').paused);
      await v.press('Space');
      assert.equal(await v.evaluate(el=>el.paused),true);
      assert.equal(await chapter.getAttribute('aria-current'),'true');
      const f=await v.evaluate(el=>el.currentTime);
      await v.press('Shift+ArrowRight');
      await ready(name+'-18s');
      assert.ok(Math.abs(await v.evaluate(el=>el.currentTime)-f-1/60)<.017);
      await v.press('z');
      assert.equal(await $('#lens').getAttribute('aria-pressed'),'true');
      assert.ok((await v.evaluate(el=>el.style.transform)).includes('scale('));
      await v.press('z');
      assert.equal(await v.evaluate(el=>el.style.transform),'none');
      console.log('PASS',name,'playback, tracked cut switch, chapters, controls, links');
    }
    if(extended){
      await $('#parts button').nth(names.indexOf('Mill')).click();
      await ready('Mill-18s');
      for (const [name,tab] of [['Plate44','Plate'],['Mill','Mill']]){
        await $('#paired').press('Enter');
        await ready(name+'-18s');
        assert.equal(await $('#parts button:focus').textContent(),tab);
      }
      await page.goto(url+'#Mill');
      await page.reload();
      await ready('Mill-18s');
      const last=$('#chapterList button').last();
      assert.match(await last.textContent(),/17\.6sReturn to the plate/);
      await last.click();
      await page.waitForFunction(()=>document.querySelector('video').ended);
      assert.equal(await last.getAttribute('aria-current'),'true');
      await $('#seek').fill('953');
      await ready('Mill-18s');
      for(const [width,height] of [[1440,900],[1024,680],[736,812],[390,844],[320,568]]){
        await page.setViewportSize({width,height});
        await visible();
        await shot(width+'-mill');
      }
      console.log('PASS same STEP across both apps, keyboard round trip and direct Mill link');
    }
    if(closeup){
      await page.goto(url+'#Bearing-zoom');
      await page.reload();
      await ready('QCAM-Bearing');
      assert.equal(await v.evaluate(el=>el.paused),true);
      await inspectInputs('Bearing','Zoom');
      if(session('Bearing').measurement){
        const receipt=await page.evaluate(()=>JSON.parse(document.querySelector('#films').textContent).find(f=>f.name==='Bearing'));
        for(const chapter of [6,7,8,9]){
          const stop=receipt.chapters.Zoom[chapter][0],quick=receipt.chapters['18s'][chapter][0];
          await $('#seek').fill(String(stop));
          await ready('QCAM-Bearing');
          assert.equal(await shown(),stop);
          await $('[data-cut="18s"]').click();
          await ready('Bearing-18s');
          assert.equal(await shown(),quick);
          await $('[data-cut="Zoom"]').click();
          await ready('QCAM-Bearing');
          assert.equal(await shown(),stop);
          assert.equal(await $('#chapterList button').nth(chapter).getAttribute('aria-current'),'true');
        }
        const item=await $('#inputList option').filter({hasText:'Signed U position in mm'}).getAttribute('value');
        await $('#inputList').selectOption(item);
        await ready('QCAM-Bearing');
        for(const width of [1440,1024,390,320]){
          await page.setViewportSize({width,height:width>768?680:700});
          await visible();
          if(await $('#pressReadout').isVisible()){
            assert.equal(await $('#pressName').textContent(),'Signed U position in mm');
            const clicks=session('Bearing').events.filter(e=>e[1]==='down');
            assert.equal(clicks.length,85);
            assert.equal(clicks[50][4],'Signed U position in mm');
            const cs=Math.round(100*clicks[50][0]);
            const pad=value=>String(value).padStart(2,'0');
            const when=Math.floor(cs/6000)+':'+pad(Math.floor(cs/100)%60)+'.'+pad(cs%100);
            assert.equal(await $('#pressDetail').textContent(),'51 / 85 · Source '+when);
            await $('#inputList').focus();
            assert.equal(await $('.pressChoice').evaluate(el=>getComputedStyle(el).outlineStyle),'solid');
            const fit=await page.evaluate(()=>{
              const span=document.querySelector('#pressName'), total=document.querySelector('#pressDetail');
              const before=span.textContent;
              const height=document.querySelector('.inputs').clientHeight;
              try {
                const labels=JSON.parse(document.querySelector('#films').textContent).flatMap(item=>item.inputs.map(e=>e.label));
                return labels.filter(label=>{
                  span.textContent=label;
                  return span.clientWidth<span.scrollWidth || total.clientWidth<total.scrollWidth ||
                    document.querySelector('.inputs').clientHeight!==height;
                });
              }finally{span.textContent=before;}
            });
            assert.deepEqual(fit,[]);
            await v.focus();
          }
          await shot(width+'-press');
        }
      }
      await $('#seek').fill('480');
      await ready('QCAM-Bearing');
      assert.equal(await $('[data-cut="Zoom"]').getAttribute('aria-pressed'),'true');
      assert.equal(await $('video').getAttribute('aria-label'),'Bearing seat, 19.8 second close-up');
      const [fullRecording]=await Promise.all([page.waitForEvent('popup'),$('#original').click()]);
      await fullRecording.waitForURL('**/Bearing-Full.mp4');
      await fullRecording.close();
      assert.equal(await v.evaluate(el=>Math.floor(el.currentTime*60+.0001)),480);
      await $('summary').click();
      assert.match(await $('#proof').textContent(),/Every recorded mouse press/);
      assert.ok(fs.existsSync(path.resolve(path.dirname(file),await $('#evidence a').filter({hasText:'Frame map'}).getAttribute('href'))));
      await $('summary').click();
      await v.press('z');
      assert.equal(await $('#lens').getAttribute('aria-pressed'),'true');
      await v.press('z');
      for(const width of [1440,1201,1200,1024,951,950,768,736,735,501,500,411,410,390,375,350,320]){
        await page.setViewportSize({width,height:width>768?780:700});
        await visible();
        if([1024,390,320].includes(width)) await shot(width+'-closeup');
      }
      await $('[data-cut="Full"]').press('Enter');
      await ready('Bearing-Full');
      const frameNo=await v.evaluate(el=>Math.floor(60*el.currentTime+.0001));
      const film=await page.evaluate(()=>{
        const item=JSON.parse(document.querySelector('#films').textContent).find(f=>f.name==='Bearing');
        return item.cuts;
      });
      assert.equal(film.Full[frameNo],film.Zoom[480]);
      await $('[data-cut="Zoom"]').click();
      await ready('QCAM-Bearing');
      await $('#parts button').first().click();
      await ready('Carrier-18s');
      assert.equal(await $('[data-cut="Zoom"]').isVisible(),false);
      console.log('PASS close-up, 17 widths, focused frame, full-take match and film switch');
    }
    if(bearing){
      await page.goto(url+'#Bearing');
      await page.reload();
      await ready('Bearing-18s');
      const equal=$('#chapterList button').filter({hasText:'Compare equal added and removed volumes'});
      await equal.press('Enter');
      await page.waitForFunction(()=>!document.querySelector('video').seeking && !document.querySelector('video').paused);
      await v.press('Space');
      assert.equal(await equal.getAttribute('aria-current'),'true');
      for(const [width,height] of [[1440,900],[1024,680],[390,844],[320,568]]){
        await page.setViewportSize({width,height});
        await visible();
        if(extended && width<=390){
          const rows=await $('#parts button').evaluateAll(buttons=>buttons.map(b=>b.getBoundingClientRect().top));
          assert.equal(new Set(rows.slice(0,3)).size,1);
          assert.equal(new Set(rows.slice(3)).size,1);
          assert.ok(rows[3]>rows[0]);
        }
        await shot(width+'-bearing');
      }
      console.log('PASS Bearing file, paired histories, provenance, direct link and layout');
    }
    await page.goto(url+'#Carrier');
    await page.reload();
    await ready('Carrier-18s');
    await $('#seek').fill('824');
    await ready('Carrier-18s');
    for(const [width,height] of [[1440,900],[1024,680],[768,920],[390,844],[320,568]]){
      await page.setViewportSize({width,height});
      await visible();
      await shot(width+'-design');
    }
    await page.setViewportSize({width:1440,height:900});
    await $('#lens').click();
    await $('#seek').fill('689');
    await ready('Carrier-18s');
    await shot('follow');
    await $('#lens').click();
    await $('summary').click();
    await shot('proof');
    await $('#full').click();
    await page.waitForFunction(()=>document.fullscreenElement!==null);
    await $('#full').click();
    await page.waitForFunction(()=>document.fullscreenElement===null);
    await context.close();
    const mobile=await browser.newContext({isMobile:true,hasTouch:true,viewport:{width:390,height:844},offline:true});
    const m=await mobile.newPage();
    m.on('pageerror',e=>errors.push(String(e)));
    m.setDefaultTimeout(8000);
    for(const bad of ['Carrier-zoom','Carrier-18s/0','Unknown-18s/1','Carrier-slow/3']){
      await m.goto(url+'#'+bad);
      await m.waitForFunction(()=>document.querySelector('video').readyState>=2&&!document.querySelector('#invalidPress').hidden);
      assert.equal(await m.locator('video').evaluate(el=>el.paused),true);
    }
    await m.goto(url+'#Plate44');
    await m.waitForFunction(()=>document.querySelector('video').currentTime>.08);
    await m.locator('#play').tap();
    await m.locator('[data-cut="Full"]').tap();
    await m.waitForFunction(()=>document.querySelector('video').currentSrc.endsWith('Plate44-Full.mp4'));
    await m.locator('#chapterList button').nth(8).tap();
    await m.waitForFunction(()=>document.querySelector('video').currentTime>46);
    await m.locator('#play').tap();
    assert.equal(await m.locator('video').evaluate(el=>el.paused),true);
    await shot('390-stock',m);
    if(extended){
      await m.locator('#paired').tap();
      await m.waitForFunction(()=>document.querySelector('video').currentSrc.endsWith('Mill-Full.mp4'));
      await m.locator('#chapterList button').nth(10).tap();
      await m.waitForFunction(()=>document.querySelector('video').currentTime>45);
      await m.locator('#play').tap();
      assert.equal(await m.locator('video').evaluate(el=>el.paused),true);
      await shot('390-slot',m);
    }
    if(closeup){
      await m.goto(url+'#Bearing-zoom');
      await m.reload();
      await m.waitForFunction(()=>document.querySelector('video').currentTime>.08);
      await m.locator('#play').tap();
      const mPress=m.locator('#inputList');
      const mNext=m.locator('#nextInput');
      await mNext.tap();
      const now=Number(await mPress.inputValue());
      assert.ok(now>=0);
      await mNext.tap();
      assert.equal(Number(await mPress.inputValue()),now+1);
      assert.ok(await m.locator('#pressReadout').isVisible());
      assert.ok((await m.locator('#inputList option:checked').textContent()).endsWith(await m.locator('#pressName').textContent()));
      await m.locator('#previousInput').tap();
      assert.equal(Number(await mPress.inputValue()),now);
      assert.equal(await m.locator('video').evaluate(el=>el.paused),true);
      await m.locator('#chapterList button').filter({hasText:pocketEdit?'Edit pocket start':'Edit step 04'}).tap();
      await m.waitForFunction(()=>document.querySelector('video').currentTime>8.6);
      await m.locator('#play').tap();
      const [pair]=await Promise.all([m.waitForEvent('download'),m.locator('#comparison').tap()]);
      assert.equal(hash(await pair.path()),hash(path.join(path.dirname(file),'Speedpaints','Bearing','Bearing.qcompare')));
      assert.ok(m.url().endsWith('#Bearing-zoom'));
      await m.locator('[data-cut="Full"]').tap();
      await m.waitForFunction(()=>{
        const v=document.querySelector('video');
        return v.paused && !v.seeking && v.currentSrc.endsWith('Bearing-Full.mp4') && v.currentTime>76;
      });
      await shot('390-replay',m);
      await m.locator('[data-cut="Zoom"]').tap();
      await m.waitForFunction(()=>{
        const v=document.querySelector('video');
        return v.paused && !v.seeking && v.currentSrc.endsWith('QCAM-Bearing.mp4');
      });
      await m.locator('#seek').fill('1170');
      await m.locator('#play').tap();
      await m.waitForFunction(()=>document.querySelector('video').ended);
      assert.equal(await m.locator('#clock').textContent(),'0:20 / 0:20');
      console.log('PASS emulated touch close-up, paired download, seek, clock and replay');
    }
    await mobile.close();
    assert.deepEqual(errors,[]);
    console.log('PASS offline desktop 320–1440, full screen, keyboard, emulated touch and autoplay');
  } finally {
    if(browser) await browser.close();
    fs.rmSync(profile,{recursive:true,force:true});
  }
})().catch(error=>{console.error(error);process.exitCode=1;});
