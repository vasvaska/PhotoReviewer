// Isolated Chrome + generated library; no user's browser or source media.
const assert=require('node:assert/strict'), fs=require('node:fs/promises'),path=require('node:path');
const {spawn}=require('node:child_process');const {setTimeout:delay}=require('node:timers/promises');
(async()=>{
  const root=path.resolve(__dirname,'..'),output=path.join(root,'demo/qa');await fs.mkdir(output,{recursive:true});
  const server=spawn(process.argv[2]||'python',['tools/demo_server.py'],{cwd:root,windowsHide:true,stdio:['ignore','pipe','pipe']});
  let serverText='',serverErrors='';server.stdout.on('data',d=>serverText+=d);server.stderr.on('data',d=>serverErrors+=d);
  let chrome,ws;
  const errors=[],blocked=[];
  try{
    for(let i=0;i<200&&!serverText.includes('\n');i++){if(server.exitCode!==null)throw Error(serverErrors);await delay(100);}
    const fixture=JSON.parse(serverText.split('\n')[0]),base=fixture.url;
    const profile=await fs.mkdtemp(path.join(root,'test-work/chrome-'));
    chrome=spawn('C:/Program Files/Google/Chrome/Application/chrome.exe',['--headless=new','--remote-debugging-port=0','--user-data-dir='+profile,'--no-first-run','--no-default-browser-check','--disable-background-networking','about:blank'],{stdio:'ignore',windowsHide:true});
    let port;for(let i=0;i<100;i++){try{port=(await fs.readFile(path.join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0];break;}catch{await delay(100);}}
    assert.ok(port,'Chrome did not start');
    const targets=await(await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    ws=new WebSocket(targets.find(t=>t.type==='page').webSocketDebuggerUrl);await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject;});
    let seq=0;const pending=new Map();
    const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});
    let searchRequests=0,previewRequests=0,lastSearchOffline=false;
    ws.onmessage=event=>{
      const value=JSON.parse(event.data);
      if(value.id){const task=pending.get(value.id);pending.delete(value.id);value.error?task.reject(Error(JSON.stringify(value.error))):task.resolve(value.result);}
      else if(value.method==='Runtime.exceptionThrown')errors.push(value.params.exceptionDetails.exception?.description||value.params.exceptionDetails.text);
      else if(value.method==='Fetch.requestPaused'){
        const p=value.params;
        if(p.request.url===base+'api/places/search'){
          searchRequests++;const payload=JSON.parse(p.request.postData),query=payload.query;lastSearchOffline=payload.offline;
          const body=JSON.stringify(payload.offline?{places:[],error:'Offline results'}:query==='Nothing'?{places:[]}:query==='Unavailable'?{places:[],error:'Online search unavailable. Saved and offline places are still available.'}:{places:[{name:query+', Stephansplatz 3, 1010 Vienna, Austria',latitude:48.20849,longitude:16.37312,zoom:18,source:'online'},{name:'Second address, Vienna, Austria',latitude:48.21,longitude:16.37,zoom:17,source:'online'}]});
          delay(query==='Slow'?900:600).then(()=>call('Fetch.fulfillRequest',{requestId:p.requestId,responseCode:200,responseHeaders:[{name:'Content-Type',value:'application/json'}],body:Buffer.from(body).toString('base64')})).catch(()=>{});
        }else if(p.request.url===base+'api/changes/preview'){
          previewRequests++;
          const plans=Array.from({length:205},(_,i)=>({id:'draft'+i,rel:'Trip/Vienna/'+i+'-long-photo-filename.jpg',kind:'write',version:1,storage:'Embedded',before:{city:''},changes:{city:'Vienna'}}));
          const body=JSON.stringify({id:'browser-only-review',plans,backups:'Test backups',recovery:'Test recovery'});
          delay(700).then(()=>call('Fetch.fulfillRequest',{requestId:p.requestId,responseCode:200,responseHeaders:[{name:'Content-Type',value:'application/json'}],body:Buffer.from(body).toString('base64')})).catch(()=>{});
        }else{
          const allowed=p.request.url.startsWith(base);if(!allowed)blocked.push(p.request.url);
          call(allowed?'Fetch.continueRequest':'Fetch.failRequest',allowed?{requestId:p.requestId}:{requestId:p.requestId,errorReason:'BlockedByClient'}).catch(e=>errors.push(e.message));
        }
      }
    };
    const evaluate=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
    const wait=async expression=>{for(let i=0;i<200;i++){try{if(await evaluate(`(()=>{try{return Boolean(${expression})}catch{return false}})()`))return;}catch(error){if(!/Inspected target navigated or closed|Execution context was destroyed|Cannot find context/.test(error.message))throw error;}await delay(100);}throw Error('Timed out: '+expression+'\n'+await evaluate('document.body.innerText')+'\n'+errors.join('\n')+'\n'+serverErrors);};
    const click=async id=>{await wait('!pending');await evaluate(`document.getElementById(${JSON.stringify(id)}).click()`);await wait('!pending');};
    const screenshot=async name=>{const s=await call('Page.captureScreenshot',{format:'png'});await fs.writeFile(path.join(output,name+'.png'),Buffer.from(s.data,'base64'));};
    await call('Runtime.enable');await call('Page.enable');await call('Page.addScriptToEvaluateOnNewDocument',{source:"localStorage.setItem('map-detail','offline');"});await call('Fetch.enable',{patterns:[{urlPattern:'*',requestStage:'Request'}]});await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
    await call('Page.navigate',{url:base});await wait('state && !pending');await screenshot('chooser-desktop');
    await evaluate(`document.getElementById('source').value=${JSON.stringify(fixture.source)};document.getElementById('name').value='Review test';document.getElementById('projectFolder').value=${JSON.stringify(fixture.project)};document.getElementById('create').requestSubmit()`);
    await wait('state?.job?.state === "completed" && result && !pending');
    await wait('map && placeData.length && !pending');
    async function search(text){await evaluate(`document.getElementById('placeSearch').value=${JSON.stringify(text)};document.getElementById('placeSearch').dispatchEvent(new Event('input',{bubbles:true}));document.getElementById('placeSearchForm').requestSubmit()`);}
    await search('48.20849, 16.37312');await wait('document.querySelector("[data-place-index]")');
    assert.equal(searchRequests,0,'Coordinates need no network');
    await evaluate('document.querySelector("[data-place-index]").click()');
    assert.ok(await evaluate('Math.abs(map.getCenter().lat-48.20849)<.0001 && Boolean(searchPin)'),'Coordinate search zooms and marks point');
    await search('95, 200');assert.ok(await evaluate('document.getElementById("placeResults").innerText.includes("Latitude")'));assert.equal(searchRequests,0);
    await evaluate('document.getElementById("placeSearch").value="Stephansplatz";document.getElementById("placeSearch").dispatchEvent(new Event("input"))');await delay(250);assert.equal(searchRequests,0,'Typing does not make network requests');
    await evaluate('document.getElementById("placeSearchForm").requestSubmit()');
    await wait('document.getElementById("placeSearchForm").getAttribute("aria-busy")==="true"');
    assert.equal(await evaluate('pending'),false,'Search does not block action queue');
    await wait('document.querySelectorAll("[data-place-index]").length===2 && !document.getElementById("placeSearchForm").hasAttribute("aria-busy")');
    assert.ok(await evaluate('document.getElementById("placeResults").matches(":popover-open")'));
    assert.ok(await evaluate('(()=>{const b=document.querySelectorAll("[data-place-index]")[1],r=b.getBoundingClientRect();return document.elementFromPoint(r.x+10,r.y+r.height/2)===b})()'),'Dropdown stays usable beyond compact map boundary');
    await screenshot('map-address-search-desktop');
    await evaluate('document.querySelector("[data-place-index]").click()');assert.equal(await evaluate('map.getZoom()'),18);
    assert.ok(await evaluate('searchPin.getElement().title.includes("Stephansplatz")'));
    // Keyboard: Enter searches, arrows highlight, Enter selects, Enter again moves the map.
    const press=async(key,code,keyCode,text)=>{await call('Input.dispatchKeyEvent',{type:'keyDown',key,code,windowsVirtualKeyCode:keyCode,...(text?{text}:{})});await call('Input.dispatchKeyEvent',{type:'keyUp',key,code,windowsVirtualKeyCode:keyCode});};
    await evaluate('placeSearch.close();searchPin?.remove();searchPin=null;map.setView([10,10],5,{animate:false});const i=document.getElementById("placeSearch");i.focus();i.value="Stephansplatz";i.dispatchEvent(new Event("input",{bubbles:true}))');
    await press('Enter','Enter',13,'\r');await wait('document.querySelectorAll("[data-place-index]").length===2 && !document.getElementById("placeSearchForm").hasAttribute("aria-busy")');
    assert.ok(await evaluate('document.querySelector("[data-place-index=\'0\']").classList.contains("is-active") && document.activeElement.id==="placeSearch"'),'First result is highlighted and focus stays in the search box');
    await press('ArrowDown','ArrowDown',40);
    assert.ok(await evaluate('document.querySelector("[data-place-index=\'1\']").classList.contains("is-active") && document.getElementById("placeSearch").getAttribute("aria-activedescendant")==="place-option-1"'),'Arrow keys move the highlight');
    await press('Enter','Enter',13,'\r');
    assert.ok(await evaluate('document.getElementById("placeResults").matches(":popover-open") && document.querySelector("[data-place-index=\'1\']").getAttribute("aria-selected")==="true" && document.querySelector(".place-search-hint")?.textContent.includes("Enter again")'),'First Enter selects the highlighted result');
    assert.ok(await evaluate('!searchPin && map.getZoom()===5 && Math.abs(map.getCenter().lat-10)<.5'),'Selecting does not move the map yet');
    const chosenName=await evaluate('document.querySelector("[data-place-index=\'1\']").textContent');
    await press('Enter','Enter',13,'\r');
    assert.ok(await evaluate('document.getElementById("placeResults").hidden && Boolean(searchPin) && map.getZoom()>5 && Math.abs(map.getCenter().lat-10)>1'),'Second Enter confirms and moves the map');
    assert.equal(await evaluate('searchPin.getElement().title'),chosenName);
    // Recent searches become jump-to buttons on the map and survive a reload.
    await wait('document.querySelectorAll("#recentPlaces [data-recent-place]").length>=2 && !document.getElementById("recentPlaces").hidden');
    assert.equal(await evaluate('document.querySelector("#recentPlaces [data-recent-place]").title'),'Go to '+chosenName,'Newest search comes first');
    assert.ok(await evaluate('(()=>{const r=document.getElementById("recentPlaces").getBoundingClientRect(),f=document.getElementById("placeSearchForm").getBoundingClientRect(),m=document.getElementById("mapPanel").getBoundingClientRect(),z=document.querySelector(".leaflet-control-zoom")?.getBoundingClientRect();return r.top>=f.bottom&&r.bottom<=m.bottom&&r.right<=m.right&&(!z||!z.width||z.top>=r.bottom)})()'),'Recent buttons sit below the search box without covering map controls');
    await wait('fetch("/api/state").then(r=>r.json()).then(s=>{window.__savedRecent=s.project.settings.recent_places;}) && window.__savedRecent?.length>=2');
    await call('Page.reload');await wait('state?.project && map && !pending');
    await wait('document.querySelectorAll("#recentPlaces [data-recent-place]").length>=2');
    await evaluate('map.setView([10,10],5,{animate:false});searchPin?.remove();searchPin=null');
    await evaluate('document.querySelector("#recentPlaces [data-recent-place=\'1\']").click()');
    assert.ok(await evaluate('Boolean(searchPin) && map.getZoom()>5 && document.querySelector("#recentPlaces [data-recent-place]").title.includes("Stephansplatz")'),'A recent button jumps to its place and moves to the front');
    await screenshot('map-recent-searches-desktop');
    await evaluate('document.querySelector("#recentPlaces [data-clear-recent]").click()');
    assert.ok(await evaluate('document.getElementById("recentPlaces").hidden'),'Recent searches can be cleared');
    await search('Slow');await delay(100);await search('Fast');await wait('document.getElementById("placeResults").innerText.includes("Fast,")');await delay(700);
    assert.equal(await evaluate('document.getElementById("placeResults").innerText.includes("Slow,")'),false,'Old request cannot replace new result');
    await search('Nothing');await wait('document.getElementById("placeResults").innerText.includes("No places found")');
    await search('Unavailable');await wait('document.getElementById("placeResults").innerText.includes("Online search unavailable")');
    const requestsBeforeOffline=searchRequests;
    await evaluate('Object.defineProperty(navigator,"onLine",{get:()=>false,configurable:true})');await search('Vienna');await wait('document.querySelectorAll("[data-place-index]").length>0');
    assert.equal(searchRequests,requestsBeforeOffline+1);assert.equal(lastSearchOffline,true);await evaluate('delete navigator.onLine;placeSearch.close();searchPin?.remove();searchPin=null');
    // Review opens immediately; the long list renders in usable batches.
    await evaluate('document.getElementById("reviewChanges").click()');await wait('document.getElementById("confirmDialog").open');
    assert.ok(await evaluate('!document.getElementById("reviewStatus").hidden && document.getElementById("confirmWrite").disabled'),'Review shows loading before response');
    await wait('!pending && preview?.plans.length===205');
    assert.equal(await evaluate('document.querySelectorAll("#changeList .change-entry").length'),80);
    assert.ok(await evaluate('document.getElementById("changeCounts").innerText.includes("205") && !document.getElementById("confirmWrite").disabled'));
    await click('moreChanges');assert.equal(await evaluate('document.querySelectorAll("#changeList .change-entry").length'),160);
    await click('moreChanges');assert.equal(await evaluate('document.querySelectorAll("#changeList .change-entry").length'),205);
    assert.ok(await evaluate('document.getElementById("moreChanges").hidden'));await screenshot('large-draft-review-desktop');
    await evaluate('document.getElementById("confirmDialog").close()');
    await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});
    await search('Stephansplatz');await wait('document.querySelectorAll("[data-place-index]").length===2');
    assert.equal(await evaluate('document.documentElement.scrollWidth<=innerWidth'),true);
    assert.ok(await evaluate('(()=>{const r=document.getElementById("placeResults").getBoundingClientRect();return r.left>=0&&r.right<=innerWidth&&r.bottom<=innerHeight})()'));
    await screenshot('map-address-search-mobile');
    await call('Input.dispatchKeyEvent',{type:'keyDown',key:'Escape',code:'Escape'});
    assert.deepEqual(errors,[]);assert.deepEqual(blocked,[]);
    const report={passed:true,searchRequests,previewRequests,checks:['coordinates without network','address lookup and search pin','explicit submit only','two-step keyboard Enter selection','recent searches as jump-to buttons','search independent of action queue','stale request cancellation','offline and provider failure feedback','dropdown escapes compact map clipping','immediate review loading','205 drafts rendered in batches','mobile no overflow'],screenshots:output};
    await fs.writeFile(path.join(output,'map-search-browser-results.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2));await call('Browser.close');
  }finally{ws?.close();if(chrome?.exitCode===null)chrome.kill();if(server.exitCode===null)server.kill();}
})().catch(e=>{console.error(e);process.exitCode=1;});
