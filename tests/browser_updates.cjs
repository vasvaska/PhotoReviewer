// Real UI acceptance on generated media, isolated Chrome, and mocked internet map tiles.
const assert=require('node:assert/strict'),fs=require('node:fs/promises'),path=require('node:path');
const {spawn}=require('node:child_process');const {setTimeout:delay}=require('node:timers/promises');

(async()=>{
  const root=path.resolve(__dirname,'..'),output=path.join(root,'demo/qa');await fs.mkdir(output,{recursive:true});
  const server=spawn(process.argv[2]||'python',['tools/updates_demo_server.py'],{cwd:root,windowsHide:true,stdio:['ignore','pipe','pipe']});
  let serverText='',serverErrors='',chrome,ws,failTiles=false,tileRequests=0;
  const errors=[],blocked=[];
  server.stdout.on('data',d=>serverText+=d);server.stderr.on('data',d=>serverErrors+=d);
  try{
    for(let i=0;i<600&&!serverText.includes('\n');i++){if(server.exitCode!==null)throw Error(serverErrors);await delay(100);}
    const fixture=JSON.parse(serverText.split('\n')[0]),base=fixture.url;
    const profile=await fs.mkdtemp(path.join(root,'test-work/chrome-updates-'));
    chrome=spawn('C:/Program Files/Google/Chrome/Application/chrome.exe',['--headless=new','--remote-debugging-port=0','--user-data-dir='+profile,'--no-first-run','--no-default-browser-check','--disable-background-networking','about:blank'],{stdio:'ignore',windowsHide:true});
    let port;for(let i=0;i<100;i++){try{port=(await fs.readFile(path.join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0];break;}catch{await delay(100);}}
    assert.ok(port,'Isolated Chrome did not start');
    const targets=await(await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    ws=new WebSocket(targets.find(t=>t.type==='page').webSocketDebuggerUrl);await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject;});
    let seq=0,dragData=null;const pendingCalls=new Map();
    const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pendingCalls.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});
    const tile='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/2S8AAAAASUVORK5CYII=';
    ws.onmessage=event=>{
      const value=JSON.parse(event.data);
      if(value.id){const task=pendingCalls.get(value.id);pendingCalls.delete(value.id);value.error?task.reject(Error(JSON.stringify(value.error))):task.resolve(value.result);}
      else if(value.method==='Input.dragIntercepted')dragData=value.params.data;
      else if(value.method==='Runtime.exceptionThrown')errors.push(value.params.exceptionDetails.exception?.description||value.params.exceptionDetails.text);
      else if(value.method==='Fetch.requestPaused'){
        const p=value.params,isTile=/^https:\/\/tile\.openstreetmap\.org\/\d+\/\d+\/\d+\.png/.test(p.request.url);
        let method,params;
        if(isTile){tileRequests++;method=failTiles?'Fetch.failRequest':'Fetch.fulfillRequest';params=failTiles?{requestId:p.requestId,errorReason:'InternetDisconnected'}:{requestId:p.requestId,responseCode:200,responseHeaders:[{name:'Content-Type',value:'image/png'},{name:'Cache-Control',value:'max-age=3600'}],body:tile};}
        else if(p.request.url.startsWith(base)){method='Fetch.continueRequest';params={requestId:p.requestId};}
        else{blocked.push(p.request.url);method='Fetch.failRequest';params={requestId:p.requestId,errorReason:'BlockedByClient'};}
        call(method,params).catch(e=>errors.push(e.message));
      }
    };
    const evaluate=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
    const wait=async(expression,attempts=300)=>{for(let i=0;i<attempts;i++){if(await evaluate(`(()=>{try{return Boolean(${expression})}catch{return false}})()`))return;await delay(100);}throw Error('Timed out: '+expression+'\n'+await evaluate('document.body.innerText')+'\n'+errors.join('\n')+'\n'+serverErrors);};
    const waitSelector=selector=>wait('document.querySelector('+JSON.stringify(selector)+')');
    const click=async id=>{await wait('!pending');await evaluate(`document.getElementById(${JSON.stringify(id)}).click()`);await wait('!pending');};
    const clickSelector=async selector=>{await wait('!pending');await evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);await wait('!pending');};
    const screenshot=async name=>{const shot=await call('Page.captureScreenshot',{format:'png'});await fs.writeFile(path.join(output,name+'.png'),Buffer.from(shot.data,'base64'));};
    const reset=async()=>{await evaluate('selected.clear();q.filters={queue:"all"};q.context=false;q.offset=0;syncControls();action(()=>loadWorkspace())');await wait('!pending');};
    await call('Runtime.enable');await call('Page.enable');await call('Fetch.enable',{patterns:[{urlPattern:'*',requestStage:'Request'}]});
    await call('Emulation.setDeviceMetricsOverride',{width:1600,height:1100,deviceScaleFactor:1,mobile:false});
    await call('Page.navigate',{url:base});await wait('state && !pending');
    await evaluate(`document.getElementById('source').value=${JSON.stringify(fixture.source)};document.getElementById('name').value='Timeline review';document.getElementById('projectFolder').value=${JSON.stringify(fixture.project)};document.getElementById('create').requestSubmit()`);
    await wait('state?.job?.state==="completed" && result && !pending',600);await reset();
    assert.equal(await evaluate('result.total'),fixture.total);
    await waitSelector('#timeline [data-year="unknown"]');
    await screenshot('updates-initial-desktop');
    const timelineGeometry=await evaluate('(()=>{const t=document.getElementById("timeline").getBoundingClientRect(),m=document.getElementById("map").getBoundingClientRect();return {timeline:{x:t.x,right:t.right,width:t.width,height:t.height},map:{x:m.x,y:m.y,width:m.width,height:m.height}}})()');
    assert.ok(timelineGeometry.timeline.width>0&&timelineGeometry.timeline.right<=timelineGeometry.map.x+2&&timelineGeometry.timeline.height>150,'Timeline is vertical to the left of the map: '+JSON.stringify(timelineGeometry));
    assert.equal(await evaluate('document.getElementById("media").closest("#filterPopover")===null && document.getElementById("media").getBoundingClientRect().width>0'),true,'Media selector is outside filters');
    await wait('document.getElementById("mapStreets").getAttribute("aria-pressed")==="true"');
    for(let i=0;i<100&&!tileRequests;i++)await delay(100);assert.ok(tileRequests>0,'Online street tiles are requested');
    await click('mapOffline');assert.equal(await evaluate('document.getElementById("mapOffline").getAttribute("aria-pressed")'), 'true');
    await evaluate('map.setView([40.7,-74],12);true');await wait('!pending');
    failTiles=true;await click('mapStreets');await wait('document.getElementById("mapOffline").getAttribute("aria-pressed")==="true"');
    failTiles=false;await click('fitScope');
    await clickSelector('#timeline [data-year="unknown"]');await wait('result.total===1 && !pending');
    assert.equal(await evaluate('result.items.every(p=>!p.values.date)'),true,'Unknown year is a real dated-state filter');
    assert.equal(await evaluate('document.querySelector("[data-clear-filter=year]")===null && document.getElementById("activeFilters").hidden'),true,'Timeline selection does not add a redundant year chip');
    await clickSelector('#timeline [data-year="all"]');await wait('result.total===65 && !pending');
    // A slow request must not swallow the user's next year or block local views.
    await evaluate(`window.__originalApi=api;window.__heldQuery=false;api=async(route,body)=>{if(route==='/api/query'&&!window.__heldQuery){window.__heldQuery=true;await new Promise(resolve=>window.__releaseQuery=resolve);}return window.__originalApi(route,body);};document.querySelector('#timeline [data-year="2020"]').click()`);
    await wait('window.__heldQuery && pending');
    await evaluate(`document.querySelector('#timeline [data-year="2021"]').click();document.querySelector('#timeline [data-year="unknown"]').click();document.getElementById('media').value='photo';document.getElementById('media').dispatchEvent(new Event('change'));document.getElementById('gridView').click()`);
    assert.equal(await evaluate('view'), 'grid', 'View switching remains immediate during a query');
    assert.equal(await evaluate('document.querySelector("#timeline [data-year=unknown]").getAttribute("aria-pressed")'), 'true', 'Latest year highlights immediately');
    await evaluate('window.__releaseQuery()');await wait('!pending && !queuedNavigation && q.filters.year==="unknown" && q.filters.media==="photo" && result.total===1');
    await evaluate('api=window.__originalApi');
    // Updating indicator: inline in the queue bar, non-blocking, and gone after the refresh.
    await evaluate(`window.__fetch=fetch;window.fetch=async(input,init)=>{if(String(input).startsWith('/api/query')){await new Promise(resolve=>window.__releaseFetch=resolve);}return window.__fetch(input,init);};document.querySelector('#timeline [data-year="all"]').click()`);
    await wait('typeof window.__releaseFetch==="function" && document.getElementById("viewStatus").classList.contains("is-active")');
    const updating=await evaluate(`(()=>{const n=document.getElementById('viewStatus'),r=n.getBoundingClientRect(),bar=n.closest('.queue-bar').getBoundingClientRect();return {text:n.innerText.trim(),visible:getComputedStyle(n).visibility==='visible'&&r.width>0,inBar:r.top>=bar.top&&r.bottom<=bar.bottom,floating:!document.getElementById('requestActivity').hidden,dialogs:document.querySelectorAll('dialog[open]').length,disabled:['search','sort','gridView','mapView','pageSize','showContext'].filter(id=>document.getElementById(id).disabled),busy:document.getElementById('photos').getAttribute('aria-busy'),bar:document.querySelector('.queue-bar').classList.contains('is-updating')}})()`);
    assert.deepEqual(updating,{text:'Updating view…',visible:true,inBar:true,floating:false,dialogs:0,disabled:[],busy:'true',bar:true},'Refreshes show a persistent inline indicator without blocking controls');
    await screenshot('updates-updating-indicator');
    await evaluate('window.__releaseFetch();window.fetch=window.__fetch;delete window.__releaseFetch');await wait('!pending && !q.filters.year');
    await wait('!document.getElementById("viewStatus").classList.contains("is-active") && document.getElementById("photos").getAttribute("aria-busy")==="false"');
    assert.equal(await evaluate('document.querySelector("[data-clear-filter=year]")===null'),true);
    await evaluate(`document.getElementById('media').value='';document.getElementById('media').dispatchEvent(new Event('change'))`);await wait('!pending && q.filters.media===""');
    await clickSelector('#timeline [data-year="all"]');await wait('result.total===65 && !pending');
    await click('mapView');
    await evaluate('document.getElementById("media").value="video";document.getElementById("media").dispatchEvent(new Event("change"))');await wait('result.total===1 && !pending');
    assert.equal(await evaluate('result.items[0].media_type'), 'video');
    assert.equal(await evaluate('document.getElementById("activeFilters").innerText.includes("Media")'),false,'Choosing a media type adds no filter chip');
    assert.deepEqual(await evaluate('[...document.getElementById("media").options].map(o=>o.value)'),['','photo','video','animation','other'],'Media type choices sit in the filter row');
    assert.equal(await evaluate('document.getElementById("media").closest(".scope-bar")!==null'),true);
    assert.ok(await evaluate('Number(result.items[0].duration)>0'),'Video duration is exposed');
    assert.equal(await evaluate(`(()=>{const m=document.querySelector('.photo-card .video-marker'),d=m?.querySelector('.video-duration'),preview=m?.closest('.card-preview').getBoundingClientRect(),box=m?.getBoundingClientRect(),name=m?.closest('.photo-card').querySelector('.photo-name').getBoundingClientRect();return Boolean(d&&/^\\d+:\\d{2}$/.test(d.textContent)&&getComputedStyle(d).display!=='none'&&parseFloat(getComputedStyle(m).fontSize)>=9&&box.bottom<=preview.bottom&&box.right<=preview.right&&box.bottom<=name.top&&box.width<preview.width/2)})()`),true,'Grid cards show a compact video duration inside the thumbnail corner');
    // Year selection narrows matching items and their context.
    await evaluate('document.getElementById("showContext").checked=true;document.getElementById("showContext").dispatchEvent(new Event("change"))');await wait('q.context && !pending && result.total===65');
    await clickSelector('#timeline [data-year="2021"]');await wait('q.filters.year==="2021" && !pending');
    assert.ok(await evaluate('result.items.length>0 && result.items.every(p=>p.values.date.startsWith("2021")) && result.total===result.timeline.find(y=>y.year==="2021").total && result.items.some(p=>!p.matching)'),'Context shows only the selected year');
    assert.ok(await evaluate('document.querySelector("#timeline [data-year=\'2021\']").getAttribute("aria-pressed")==="true" && document.getElementById("showContext").checked'),'Year stays selected with context on');
    await clickSelector('#timeline [data-year="all"]');await wait('!q.filters.year && !pending && result.total===65');
    await reset();
    await evaluate('document.getElementById("pageSize").value="48";document.getElementById("pageSize").dispatchEvent(new Event("change"))');await wait('result.items.length===48 && !pending');
    assert.equal(await evaluate('(()=>{const n=document.querySelector(".photo-name");return getComputedStyle(n).textOverflow!=="ellipsis"&&n.scrollHeight<=n.clientHeight+1})()'),true,'Long filenames wrap without clipping');
    await click('toggleMediaDetails');assert.ok(await evaluate('document.getElementById("photos").innerText.includes("Test Camera")'),'Camera metadata is available in the detailed grid');await click('toggleMediaDetails');
    const monthCheck=`(()=>{const n=document.getElementById('photos'),top=n.getBoundingClientRect().top,c=[...n.querySelectorAll('.photo-card')].find(x=>x.getBoundingClientRect().bottom>top+1),l=document.getElementById('gridMonth');return {shown:!l.hidden&&l.offsetWidth>0,text:l.textContent,expected:galleryMonthLabel(c.dataset.day),day:c.dataset.day}})()`;
    await evaluate('document.getElementById("pageSize").value="96";document.getElementById("pageSize").dispatchEvent(new Event("change"))');await wait('result.items.length>48 && !pending');
    const monthTop=await evaluate(monthCheck);assert.ok(monthTop.shown&&monthTop.text===monthTop.expected,'Month indicator shows the month in view');
    // Show about one row so a later month can reach the top of the grid.
    await evaluate(`(()=>{const n=document.getElementById('photos');n.style.maxHeight='190px';const c=[...n.querySelectorAll('.photo-card')].find(x=>x.dataset.day.startsWith('2021'));n.scrollTop+=c.getBoundingClientRect().top-n.getBoundingClientRect().top-2;})()`);await delay(150);
    const monthBottom=await evaluate(monthCheck);assert.equal(monthBottom.text,monthBottom.expected,'Month indicator follows scrolling');
    assert.notEqual(monthBottom.text,monthTop.text,'Scrolling to later media changes the month');
    await evaluate('document.getElementById("photos").style.maxHeight="";document.getElementById("photos").scrollTop=0');await delay(150);assert.equal((await evaluate(monthCheck)).text,monthTop.text);
    await evaluate('document.getElementById("pageSize").value="48";document.getElementById("pageSize").dispatchEvent(new Event("change"))');await wait('result.items.length===48 && !pending');
    await screenshot('updates-grid-timeline-desktop');
    // Range selection starts on page one and reaches an item on page two.
    const anchor=await evaluate('result.items[0].id');
    await clickSelector(`[data-select="${anchor}"]`);await click('next');
    await evaluate('document.querySelector(`[data-select="${result.items[2].id}"]`).dispatchEvent(new MouseEvent("click",{bubbles:true,shiftKey:true}))');
    await wait('selected.size===51 && !pending');
    await click('clearSelection');
    await evaluate('document.querySelector(`[data-select="${result.items[0].id}"]`).click()');await wait('selected.size===1 && !pending');
    await evaluate('document.querySelector(`[data-open="${result.items[2].id}"]`).dispatchEvent(new MouseEvent("click",{bubbles:true,shiftKey:true}))');
    await wait('selected.size===3 && !pending');assert.equal(await evaluate('active'),null,'Shift thumbnail click selects instead of opening details');
    await click('clearSelection');await click('previous');
    // The day checkbox selects the entire day, including items beyond the current page.
    await waitSelector('[data-select-day="2020-06-15"]');
    await clickSelector('[data-select-day="2020-06-15"]');await wait('selected.size===54 && !pending');
    await click('clearSelection');
    await evaluate('document.getElementById("pageSize").value="192";document.getElementById("pageSize").dispatchEvent(new Event("change"))');await wait('result.items.length===65 && !pending');
    assert.ok(await evaluate('document.querySelectorAll(".photo-card").length===65'));
    await evaluate('document.getElementById("gap").value="6";document.getElementById("gap").dispatchEvent(new Event("change"))');await wait('!pending');
    assert.ok(await evaluate('document.querySelectorAll("[data-select-period]").length>=3'),'Separated time periods are shown');
    await clickSelector('[data-select-period]');await wait('selected.size===54 && !pending');await click('clearSelection');
    // Save an edit, then cancel just that item from the final review.
    const editId=await evaluate('result.items.find(p=>p.media_type==="photo"&&p.values.date).id');
    await evaluate(`action(()=>openItem(${JSON.stringify(editId)}))`);await wait('active && !pending');
    await evaluate('document.getElementById("edit-city").value="Review cancellation test";document.getElementById("edit-city").dispatchEvent(new Event("input",{bubbles:true}));document.getElementById("editForm").requestSubmit()');await wait('active.values.city==="Review cancellation test" && !pending');
    await click('closeInspector');await click('reviewChanges');
    await wait('document.getElementById("confirmDialog").open');
    await screenshot('updates-review-desktop');
    await clickSelector(`[data-cancel-change="${editId}"][data-cancel-kind="metadata"]`);
    await wait(`!preview.plans.some(p=>p.kind==="write"&&p.id===${JSON.stringify(editId)}) && !pending`);
    await evaluate('document.getElementById("confirmDialog").close()');
    // Arbitrary removal stages a move; per-item cancellation retains the file.
    const removeId=await evaluate('result.items.find(p=>p.media_type==="photo"&&p.id!=='+JSON.stringify(editId)+').id');
    await evaluate(`document.querySelector('[data-select="${removeId}"]').click()`);await wait('selected.size===1 && !pending');
    await click('removeSelected');await wait('!pending && result.total===64');
    assert.equal(await evaluate('document.querySelector("dialog[open]")===null'),true,'Queueing removal needs no confirmation');
    assert.equal(await evaluate(`document.querySelector('[data-id="${removeId}"]')===null && selected.size===0`),true,'Queued media disappears and is deselected');
    await click('undoRemoval');await wait('!pending && result.total===65');
    assert.equal(await evaluate(`!!document.querySelector('[data-id="${removeId}"]')`),true,'Undo brings the item back');
    await clickSelector(`[data-remove-item="${removeId}"]`);await wait('!pending && result.total===64');
    await click('showContext');await wait('!pending');
    assert.equal(await evaluate(`document.querySelector('[data-id="${removeId}"]')===null`),true,'Context does not reintroduce queued removals');
    await clickSelector('[data-queue="removals"]');await wait('!pending && result.total===1');
    assert.equal(await evaluate('result.items[0].id'),removeId);
    await screenshot('updates-removal-queue');
    await click('selectAll');assert.equal(await evaluate('document.getElementById("removeSelected").textContent'),'Undo removal');
    await click('removeSelected');await wait('!pending && result.total===0');
    await clickSelector('[data-queue="all"]');await wait('!pending && result.total===65');await click('showContext');
    await clickSelector(`[data-remove-item="${removeId}"]`);await wait('!pending && result.total===64');
    await click('reviewChanges');await wait('document.getElementById("confirmDialog").open');
    assert.equal(await evaluate(`preview.plans.some(p=>p.kind==='remove'&&p.id===${JSON.stringify(removeId)})`),true);
    await screenshot('updates-removal-review-desktop');
    await clickSelector(`[data-cancel-change="${removeId}"][data-cancel-kind="remove"]`);
    await wait(`!preview.plans.some(p=>p.id===${JSON.stringify(removeId)}&&p.kind==='remove') && !pending`);
    await evaluate('document.getElementById("confirmDialog").close()');
    assert.equal(await evaluate(`!!document.querySelector('[data-id="${removeId}"]')`),true,'Per-item review cancellation returns the image to the grid');
    // Stage once more, confirm the move, and restore through Recovery.
    await clickSelector(`[data-remove-item="${removeId}"]`);await wait('!pending && result.total===64');
    await click('reviewChanges');await wait('document.getElementById("confirmDialog").open');await click('confirmWrite');
    await wait('state.operation?.job?.state==="completed" && state.operation.job.moved===1 && !pending');
    assert.equal(await evaluate('state.operation.job.failed.length'),0);
    await click('recoveryButton');await wait('document.querySelector("[data-restore]")');await clickSelector(`[data-restore="${removeId}"]`);await wait('!document.querySelector("[data-restore]") && !pending');
    await evaluate('document.getElementById("recoveryDialog").close()');
    // One click stages only GPS for the photo/video selection. Holds open details.
    await reset();await click('mapView');
    const locationTargets=await evaluate(`(async()=>{const photo=result.items.find(p=>p.media_type==='photo');const video=(await api('/api/query',{filters:{queue:'all',media:'video'}})).items[0];selected.clear();for(const p of [photo,video])selected.set(p.id,p);renderSelection();renderGallery();return [photo.id,video.id];})()`);
    const beforeLocation=await evaluate(`itemsFor(${JSON.stringify(locationTargets)})`);
    const mapPoint=async()=>{await delay(200);return evaluate(`(()=>{const r=document.getElementById('map').getBoundingClientRect();const x=Math.round(r.left+r.width*.62),y=Math.round(r.top+r.height*.61),p=map.mouseEventToLatLng({clientX:x,clientY:y});return {x,y,lat:p.lat,lng:((p.lng+180)%360+360)%360-180};})()`);};
    const press=async(point,hold=0)=>{await call('Input.dispatchMouseEvent',{type:'mouseMoved',x:point.x,y:point.y});await call('Input.dispatchMouseEvent',{type:'mousePressed',x:point.x,y:point.y,button:'left',buttons:1,clickCount:1});if(hold)await delay(hold);await call('Input.dispatchMouseEvent',{type:'mouseReleased',x:point.x,y:point.y,button:'left',buttons:0,clickCount:1});};
    await click('setLocation');assert.equal(await evaluate('view'),'map','Set location keeps the split view');
    assert.ok(await evaluate('document.getElementById("galleryPanel").getBoundingClientRect().height>0'),'Media stays visible while choosing location');
    const placed=await mapPoint();await press(placed);await wait('mode==="" && !pending && !queuedNavigation');
    assert.equal(await evaluate('document.getElementById("batchDialog").open'),false,'A short click does not open details');
    const afterLocation=await evaluate(`itemsFor(${JSON.stringify(locationTargets)})`);
    assert.ok(await evaluate('pickPin && map.hasLayer(pickPin) && document.querySelector(".chosen-location span").textContent==="＋"'),'Chosen location stays visible as a distinctive crosshair');
    await screenshot('updates-chosen-location');
    for(const p of afterLocation){assert.ok(Math.abs(Number(p.values.latitude)-placed.lat)<1e-7,'Latitude at click: '+JSON.stringify({placed,values:p.values,version:p.version}));assert.ok(Math.abs(Number(p.values.longitude)-placed.lng)<1e-7);const before=beforeLocation.find(b=>b.id===p.id);for(const key of ['date','time','city','country','note'])assert.equal(p.values[key],before.values[key],key+' is preserved');assert.equal(p.thumbnail_key,before.thumbnail_key,'A map click stages edits without writing the source file');}
    await click('setLocation');const held=await mapPoint();await press(held,700);await wait('document.getElementById("batchDialog").open && !pending');
    assert.equal(await evaluate('view'),'map');
    assert.equal(await evaluate('batch.length'),2);
    assert.ok(Math.abs(Number(await evaluate('document.getElementById("batch-latitude").value'))-held.lat)<1e-7);
    assert.equal(await evaluate('document.querySelector("[data-batch-mode=latitude]").value'),'set');
    assert.equal(await evaluate('document.querySelector("[data-batch-mode=city]").value'),'keep');
    await screenshot('updates-location-details');
    await evaluate('document.getElementById("batchDialog").close()');
    assert.deepEqual((await evaluate(`itemsFor(${JSON.stringify(locationTargets)})`)).map(p=>p.version),afterLocation.map(p=>p.version),'Cancelling hold details does not stage another click');
    // Dragging cancels the hold and still pans; controls do not place coordinates.
    await click('setLocation');const drag=await mapPoint();
    await call('Input.dispatchMouseEvent',{type:'mousePressed',x:drag.x,y:drag.y,button:'left',buttons:1,clickCount:1});
    await call('Input.dispatchMouseEvent',{type:'mouseMoved',x:drag.x+20,y:drag.y+6,buttons:1});
    await call('Input.dispatchMouseEvent',{type:'mouseMoved',x:drag.x+45,y:drag.y+12,buttons:1});await delay(650);
    await call('Input.dispatchMouseEvent',{type:'mouseReleased',x:drag.x+45,y:drag.y+12,button:'left',buttons:0,clickCount:1});
    await wait('!pending');assert.equal(await evaluate('mode'),'location');assert.equal(await evaluate('document.getElementById("batchDialog").open'),false);
    await clickSelector('.leaflet-control-zoom-in');await wait('!pending');assert.equal(await evaluate('mode'),'location','Zoom controls do not place a location');
    assert.deepEqual((await evaluate(`itemsFor(${JSON.stringify(locationTargets)})`)).map(p=>p.version),afterLocation.map(p=>p.version));
    await click('cancelMode');await click('gridView');await click('setLocation');assert.equal(await evaluate('view'),'map','Grid switches to the split when a map is needed');
    await click('cancelMode');
    // Keyboard users can open details without holding a pointer.
    await click('setLocation');await call('Input.dispatchKeyEvent',{type:'keyDown',key:'Enter',code:'Enter',windowsVirtualKeyCode:13,modifiers:8});await call('Input.dispatchKeyEvent',{type:'keyUp',key:'Enter',code:'Enter',windowsVirtualKeyCode:13,modifiers:8});
    await wait('document.getElementById("batchDialog").open && !pending');await evaluate('document.getElementById("batchDialog").close()');
    // With no selection, the active item is the target; a touch hold opens details.
    await click('clearSelection');await evaluate(`document.querySelector('[data-open="${locationTargets[0]}"]').click()`);await wait('active && !pending');
    assert.equal(await evaluate('document.getElementById("setLocation").disabled'),false,'Opening a single item immediately enables location picking');
    await call('Emulation.setTouchEmulationEnabled',{enabled:true,maxTouchPoints:2});
    await click('setLocation');const touch=await mapPoint();
    assert.equal(await evaluate('mode'),'location','Touch hold starts in location mode');
    await evaluate(`window.__touchEvents=[];for(const type of ['pointerdown','pointerup','pointercancel','pointerleave','contextmenu'])document.addEventListener(type,e=>{if(window.__touchEvents.length<20)window.__touchEvents.push({type,id:e.pointerId,button:e.button,target:e.target.id||e.target.className,mode})},true)`);
    await call('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x:touch.x,y:touch.y,id:1}]});await delay(700);
    await call('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    try{await wait('document.getElementById("batchDialog").open && !pending',80);}catch(error){throw new Error(error.message+'\nTouch events: '+JSON.stringify(await evaluate('({events:window.__touchEvents,mode,pending,focused:document.activeElement.id})')));}
    assert.equal(await evaluate('batch.length'),1);assert.equal(await evaluate('batch[0].id'),locationTargets[0]);
    await evaluate('document.getElementById("batchDialog").close()');await click('closeInspector');
    await evaluate(`action(async()=>{for(const p of await itemsFor(${JSON.stringify(locationTargets)}))await api('/api/changes/cancel',{id:p.id,version:p.version,kind:'metadata'});await loadWorkspace();})`);await wait('!pending');
    // Copy metadata from one file to several, with a preview before saving.
    await reset();await clickSelector('#timeline [data-year="all"]');
    const copyIds=await evaluate(`(async()=>{const r=await api('/api/query',{project:state.project.id,scope:q.scope,filters:{queue:'all'},sort:'date',limit:768});const a=r.items.filter(p=>p.values.date.startsWith('2020-06-15')).slice(0,2).map(p=>p.id),b=r.items.find(p=>p.values.date.startsWith('2021'));return [b.id,...a];})()`);
    await evaluate(`selected.clear();for(const id of ${JSON.stringify(copyIds)})selected.set(id,true);renderGallery();renderSelection?.()`);
    await click('editSelected');await wait('document.getElementById("batchDialog").open && !pending && batch.length===3');
    assert.equal(await evaluate('document.getElementById("batchCopy").hidden'),false,'Copy is offered for several files');
    await click('batchCopy');
    await evaluate(`document.getElementById('batchCopySource').value=${JSON.stringify(copyIds[0])};document.getElementById('batchCopySource').dispatchEvent(new Event('change',{bubbles:true}))`);
    await evaluate(`(()=>{const b=document.querySelector('[data-copy-field="location"]');b.checked=false;b.dispatchEvent(new Event('change',{bubbles:true}))})()`);
    const copyPreviewState=await evaluate(`({fields:document.getElementById('batchFields').hidden,panel:!document.getElementById('batchCopyPanel').hidden,title:document.getElementById('batchTitle').textContent,open:document.getElementById('batchTargetDetails').open,changes:document.querySelectorAll('#batchTargets .copy-change').length,source:document.querySelector('#batchTargets .copy-source').textContent.includes('2021'),text:document.getElementById('batchTargets').innerText,summary:document.getElementById('batchCopySummary').textContent})`);
    assert.equal(copyPreviewState.fields,true);assert.equal(copyPreviewState.panel,true);assert.equal(copyPreviewState.open,true,'The preview is open before saving');
    assert.equal(copyPreviewState.title,'Copy metadata · 2 of 2');assert.ok(copyPreviewState.source,'The source file is named');
    assert.equal(copyPreviewState.changes,4,'Each target previews date and time changes');assert.ok(copyPreviewState.text.includes('→ 2021-08-11'),copyPreviewState.text);
    assert.ok(/^Date, Time from .+ → 2 files/.test(copyPreviewState.summary),copyPreviewState.summary);
    await screenshot('updates-copy-metadata');
    await evaluate('document.querySelector("#batchForm .primary").click()');await wait('!document.getElementById("batchDialog").open && !pending');
    const copied=await evaluate(`(async()=>(await itemsFor(${JSON.stringify(copyIds)})).map(p=>[p.values.date,p.values.time,p.values.latitude]))()`);
    assert.deepEqual(copied.slice(1).map(v=>v.slice(0,2)),[copied[0].slice(0,2),copied[0].slice(0,2)],'Date and time were copied');
    assert.ok(await evaluate('document.getElementById("toast").textContent.includes("Copied to 2 files")'));
    await evaluate(`action(async()=>{for(const p of await itemsFor(${JSON.stringify(copyIds)}))if(p.version)await api('/api/changes/cancel',{id:p.id,version:p.version,kind:'metadata'}).catch(()=>{});selected.clear();await loadWorkspace();})`);await wait('!pending');
    // Drag selected cards onto the map: a real browser drag, previewed in the batch editor before saving.
    await reset();await click('mapView');await wait('view==="map" && !pending');
    const dropIds=await evaluate(`(()=>{const ids=result.items.slice(0,2).map(p=>p.id);selected.clear();for(const id of ids)selected.set(id,true);renderGallery();const c=document.querySelector('.photo-card[data-id="'+ids[0]+'"]');c.scrollIntoView({block:'center'});return ids;})()`);
    await delay(150);
    const from=await evaluate(`(()=>{const r=document.querySelector('.photo-card[data-id="${dropIds[0]}"] .card-preview').getBoundingClientRect();return {x:Math.round(r.left+r.width/2),y:Math.round(r.top+r.height/2)};})()`);
    const dropAt=await mapPoint();
    await call('Input.setInterceptDrags',{enabled:true});dragData=null;
    await call('Input.dispatchMouseEvent',{type:'mouseMoved',x:from.x,y:from.y});
    await call('Input.dispatchMouseEvent',{type:'mousePressed',x:from.x,y:from.y,button:'left',buttons:1,clickCount:1});
    for(let i=1;i<=8&&!dragData;i++){await call('Input.dispatchMouseEvent',{type:'mouseMoved',x:from.x+(dropAt.x-from.x)*i/8,y:from.y+(dropAt.y-from.y)*i/8,button:'left',buttons:1});await delay(40);}
    assert.ok(dragData,'Dragging a card starts a browser drag');
    assert.ok(dragData.items.some(item=>item.mimeType==='application/x-photoreview-ids'&&JSON.parse(item.data).length===2),'The drag carries both selected items');
    await call('Input.dispatchDragEvent',{type:'dragEnter',x:dropAt.x,y:dropAt.y,data:dragData});
    await call('Input.dispatchDragEvent',{type:'dragOver',x:dropAt.x,y:dropAt.y,data:dragData});
    assert.ok(await evaluate('document.getElementById("mapPanel").classList.contains("drop-active") && !!dropPin && document.body.classList.contains("dragging-media")'),'Map shows the drop target and a pin while dragging');
    await screenshot('updates-map-drop-dragging');
    await call('Input.dispatchDragEvent',{type:'drop',x:dropAt.x,y:dropAt.y,data:dragData});
    await call('Input.dispatchMouseEvent',{type:'mouseReleased',x:dropAt.x,y:dropAt.y,button:'left',buttons:0,clickCount:1});
    await call('Input.setInterceptDrags',{enabled:false});
    await evaluate('endMapDrop()');
    await wait('document.getElementById("batchDialog").open && !pending && batch.length===2');
    const dropPreview=await evaluate(`(async()=>({title:document.getElementById('batchTitle').textContent,open:document.getElementById('batchTargetDetails').open,label:document.getElementById('batchTargetsLabel').textContent,changes:document.querySelectorAll('#batchTargets .copy-change').length,lat:Number(document.getElementById('batch-latitude').value),lng:Number(document.getElementById('batch-longitude').value),pin:!!pickPin,saved:(await itemsFor(${JSON.stringify(dropIds)})).map(p=>p.values.latitude)}))()`);
    assert.equal(dropPreview.title,'Set location · 2');assert.equal(dropPreview.open,true,'Affected items are listed before saving');assert.equal(dropPreview.label,'Affected items · 2');
    assert.equal(dropPreview.changes,4,'Each item previews its latitude and longitude change');
    assert.ok(Math.abs(dropPreview.lat-dropAt.lat)<.01&&Math.abs(dropPreview.lng-dropAt.lng)<.01,'Drop point becomes the location: '+JSON.stringify([dropPreview,dropAt]));
    assert.ok(dropPreview.pin,'The chosen point stays marked on the map');assert.ok(dropPreview.saved.every(v=>Math.abs(Number(v)-dropPreview.lat)>1e-6),'Nothing is saved before confirming');
    await screenshot('updates-map-drop-preview');
    await evaluate('document.querySelector("#batchForm .primary").click()');await wait('!document.getElementById("batchDialog").open && !pending');
    const dropped=await evaluate(`(async()=>(await itemsFor(${JSON.stringify(dropIds)})).map(p=>[Number(p.values.latitude),Number(p.values.longitude)]))()`);
    assert.ok(dropped.every(([lat,lng])=>Math.abs(lat-dropPreview.lat)<1e-6&&Math.abs(lng-dropPreview.lng)<1e-6),'Both items got the dropped location');
    await evaluate(`action(async()=>{for(const p of await itemsFor(${JSON.stringify(dropIds)}))await api('/api/changes/cancel',{id:p.id,version:p.version,kind:'metadata'}).catch(()=>{});selected.clear();await loadWorkspace();})`);await wait('!pending');
    // Background queue: a real analysis is listed as a job.
    await reset();await click('analyze');
    await wait('(state.jobs||[]).some(j=>j.kind==="analysis"&&j.state==="completed") && state.job?.state==="completed" && !pending',600);
    assert.ok(await evaluate('!document.getElementById("jobs").hidden && document.getElementById("jobsCount").hidden'),'Finished jobs stay listed without an active count');
    await evaluate('document.getElementById("jobsSummary").click()');
    assert.ok(await evaluate('document.getElementById("jobsList").innerText.includes("Analyze library") && document.getElementById("jobsList").innerText.includes("Completed")'));
    await evaluate('document.getElementById("jobs").open=false');
    // Running analysis + queued write: editing stays available, unsafe actions wait.
    await evaluate(`(()=>{window.__api=api;window.__cancelled=[];window.__fake=null;api=async(route,body)=>{if(route==='/api/jobs/cancel'){window.__cancelled.push(body.id);return {};}const value=await window.__api(route,body);if(route==='/api/state'&&window.__fake)return window.__fake(value);return value;};})()`);
    await evaluate(`window.__fake=v=>({...v,job:{id:'fake',state:'running',processed:3,current_path:'',summary:{stage:'Duplicates',total:9}},jobs:[...v.jobs,{id:'run',kind:'analysis',state:'running',label:'Analyze library',created:'2026-12-12T10:00:00',progress:{stage:'Duplicates',done:3,total:9},error:''},{id:'next',kind:'write',state:'queued',label:'Write changes · 2 metadata',created:'2026-12-12T10:00:01',progress:null,error:''}]})`);
    await evaluate(`selected.clear();selected.set(result.items[0].id,true);action(()=>refresh())`);await wait('!pending && state.jobs.length>=3');
    const queuedUi=await evaluate(`({edit:document.getElementById('editSelected').disabled,review:document.getElementById('reviewChanges').disabled,location:document.getElementById('setLocation').disabled,analyze:document.getElementById('analyze').disabled,library:document.getElementById('libraryButton').disabled,count:document.getElementById('jobsCount').textContent})`);
    assert.deepEqual(queuedUi,{edit:false,review:false,location:false,analyze:true,library:true,count:'2'},'During analysis editing stays available and unsafe actions wait');
    await evaluate('document.getElementById("jobsSummary").click()');
    const jobsText=await evaluate('document.getElementById("jobsList").innerText');
    assert.ok(/Analyze library\s*Running[\s\S]*Duplicates · 3 \/ 9[\s\S]*Write changes · 2 metadata\s*Queued/.test(jobsText),jobsText);
    await screenshot('updates-background-jobs');
    await clickSelector('[data-cancel-job="next"]');assert.deepEqual(await evaluate('window.__cancelled'),['next'],'Queued jobs can be removed');
    await evaluate(`window.__fake=v=>({...v,operation:{...v.operation,job:{id:'w',state:'running',total:2,done:1,failed:[],succeeded:[],active:null}},jobs:[{id:'w',kind:'write',state:'running',label:'Write changes · 2 metadata',created:'2026-12-12T10:00:02',progress:{stage:'Writing',done:1,total:2},error:''}]})`);
    await evaluate('action(()=>refresh())');await wait('!pending && writing()');
    const writingUi=await evaluate(`({edit:document.getElementById('editSelected').disabled,review:document.getElementById('reviewChanges').disabled,analyze:document.getElementById('analyze').disabled,label:document.getElementById('analyze').textContent})`);
    assert.deepEqual(writingUi,{edit:true,review:true,analyze:false,label:'Queue analysis'},'Writes lock editing; analysis can be queued');
    await evaluate('window.__fake=null;api=window.__api;document.getElementById("jobs").open=false;selected.clear();action(()=>refresh())');await wait('!pending && !writing()');
    await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await delay(300);
    assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true,'Mobile has no horizontal overflow');
    await click('gridView');await screenshot('updates-grid-mobile');
    assert.deepEqual(errors,[],'No JavaScript exceptions');assert.deepEqual(blocked,[],'No unexpected external requests');
    const report={passed:true,tileRequests,checks:['background job queue panel','drag photos onto the map with preview','copy metadata from a file with preview','inline updating indicator','year filter narrows context','grid month indicator follows scrolling','online street tiles','offline fallback','left vertical timeline','unknown year','no redundant year chip','latest queued year selection','immediate view switch during query','direct media selector','long filename wrapping','camera and duration metadata','larger pages','cross-page Shift checkbox selection','Shift thumbnail selection','whole-day selection','time-gap grouping and period selection','per-item metadata cancellation','one-click removal without confirmation','hidden removals with context','removal toast undo','dedicated removal queue and bulk undo','arbitrary staged removal','per-item removal cancellation','confirmed removal and restore','single-click GPS staging for photos and videos','split view retained while choosing location','hold details without trailing click','drag and zoom do not stage coordinates','keyboard location details','active-item touch hold','mobile layout'],project:fixture.project,screenshots:output};
    await fs.writeFile(path.join(output,'browser-updates-results.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2));
    await call('Browser.close');
  }finally{ws?.close();if(chrome?.exitCode===null)chrome.kill();if(server.exitCode===null)server.kill();}
})().catch(error=>{console.error(error);process.exitCode=1;});
