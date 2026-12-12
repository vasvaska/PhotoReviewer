// Generated media, isolated Chrome, and mocked online tiles. Never touches a user's library.
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {setTimeout: delay} = require('node:timers/promises');

(async () => {
  const root = path.resolve(__dirname, '..');
  const output = path.join(root, 'demo', 'qa');
  await fs.mkdir(output, {recursive: true});
  const server = spawn(process.argv[2] || 'python', ['tools/updates_demo_server.py'], {
    cwd: root, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe']
  });
  let serverText = '', serverErrors = '', chrome, ws, tileRequests = 0;
  const errors = [], blocked = [];
  server.stdout.on('data', data => serverText += data);
  server.stderr.on('data', data => serverErrors += data);
  try {
    for (let i = 0; i < 600 && !serverText.includes('\n'); i++) {
      if (server.exitCode !== null) throw new Error(serverErrors);
      await delay(100);
    }
    const fixture = JSON.parse(serverText.split('\n')[0]);
    const base = fixture.url;
    const profile = await fs.mkdtemp(path.join(root, 'test-work', 'chrome-layout-'));
    chrome = spawn('C:/Program Files/Google/Chrome/Application/chrome.exe', [
      '--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + profile,
      '--no-first-run', '--no-default-browser-check', '--disable-background-networking', 'about:blank'
    ], {stdio: 'ignore', windowsHide: true});
    let port;
    for (let i = 0; i < 100; i++) {
      try { port = (await fs.readFile(path.join(profile, 'DevToolsActivePort'), 'utf8')).split('\n')[0]; break; }
      catch { await delay(100); }
    }
    assert.ok(port, 'Isolated Chrome did not start');
    const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
    ws = new WebSocket(targets.find(target => target.type === 'page').webSocketDebuggerUrl);
    await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
    let sequence = 0;
    const pendingCalls = new Map();
    const call = (method, params = {}) => new Promise((resolve, reject) => {
      const id = ++sequence;
      pendingCalls.set(id, {resolve, reject});
      ws.send(JSON.stringify({id, method, params}));
    });
    const tile = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/2S8AAAAASUVORK5CYII=';
    ws.onmessage = event => {
      const value = JSON.parse(event.data);
      if (value.id) {
        const task = pendingCalls.get(value.id); pendingCalls.delete(value.id);
        value.error ? task.reject(new Error(JSON.stringify(value.error))) : task.resolve(value.result);
      } else if (value.method === 'Runtime.exceptionThrown') {
        errors.push(value.params.exceptionDetails.exception?.description || value.params.exceptionDetails.text);
      } else if (value.method === 'Fetch.requestPaused') {
        const request = value.params;
        if (/^https:\/\/tile\.openstreetmap\.org\/\d+\/\d+\/\d+\.png/.test(request.request.url)) {
          tileRequests++;
          call('Fetch.fulfillRequest', {requestId: request.requestId, responseCode: 200,
            responseHeaders: [{name: 'Content-Type', value: 'image/png'}], body: tile}).catch(error => errors.push(error.message));
        } else if (request.request.url.startsWith(base)) {
          call('Fetch.continueRequest', {requestId: request.requestId}).catch(error => errors.push(error.message));
        } else {
          blocked.push(request.request.url);
          call('Fetch.failRequest', {requestId: request.requestId, errorReason: 'BlockedByClient'}).catch(error => errors.push(error.message));
        }
      }
    };
    const evaluate = async expression => {
      const response = await call('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true});
      if (response.exceptionDetails) throw new Error(JSON.stringify(response.exceptionDetails));
      return response.result.value;
    };
    const wait = async (expression, attempts = 300) => {
      for (let i = 0; i < attempts; i++) {
        if (await evaluate(`(() => { try { return Boolean(${expression}); } catch { return false; } })()`)) return;
        await delay(100);
      }
      throw new Error('Timed out: ' + expression + '\n' + await evaluate('document.body.innerText') + '\n' + errors.join('\n') + '\n' + serverErrors);
    };
    const click = async id => {
      await wait('!pending');
      await evaluate(`document.getElementById(${JSON.stringify(id)}).click()`);
      await wait('!pending');
    };
    const screenshot = async name => {
      const shot = await call('Page.captureScreenshot', {format: 'png'});
      await fs.writeFile(path.join(output, name + '.png'), Buffer.from(shot.data, 'base64'));
    };
    const snapshot = () => evaluate(`(() => {
      const controller = window.workspaceLayout || workspaceLayout;
      const value = typeof controller.snapshot === 'function' ? controller.snapshot() : controller.snapshot;
      return {ratio: value.ratio, pinned: value.pinned, rich: value.rich};
    })()`);
    const rows = () => evaluate(`(() => {
      const pane = document.getElementById('photos').getBoundingClientRect();
      const cards = [...document.querySelectorAll('.photo-card')].map(node => node.getBoundingClientRect());
      const visible = cards.filter(rect => rect.top >= pane.top - 1 && rect.bottom <= pane.bottom + 1);
      const style = getComputedStyle(document.getElementById('photos'));
      const headings = [...document.querySelectorAll('.gallery-period-heading,.gallery-day-heading')]
          .filter(node => node.getBoundingClientRect().top <= (cards[0]?.top || 0));
      return {rows: new Set(visible.map(rect => Math.round(rect.top))).size,
        paneHeight: pane.height, cardHeight: cards[0]?.height || 0,
        headingsHeight: headings.reduce((sum, node) => sum + node.getBoundingClientRect().height, 0),
        threeRowSpacing: (parseFloat(style.rowGap)||0)*(headings.length+2)+(parseFloat(style.paddingTop)||0)+(parseFloat(style.paddingBottom)||0)};
    })()`);
    const visibleAnchor = () => evaluate(`(() => {
      const top = document.getElementById('photos').getBoundingClientRect().top;
      return [...document.querySelectorAll('.photo-card')].find(node => node.getBoundingClientRect().bottom > top + 1)?.dataset.id;
    })()`);
    const wheel = async deltaY => {
      const point = await evaluate(`(() => { const rect = document.getElementById('photos').getBoundingClientRect();
        return {x: rect.left + Math.min(90, rect.width / 2), y: rect.top + Math.min(90, rect.height / 2)}; })()`);
      await call('Input.dispatchMouseEvent', {type: 'mouseWheel', ...point, deltaX: 0, deltaY});
      await delay(180);
    };
    const pointerClick = async point => {
      await call('Input.dispatchMouseEvent', {type: 'mousePressed', ...point, button: 'left', buttons: 1, clickCount: 1});
      await call('Input.dispatchMouseEvent', {type: 'mouseReleased', ...point, button: 'left', buttons: 0, clickCount: 1});
    };
    const emptyGridPoint = () => evaluate(`(() => {
      const pane = document.getElementById('photos'); pane.scrollTop = 0;
      const bounds = pane.getBoundingClientRect();
      const cards = [...pane.querySelectorAll('.photo-card')].map(node => node.getBoundingClientRect());
      for (const first of cards) for (const second of cards) {
        if (second.left <= first.right || Math.abs(first.top - second.top) > 1) continue;
        const x = (first.right + second.left) / 2;
        const y = Math.max(bounds.top + 2, first.top + Math.min(50, first.height / 2));
        if (y >= bounds.bottom) continue;
        const hit = document.elementFromPoint(x, y);
        if (hit === pane) return {x, y};
      }
      throw new Error('Could not find a visible empty grid gutter');
    })()`);

    await call('Runtime.enable'); await call('Page.enable');
    await call('Fetch.enable', {patterns: [{urlPattern: '*', requestStage: 'Request'}]});
    await call('Emulation.setDeviceMetricsOverride', {width: 1366, height: 768, deviceScaleFactor: 1, mobile: false});
    await call('Page.navigate', {url: base}); await wait('state && !pending');
    await evaluate(`document.getElementById('source').value=${JSON.stringify(fixture.source)};
      document.getElementById('name').value='Layout review';
      document.getElementById('projectFolder').value=${JSON.stringify(fixture.project)};
      document.getElementById('create').requestSubmit()`);
    await wait('state?.job?.state === "completed" && result && !pending', 600);
    await evaluate('selected.clear();q.filters={queue:"all"};q.context=false;q.offset=0;syncControls();action(()=>loadWorkspace())');
    await wait('result.total === 65 && !pending');
    await wait('document.getElementById("mapDivider") && (window.workspaceLayout || typeof workspaceLayout !== "undefined")');
    await delay(300);
    const palette = await evaluate(`(() => {
      const style = node => getComputedStyle(node);
      const colors = value => value.match(/[\\d.]+/g).slice(0,3).map(Number);
      const luminance = value => colors(value).map(v => {v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4;}).reduce((n,v,i)=>n+v*[.2126,.7152,.0722][i],0);
      const contrast = (a,b) => (Math.max(luminance(a),luminance(b))+.05)/(Math.min(luminance(a),luminance(b))+.05);
      const nodes = [document.body,document.querySelector('.photo-name'),document.querySelector('.primary'),document.getElementById('search')];
      return {background:style(document.body).backgroundColor,panel:style(document.querySelector('.photo-card')).backgroundColor,
        contrasts:nodes.map(node=>contrast(style(node).color, node.matches('.photo-name')?style(node.closest('.photo-card')).backgroundColor:style(node).backgroundColor)),
        mutedContrast:contrast(style(document.querySelector('.counts')).color,style(document.querySelector('.photo-card')).backgroundColor),
        offlineLand:offlineGeography.options.style.fillColor};
    })()`);
    assert.equal(palette.background,'rgb(29, 36, 32)');
    assert.equal(palette.panel,'rgb(37, 46, 40)');
    assert.ok([...palette.contrasts,palette.mutedContrast].every(ratio=>ratio>=4.5),'Palette text contrast: '+JSON.stringify(palette));
    assert.equal(palette.offlineLand,'#354b37');
    assert.equal(await evaluate('document.getElementById("reviewWorkspace").classList.contains("media-details")'), false, 'Cards are compact by default');
    const laptopRows = await rows();
    await screenshot('layout-default-laptop');
    assert.ok(laptopRows.rows >= 2, 'Default laptop layout should show two complete compact rows: ' + JSON.stringify(laptopRows));

    // Details are opt-in and reversible without changing filters or selections.
    await click('toggleMediaDetails');
    assert.equal(await evaluate('document.getElementById("reviewWorkspace").classList.contains("media-details")'), true);
    assert.equal((await snapshot()).rich, true);
    assert.ok(await evaluate('[...document.querySelectorAll(".photo-specifications")].some(node=>node.getBoundingClientRect().height>0)'), 'Expanded metadata is visible');
    await click('toggleMediaDetails');
    assert.equal((await snapshot()).rich, false);

    // Scroll-focused grid preserves scope, filters, selection and the visible media anchor.
    await evaluate('document.getElementById("search").value="IMG_20200615";document.getElementById("search").dispatchEvent(new Event("input"))');
    await wait('result.total === 54 && !pending');
    const selectedId = await evaluate('result.items[0].id');
    await evaluate(`document.querySelector('[data-select="${selectedId}"]').click()`); await wait('selected.size === 1 && !pending');
    await evaluate('document.getElementById("photos").scrollTop = 40');
    const beforeAnchor = await visibleAnchor();
    const beforeScroll = await evaluate('document.getElementById("photos").scrollTop');
    await wheel(80); await wheel(80); await wait('document.getElementById("reviewWorkspace").classList.contains("grid-focused")');
    assert.ok(await evaluate('document.getElementById("showMap").getBoundingClientRect().height > 0'), 'Collapsed gallery offers Show map');
    const afterAnchor = await visibleAnchor();
    const afterScroll = await evaluate('document.getElementById("photos").scrollTop');
    assert.ok(afterScroll >= beforeScroll - 2 && afterScroll <= beforeScroll + 200,
      'Auto-collapse preserves scroll progress apart from the normal wheel movement: ' + JSON.stringify({beforeScroll,afterScroll,beforeAnchor,afterAnchor}));
    assert.equal(await evaluate('q.filters.search'), 'IMG_20200615');
    assert.equal(await evaluate(`selected.has(${JSON.stringify(selectedId)})`), true);
    await evaluate('document.getElementById("photos").scrollTop = 280');
    await wheel(-100);
    assert.equal(await evaluate('document.getElementById("reviewWorkspace").classList.contains("grid-focused")'), true, 'Upward scrolling in the middle stays grid-focused');
    await evaluate('document.getElementById("photos").scrollTop = 0');
    await wheel(-120); await wait('!document.getElementById("reviewWorkspace").classList.contains("grid-focused")');
    await delay(250);
    assert.ok(await evaluate('Math.abs(map.getSize().y-document.getElementById("mapPanel").getBoundingClientRect().height)<3'), 'Leaflet follows the settled expanded map height');

    await click('pinMap'); assert.equal((await snapshot()).pinned, true);
    await evaluate('document.getElementById("photos").scrollTop = 40'); await wheel(220);
    assert.equal(await evaluate('document.getElementById("reviewWorkspace").classList.contains("grid-focused")'), false, 'Pin blocks auto-collapse');
    await click('pinMap'); assert.equal((await snapshot()).pinned, false);
    await delay(300);

    // Native drag and keyboard movement resize and pin the map.
    const beforeDrag = await snapshot();
    const divider = await evaluate('(() => {const r=document.getElementById("mapDivider").getBoundingClientRect();return {x:r.left+r.width/2,y:r.top+r.height/2};})()');
    const dragTarget = await evaluate(`(()=>{const n=document.elementFromPoint(${divider.x},${divider.y});window.__dragEvents=[];for(const type of ['pointerdown','pointermove','pointerup','lostpointercapture'])document.addEventListener(type,e=>{if(window.__dragEvents.length<15)window.__dragEvents.push({type:e.type,target:e.target.id||e.target.className,path:e.composedPath().slice(0,5).map(n=>n.tagName+'#'+n.id),x:e.clientX,y:e.clientY,button:e.button,buttons:e.buttons})},true);return {hit:n?.outerHTML?.slice(0,180),view,narrow:matchMedia('(max-width:760px)').matches,disabled:document.getElementById('mapDivider').disabled}})()`);
    await call('Input.dispatchMouseEvent', {type:'mousePressed', ...divider, button:'left', buttons:1, clickCount:1});
    const pressed=await evaluate('({resizing:document.getElementById("reviewWorkspace").classList.contains("resizing-map"),events:window.__dragEvents.length})');
    await call('Input.dispatchMouseEvent', {type:'mouseMoved', x:divider.x, y:divider.y+60, buttons:1});
    await call('Input.dispatchMouseEvent', {type:'mouseReleased', x:divider.x, y:divider.y+60, button:'left', buttons:0, clickCount:1});
    await delay(200);
    const afterDrag = await snapshot();
    assert.ok(afterDrag.ratio > beforeDrag.ratio + .01, 'Dragging grows the map: ' + JSON.stringify({beforeDrag,afterDrag,divider,dragTarget,pressed,events:await evaluate('window.__dragEvents'),errors}));
    assert.equal(afterDrag.pinned, true, 'Dragging pins the chosen size');
    await evaluate('document.getElementById("mapDivider").focus()');
    await call('Input.dispatchKeyEvent', {type:'keyDown', key:'ArrowUp', code:'ArrowUp', windowsVirtualKeyCode:38});
    await call('Input.dispatchKeyEvent', {type:'keyUp', key:'ArrowUp', code:'ArrowUp', windowsVirtualKeyCode:38});
    assert.ok((await snapshot()).ratio < afterDrag.ratio, 'Arrow key resizes the split');

    await click('mapFocusView');
    assert.equal(await evaluate('view'), 'map-only');
    assert.equal(await evaluate('document.getElementById("galleryPanel").getBoundingClientRect().height === 0'), true, 'Full map hides the gallery');
    await click('gridView');
    assert.equal(await evaluate('view'), 'grid');
    assert.ok(await evaluate('document.getElementById("timeline").getBoundingClientRect().width > 0'), 'Timeline remains available in grid view');
    assert.ok(await evaluate('document.getElementById("timeline").getBoundingClientRect().right <= document.getElementById("photos").getBoundingClientRect().left + 2'), 'Grid timeline remains on the left');
    await evaluate('document.getElementById("photos").scrollTop = 0');
    const gridRows = await rows();
    await screenshot('layout-full-grid-laptop');
    if (gridRows.paneHeight >= gridRows.cardHeight * 3 + gridRows.headingsHeight + gridRows.threeRowSpacing) {
      assert.ok(gridRows.rows >= 3, 'Full grid fits three complete rows: ' + JSON.stringify(gridRows));
    }
    await click('mapView');
    assert.equal(await evaluate('view'), 'map');
    assert.equal(await evaluate('q.filters.search'), 'IMG_20200615', 'Changing views preserves filters');
    assert.equal(await evaluate(`selected.has(${JSON.stringify(selectedId)})`), true, 'Changing views preserves selection');

    // Protected surfaces do not dismiss an editor; genuine empty background does.
    await evaluate(`document.querySelector('[data-open="${selectedId}"]').click()`); await wait('active && !pending');
    await evaluate('document.getElementById("edit-city").click()');
    assert.equal(await evaluate('active.id'), selectedId);
    await click('fitScope'); assert.equal(await evaluate('active.id'), selectedId);
    await evaluate('document.getElementById("map").dispatchEvent(new MouseEvent("click",{bubbles:true}))');
    assert.equal(await evaluate('active.id'), selectedId);
    await evaluate(`document.querySelector('[data-open="${selectedId}"]').click()`); await wait('active && !pending');
    assert.equal(await evaluate('active.id'), selectedId, 'Clicking a card keeps details open');
    await pointerClick(await emptyGridPoint()); await wait('active === null && !pending');
    assert.equal(await evaluate(`selected.has(${JSON.stringify(selectedId)})`), true, 'Click-away does not clear selection');

    await evaluate(`document.querySelector('[data-open="${selectedId}"]').click()`); await wait('active && !pending');
    const unsaved = 'Unsaved click-away test';
    await evaluate(`document.getElementById('edit-city').value=${JSON.stringify(unsaved)};document.getElementById('edit-city').dispatchEvent(new Event('input',{bubbles:true}))`);
    await pointerClick(await emptyGridPoint()); await wait('document.getElementById("leaveDialog").open');
    assert.equal(await evaluate('active.id'), selectedId);
    await evaluate('document.getElementById("stay").click()'); await wait('!document.getElementById("leaveDialog").open && !pending');
    assert.equal(await evaluate('document.getElementById("edit-city").value'), unsaved, 'Back keeps unsaved edits');
    await pointerClick(await emptyGridPoint()); await wait('document.getElementById("leaveDialog").open');
    await evaluate('document.getElementById("leave").click()'); await wait('active === null && !pending');
    assert.notEqual(await evaluate(`(async()=> (await itemsFor([${JSON.stringify(selectedId)}]))[0].values.city)()`), unsaved, 'Discarded click-away edits are not saved');

    await call('Emulation.setDeviceMetricsOverride', {width:390,height:844,deviceScaleFactor:1,mobile:true});
    await click('gridView'); await delay(250);
    assert.equal(await evaluate('document.documentElement.scrollWidth <= innerWidth'), true, 'Narrow layout has no horizontal overflow');
    await screenshot('layout-compact-mobile');
    assert.deepEqual(errors, [], 'No JavaScript exceptions');
    assert.deepEqual(blocked, [], 'No unexpected external requests');
    const report = {passed:true, fixture:fixture.project, tileRequests, palette,
      laptopRows, gridRows, beforeDrag, afterDrag, scrollTransition:{beforeScroll,afterScroll,beforeAnchor,afterAnchor},
      checks:['compact laptop rows','opt-in metadata','scroll collapse and top-only restore','pin override',
        'drag and keyboard resizing','selection/filter/anchor persistence','full map and full grid modes',
        'persistent timeline','protected click surfaces','clean click-away dismissal',
        'dirty click-away Back/Discard guard','narrow no overflow'], screenshots:output};
    await fs.writeFile(path.join(output,'browser-layout-results.json'), JSON.stringify(report,null,2));
    console.log(JSON.stringify(report,null,2));
    await call('Browser.close');
  } finally {
    ws?.close();
    if (chrome?.exitCode === null) chrome.kill();
    if (server.exitCode === null) server.kill();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
