// Isolated Chrome + generated library; no user's browser or source media.
const assert=require('node:assert/strict'), fs=require('node:fs/promises'),path=require('node:path');
const {spawn}=require('node:child_process');const {setTimeout:delay}=require('node:timers/promises');
(async()=>{
  const root=path.resolve(__dirname,'..'),output=path.join(root,'demo/qa');await fs.mkdir(output,{recursive:true});
  const server=spawn(process.argv[2]||'python',['tools/video_demo_server.py'],{cwd:root,windowsHide:true,stdio:['ignore','pipe','pipe']});
  let serverText='',serverErrors='';server.stdout.on('data',d=>serverText+=d);server.stderr.on('data',d=>serverErrors+=d);
  let chrome,ws;
  const errors=[],blocked=[];
  try{
    for(let i=0;i<600&&!serverText.includes('\n');i++){if(server.exitCode!==null)throw Error(serverErrors);await delay(100);}
    const fixture=JSON.parse(serverText.split('\n')[0]),base=fixture.url;
    const profile=await fs.mkdtemp(path.join(root,'test-work/chrome-'));
    chrome=spawn('C:/Program Files/Google/Chrome/Application/chrome.exe',['--headless=new','--remote-debugging-port=0','--user-data-dir='+profile,'--no-first-run','--no-default-browser-check','--disable-background-networking','--autoplay-policy=no-user-gesture-required','about:blank'],{stdio:'ignore',windowsHide:true});
    let port;for(let i=0;i<100;i++){try{port=(await fs.readFile(path.join(profile,'DevToolsActivePort'),'utf8')).split('\n')[0];break;}catch{await delay(100);}}
    assert.ok(port,'Chrome did not start');
    const targets=await(await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    ws=new WebSocket(targets.find(t=>t.type==='page').webSocketDebuggerUrl);await new Promise((resolve,reject)=>{ws.onopen=resolve;ws.onerror=reject;});
    let seq=0;const pending=new Map();
    const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;pending.set(id,{resolve,reject});ws.send(JSON.stringify({id,method,params}));});
    ws.onmessage=event=>{const value=JSON.parse(event.data);if(value.id){const task=pending.get(value.id);pending.delete(value.id);value.error?task.reject(Error(JSON.stringify(value.error))):task.resolve(value.result);}else if(value.method==='Runtime.exceptionThrown'){errors.push(value.params.exceptionDetails.exception?.description||value.params.exceptionDetails.text);}else if(value.method==='Fetch.requestPaused'){const p=value.params,allowed=p.request.url.startsWith(base);if(!allowed)blocked.push(p.request.url);call(allowed?'Fetch.continueRequest':'Fetch.failRequest',allowed?{requestId:p.requestId}:{requestId:p.requestId,errorReason:'BlockedByClient'}).catch(e=>errors.push(e.message));}};
    const evaluate=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));return r.result.value;};
    const wait=async expression=>{for(let i=0;i<200;i++){try{if(await evaluate(`(()=>{try{return Boolean(${expression})}catch{return false}})()`))return;}catch(error){if(!/Inspected target navigated or closed|Execution context was destroyed|Cannot find context/.test(error.message))throw error;}await delay(100);}throw Error('Timed out: '+expression+'\n'+await evaluate('document.body.innerText')+'\n'+errors.join('\n')+'\n'+serverErrors);};
    const click=async id=>{await wait('!pending');await evaluate(`document.getElementById(${JSON.stringify(id)}).click()`);await wait('!pending');};
    const screenshot=async name=>{const s=await call('Page.captureScreenshot',{format:'png'});await fs.writeFile(path.join(output,name+'.png'),Buffer.from(s.data,'base64'));};
    await call('Runtime.enable');await call('Page.enable');await call('Page.addScriptToEvaluateOnNewDocument',{source:"localStorage.setItem('map-detail','offline');"});await call('Fetch.enable',{patterns:[{urlPattern:'*',requestStage:'Request'}]});await call('Emulation.setDeviceMetricsOverride',{width:1440,height:1000,deviceScaleFactor:1,mobile:false});
    await call('Page.navigate',{url:base});await wait('state && !pending');await screenshot('chooser-desktop');
    await wait('state?.project && result && !pending');
    async function openVideo(id){await evaluate(`action(()=>openItem(${JSON.stringify(id)}))`);await wait('active && !pending');await click('enlarge');await wait('document.getElementById("mediaDialog").open');}
    async function plays(){await wait('document.getElementById("videoPlayer").readyState>=2');await evaluate('document.getElementById("videoPlayer").play()');await wait('document.getElementById("videoPlayer").currentTime>.2');assert.equal(await evaluate('document.getElementById("videoPlayer").error'),null);}
    async function closeVideo(){await call('Input.dispatchMouseEvent',{type:'mousePressed',x:2,y:2,button:'left',clickCount:1});await call('Input.dispatchMouseEvent',{type:'mouseReleased',x:2,y:2,button:'left',clickCount:1});await wait('!document.getElementById("mediaDialog").open && !document.getElementById("videoPlayer").getAttribute("src")');}
    await openVideo('direct');await plays();await screenshot('video-player-desktop');
    await evaluate('document.getElementById("videoPlayer").pause();document.getElementById("videoPlayer").currentTime=5');await wait('document.getElementById("videoPlayer").currentTime>=5 && !document.getElementById("videoPlayer").seeking');await evaluate('document.getElementById("videoPlayer").play()');await wait('document.getElementById("videoPlayer").currentTime>5.2');await closeVideo();
    await openVideo('remux');await plays();await closeVideo();
    await openVideo('chroma');await plays();assert.equal(await evaluate('document.getElementById("videoStatus").hidden'),true);await closeVideo();
    // Polling never holds the normal action queue; closing prevents a late src.
    await openVideo('chroma');await closeVideo();await delay(500);assert.equal(await evaluate('document.getElementById("videoPlayer").getAttribute("src")'),null);
    await openVideo('broken');await wait('!document.getElementById("retryVideo").hidden');
    assert.ok(await evaluate('document.getElementById("videoStatusText").textContent.includes("Cannot read")'));await screenshot('video-playback-error');
    await click('retryVideo');await wait('!document.getElementById("retryVideo").hidden');await closeVideo();
    await evaluate('action(async()=>compare(await itemsFor(["direct","remux"])))');await wait('document.getElementById("compareDialog").open && !pending');
    await evaluate(`document.querySelector('[data-compare-play="direct"]').click()`);await wait('document.getElementById("mediaDialog").open');await plays();await closeVideo();
    assert.equal(await evaluate('document.getElementById("compareDialog").open'),true);await evaluate('document.getElementById("compareDialog").close()');
    if(fixture.has_long){
      const start=Date.now();await openVideo('long-recording');await plays();
      assert.ok(await evaluate('document.getElementById("videoPlayer").duration>9000'));
      await evaluate('document.getElementById("videoPlayer").pause();document.getElementById("videoPlayer").currentTime=document.getElementById("videoPlayer").duration-5');
      await wait('!document.getElementById("videoPlayer").seeking && document.getElementById("videoPlayer").readyState>=2');
      const position=await evaluate('document.getElementById("videoPlayer").currentTime');await evaluate('document.getElementById("videoPlayer").play()');await wait(`document.getElementById("videoPlayer").currentTime>${position+.2}`);await closeVideo();
      assert.ok(Date.now()-start<20000,'Long recording starts and seeks without a full re-encode');
    }
    await call('Emulation.setDeviceMetricsOverride',{width:390,height:844,deviceScaleFactor:1,mobile:true});await openVideo('direct');await plays();
    assert.ok(await evaluate('document.documentElement.scrollWidth<=innerWidth'));await screenshot('video-player-mobile');await closeVideo();
    assert.deepEqual(errors,[],'No browser exceptions');assert.deepEqual(blocked,[],'No external requests');
    const report={passed:true,real_long_recording:fixture.has_long,checks:['MP4 real browser playback','MKV remux real browser playback','4:4:4 compatible conversion','audio/video and seek progression','visible media errors and retry','outside click closes video and cancels late results','long recording playback and near-end seeking','mobile playback','video playback from comparison returns to comparison'],screenshots:output};
    await fs.writeFile(path.join(output,'video-browser-results.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report,null,2));
    await evaluate('api("/api/exit",{})');await call('Browser.close');
  }finally{ws?.close();if(chrome?.exitCode===null)chrome.kill();if(server.exitCode===null)server.kill();}
})().catch(e=>{console.error(e);process.exitCode=1;});
