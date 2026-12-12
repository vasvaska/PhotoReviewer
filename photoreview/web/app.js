'use strict';
function themeColor(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fields = {date:'Date',time:'Time',city:'Place',country:'Country',latitude:'Latitude',longitude:'Longitude'};
let state, token, pending = false, active = null, dirty = false, map, markers, focusPin, pickPin, rectangle, dragStart;
let mode = '', selected = new Map(), cache = new Map(), result, batch, comparison, preview, placeData = [], mapLabels;
let sequence = 0, polling = false, lastJob = '', leaveResolve, returnFocus;
let q = {scope:{folder:'',from:'',to:'',undated:true},filters:{queue:'needs'},context:false,sort:'date',offset:0,limit:48,page_size:'auto',gap:24};
let view = 'map', needsFit = true, mapTimer, searchTimer, toastTimer, synchronizing = false;
let batchProposals=new Map(),usingSuggestions=false,usingCopy=false,batchPreview=false,renamingView=null;
let streetLayer, offlineGeography, streetFailures=0,streetLoads=0,streetActive=false,mapPreference=localStorage.getItem('map-detail')||'auto';
const removalPendingIds=new Set();let removalSequence=0;
let workspaceLayout;
let queuedNavigation=null, mapRefreshRequested=false, lastQueryZoom=null;
let locationGesture;
let reviewOffset=0;
const activities=new Map();let activitySequence=0;
function activity(label){const id=++activitySequence;activities.set(id,label);renderActivity();return ()=>{activities.delete(id);renderActivity();};}
function renderActivity(){
  const label=[...activities.values()].at(-1)||'',active=activities.size>0,workspace=!$('workspace').hidden;
  // Outside a library (chooser) a floating notice is used; inside, the inline status below.
  const node=$('requestActivity');node.hidden=!active||workspace;node.querySelector('span').textContent=label;node.setAttribute('aria-busy',String(active));
  renderViewStatus(label,active&&workspace);
}
// Persistent, non-blocking refresh indicator in the queue bar: shown after a short
// delay (no flicker on instant refreshes) and kept long enough to be noticed.
let viewStatusShownAt=0,viewStatusTimer=0;
function renderViewStatus(label,active){
  const node=$('viewStatus'),bar=node.closest('.queue-bar'),shown=node.classList.contains('is-active');clearTimeout(viewStatusTimer);
  for(const id of ['photos','map'])$(id)?.setAttribute('aria-busy',String(active));
  const show=()=>{node.classList.add('is-active');bar.classList.add('is-updating');viewStatusShownAt=Date.now();};
  const hide=()=>{node.classList.remove('is-active');bar.classList.remove('is-updating');};
  if(active){node.querySelector('span').textContent=label;if(!shown)viewStatusTimer=setTimeout(show,120);}
  else if(shown)viewStatusTimer=setTimeout(hide,Math.max(0,450-(Date.now()-viewStatusShownAt)));
}
let draftNotice=null, savingDrafts=0, titleError=false, dismissedNotice='', visibleNotice='', pickedTargets=null;

function notify(text,undo=null,undoId='undoRemoval') {const node=$('toast');node.textContent=text;if(undo){const button=document.createElement('button');button.type='button';button.id=undoId;button.textContent='Undo';button.onclick=()=>navigate(async()=>{node.hidden=true;await undo();},undoId);node.append(button);}node.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>node.hidden=true,undo?8000:3500);}
function message(text) { $('message').querySelector('span').textContent=text; $('message').hidden=!text; }
function url(route, args={}) { return route+'?'+new URLSearchParams({project:state.project.id,...args}); }
function thumb(p) { return url('/api/thumbnail',{id:p.id,...(p.thumbnail_key?{v:p.thumbnail_key}:{})}); }
async function api(route, body) {
  const labels={'/api/query':'Updating view…','/api/items':'Loading media…','/api/selection':'Loading selection…','/api/selection/range':'Selecting items…','/api/changes/preview':'Preparing review…','/api/changes/write':'Starting writes…','/api/review/save':'Saving drafts…','/api/project/open':'Opening library…','/api/project/create':'Creating library…','/api/duplicates/reject':'Updating duplicate matches…','/api/duplicates/rejections/undo':'Restoring duplicate matches…','/api/project/completion':'Checking project storage…','/api/project/files':'Loading file list…','/api/project/complete':'Completing project…','/api/project/export':'Exporting report…','/api/changes/cancel':'Cancelling item…','/api/removals/stage':'Updating removal queue…'};
  const path=route.split('?')[0],finish=path==='/api/state'?()=>{}:activity(labels[path]||'Loading…');
  const saving=route==='/api/review/save';
  if(saving){savingDrafts++;renderPageTitle();}
  try {
  const response=await fetch(route,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-PhotoReview-Token':token},body:JSON.stringify({project_id:state?.project?.id,...body})});
  const value=await response.json(); if(!response.ok) throw new Error(value.error||'Request failed');
  if(state?.project?.completed&&['/api/review/save','/api/review/note','/api/duplicates/keep','/api/duplicates/reject','/api/duplicates/rejections/undo','/api/removals/stage','/api/changes/cancel','/api/recovery/restore','/api/project/relink','/api/replacement/accept'].includes(path)){state.project.completed=null;$('completionButton').textContent='Complete project';$('libraryButton').title=state.project.name;}
  if(saving){draftNotice={id:'draft-'+Date.now(),at:Date.now(),count:value.saved||0,metadata:body.updates.some(p=>Object.keys(p.changes||{}).some(k=>k in fields))};renderOperation();}
  if(route==='/api/changes/cancel'){draftNotice=null;renderOperation();}
  return value;
  } finally {finish();if(saving){savingDrafts--;renderPageTitle();}}
}
async function action(fn) { if(pending)return; pending=true;titleError=false; document.body.classList.add('busy'); try{await fn();}catch(error){titleError=true;message(error.message);}finally{pending=false;document.body.classList.remove('busy');renderPageTitle();queueMicrotask(drainNavigation);} }
function renderPageTitle(){document.title=PhotoReviewFeedback.title({state,dirty,saving:!!savingDrafts,draft:draftNotice,ready:!!state&&(!state.project||!!result),error:titleError});}
function navigate(fn, key='filters') {
  const projectId=state?.project?.id;
  queuedNavigation??=new Map();
  queuedNavigation.set(key,()=>{if(state?.project?.id===projectId)return fn();});
  drainNavigation();
}
function drainNavigation() {
  if(pending)return;
  if(queuedNavigation){const [key,next]=queuedNavigation.entries().next().value;queuedNavigation.delete(key);if(!queuedNavigation.size)queuedNavigation=null;void action(next);}
  else if(mapRefreshRequested){mapRefreshRequested=false;if(map&&map.getZoom()!==lastQueryZoom)void action(()=>loadWorkspace({mapOnly:true}));}
}
async function guard(fn) { if(dirty){$('leaveDialog').showModal();const discard=await new Promise(resolve=>leaveResolve=resolve);if(!discard)return false;dirty=false;if(active)renderEditor();}await fn();return true; }
function busy() { return ['running','cancelling'].includes(state?.job?.state)||state?.operation?.job?.state==='running'; }
// Background queue: edits stay available during analysis; only writes lock editing.
function writing() { return state?.operation?.job?.state==='running'; }
function queuedJobs() { return (state?.jobs||[]).filter(j=>j.state==='queued'); }
function jobsActive() { return (state?.jobs||[]).some(j=>['queued','running'].includes(j.state)); }
function analysisPending() { return ['running','cancelling'].includes(state?.job?.state)||(state?.jobs||[]).some(j=>j.kind==='analysis'&&['queued','running'].includes(j.state)); }
const JOB_STATES={queued:'Queued',running:'Running',completed:'Completed',failed:'Failed',cancelled:'Cancelled'};
function renderJobs(){
  const jobs=state?.jobs||[],node=$('jobs'),count=jobs.filter(j=>['queued','running'].includes(j.state)).length;
  node.hidden=!state?.project||!jobs.length;if(node.hidden){node.open=false;return;}
  $('jobsCount').textContent=count?String(count):'';$('jobsCount').hidden=!count;node.classList.toggle('has-active-jobs',!!count);
  $('jobsSummary').setAttribute('aria-label',`Background jobs: ${count} active, ${jobs.length-count} finished`);
  const order={running:0,queued:1};
  $('jobsList').innerHTML=[...jobs].sort((a,b)=>(order[a.state]??2)-(order[b.state]??2)||(a.state in order?0:b.created.localeCompare(a.created))).map(j=>{
    const p=j.progress,total=p?.total||0,done=Math.min(p?.done||0,total);
    const progress=j.state==='running'?`<progress ${total?`max="${total}" value="${done}"`:''} aria-label="${esc(j.label)} progress"></progress><small>${esc(p?.stage||'Starting')}${total?` · ${done.toLocaleString()} / ${total.toLocaleString()}`:''}</small>`:'';
    const cancel=j.state==='queued'||(j.state==='running'&&j.kind==='analysis')?`<button type="button" class="quiet" data-cancel-job="${j.id}">${j.state==='queued'?'Remove':'Cancel'}</button>`:'';
    return `<li class="job job-${j.state}" data-job="${j.id}"><div class="job-heading"><strong>${esc(j.label)}</strong><span class="job-state">${JOB_STATES[j.state]||esc(j.state)}</span>${cancel}</div>${progress}${j.error?`<small class="job-error">${esc(j.error)}</small>`:''}</li>`;}).join('');
}
function inputType(key) { return key==='date'?'date':key==='time'?'time':['latitude','longitude'].includes(key)?'number':'text'; }
function inputAttrs(key) { return key==='time'?'step="1"':key==='latitude'?'step="any" min="-90" max="90"':key==='longitude'?'step="any" min="-180" max="180"':''; }
function coordinate(p) { const v=p.values;if(v.latitude===''||v.longitude==='')return null;const a=Number(v.latitude),b=Number(v.longitude);return Number.isFinite(a+b)?[a,b]:null; }
function textValues(values) { return Object.entries(values).map(([key,value])=>`${fields[key]||key}: ${value||'—'}`).join(' · '); }

function syncControls() {
  for(const id of ['folder','from','to'])$(id).value=q.scope[id]||'';
  $('undated').checked=q.scope.undated;
  for(const id of ['search','media','gps','city','country'])$(id).value=q.filters[id]||'';
  syncGpsControls();
  $('showContext').checked=q.context; $('sort').value=q.sort;
  $('pageSize').value=q.page_size||'auto';$('gap').value=String(q.gap||24);
  $('dateSummary').textContent=q.scope.from||q.scope.to?`${q.scope.from||'…'} – ${q.scope.to||'…'}`:'Dates';
  for(const button of document.querySelectorAll('[data-queue]'))button.setAttribute('aria-pressed',String(button.dataset.queue===q.filters.queue));
  syncViewControls();
}
function syncGpsControls(value=q.filters.gps||'') { $('gpsWith').setAttribute('aria-pressed',String(value==='with'));$('gpsWithout').setAttribute('aria-pressed',String(value==='without')); }
function syncViewControls() {
  $('mapView').setAttribute('aria-pressed',String(view==='map'));$('gridView').setAttribute('aria-pressed',String(view==='grid'));
  $('mapFocusView').setAttribute('aria-pressed',String(view==='map-only'));
  $('reviewWorkspace').classList.toggle('grid-only',view==='grid');
  workspaceLayout?.syncView(view);
}
function remember() { if(state?.project)localStorage.setItem('workspace:'+state.project.id,JSON.stringify({q,view,layout:workspaceLayout?.snapshot()})); }
function restoreView() { let preferences;try{const value=JSON.parse(localStorage.getItem('workspace:'+state.project.id)||'null');if(value){q=value.q;view=value.view||'map';preferences=value.layout;}}catch{}q.offset=0;workspaceLayout?.restore(preferences);syncControls(); }
async function refresh(load=false) {
  const previous=state?.project?.id;state=await api('/api/state');token=state.token;renderRecentPlaces();$('appVersion').textContent=state.version?'Photo Review '+state.version:'';
  const project=state.project;
  for(const id of ['libraryButton','analyze','reviewChanges','recoveryButton','savedViewsButton','duplicateDecisionsButton','completionButton'])$(id).hidden=!project;
  $('recentSection').hidden=!state.recent.length;
  $('recent').innerHTML=state.recent.map((p,i)=>`<button data-recent="${i}"><strong>${esc(p.name)}${(p.folder===project?.folder?project.completed:p.completed)?' <span class="badge">Completed</span>':''}</strong><small>${esc(p.folder)}</small></button>`).join('');
  if(!project){$('chooser').hidden=false;$('workspace').hidden=true;return;}
  if(previous!==project.id){placeSearch.close();searchPin?.remove();searchPin=null;removalPendingIds.clear();$('toast').hidden=true;draftNotice=null;dismissedNotice='';queuedNavigation=null;mapRefreshRequested=false;lastQueryZoom=null;selected.clear();cache.clear();active=null;dirty=false;$('inspector').hidden=true;restoreView();needsFit=true;load=true;}
  $('chooser').hidden=true;$('workspace').hidden=false;$('libraryButton').textContent=project.name;
  $('completionButton').textContent=project.completed?'Project completed':'Complete project';$('libraryButton').title=project.completed?'Completed '+new Date(project.completed.at).toLocaleString():project.name;
  const job=state.job, running=['running','cancelling'].includes(job?.state);
  $('analysisProgress').hidden=!running;
  if(running){$('stageName').textContent=job.summary?.stage||'Inventory';$('stageCount').textContent=job.summary?.total?`${job.processed} / ${job.summary.total}`:String(job.processed);$('stagePath').textContent=job.current_path;
    if(job.summary?.total){$('stageProgress').max=job.summary.total;$('stageProgress').value=job.processed;}else $('stageProgress').removeAttribute('value');}
  for(const id of ['saveEdit','editSelected','compareSelected','reviewChanges'])$(id).disabled=writing();
  for(const id of ['notDuplicateItem','notDuplicates'])$(id).disabled=busy();
  $('libraryButton').disabled=busy()||jobsActive();
  $('analyze').disabled=analysisPending();$('analyze').textContent=busy()&&!analysisPending()?'Queue analysis':'Analyze';
  $('analyze').title=analysisPending()?'Analysis is already running or queued':busy()?'Runs after the current job':'';
  $('setLocation').disabled=writing()||(!selected.size&&!active);
  renderJobs();
  const jobKey=job?job.id+job.state:'';
  if(lastJob&&lastJob!==jobKey&&job?.state==='failed')message(job.error);
  const finished=lastJob!==jobKey&&job?.state==='completed';lastJob=jobKey;
  renderOperation();
  if(load||finished)await loadWorkspace();
  if(finished&&q.filters.queue==='needs'&&!result.queues.needs){q.filters.queue=result.queues.suggestions?'suggestions':'all';syncControls();await loadWorkspace();}
}
function renderOperation() {
  const op=state.operation,job=op?.job,node=$('operationProgress');
  renderPageTitle();
  const draftNew=draftNotice&&job?.state!=='running'&&!op?.interrupted&&(!job?.finished||draftNotice.at>Date.parse(job.finished));
  visibleNotice=draftNew?draftNotice.id:job?.id||'recovery';
  if(dismissedNotice===visibleNotice&&!op?.interrupted){node.hidden=true;return;}
  if(draftNew){node.hidden=false;node.dataset.state='draft';node.innerHTML=`<strong>Draft saved</strong><span>${draftNotice.count} ${draftNotice.count===1?'item':'items'} · ${draftNotice.metadata?'Review changes to write metadata':'Saved to library'}</span><button id="closeResults" class="quiet" aria-label="Dismiss save summary">×</button>`;return;}
  node.hidden=!job&&!op?.interrupted;
  if(op?.interrupted){node.innerHTML='<strong>Interrupted operation</strong><button id="openReconcile">Recovery</button>';return;}
  if(!job)return;
  const model=PhotoReviewFeedback.operation(job);node.dataset.state=model.failed?'errors':job.state;
  if(job.state==='running'||job.state==='completed')node.innerHTML=`<strong>${esc(model.headline)}</strong><progress max="${job.total||1}" ${job.total?`value="${job.done||0}"`:''} aria-label="Write progress"></progress><span>${esc(model.summary)}</span>${model.running&&job.active?`<span class="operation-file">${esc(job.active.rel)}</span>`:''}${!model.running?'<button id="showWriteResults">View results</button>':''}${model.failed?`<button id="reviewErrors">Review ${model.failed} ${model.failed===1?'error':'errors'}</button>`:''}${job.moved?`<button id="openRecoveryResult">Recovery</button>`:''}${!model.running?'<button id="closeResults" class="quiet" aria-label="Dismiss write summary">×</button>':''}`;
  else node.hidden=true;
}
async function showOperationResults(errorsOnly=false){
  const job=state.operation?.job;if(!job)return;
  let rows=job.results;
  if(!rows){const succeeded=await itemsFor(job.succeeded||[]);rows=[...succeeded.map(p=>({rel:p.rel,status:'completed'})),...(job.failed||[]).map(p=>({...p,status:'failed'}))];}
  const model=PhotoReviewFeedback.operation(job),times=[job.finished?`Finished ${new Date(job.finished).toLocaleString()}`:'',job.written_embedded?`${job.written_embedded} embedded`:'',job.written_companions?`${job.written_companions} XMP ${job.written_companions===1?'companion':'companions'}`:''].filter(Boolean);
  $('operationResultsContent').innerHTML=`<p class="result-summary">${esc(model.headline)} · ${esc(model.summary)}</p>${times.length?`<p class="detail-meta">${esc(times.join(' · '))}</p>`:''}`+rows.filter(p=>!errorsOnly||p.status==='failed').map(p=>`<section class="change-entry"><strong>${esc(p.rel||'Operation')}</strong><span class="badge ${p.status==='failed'?'error-badge':''}">${p.status==='verified'?`${p.storage==='XMP'?'XMP companion':'Embedded metadata'} · verified`:p.status==='moved'?'Moved to recovery':p.status==='already_removed'?'Removed outside the app':p.status==='failed'?'Failed':'Completed'}</span>${p.error?`<p class="error">${esc(p.error)}</p>`:''}${p.changes?`<dl>${Object.entries(p.changes).map(([k,v])=>`<div><dt>${esc(fields[k]||k)}</dt><dd>${esc(p.before?.[k]||'Not set')} → <strong>${esc(v||'Cleared')}</strong></dd></div>`).join('')}</dl>`:''}${p.backup?`<details><summary>Backup</summary><div class="target-list">${esc(p.backup)}</div></details>`:''}${p.recovery?`<details><summary>Recovery files</summary><div class="target-list">${p.recovery.map(path=>`<div>${esc(path)}</div>`).join('')}</div></details>`:''}</section>`).join('');
  $('operationResultsDialog').showModal();
}
async function loadWorkspace(options={}) {
  if(!state?.project)return;
  const seq=++sequence;
  q.limit=typeof galleryPageLimit==='function'?galleryPageLimit():Math.min(768,Number(q.page_size)||48);
  const zoom=map?.getZoom()??4;
  const value=await api('/api/query',{...q,selected:[...selected.keys()],zoom});
  if(seq!==sequence)return;
  result=value;lastQueryZoom=zoom;
  q.offset=value.offset;q.limit=value.limit;
  value.items.forEach(p=>{cache.set(p.id,p);if(selected.has(p.id))selected.set(p.id,p);});
  if(!options.mapOnly){
    const folder=q.scope.folder;
    const parents=new Set(value.folders.flatMap(f=>{const parts=f.split('/');return parts.map((_,i)=>parts.slice(0,i+1).join('/'));}).filter(x=>x!=='.'));
    $('folder').innerHTML='<option value="">Entire library</option>'+[...parents].sort().map(f=>`<option value="${esc(f)}">${esc(f)}</option>`).join('');$('folder').value=folder;
    renderGallery();
    workspaceLayout?.update();
  }
  for(const button of document.querySelectorAll('[data-queue]'))button.querySelector('span').textContent=value.queues[button.dataset.queue];
  $('counts').innerHTML=`<span class="legend-match">Matching ${value.matching.toLocaleString()}</span>${q.context?`<span class="legend-other">Other ${value.other.toLocaleString()}</span>`:''}`;
  $('reviewChanges').textContent=`Review changes${value.queues.ready?' · '+value.queues.ready:''}`;
  renderSelection();renderFilterChips();renderTimeline();await ensureMap();renderMarkers();remember();
}
// Media grid: date/event headers share the same columns as the cards.
let galleryAnchor=null;
function gallerySelectionKey(){return JSON.stringify([state?.project?.id,q.scope,q.filters,q.sort,q.context]);}
function galleryPageLimit(){
  const choice=q.page_size??'auto';
  if(choice!=='auto')return Math.min(768,Math.max(1,Number(choice)||48));
  const node=$('photos'),width=node?.clientWidth||$('galleryPanel')?.clientWidth||960;
  let columns=Math.max(1,Math.floor((width-24+12)/(180+12)));
  if(node&&typeof getComputedStyle==='function'){
    const tracks=getComputedStyle(node).gridTemplateColumns;
    if(/^\d+(?:\.\d+)?px(?:\s+\d+(?:\.\d+)?px)*$/.test(tracks))columns=tracks.trim().split(/\s+/).length;
  }
  const cardHeight=node?.querySelector?.('.photo-card')?.offsetHeight||($('reviewWorkspace')?.classList?.contains('media-details')?300:170);
  const rows=Math.max(1,Math.ceil((node?.clientHeight||320)/(cardHeight+12)));
  return Math.min(768,Math.max(columns*rows,Math.ceil(48/columns)*columns));
}
function galleryDateLabel(day){
  if(!day||day==='unknown')return 'Unknown date';
  const value=new Date(day+'T12:00:00');
  return Number.isNaN(value.valueOf())?day:value.toLocaleDateString(undefined,{weekday:'short',day:'numeric',month:'short',year:'numeric'});
}
function galleryDuration(value){
  const number=Number(value);if(!Number.isFinite(number)||number<=0)return '';
  const seconds=Math.round(number),hours=Math.floor(seconds/3600),minutes=Math.floor(seconds%3600/60);
  return hours?`${hours}:${String(minutes).padStart(2,'0')}:${String(seconds%60).padStart(2,'0')}`:`${minutes}:${String(seconds%60).padStart(2,'0')}`;
}
function galleryBytes(value){const bytes=Number(value);if(!Number.isFinite(bytes)||bytes<0)return '';return bytes>=1024**3?(bytes/1024**3).toFixed(1)+' GB':bytes>=1024**2?(bytes/1024**2).toFixed(1)+' MB':bytes>=1024?(bytes/1024).toFixed(0)+' KB':bytes+' B';}
function galleryCard(photo){
  const p=photo,v=p.values,place=[v.city,v.country].filter(Boolean).join(', '),duration=galleryDuration(p.duration);
  const specifications=[p.format,p.width&&p.height?`${p.width} × ${p.height}`:'',duration,galleryBytes(p.size)].filter(Boolean).join(' · ');
  const gps=coordinate(p),camera=[p.camera,p.lens].filter(Boolean).join(' · '),encoding=[p.frame_rate?`${Number(p.frame_rate).toFixed(2).replace(/\.?0+$/,'')} fps`:'',p.video_codec,p.audio_codec].filter(Boolean).join(' · ');
  const status=p.state!=='present'?p.state==='changed'?'File replaced':p.state==='missing'?'Missing file':p.state:p.error?'Read error':p.marked?'Removal':Object.keys(p.changes||{}).length?'Ready':p.conflict&&!p.reviewed?'Conflicting details':p.reviewed?'Reviewed':p.needs_review?'Needs review':'';
  return `<article class="photo-card ${p.matching?'':'context'} ${selected.has(p.id)?'selected':''} ${active?.id===p.id?'active':''} ${p.marked?'removal-marked':''}" data-id="${p.id}" data-day="${esc(p.day||v.date||'unknown')}" draggable="true"><button class="open-photo" data-open="${p.id}" title="Double-click for large preview" aria-label="Open ${esc(p.name)}"><span class="card-preview">${p.state==='present'&&!p.error?`<img src="${thumb(p)}" alt="" loading="lazy" decoding="async" draggable="false">`:`<span class="thumb-fallback">${esc(p.state==='present'?'Preview unavailable':status)}</span>`}${p.media_type==='video'?`<span class="video-marker${duration?'':' no-duration'}" title="${duration?'Video · '+esc(duration):'Video'}"><span aria-hidden="true">▶</span> <span class="video-duration">${esc(duration||'Video')}</span></span>`:''}</span><span class="photo-info"><strong class="photo-name">${esc(p.name)}</strong><span class="photo-date"><span class="photo-compact-date">${esc(v.date||'Unknown date')}${v.city||v.country?' · '+esc(v.city||v.country):''}</span><span class="photo-full-date">${esc(galleryDateLabel(v.date))}${v.time?' · '+esc(v.time):''}</span></span>${place?`<span class="photo-place">${esc(place)}</span>`:''}<small class="photo-folder">${esc(p.folder==='.'?'':p.folder)}</small><small class="photo-specifications">${esc(specifications)}</small>${encoding?`<small class="photo-encoding">${esc(encoding)}</small>`:''}${gps?`<small class="photo-gps">${gps.map(n=>n.toFixed(5)).join(', ')}</small>`:''}${camera?`<small class="photo-camera">${esc(camera)}</small>`:''}${p.values.note?`<small class="photo-note">${esc(p.values.note)}</small>`:''}<span class="photo-statuses">${!p.matching?'<span class="badge context-badge">Other</span>':''}${status?`<span class="badge ${p.error?'error-badge':''}">${esc(status)}</span>`:''}${p.storage==='XMP'?'<span class="badge">XMP companion</span>':''}</span></span></button><label class="photo-check"><input type="checkbox" data-select="${p.id}" aria-label="Select ${esc(p.name)}" ${selected.has(p.id)?'checked':''}></label><button class="card-removal" ${removalPendingIds.has(p.id)||busy()?'disabled':''} data-remove-item="${p.id}" title="${p.marked?'Undo removal':'Remove '+esc(p.name)}" aria-label="${p.marked?'Undo removal of':'Remove'} ${esc(p.name)}">${p.marked?'Undo':'Remove'}</button>${p.duplicate_groups?.length?`<button class="card-not-duplicate not-duplicate-action" data-reject-duplicate="${p.id}" ${busy()?'disabled':''} aria-label="Mark ${esc(p.name)} as not a duplicate">Not a duplicate</button>`:''}</article>`;
}
function galleryHeaderState(items,metadata){
  const matching=items.filter(p=>p.matching),count=Number(metadata?.matching??matching.length),selectedCount=Number(metadata?.selected??matching.filter(p=>selected.has(p.id)).length);
  return {count,checked:count>0&&selectedCount===count,partial:selectedCount>0&&selectedCount<count};
}
function galleryEventLabel(start,end){
  if(!start)return 'Unknown date';
  const first=start.slice(0,10),last=(end||start).slice(0,10);
  if(first!==last)return `${galleryDateLabel(first)} – ${galleryDateLabel(last)}`;
  const a=start.slice(11,16),b=(end||start).slice(11,16);
  return `${galleryDateLabel(first)}${a&&b&&a!==b?' · '+a+'–'+b:''}`;
}
// Month indicator: the month of the first card in view, updated while scrolling.
function galleryMonthLabel(day){
  if(!day||day==='unknown')return 'Unknown date';
  const value=new Date(day.slice(0,10)+'T12:00:00');
  return Number.isNaN(value.valueOf())?day:value.toLocaleDateString(undefined,{month:'long',year:'numeric'});
}
let galleryMonthFrame=0;
function updateGalleryMonth(){
  galleryMonthFrame=0;const node=$('photos'),label=$('gridMonth');if(!node?.getBoundingClientRect||!label)return;
  const top=node.getBoundingClientRect().top,card=[...node.querySelectorAll('.photo-card')].find(n=>n.getBoundingClientRect().bottom>top+1);
  label.hidden=!card;if(!card)return;
  const text=galleryMonthLabel(card.dataset.day);if(label.textContent!==text)label.textContent=text;
}
function scheduleGalleryMonth(){if(!galleryMonthFrame)galleryMonthFrame=requestAnimationFrame(updateGalleryMonth);}
function renderGallery() {
  const scroll=$('photos').scrollTop,items=result.items;
  if(galleryAnchor&&galleryAnchor.key!==gallerySelectionKey())galleryAnchor=null;
  let output='',lastEvent=null,lastDay=null,previousStamp=null,localEvent=0;
  for(const p of items){
    const day=p.day||p.values.date||'unknown';
    if(q.sort==='date'){
      const stamp=p.values.date?Date.parse(p.values.date+'T'+(p.values.time||'12:00:00')):null;
      if(lastEvent===null||stamp!==null&&previousStamp!==null&&stamp-previousStamp>Number(q.gap||24)*3600000)localEvent++;
      const event=p.event_id??(stamp===null?'unknown':'local-'+localEvent);
      if(event!==lastEvent){
        let mergedDay=false;
        if(p.event_start&&p.event_end){
          const periodItems=items.filter(item=>item.event_id===event),metadata=(Array.isArray(result.periods)?result.periods.find(value=>value.id===event):result.periods?.[event])||{matching:p.event_matching,selected:p.event_selected};
          const status=galleryHeaderState(periodItems,metadata);
          mergedDay=p.event_start.slice(0,10)===day&&p.event_end.slice(0,10)===day&&status.count===Number(result.day_counts?.[day]?.matching);
          output+=`<div class="gallery-period-heading"><label class="check"><input type="checkbox" data-select-period="${esc(JSON.stringify([p.event_start,p.event_end]))}" ${mergedDay?`data-select-day="${esc(day)}"`:''} ${status.checked?'checked':''} ${!status.count?'disabled':''} data-partial="${status.partial}" aria-label="Select matching items in ${esc(galleryEventLabel(p.event_start,p.event_end))}"><strong>${esc(galleryEventLabel(p.event_start,p.event_end))}</strong></label><span>${p.event_count??periodItems.length} items</span></div>`;
        }
        lastEvent=event;lastDay=mergedDay?day:null;
      }
      if(day!==lastDay){
        const metadata=result.day_counts?.[day],status=galleryHeaderState(items.filter(item=>(item.day||item.values.date||'unknown')===day),metadata);
        output+=`<div class="gallery-day-heading"><label class="check"><input type="checkbox" data-select-day="${esc(day)}" ${status.checked?'checked':''} ${!status.count?'disabled':''} data-partial="${status.partial}" aria-label="Select matching items on ${esc(galleryDateLabel(day))}"><span>${esc(galleryDateLabel(day))}</span></label><span>${status.count}</span></div>`;
        lastDay=day;
      }
      previousStamp=stamp;
    }
    output+=galleryCard(p);
  }
  $('photos').innerHTML=output;
  for(const node of $('photos').querySelectorAll('[data-partial="true"]'))node.indeterminate=true;
  for(const img of $('photos').querySelectorAll('img'))img.onerror=()=>{const node=document.createElement('span');node.className='thumb-fallback';node.textContent='Preview unavailable';img.replaceWith(node);};
  $('photos').scrollTop=scroll;$('emptyResults').hidden=!!result.total;updateGalleryMonth();
  $('previous').disabled=q.offset===0;$('next').disabled=q.offset+q.limit>=result.total;
  const first=result.total?q.offset+1:0,last=Math.min(result.total,q.offset+items.length);
  $('pageLabel').textContent=`${first}–${last} / ${result.total}`;
  const page=items.filter(p=>p.matching);
  $('selectPage').checked=!!page.length&&page.every(p=>selected.has(p.id));
  $('selectPage').indeterminate=page.some(p=>selected.has(p.id))&&!$('selectPage').checked;
}
function renderSelection() {
  if(pickPin&&pickedTargets){const targets=selected.size?[...selected.keys()]:active?[active.id]:[];if(targets.length!==pickedTargets.length||targets.some(id=>!pickedTargets.includes(id))){pickPin.remove();pickPin=null;pickedTargets=null;}}
  $('selectionTools').hidden=!selected.size;
  $('selectionCount').textContent=`${selected.size} selected${result?.selected_other?' · '+result.selected_other+' other':''}${result?.selected_hidden?' · '+result.selected_hidden+' hidden':''}`;
  $('compareSelected').disabled=writing()||selected.size<2;
  if($('removeSelected'))$('removeSelected').disabled=writing()||!selected.size;
  $('removeSelected').textContent=selected.size&&[...selected.values()].every(p=>p.marked)?'Undo removal':'Remove';
  $('setLocation').disabled=writing()||(!selected.size&&!active);
  $('setLocation').textContent=`Set location${selected.size?' · '+selected.size:active?' · 1':''}`;
}
async function selectGalleryItem(ident,checked,extend=false){
  const key=gallerySelectionKey();
  if(extend&&galleryAnchor?.key===key){
    const data=await api('/api/selection/range',{...q,anchor:galleryAnchor.id,id:ident});
    for(const p of data.items){if(p.values)cache.set(p.id,p);checked?selected.set(p.id,cache.get(p.id)||p):selected.delete(p.id);}
  }else{
    checked?selected.set(ident,cache.get(ident)||{id:ident}):selected.delete(ident);
    galleryAnchor={id:ident,key};
  }
  await loadWorkspace();
}
function selectionEntry(p){return {...cache.get(p.id),...p,marked:q.filters.queue==='removals'};}
async function selectGalleryGroup(filters,checked){
  const data=await api('/api/selection',{scope:q.scope,filters:{...q.filters,...filters}});
  for(const p of data.items)checked?selected.set(p.id,selectionEntry(p)):selected.delete(p.id);
  await loadWorkspace();
}
function renderFilterChips() {
  const labels={media:'Media',gps:'GPS',city:'Place',country:'Country',area:'Map area',group:'Duplicate group',queue:'Queue',year:'Year',day:'Day',period:'Period'};
  const entries=Object.entries(q.filters).filter(([k,v])=>v&&(k!=='queue'||!['needs','suggestions','duplicates','all','removals'].includes(v))&&!['search','year','gps','media'].includes(k));
  $('filterCount').textContent=entries.length||'';
  $('activeFilters').hidden=!entries.length;
  $('activeFilters').innerHTML=entries.map(([k,v])=>`<button data-clear-filter="${k}">${esc(labels[k]||k)}${['area','group','period'].includes(k)?'':': '+esc(v==='unknown'?'Unknown':v)} ×</button>`).join('');
}
function renderTimeline(){if(!result)return;const entries=result.timeline||[],total=entries.reduce((n,e)=>n+e.total,0),matching=entries.reduce((n,e)=>n+e.matching,0);
  $('timeline').innerHTML=`<button data-year="all" aria-pressed="${!q.filters.year}"><strong>All years</strong><small>${matching.toLocaleString()} / ${total.toLocaleString()}</small></button>`+entries.map(e=>`<button data-year="${e.year}" class="${e.year==='unknown'?'timeline-unknown':''}" aria-pressed="${q.filters.year===e.year}" ${e.total?'':'disabled'}><strong>${e.year==='unknown'?'Unknown year':e.year}</strong><small>${e.matching.toLocaleString()} / ${e.total.toLocaleString()}</small></button>`).join('');}
async function ensureMap() {
  if(map){map.invalidateSize(false);return;}
  map=L.map('map',{preferCanvas:true,worldCopyJump:true,maxZoom:19,tapHold:false}).setView([20,0],2);
  markers=L.layerGroup().addTo(map);
  mapLabels=L.layerGroup().addTo(map);L.control.scale({imperial:false}).addTo(map);
  for(const node of document.querySelectorAll('.map-search,.map-actions,.map-modes')){L.DomEvent.disableClickPropagation(node);L.DomEvent.disableScrollPropagation(node);}
  const data=await (await fetch('/vendor/natural-earth/ne_50m_admin_0_countries.geojson')).json();
  offlineGeography=L.geoJSON(data,{interactive:false,style:{color:themeColor('--map-border'),weight:.7,fillColor:themeColor('--map-land'),fillOpacity:1}}).addTo(map);
  map.attributionControl.addAttribution('<a href="https://www.naturalearthdata.com/" target="_blank" rel="noreferrer">Natural Earth</a>');
  const cities=await (await fetch('/vendor/natural-earth/ne_50m_populated_places_simple.geojson')).json();
  placeData=cities.features.map(f=>({name:f.properties.name,country:f.properties.adm0name,latitude:f.properties.latitude,longitude:f.properties.longitude}));
  map.on('moveend',renderMapLabels);
  map.on('zoomend',()=>{clearTimeout(mapTimer);mapTimer=setTimeout(()=>{if(map.getZoom()!==lastQueryZoom){mapRefreshRequested=true;drainNavigation();}},120);});
  map.on('mousedown',event=>{if(!['select','filter'].includes(mode))return;dragStart=event.latlng;rectangle=L.rectangle([dragStart,dragStart],{color:themeColor('--orange'),weight:1}).addTo(map);});
  map.on('mousemove',event=>{if(dragStart)rectangle.setBounds(L.latLngBounds(dragStart,event.latlng));});
  map.on('mouseup',event=>{if(!dragStart)return;const bounds=L.latLngBounds(dragStart,event.latlng),which=mode;dragStart=null;setMode('');const area=[bounds.getSouth(),bounds.getWest(),bounds.getNorth(),bounds.getEast()];action(async()=>{if(which==='filter'){q.filters.area=area;q.offset=0;}else{const value=await api('/api/selection',{scope:q.scope,filters:{...q.filters,area}});value.items.forEach(p=>selected.set(p.id,selectionEntry(p)));}await loadWorkspace();});});
  locationGesture=PhotoMapLocation.create({element:map.getContainer(),enabled:()=>mode==='location'&&!writing()&&!document.querySelector('dialog[open]'),
    onPlace:event=>chooseMapLocation(event,false),onDetails:event=>chooseMapLocation(event,true)});
  bindMapDrop(map.getContainer());
  map.on('dragstart zoomstart',()=>locationGesture.cancel());
  for(const node of document.querySelectorAll('.map-detail')){L.DomEvent.disableClickPropagation(node);L.DomEvent.disableScrollPropagation(node);}
  setStreetMode(mapPreference!=='offline'&&navigator.onLine,false);
}
function setStreetMode(enabled,remember=true){
  if(remember){mapPreference=enabled?'streets':'offline';localStorage.setItem('map-detail',mapPreference);}
  if(!map)return;
  if(enabled&&streetActive&&streetLayer&&map.hasLayer(streetLayer)){$('mapLayerStatus').textContent='';return;}
  streetActive=!!enabled;streetFailures=0;streetLoads=0;
  if(streetActive){
    if(!streetLayer){
      streetLayer=L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,updateWhenIdle:true,keepBuffer:0,referrerPolicy:'strict-origin-when-cross-origin',attribution:'© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap</a> contributors'});
      streetLayer.on('loading',()=>{streetFailures=0;streetLoads=0;if(streetActive)$('mapLayerStatus').textContent='Loading…';});
      streetLayer.on('tileload',()=>{streetLoads++;if(streetActive)$('mapLayerStatus').textContent='';});
      streetLayer.on('tileerror',()=>{streetFailures++;if(streetFailures>=3&&!streetLoads&&streetActive)streetFallback();});
      streetLayer.on('load',()=>{if(streetActive&&!streetLoads&&streetFailures)streetFallback();});
    }
    if(map.hasLayer(offlineGeography))map.removeLayer(offlineGeography);
    if(mapLabels)mapLabels.clearLayers();
    $('mapLayerStatus').textContent='Loading…';streetLayer.addTo(map);
  }else{
    streetLayer?.remove();offlineGeography?.addTo(map);$('mapLayerStatus').textContent='';renderMapLabels();
  }
  $('mapStreets').textContent='Streets';$('mapStreets').setAttribute('aria-pressed',String(streetActive));$('mapOffline').setAttribute('aria-pressed',String(!streetActive));
}
function streetFallback(){setStreetMode(false,false);$('mapLayerStatus').textContent='Offline map';$('mapStreets').textContent='Retry streets';}
function renderMarkers() {
  if(!map||!result)return;markers.clearLayers();
  for(const c of result.markers){
    const mixed=c.matching&&c.other;
    const marker=L.marker([c.lat,c.lng],{icon:L.divIcon({className:`pin ${!c.matching?'context-pin':''} ${mixed?'mixed-pin':''} ${c.selected?'selected-pin':''}`,html:`<span>${c.matching||c.other}${mixed?'<em>'+c.other+'</em>':''}</span>`,iconSize:[mixed?48:32,32],iconAnchor:[16,16]}),title:`${c.matching} matching, ${c.other} other`,keyboard:true}).addTo(markers);
    marker.on('click',()=>navigate(async()=>{
      if(mode==='location')return;
      if(c.count===1){await openItem(c.id);return;}
      const epsilon=.00000001;
      const data=await api('/api/cluster',{...q,box:[c.south-epsilon,c.west-epsilon,c.north+epsilon,c.east+epsilon]});
      data.items.forEach(p=>cache.set(p.id,p));
      const node=document.createElement('div');node.innerHTML=`<strong>${c.matching} matching${q.context?' · '+c.other+' other':''}</strong><div class="cluster-items">${data.items.map(p=>`<button data-open="${p.id}" aria-label="Open ${esc(p.name)}"><img src="${thumb(p)}" alt="${esc(p.name)}">${!p.matching?'<span class="badge">Other</span>':''}</button>`).join('')}</div>`;
      node.onclick=event=>{const id=event.target.closest('[data-open]')?.dataset.open;if(id)navigate(()=>openItem(id),'item');};
      marker.bindPopup(node,{maxWidth:320}).openPopup();
    },'item'));
  }
  $('mapEmpty').hidden=!!result.markers.length;
  if(needsFit){needsFit=false;fitScope();}
  if(active)focusItem(active,false);
  renderMapLabels();
}
function renderMapLabels() {
  if(!mapLabels||!placeData.length)return;mapLabels.clearLayers();if(streetActive)return;
  const bounds=map.getBounds(),zoom=map.getZoom(),cells=new Set();
  for(const place of placeData){
    if(!bounds.contains([place.latitude,place.longitude]))continue;
    const pos=map.latLngToContainerPoint([place.latitude,place.longitude]),key=Math.floor(pos.x/140)+':'+Math.floor(pos.y/40);
    if(cells.has(key)||zoom<4&&cells.size>8)continue;cells.add(key);
    L.marker([place.latitude,place.longitude],{interactive:false,icon:L.divIcon({className:'place-label',html:esc(place.name),iconSize:[130,20],iconAnchor:[-6,6]})}).addTo(mapLabels);
  }
}
function fitScope() { if(result?.bounds){const [s,w,n,e]=result.bounds;map.fitBounds([[s,w],[n,e]],{padding:[45,45],maxZoom:14,animate:false});} }
function setMode(value) {
  locationGesture?.cancel();
  mode=value;dragStart=null;if(rectangle){rectangle.remove();rectangle=null;}if(pickPin){pickPin.remove();pickPin=null;}pickedTargets=null;
  if(!map)return;
  ['select','filter'].includes(mode)?map.dragging.disable():map.dragging.enable();
  $('selectArea').setAttribute('aria-pressed',String(mode==='select'));$('filterArea').setAttribute('aria-pressed',String(mode==='filter'));$('setLocation').setAttribute('aria-pressed',String(mode==='location'));$('cancelMode').hidden=!mode;
  $('mapMode').textContent=mode==='location'?`Location for ${selected.size||1}`:mode?'Drag an area':'';
  const canvas=map.getContainer();canvas.classList.toggle('location-picking',mode==='location');
  canvas.setAttribute('aria-label',mode==='location'?'Click to set location; hold for details. Enter uses the map center; Shift+Enter opens details.':'Media locations');
  if(active)focusItem(active,false);
}
function chooseMapLocation(event,details) {
  if(mode!=='location')return;
  searchPin?.remove();searchPin=null;
  const point=event?map.mouseEventToLatLng(event):map.getCenter();
  const ids=selected.size?[...selected.keys()]:active?[active.id]:[];
  if(!ids.length)return;
  const latitude=String(point.lat),longitude=String(((point.lng+180)%360+360)%360-180);
  setMode('');
  const pin=createLocationPin([latitude,longitude],true);
  pickPin=pin;pickedTargets=ids;let staged=false;
  navigate(async()=>{
    try {
      await guard(async()=>{
        const items=await itemsFor(ids);
        if(items.length!==ids.length)throw new Error('Selection changed; choose the items again');
        if(details){await openBatch(items,{latitude,longitude});$('batchTitle').textContent=`Location details · ${items.length}`;return;}
        await api('/api/review/save',{updates:items.map(p=>({id:p.id,version:p.version,changes:{latitude,longitude}}))});
        staged=true;
        if(active){active=(await itemsFor([active.id]))[0];renderEditor();}
        await loadWorkspace();notify(`Location set · ${items.length}`);
      });
    } finally {
      if(!staged&&(!details||!$('batchDialog').open)){pin.remove();if(pickPin===pin){pickPin=null;pickedTargets=null;}}
    }
  },'location');
}
function createLocationPin(point,draft=false){return L.marker(point,{interactive:false,keyboard:false,zIndexOffset:2500,title:draft?'Chosen GPS location':'Current item’s GPS location',icon:L.divIcon({className:`gps-target-pin${draft?' chosen-location':''}`,html:'<span aria-hidden="true">＋</span>',iconSize:[36,36],iconAnchor:[18,18]})}).addTo(map);}
function focusItem(photo,pan=true) {
  if(focusPin)focusPin.remove();const p=coordinate(photo);if(!p||!map)return;
  const chosen=pickPin?.getLatLng();if(!chosen||Math.abs(chosen.lat-p[0])>1e-7||Math.abs(chosen.lng-p[1])>1e-7)focusPin=createLocationPin(p);
  if(pan&&!map.getBounds().contains(p))map.panTo(p);
}
async function itemsFor(ids) {
  const items=[];
  for(let i=0;i<ids.length;i+=100){const response=await api(url('/api/items',{ids:ids.slice(i,i+100).join(',')}));items.push(...response.items);response.items.forEach(p=>cache.set(p.id,p));}
  return items;
}
async function openItem(ident) { await guard(async()=>{const p=(await itemsFor([ident]))[0];if(!p)return;returnFocus=document.activeElement;active=p;renderEditor();focusItem(p);if(result)renderGallery();requestAnimationFrame(()=>map?.invalidateSize(false));}); }
function renderEditor() {
  if(!active)return;$('inspector').hidden=false;$('detailName').textContent=active.name;$('detailName').title=active.rel;
  $('detailImage').src=thumb(active);$('detailImage').alt=active.name;
  $('detailMeta').textContent=[active.format,active.width&&active.height?`${active.width} × ${active.height}`:'',active.camera,active.storage==='XMP'?'XMP companion':''].filter(Boolean).join(' · ');
  const detailRows=[['Filename',active.name],['Folder',active.folder],['Size',new Intl.NumberFormat(undefined,{maximumFractionDigits:2}).format(active.size/1024/1024)+' MB'],['Dimensions',active.width&&active.height?`${active.width} × ${active.height}`:''],['Duration',active.duration!=null?`${Math.floor(active.duration/60)}:${String(Math.floor(active.duration%60)).padStart(2,'0')}`:''],['Camera',active.camera],['Lens',active.lens],['Frame rate',active.frame_rate],['Video',active.video_codec],['Audio',active.audio_codec],['Metadata',active.storage==='XMP'?'XMP companion':'Embedded'],['State',active.marked?'Marked for removal':active.state]];
  $('fileDetails').innerHTML=detailRows.filter(([,v])=>v!==''&&v!=null).map(([k,v])=>`<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('');
  $('removeItem').textContent=active.marked?'Undo removal':'Remove';$('removeItem').disabled=writing()||active.removed||active.state!=='present';
  const error=active.error||(active.state!=='present'?active.state==='changed'?'File replaced':'File missing':'')||(!active.editing_supported?'Metadata editing unavailable':'');
  $('detailError').hidden=!error;$('detailError').textContent=error;$('replacement').hidden=active.state!=='changed';
  $('editorFields').innerHTML=[['date','time'],['city'],['country'],['latitude','longitude']].map(keys=>`<div class="field-row">${keys.map(k=>`<label>${fields[k]}<input id="edit-${k}" type="${inputType(k)}" ${inputAttrs(k)} value="${esc(active.values[k])}" ${active.editing_supported?'':'disabled'}><span class="before-value" id="before-${k}">${active.values[k]!==active.baseline[k]?'Was '+esc(active.baseline[k]||'—'):''}</span></label>`).join('')}</div>`).join('');
  $('note').value=active.values.note||'';$('compareDuplicates').hidden=!active.duplicate_groups.length;
  $('duplicateActions').hidden=!active.duplicate_groups.length;
  renderEvidence();
  dirty=false;updateDirty();$('saveEdit').disabled=writing()||active.state!=='present'||active.marked;
  renderSelection();
  inspectorMode();
  if(window.matchMedia('(max-width:760px)').matches){$('detailName').setAttribute('tabindex','-1');$('detailName').focus();}
}
function renderEvidence(){
  const model=PhotoReviewFeedback.evidence(active);
  $('evidenceCount').textContent=model.candidates.length||'';$('evidenceMeaning').textContent=model.summary;
  $('evidenceList').innerHTML=model.candidates.map((candidate,i)=>`<article class="evidence-card"><div class="evidence-heading"><span class="badge">${esc(candidate.source)}</span><span class="evidence-effect ${candidate.effect.startsWith('Differs')?'conflicting':''}">${esc(candidate.effect)}</span></div>${candidate.reason?`<p class="evidence-reason">${esc(candidate.reason)}</p>`:''}<dl class="evidence-comparison">${candidate.rows.map(row=>`<div><dt>${esc(row.label)}</dt><dd>${row.same?esc(row.saved):`<span>${esc(row.saved||'Not set')}</span> → <strong>${esc(row.suggested)}</strong>`}</dd></div>`).join('')}</dl>${candidate.text?`<small>${esc(candidate.text)}</small>`:''}${candidate.crop?`<img src="${url('/api/evidence',{path:candidate.crop})}" alt="Recognized date stamp">`:''}${candidate.canUse?`<button type="button" data-use-evidence="${i}">Use suggestion</button>`:''}</article>`).join('');
}
function inspectorMode(){const modal=!!active&&window.matchMedia('(max-width:760px)').matches;
  for(const node of document.querySelectorAll('.app-header,.scope-bar,.queue-bar,#activeFilters,#timeline,#mapPanel,#galleryPanel'))node.inert=modal;
  if(modal){$('inspector').setAttribute('role','dialog');$('inspector').setAttribute('aria-modal','true');$('inspector').setAttribute('aria-label','Media details');}
  else{$('inspector').removeAttribute('role');$('inspector').removeAttribute('aria-modal');}}
function editorValues() { const value={};for(const key of Object.keys(fields))value[key]=$('edit-'+key).value;value.note=$('note').value;return value; }
function updateDirty() { dirty=active&&JSON.stringify(editorValues())!==JSON.stringify({...Object.fromEntries(Object.keys(fields).map(k=>[k,active.values[k]])),note:active.values.note||''});$('discard').hidden=!dirty;$('editorStatus').textContent=active?.marked?'Marked for removal':dirty?'Unsaved':Object.keys(active?.changes||{}).length?'Ready to write':active?.reviewed?'Reviewed':'';renderPageTitle(); }
function closeEditor() { $('inspector').hidden=true;active=null;dirty=false;inspectorMode();focusPin?.remove();returnFocus?.focus?.();map?.invalidateSize(false);if(result)renderGallery();renderSelection(); }
async function openBatch(items, preset={}) {
  batch=items;$('batchTitle').textContent=`Edit ${items.length} ${items.length===1?'item':'items'}`;
  usingSuggestions=false;usingCopy=false;batchPreview=false;batchProposals=new Map();$('batchFields').hidden=false;$('batchTargetDetails').open=false;
  for(const p of items){const changes={};for(const key of Object.keys(fields)){if(p.values[key])continue;const values=[...new Set(p.evidence.map(c=>c.values[key]).filter(Boolean))];if(values.length===1)changes[key]=values[0];}
    if('time'in changes&&!('date'in changes)&&!p.values.date)delete changes.time;
    if(('latitude'in changes)!==('longitude'in changes)){delete changes.latitude;delete changes.longitude;}
    if(Object.keys(changes).length&&p.editing_supported&&!p.error)batchProposals.set(p.id,changes);}
  $('batchSuggestions').hidden=!batchProposals.size;$('batchSuggestions').textContent=`Use suggestions · ${batchProposals.size}`;
  $('batchFields').innerHTML=Object.keys(fields).map(k=>`<div class="batch-row"><label for="batch-${k}">${fields[k]}</label><select data-batch-mode="${k}" aria-label="${fields[k]} action"><option value="keep">Keep</option><option value="set" ${k in preset?'selected':''}>Set</option><option value="clear">Clear</option></select><input id="batch-${k}" type="${inputType(k)}" ${inputAttrs(k)} value="${esc(preset[k]||'')}" ${k in preset?'':'disabled'} aria-label="${fields[k]} value"></div>`).join('');
  $('batchCopy').hidden=items.length<2;
  const source=items.find(p=>p.id===active?.id)||items.find(p=>COPY_GROUPS.some(g=>copyValue(p,g)))||items[0];
  $('batchCopySource').innerHTML=items.map(p=>`<option value="${esc(p.id)}" ${p===source?'selected':''}>${esc(p.name||p.rel)}</option>`).join('');
  renderBatchMode();
  $('batchDialog').showModal();
}
// Copy metadata from one file: groups of fields that are copied together.
const COPY_GROUPS=[{key:'date',label:'Date',fields:['date']},{key:'time',label:'Time',fields:['time']},
  {key:'location',label:'Location',fields:['latitude','longitude']},{key:'place',label:'Place & country',fields:['city','country']}];
function copyValue(p,group){return group.fields.some(k=>p.values[k]);}
function copySource(){return batch.find(p=>p.id===$('batchCopySource').value)||batch[0];}
function copyPlan(){
  const source=copySource(),groups=COPY_GROUPS.filter(g=>document.querySelector(`[data-copy-field="${g.key}"]`)?.checked&&copyValue(source,g));
  const keys=groups.flatMap(g=>g.fields);
  return {source,keys,targets:batch.filter(p=>p.id!==source.id).map(p=>{
    const changes={};for(const k of keys)if((p.values[k]||'')!==(source.values[k]||''))changes[k]=source.values[k]||'';
    const blocked=!p.editing_supported||p.error;
    return {item:p,changes,blocked};
  })};
}
function copyPreview(target){
  if(target.blocked)return '<strong class="copy-skip"> · Skipped: editing unavailable</strong>';
  const entries=Object.entries(target.changes);
  if(!entries.length)return '<span class="copy-same"> · Already matches</span>';
  return ' · '+entries.map(([k,v])=>`<span class="copy-change">${esc(fields[k])}: <s>${esc(target.item.values[k]||'—')}</s> → <strong>${esc(v||'—')}</strong></span>`).join(' ');
}
function batchFieldChanges(){const changes={};for(const node of document.querySelectorAll('[data-batch-mode]'))if(node.value!=='keep')changes[node.dataset.batchMode]=node.value==='clear'?'':$('batch-'+node.dataset.batchMode).value;return changes;}
// Drag media from the grid onto the map to set their location; the batch editor previews it before saving.
const DROP_TYPE='application/x-photoreview-ids';
let dropPin=null;
function dragTargets(id){return selected.has(id)?[...selected.keys()]:[id];}
function endMapDrop(){document.body.classList.remove('dragging-media');$('mapPanel').classList.remove('drop-active');dropPin?.remove();dropPin=null;}
function dropMedia(ids,point){
  const latitude=String(point.lat),longitude=String(((point.lng+180)%360+360)%360-180);
  searchPin?.remove();searchPin=null;if(mode)setMode('');
  pickPin?.remove();pickPin=createLocationPin([latitude,longitude],true);
  navigate(()=>guard(async()=>{
    const items=await itemsFor(ids);if(!items.length)throw new Error('These items are no longer available');
    await openBatch(items,{latitude,longitude});batchPreview=true;renderBatchMode();
  }),'location');
}
function bindMapDrop(canvas){
  const accepts=event=>[...(event.dataTransfer?.types||[])].includes(DROP_TYPE)&&!writing()&&!document.querySelector('dialog[open]');
  canvas.addEventListener('dragover',event=>{if(!accepts(event))return;event.preventDefault();event.dataTransfer.dropEffect='copy';
    const point=map.mouseEventToLatLng(event);if(dropPin)dropPin.setLatLng(point);else dropPin=createLocationPin(point,true);$('mapPanel').classList.add('drop-active');});
  canvas.addEventListener('dragleave',event=>{if(canvas.contains(event.relatedTarget))return;dropPin?.remove();dropPin=null;$('mapPanel').classList.remove('drop-active');});
  canvas.addEventListener('drop',event=>{if(!accepts(event))return;event.preventDefault();let ids;try{ids=JSON.parse(event.dataTransfer.getData(DROP_TYPE));}catch{ids=null;}
    const point=map.mouseEventToLatLng(event);endMapDrop();if(Array.isArray(ids)&&ids.length)dropMedia(ids,point);});
}
function renderBatchMode(){
  const n=batch.length;
  $('batchFields').hidden=usingSuggestions||usingCopy;$('batchCopyPanel').hidden=!usingCopy;
  $('batchSuggestions').textContent=usingSuggestions?'Edit fields':`Use suggestions · ${batchProposals.size}`;
  $('batchCopy').textContent=usingCopy?'Edit fields':'Copy from a file…';$('batchCopy').setAttribute('aria-pressed',String(usingCopy));
  $('batchTargetDetails').open=usingSuggestions||usingCopy;$('batchTargets').className='target-list';
  if(usingCopy){
    const source=copySource();
    for(const g of COPY_GROUPS){const box=document.querySelector(`[data-copy-field="${g.key}"]`),has=copyValue(source,g);box.disabled=!has;box.closest('label').title=has?g.fields.map(k=>source.values[k]).filter(Boolean).join(', '):'Not set on this file';box.closest('label').classList.toggle('is-missing',!has);}
    const plan=copyPlan(),changing=plan.targets.filter(t=>!t.blocked&&Object.keys(t.changes).length);
    $('batchTitle').textContent=`Copy metadata · ${changing.length} of ${n-1}`;
    $('batchCopySummary').textContent=!plan.keys.length?'Choose at least one field that is set on the source file.':
      `${COPY_GROUPS.filter(g=>g.fields.some(k=>plan.keys.includes(k))).map(g=>g.label).join(', ')} from ${source.name||source.rel} → ${changing.length} ${changing.length===1?'file':'files'}. Review the changes below before saving.`;
    $('batchTargetsLabel').textContent=`Changes · ${changing.length}`;
    $('batchTargets').innerHTML=`<div class="copy-source"><strong>Source</strong> · ${esc(source.rel)}</div>`+plan.targets.map(t=>`<div>${esc(t.item.rel)}${copyPreview(t)}</div>`).join('');
    return;
  }
  if(batchPreview&&!usingSuggestions){
    const changes=batchFieldChanges(),keys=Object.keys(changes);
    $('batchTitle').textContent=`Set location · ${n}`;$('batchTargetDetails').open=true;$('batchTargetsLabel').textContent=`Affected items · ${n}`;
    $('batchTargets').innerHTML=batch.map(p=>{const diff=keys.filter(k=>(p.values[k]||'')!==changes[k]);
      return `<div>${esc(p.rel)}${!diff.length?'<span class="copy-same"> · Already matches</span>':' · '+diff.map(k=>`<span class="copy-change">${esc(fields[k])}: <s>${esc(p.values[k]||'—')}</s> → <strong>${esc(changes[k]||'—')}</strong></span>`).join(' ')}</div>`;}).join('');
    return;
  }
  $('batchTitle').textContent=usingSuggestions?`Accept suggestions · ${batchProposals.size} of ${n}`:`Edit ${n} ${n===1?'item':'items'}`;
  $('batchTargetsLabel').textContent=`Targets · ${n}`;
  $('batchTargets').innerHTML=batch.map(p=>`<div>${esc(p.rel)}${usingSuggestions?'<strong> · '+esc(batchProposals.has(p.id)?textValues(batchProposals.get(p.id)):'Skipped')+'</strong>':''}</div>`).join('');
}
let comparisonView=null;
async function compare(items, group=null) {
  items=items.filter(p=>!p.removed);
  if(items.length<2){notify('Select at least two items');return;}
  const source=[group?.decision?.keeper,group?.keeper,items[0].id].find(id=>items.some(p=>p.id===id));
  comparison={items,group,source,candidate:items.find(p=>p.id!==source).id,targets:new Set(group?.decision?.remove||items.filter(p=>p.id!==source).map(p=>p.id))};
  comparison.targets=new Set([...comparison.targets].filter(id=>id!==source&&items.some(p=>p.id===id)));
  $('compareDialog').classList.toggle('is-duplicate-comparison',!!group);$('compareTitle').textContent=`Compare ${items.length} items`;$('compareKind').textContent=group?.kind||'';$('compareKind').hidden=!group;
  $('keepVersion').hidden=!group;$('notDuplicates').hidden=!group;$('compareDialog').classList.remove('show-compare-details');$('compareDetails').setAttribute('aria-pressed','false');
  comparisonView?.destroy();comparisonView=null;$('compareLinked').checked=true;setComparisonLayout(false);renderComparison();$('compareDialog').showModal();requestAnimationFrame(()=>comparisonView?.update());
}
function comparisonTarget(p){return `<label class="check"><input type="checkbox" data-compare-target="${p.id}" ${comparison.targets.has(p.id)?'checked':''} ${p.id===comparison.source?'disabled':''}> ${comparison.group?'Remove copy':'Target'}</label>`;}
function renderComparison(){
  const snapshot=comparisonView?.snapshot();comparisonView?.destroy();
  const {items,source,candidate,group}=comparison,pair=[items.find(p=>p.id===source),items.find(p=>p.id===candidate)];
  const existing=new Map([...$('compareItems').children].map(node=>[node.dataset.compareId,node]));
  const markup=p=>`<article class="compare-item ${p.id===source?'is-source':''}" data-compare-id="${p.id}"><header><label class="check"><input type="radio" name="comparisonSource" value="${p.id}" aria-label="Use ${esc(p.name)} as ${group?'keeper':'source'}" ${p.id===source?'checked':''}> ${group?'Keep':'Source'}</label><strong title="${esc(p.rel)}">${esc(p.name)}</strong>${group||p.duplicate_groups?.length?`<button class="not-duplicate-item not-duplicate-action" data-not-duplicate="${p.id}" ${busy()?'disabled':''} aria-label="Mark ${esc(p.name)} as not a duplicate">Not a duplicate</button>`:''}</header><div class="compare-preview" tabindex="0" role="group" aria-label="${esc(p.name)} · scroll to zoom, drag to pan, double-click or press Enter for large preview"><img class="compare-placeholder" src="${thumb(p)}" alt=""><img class="compare-image" src="${p.media_type==='video'?thumb(p):url('/api/media',{id:p.id})}" data-fallback="${p.media_type==='video'?'true':'false'}" alt="${esc(p.name)}" draggable="false" decoding="async"><span class="compare-load-status" role="status">${p.media_type==='video'?'Video preview':'Loading full-size photo…'}</span></div><div class="compare-bottom">${comparisonTarget(p)}${p.media_type==='video'?`<button data-compare-play="${p.id}">Play video</button>`:''}</div><dl class="compare-metadata"><dt>File</dt><dd>${esc(p.rel)}</dd><dt>Format</dt><dd>${esc(p.format)} · ${p.width||'?'} × ${p.height||'?'} · ${galleryBytes(p.size)}</dd>${Object.keys(fields).map(k=>`<dt>${fields[k]}</dt><dd>${esc(p.values[k]||'—')}</dd>`).join('')}</dl></article>`;
  $('compareItems').replaceChildren(...pair.map(p=>{
    let node=existing.get(p.id);
    if(!node){const template=document.createElement('template');template.innerHTML=markup(p);node=template.content.firstElementChild;}
    node.classList.toggle('is-source',p.id===source);node.querySelector('[name=comparisonSource]').checked=p.id===source;
    node.querySelector('[data-compare-target]').disabled=p.id===source;
    return node;
  }));
  for(const node of $('compareItems').querySelectorAll('.compare-preview')){
    const image=node.querySelector('.compare-image'),p=pair.find(p=>p.id===node.closest('[data-compare-id]').dataset.compareId),status=node.querySelector('.compare-load-status');
    const loaded=()=>{node.classList.add('loaded');if(image.dataset.fallback==='true'){status.textContent=p.media_type==='video'?'Video preview':'Preview only';status.hidden=false;}else status.hidden=true;};
    image.onload=loaded;image.onerror=()=>{if(image.dataset.fallback==='true'){status.textContent='Preview unavailable';status.hidden=false;return;}image.dataset.fallback='true';image.src=thumb(p);};
    if(image.complete&&image.naturalWidth)loaded();
  }
  comparisonView=PhotoComparisonView.create($('compareItems').querySelectorAll('.compare-preview'),{snapshot,onExpand:index=>showMedia(pair[index]),onChange:({zoom,label,min})=>{$('compareZoom').min=min;$('compareZoom').value=zoom;$('compareZoomLabel').textContent=label;}});
  $('compareRail').hidden=items.length<=2;$('compareRail').innerHTML=items.length>2?items.filter(p=>p.id!==source).map(p=>`<div class="compare-choice ${p.id===candidate?'is-candidate':''}"><button data-compare-candidate="${p.id}" aria-pressed="${p.id===candidate}" title="${esc(p.rel)}"><img src="${thumb(p)}" alt="" loading="lazy"><strong>${esc(p.name)}</strong></button>${comparisonTarget(p)}</div>`).join(''):'';
  $('compareNavigation').hidden=items.length<=2;$('comparePosition').textContent=`${items.filter(p=>p.id!==source).findIndex(p=>p.id===candidate)+1} / ${items.length-1}`;
  updateComparisonTargets();
}
function updateComparisonTargets(){
  for(const input of $('compareDialog').querySelectorAll('[data-compare-target]'))input.checked=comparison.targets.has(input.dataset.compareTarget);
  const count=comparison.targets.size;$('compareTargetCount').textContent=comparison.group?`${count} ${count===1?'copy':'copies'} selected for removal`:'';
  renderComparisonDecision();
}
// Duplicate decision overview: keeper, copies queued for removal, conflicts, per-item unqueue.
function comparisonRoles(){
  const {items,source,targets,group}=comparison,saved=new Set(group?.decision?.remove||[]);
  return items.map(p=>{
    const keeper=p.id===source,remove=!keeper&&targets.has(p.id),queued=saved.has(p.id)||p.marked;
    const role=keeper?'keeper':remove?(saved.has(p.id)?'queued':'pending'):'kept';
    return {item:p,keeper,remove,queued,saved:saved.has(p.id),marked:!!p.marked,role};
  });
}
function comparisonConflict(){
  const roles=comparisonRoles(),keeper=roles.find(r=>r.keeper);
  if(!keeper?.marked)return null;
  const alternative=roles.find(r=>!r.keeper&&!r.marked&&!r.saved);
  return {keeper:keeper.item,alternative:alternative?.item||null};
}
function renderComparisonDecision(){
  const panel=$('compareDecision');if(!comparison?.group){panel.hidden=true;panel.replaceChildren();$('keepVersion').disabled=busy();return;}
  const label={keeper:'Keeper',queued:'Queued for removal',pending:'Will be queued for removal',kept:'Kept'};
  const conflict=comparisonConflict(),roles=comparisonRoles(),disabled=busy()?'disabled':'';
  panel.hidden=false;
  panel.innerHTML=(conflict?`<div class="decision-conflict" role="alert"><strong>${esc(conflict.keeper.name)}</strong> is the keeper but is in the removal queue. <button type="button" data-decision-unqueue="${conflict.keeper.id}" ${disabled}>Unqueue ${esc(conflict.keeper.name)}</button>${conflict.alternative?`<button type="button" data-decision-keeper="${conflict.alternative.id}">Keep ${esc(conflict.alternative.name)} instead</button>`:'<span>No other copy is available to keep.</span>'}</div>`:'')+
    `<ul class="decision-list">${roles.map(r=>`<li class="decision-row role-${r.role}${r.item.id===comparison.candidate?' is-candidate':''}" data-decision-id="${r.item.id}"><img src="${thumb(r.item)}" alt="" loading="lazy"><span class="decision-name" title="${esc(r.item.rel)}">${esc(r.item.name)}</span><span class="decision-badge decision-role">${label[r.role]}</span>${r.marked&&r.role!=='queued'?'<span class="decision-badge is-warning">In removal queue</span>':''}<span class="decision-controls">${r.keeper?'':`<button type="button" data-decision-keeper="${r.item.id}">Make keeper</button><label class="check"><input type="checkbox" data-compare-target="${r.item.id}" ${r.remove?'checked':''}> Remove</label>`}${r.queued?`<button type="button" data-decision-unqueue="${r.item.id}" ${disabled}>Unqueue</button>`:''}<button type="button" class="not-duplicate-action" data-decision-not-duplicate="${r.item.id}" ${disabled}>Not a duplicate</button></span></li>`).join('')}</ul>`;
  $('keepVersion').disabled=busy()||!!conflict;$('keepVersion').title=conflict?`Unqueue ${conflict.keeper.name} or choose another keeper first`:'';
}
function chooseComparisonKeeper(id){
  if(!comparison.items.some(p=>p.id===id)||id===comparison.source)return;
  const previous=comparison.source;comparison.source=id;comparison.targets.delete(id);comparison.targets.add(previous);
  if(comparison.candidate===id)comparison.candidate=previous;renderComparison();
}
async function refreshComparison(){
  const {group}=comparison;
  const fresh=group?await api(url('/api/duplicate',{id:group.id})):null,items=(fresh?.items||await itemsFor(comparison.items.map(p=>p.id))).filter(p=>!p.removed);
  if(items.length<2){$('compareDialog').close();return;}
  const ids=new Set(items.map(p=>p.id));comparison.items=items;comparison.group=fresh||group;
  if(!ids.has(comparison.source))comparison.source=items[0].id;
  if(!ids.has(comparison.candidate)||comparison.candidate===comparison.source)comparison.candidate=items.find(p=>p.id!==comparison.source).id;
  comparison.targets=new Set([...comparison.targets].filter(id=>ids.has(id)&&id!==comparison.source));
  renderComparison();
}
async function unqueueComparisonItem(id){
  const photo=comparison.items.find(p=>p.id===id);if(!photo)return;
  await api('/api/changes/cancel',{id,version:photo.version,kind:'remove'});
  comparison.targets.delete(id);await refreshComparison();await loadWorkspace();notify(`${photo.name} is no longer queued for removal`);
}
function comparisonChange(event){
  if(event.target.name==='comparisonSource'){
    const previous=comparison.source;comparison.source=event.target.value;comparison.candidate=previous;comparison.targets.delete(comparison.source);comparison.targets.add(previous);renderComparison();
  }else if(event.target.dataset.compareTarget){const id=event.target.dataset.compareTarget;event.target.checked?comparison.targets.add(id):comparison.targets.delete(id);updateComparisonTargets();}
}
function chooseComparisonCandidate(id){if(id===comparison.source)return;comparison.candidate=id;renderComparison();}
function nextComparison(direction){const items=comparison.items.filter(p=>p.id!==comparison.source),index=items.findIndex(p=>p.id===comparison.candidate);chooseComparisonCandidate(items[(index+direction+items.length)%items.length].id);}
function setComparisonLayout(blink){$('compareDialog').classList.toggle('is-blink',blink);$('compareDialog').dataset.blink='0';$('compareSideBySide').setAttribute('aria-pressed',String(!blink));$('compareBlink').setAttribute('aria-pressed',String(blink));$('compareSwap').hidden=!blink;requestAnimationFrame(()=>comparisonView?.update());}
function switchComparisonImage(){$('compareDialog').dataset.blink=$('compareDialog').dataset.blink==='0'?'1':'0';}
async function copyComparison(keys) {
  const source=comparison.items.find(p=>p.id===comparison.source),ids=comparison.targets;
  const targets=comparison.items.filter(p=>ids.has(p.id));if(!targets.length){notify('Choose targets');return;}
  const values=Object.fromEntries(keys.map(k=>[k,source.values[k]]));$('compareDialog').close();await openBatch(targets,values);
}
async function refreshDuplicateMatches(){
  const ident=active?.id;await loadWorkspace();
  if(!ident||active?.id!==ident)return;
  const fresh=(await itemsFor([ident]))[0];if(!fresh)return;
  const unsaved=dirty?editorValues():null;
  active=fresh;renderEditor();
  if(unsaved){for(const key of Object.keys(fields))$('edit-'+key).value=unsaved[key];$('note').value=unsaved.note;updateDirty();}
}
async function rejectDuplicateItem(id){
  const photo=(await itemsFor([id]))[0];
  if(!photo?.duplicate_groups?.length){await refreshDuplicateMatches();return;}
  const group=await api(url('/api/duplicate',{id:photo.duplicate_groups[0]}));
  await markNotDuplicates(group,id);
}
async function markNotDuplicates(group,photoId=null){
  if(!group)return;
  const response=await api('/api/duplicates/reject',{group:group.id,signature:group.signature,...(photoId?{photo_id:photoId}:{})});
  (photoId?[photoId]:group.items.map(p=>p.id)).forEach(id=>selected.delete(id));
  $('compareDialog').close();await refreshDuplicateMatches();
  notify(photoId?'Marked as not a duplicate':'Marked as not duplicates',async()=>{await api('/api/duplicates/rejections/undo',{id:response.id});await refreshDuplicateMatches();notify('Duplicate decision undone');},'undoDuplicate');
}
async function showDuplicateDecisions(){
  const data=await api(url('/api/duplicate-rejections'));
  $('duplicateDecisionsList').innerHTML=data.rejections.map(rule=>`<div class="duplicate-decision"><div><strong>${rule.groups.map(ids=>ids.map(id=>esc(rule.names[id]||'Unavailable item')).join(' + ')).join(' ≠ ')}</strong><small>${esc(new Date(rule.created).toLocaleString())}</small></div><button data-undo-duplicate="${rule.id}">Undo</button></div>`).join('')||'<p class="detail-meta">No exclusions</p>';
  $('menu').open=false;if(!$('duplicateDecisionsDialog').open)$('duplicateDecisionsDialog').showModal();
}
async function showConfirmation() {
  await guard(refreshConfirmation);
}
async function refreshConfirmation(){
  preview=null;reviewOffset=0;$('confirmWrite').disabled=true;$('changeList').replaceChildren();$('moreChanges').hidden=true;
  $('changeCounts').replaceChildren();$('destinations').replaceChildren();$('reviewStatus').hidden=false;
  $('reviewStatus').innerHTML='<progress aria-label="Preparing review"></progress><span>Preparing review…</span>';
  if(!$('confirmDialog').open)$('confirmDialog').showModal();
  try{
    preview=await api('/api/changes/preview',{});
    const writes=preview.plans.filter(p=>p.kind==='write'),removals=preview.plans.length-writes.length;
    $('changeCounts').innerHTML=`<strong>${writes.length} metadata edits</strong><strong>${removals} removals</strong>`;
    renderMoreChanges();
    $('destinations').innerHTML=`<dt>Backups</dt><dd>${esc(preview.backups)}</dd><dt>Recovery</dt><dd>${esc(preview.recovery)}</dd>`;
    $('confirmWrite').disabled=!preview.plans.length;$('reviewStatus').hidden=true;
  }catch(error){$('reviewStatus').textContent=error.message;throw error;}
}
function renderMoreChanges(){
  if(!preview)return;const entries=preview.plans.slice(reviewOffset,reviewOffset+80);reviewOffset+=entries.length;
  const html=entries.map(p=>`<section class="change-entry"><div class="change-entry-heading"><strong>${esc(p.rel)}</strong><button class="cancel-change" data-cancel-change="${p.id}" data-cancel-kind="${p.kind==='write'?'metadata':'remove'}" data-cancel-version="${p.version??p.signature?.version}" aria-label="Cancel ${p.kind==='write'?'metadata edit':'removal'} for ${esc(p.rel)}">Cancel item</button></div>${p.kind==='write'?`<span class="badge">${p.storage==='XMP'?'XMP companion':'Metadata'}</span><dl>${Object.entries(p.changes).map(([k,v])=>`<div><dt>${fields[k]}</dt><dd><del>${esc(p.before[k]||'—')}</del> → <ins>${esc(v||'Clear')}</ins></dd></div>`).join('')}</dl>`:'<span class="badge">Move to recovery</span>'}</section>`).join('');
  $('changeList').insertAdjacentHTML('beforeend',html||(!preview.plans.length?'<div class="empty-results">No approved changes</div>':''));
  const remaining=preview.plans.length-reviewOffset;$('moreChanges').hidden=!remaining;$('moreChanges').textContent=`Show more · ${remaining} remaining`;
}
$('moreChanges').onclick=renderMoreChanges;
function enqueueRemoval(ids){
  const targets=ids.filter(id=>!removalPendingIds.has(id));if(!targets.length)return;
  targets.forEach(id=>{removalPendingIds.add(id);const button=$('photos').querySelector(`[data-remove-item="${id}"]`);if(button)button.disabled=true;});
  navigate(async()=>{try{await requestRemoval(await itemsFor(targets));}finally{targets.forEach(id=>removalPendingIds.delete(id));if(result)renderGallery();}},'remove-'+(++removalSequence));
}
async function requestRemoval(items){await guard(async()=>{
  const targets=items.filter(p=>!p.removed&&p.state==='present');if(!targets.length)throw new Error('Choose available items');
  const undo=targets.every(p=>p.marked),changed=undo?targets:targets.filter(p=>!p.marked);
  const response=await api('/api/removals/stage',{updates:changed.map(p=>({id:p.id,version:p.version})),marked:!undo});
  response.items.forEach(p=>cache.set(p.id,p));
  targets.forEach(p=>selected.delete(p.id));
  const hidden=new Set(response.items.filter(p=>q.filters.queue==='removals'?!p.marked:p.marked).map(p=>p.id));
  if(result)result.items=result.items.filter(p=>!hidden.has(p.id));
  for(const id of hidden)$('photos').querySelector(`[data-id="${id}"]`)?.remove();
  if(active&&hidden.has(active.id))closeEditor();
  await afterRemovalChange();
  if(undo){notify('Returned to library');return;}
  const projectId=state.project.id,ids=changed.map(p=>p.id);
  notify(`Queued for removal · ${ids.length}`,async()=>{if(state.project.id!==projectId)return;const photos=await itemsFor(ids),current=photos.filter(p=>p.marked&&!p.removed);if(current.length)await api('/api/removals/stage',{updates:current.map(p=>({id:p.id,version:p.version})),marked:false});await afterRemovalChange();if(photos.some(p=>p.removed))await showRecovery();else notify('Returned to library');});
});}
async function afterRemovalChange(){if(active){const p=(await itemsFor([active.id]))[0];if(!p||p.removed||(q.filters.queue==='removals'?!p.marked:p.marked))closeEditor();else{active=p;renderEditor();}}await loadWorkspace();}
let completionData=null;
async function showCompletion(){
  $('menu').open=false;$('completionError').hidden=true;$('completionCleanup').hidden=true;$('completionStatus').innerHTML='<progress aria-label="Checking project storage"></progress> Checking project storage…';
  $('completionCounts').replaceChildren();$('completionFolders').replaceChildren();$('completionBlockers').replaceChildren();$('completionCandidates').replaceChildren();$('completionKeepLabel').hidden=true;$('completionReportPath').textContent='';
  $('completeProject').disabled=true;$('exportCompletion').disabled=true;
  if(!$('completionDialog').open)$('completionDialog').showModal();
  try{completionData=await api(url('/api/project/completion'));renderCompletion();}
  catch(error){$('completionStatus').textContent=error.message;throw error;}
}
function renderCompletion(){
  const d=completionData,completed=!!d.completed;
  $('completionTitle').textContent=completed?'Project completed':'Complete project';
  const cleanup=d.backup_cleanup;$('completionCleanup').hidden=!completed||!cleanup.eligible;$('completionCleanupText').textContent=`Writes verified. Delete ${cleanup.files.toLocaleString()} original backup ${cleanup.files===1?'file':'files'} (${galleryBytes(cleanup.bytes)}) in File Explorer, then check again.`;
  $('completionStatus').textContent=completed?'Completed '+new Date(d.completed.at).toLocaleString()+(cleanup.files?'':' · No original backups remain'):d.blockers.length?'Finish pending work':'Ready to complete';
  $('completionCounts').innerHTML=`<span><strong>${d.counts.kept.toLocaleString()}</strong> media in library</span><span>${d.counts.no_date} without dates</span><span>${d.counts.no_gps} without GPS</span>`;
  $('completionBlockers').innerHTML=d.blockers.map(b=>`<div class="completion-blocker"><span>${esc(b.text)}</span><button data-completion-fix="${b.kind}">${b.kind==='writes'||b.kind==='removals'?'Review changes':b.kind==='recovery'?'Recovery':'Review files'}</button></div>`).join('');
  $('completionFolders').innerHTML=d.folders.map(f=>`<section class="completion-folder"><div class="completion-folder-heading"><strong>${esc(f.title)}</strong>${f.key!=='project'?`<span>${f.files.toLocaleString()} files · ${galleryBytes(f.bytes)}</span>`:''}<button data-completion-open="${f.key}" ${f.exists?'':'disabled'}>Open folder</button><button data-completion-copy="${f.key}">Copy path</button>${f.key==='recovery'&&completed&&d.recovery_cleanup.files?`<button data-completion-remove class="danger" ${busy()||!d.recovery_cleanup.eligible?'disabled':''}>Remove from drive</button>`:''}</div><code>${esc(f.path)}</code><p>${esc(f.guidance)}</p>${f.key!=='project'&&f.files?`<details data-completion-list="${f.key}"><summary>Files</summary><div class="completion-files"></div></details>`:''}</section>`).join('');
  $('completionCandidates').innerHTML=d.counts.duplicates?`<strong>${d.counts.duplicates} potential duplicates remain in the library</strong> <button data-completion-fix="duplicates">Review duplicates</button>`:'';
  $('completionKeepLabel').hidden=!d.counts.duplicates||completed;$('completionKeepLabel').querySelector('span').textContent=`Keep these ${d.counts.duplicates} duplicate candidates in the library`;$('completionKeepDuplicates').checked=false;
  $('closeCompletedProject').hidden=!completed;$('closeCompletedProject').disabled=busy();$('closeCompletedProject').classList.toggle('primary',completed);$('completeProject').classList.toggle('primary',!completed);
  $('completeProject').textContent=completed?'Reopen project':'Complete project';$('completeProject').disabled=busy()||(!completed&&(!!d.blockers.length||!!d.counts.duplicates));
  $('exportCompletion').disabled=busy();$('completionReportPath').textContent='Report: '+d.report_folder;if(d.report_exists){$('completionReportPath').insertAdjacentHTML('beforeend',' <button id="openCompletionReport">Open folder</button>');$('openCompletionReport').onclick=()=>action(()=>api('/api/project/open-folder',{key:'report'}));}
  for(const node of $('completionFolders').querySelectorAll('details'))node.ontoggle=()=>{if(node.open&&!node.dataset.loaded){node.dataset.loaded='true';action(()=>loadCompletionFiles(node,0));}};
}
async function loadCompletionFiles(node,offset){
  const category=node.dataset.completionList,list=node.querySelector('.completion-files');
  if(!offset)list.innerHTML='<span role="status">Loading…</span>';
  const data=await api(url('/api/project/files',{category,offset}));if(!offset)list.replaceChildren();
  list.querySelector('button')?.remove();
  list.insertAdjacentHTML('beforeend',data.items.map(f=>`<div class="completion-file"><div>${esc(f.rel)}<small>${esc(f.status)}</small></div><span>${galleryBytes(f.bytes)}</span></div>`).join(''));
  if(offset+data.items.length<data.total){const button=document.createElement('button');button.textContent=`Show more · ${data.total-offset-data.items.length} remaining`;button.onclick=()=>action(()=>loadCompletionFiles(node,offset+data.items.length));list.append(button);}
}
bind('closeCompletedProject',async()=>{await api('/api/project/close',{});$('completionDialog').close();selected.clear();cache.clear();active=null;dirty=false;completionData=null;await refresh();});
bind('openOriginalBackups',()=>api('/api/project/open-folder',{key:'backups'}));bind('checkOriginalBackups',showCompletion);
bind('completionButton',()=>guard(showCompletion));bind('refreshCompletion',showCompletion);
$('completionKeepDuplicates').onchange=()=>{$('completeProject').disabled=busy()||!!completionData?.blockers.length||!$('completionKeepDuplicates').checked;};
$('completionFolders').onclick=event=>{
  if(event.target.closest('[data-completion-remove]')){action(()=>reviewRecoveryDeletion());return;}
  const opened=event.target.closest('[data-completion-open]')?.dataset.completionOpen,copied=event.target.closest('[data-completion-copy]')?.dataset.completionCopy;
  if(opened)action(()=>api('/api/project/open-folder',{key:opened}));
  if(copied)action(async()=>{const folder=completionData.folders.find(f=>f.key===copied);await navigator.clipboard.writeText(folder.path);notify('Path copied');});
};
$('completionDialog').addEventListener('click',event=>{
  const fix=event.target.closest('[data-completion-fix]')?.dataset.completionFix;if(!fix)return;
  action(async()=>{$('completionDialog').close();if(fix==='writes'||fix==='removals')await showConfirmation();else if(fix==='recovery')await showRecovery();else{q.filters={queue:fix==='duplicates'?'duplicates':'needs'};q.context=false;q.offset=0;syncControls();await loadWorkspace();}});
});
bind('exportCompletion',async()=>{try{const result=await api('/api/project/export',{});$('completionReportPath').textContent='Report saved: '+result.folder;$('completionReportPath').insertAdjacentHTML('beforeend',' <button id="openCompletionReport">Open folder</button>');$('openCompletionReport').onclick=()=>action(()=>api('/api/project/open-folder',{key:'report'}));notify('Report exported');}catch(error){$('completionError').textContent=error.message;$('completionError').hidden=false;throw error;}});
bind('completeProject',async()=>{
  $('completeProject').disabled=true;$('completionError').hidden=true;
  try{if(completionData.completed)await api('/api/project/reopen',{});else await api('/api/project/complete',{revision:completionData.revision,keep_duplicates:$('completionKeepDuplicates').checked});await refresh();await showCompletion();}
  catch(error){$('completionError').textContent=error.message;$('completionError').hidden=false;$('completeProject').disabled=false;throw error;}
});
let recoveryDeletion=null;
async function showRecovery() {
  const data=await api(url('/api/recovery'));$('reconcile').hidden=!data.interrupted;
  const labels={external:'Removed outside the app · no recovery copy',purged:'Permanently deleted',restoring:'Restore interrupted',delete_failed:'Deletion incomplete',returned:'Returned to library',restored:'Restored · recovery copy retained'};
  $('recoveryList').innerHTML=data.recovery.map(p=>`<div class="recovery-item"><span>${esc(p.rel)}<small>${esc(labels[p.state]||'Recovery copy')}${p.error?' · '+esc(p.error):''}</small></span>${p.state==='removed'?`<button data-restore="${p.id}">Restore</button>`:''}${['removed','restored','returned','delete_failed'].includes(p.state)&&p.files?.length?`<button class="danger" data-delete-recovery="${p.id}">Delete for real</button>`:''}</div>`).join('')||'<span class="detail-meta">No removed files</span>';
  if(!$('recoveryDialog').open)$('recoveryDialog').showModal();
}
async function reviewRecoveryDeletion(id){
  const completed=id===undefined;
  recoveryDeletion=await api(completed?'/api/project/recovery/preview':'/api/recovery/delete/preview',completed?{revision:completionData.revision}:{ids:[id]});
  $('deleteRecoveryTitle').textContent=completed?'Remove from drive':'Delete for real';$('deleteRecoveryConfirm').textContent=completed?'Remove from drive':'Delete for real';
  $('deleteRecoverySummary').textContent=`${recoveryDeletion.files} recovery ${recoveryDeletion.files===1?'file':'files'} · ${galleryBytes(recoveryDeletion.bytes)}`;
  renderRecoveryDeletionFiles();
  $('confirmRecoveryDeletion').checked=false;$('deleteRecoveryConfirm').disabled=true;$('deleteRecoveryStatus').hidden=true;$('cancelRecoveryDeletion').disabled=false;
  $('deleteRecoveryDialog').showModal();
}
function renderRecoveryDeletionFiles(offset=0){
  const list=$('deleteRecoveryFiles'),files=recoveryDeletion.entries.flatMap(e=>e.files),end=Math.min(files.length,offset+200);
  if(!offset)list.replaceChildren();list.querySelector('button')?.remove();
  list.insertAdjacentHTML('beforeend',files.slice(offset,end).map(f=>`<div>${esc(f.target)}${f.exists?'':' · already missing'}</div>`).join(''));
  if(end<files.length){const button=document.createElement('button');button.textContent=`Show more · ${files.length-end} remaining`;button.onclick=()=>renderRecoveryDeletionFiles(end);list.append(button);}
}
$('deleteRecoveryDialog').addEventListener('cancel',event=>{if($('cancelRecoveryDeletion').disabled)event.preventDefault();});
$('confirmRecoveryDeletion').onchange=()=>{$('deleteRecoveryConfirm').disabled=!$('confirmRecoveryDeletion').checked;};
bind('deleteRecoveryConfirm',async()=>{
  $('deleteRecoveryConfirm').disabled=true;$('cancelRecoveryDeletion').disabled=true;$('deleteRecoveryDialog').querySelector('.dialog-heading button').disabled=true;$('deleteRecoveryStatus').hidden=false;$('deleteRecoveryStatus').textContent='Deleting recovery copies…';
  try{const completed='completion_revision' in recoveryDeletion,result=await api(completed?'/api/project/recovery/delete':'/api/recovery/delete',{preview:recoveryDeletion.id,confirm:true});$('deleteRecoveryDialog').close();await refresh(true);if(completed)await showCompletion();else await showRecovery();notify(`Permanently deleted · ${result.deleted} ${result.deleted===1?'file':'files'}`);if(result.report_error)message(result.report_error);}
  catch(error){$('deleteRecoveryStatus').textContent=error.message;throw error;}
  finally{$('cancelRecoveryDeletion').disabled=false;$('deleteRecoveryDialog').querySelector('.dialog-heading button').disabled=false;}
});
async function showViews() {
  const views=state.project.views;
  $('viewsList').innerHTML=Object.entries(views).map(([name])=>`<div class="view-item"><button data-view-name="${esc(name)}">${esc(name)}</button><button class="quiet" data-rename-view="${esc(name)}">Rename</button><button class="quiet" data-delete-view="${esc(name)}" aria-label="Delete ${esc(name)}">×</button></div>`).join('');
  if(!$('viewsDialog').open)$('viewsDialog').showModal();
}
function scopeControls() { return {folder:$('folder').value,from:$('from').value,to:$('to').value,undated:$('undated').checked}; }
async function changeScope(next=scopeControls()) {
  const changed=await guard(async()=>{q.scope=next;q.offset=0;selected.clear();needsFit=true;closeEditor();await loadWorkspace();});if(!changed)syncControls();
}
function filterControls() { return {filters:Object.fromEntries(['search','media','gps','city','country'].map(id=>[id,$(id).value])),context:$('showContext').checked,sort:$('sort').value}; }
async function changeFilters(next=filterControls()) {
  Object.assign(q.filters,next.filters);
  $('gps').value=q.filters.gps||'';syncGpsControls();
  q.context=next.context;q.sort=next.sort;q.offset=0;await loadWorkspace();
}
function resetFilters() { q.filters={queue:'all'};q.offset=0;syncControls();return loadWorkspace(); }
function bind(id, fn) { $(id).addEventListener('click',event=>{event.preventDefault();action(()=>fn(event));}); }

document.querySelectorAll('[data-close]').forEach(button=>button.onclick=()=>$(button.dataset.close).close());
document.querySelectorAll('[data-pick]').forEach(button=>button.onclick=()=>action(async()=>{const value=await api('/api/pick-folder',{});if(value.folder){$(button.dataset.pick).value=value.folder;if(button.dataset.pick==='source'&&!$('name').value)$('name').value=value.folder.replace(/[\\/]+$/,'').split(/[\\/]/).pop();}}));
bind('pickProjectParent',async()=>{const value=await api('/api/pick-folder',{});if(value.folder)$('projectFolder').value=value.folder.replace(/[\\/]+$/,'')+'/'+($('name').value||'Library')+'-'+Date.now().toString(36);});
$('create').onsubmit=event=>{event.preventDefault();action(async()=>{await api('/api/project/create',{source:$('source').value,folder:$('projectFolder').value||undefined,name:$('name').value||undefined});await refresh(true);await api('/api/analyze/start',{});await refresh();});};
bind('openProject',async()=>{const value=await api('/api/pick-folder',{});if(value.folder){await api('/api/project/open',{folder:value.folder});await refresh(true);}});
$('recent').onclick=event=>{const i=event.target.closest('[data-recent]')?.dataset.recent;if(i!==undefined)action(async()=>{await api('/api/project/open',{folder:state.recent[i].folder});await refresh(true);});};
async function libraries() { await guard(async()=>{if(busy()||jobsActive())throw new Error('Wait for background jobs to finish, or remove queued jobs');$('chooser').hidden=false;$('workspace').hidden=true;$('menu').open=false;}); }
bind('libraryButton',libraries);bind('openLibrary',libraries);
bind('analyze',()=>guard(async()=>{const value=await api('/api/analyze/start',{});await refresh();if(value.queued?.state==='queued')notify('Analysis queued · it starts after the current job');}));
$('jobsList').onclick=event=>{const id=event.target.closest('[data-cancel-job]')?.dataset.cancelJob;if(id)action(async()=>{await api('/api/jobs/cancel',{id});await refresh();});};bind('cancelAnalysis',async()=>{await api('/api/analyze/cancel',{});notify('Cancelling analysis');});
bind('reviewChanges',showConfirmation);bind('confirmWrite',async()=>{
  $('confirmWrite').disabled=true;$('reviewStatus').hidden=false;$('reviewStatus').innerHTML='<progress aria-label="Starting writes"></progress><span>Starting writes…</span>';
  try{const value=await api('/api/changes/write',{preview:preview.id});$('confirmDialog').close();await refresh();if(value.queued?.state==='queued')notify('Write queued · it starts after the current job, after re-checking every item');}
  catch(error){$('reviewStatus').textContent=error.message;throw error;}
  finally{$('confirmWrite').disabled=!preview?.plans.length;}
});
$('changeList').onclick=event=>{const button=event.target.closest('[data-cancel-change]');if(button)action(async()=>{await api('/api/changes/cancel',{id:button.dataset.cancelChange,version:Number(button.dataset.cancelVersion),kind:button.dataset.cancelKind});await afterRemovalChange();await refreshConfirmation();});};
$('removeSelected').onclick=()=>enqueueRemoval([...selected.keys()]);$('removeItem').onclick=()=>{if(active)enqueueRemoval([active.id]);};
$('photos').addEventListener('click',event=>{const reject=event.target.closest('[data-reject-duplicate]');if(reject){event.preventDefault();event.stopPropagation();reject.disabled=true;const id=reject.dataset.rejectDuplicate;navigate(async()=>{try{await rejectDuplicateItem(id);}finally{if(result)renderGallery();}},'duplicate-review-'+id);return;}const id=event.target.closest('[data-remove-item]')?.dataset.removeItem;if(id){event.preventDefault();enqueueRemoval([id]);}});
bind('dismissMessage',()=>message(''));bind('resetFilters',resetFilters);bind('emptyReset',resetFilters);
bind('clearDates',async()=>{$('from').value='';$('to').value='';await changeScope();});
for(const id of ['folder','from','to','undated'])$(id).onchange=()=>{const next=scopeControls();navigate(()=>changeScope(next),'scope');};
for(const id of ['media','gps','showContext','sort'])$(id).onchange=()=>{const next=filterControls();navigate(()=>changeFilters(next));};
$('pageSize').onchange=()=>action(async()=>{q.page_size=$('pageSize').value;q.offset=0;syncControls();await loadWorkspace();});
$('gap').onchange=()=>action(async()=>{q.gap=Number($('gap').value);q.offset=0;await loadWorkspace();});
$('timeline').onclick=event=>{const year=event.target.closest('[data-year]')?.dataset.year;if(year){for(const button of $('timeline').querySelectorAll('[data-year]'))button.setAttribute('aria-pressed',String(button.dataset.year===year));navigate(async()=>{if(year==='all')delete q.filters.year;else q.filters.year=year;delete q.filters.day;delete q.filters.period;q.offset=0;renderTimeline();renderFilterChips();await loadWorkspace();},'year');}};
for(const id of ['search','city','country'])$(id).oninput=()=>{clearTimeout(searchTimer);const next=filterControls();searchTimer=setTimeout(()=>navigate(()=>changeFilters(next)),220);};
$('queues').onclick=event=>{const queue=event.target.closest('[data-queue]')?.dataset.queue;if(queue)navigate(async()=>{q.filters.queue=queue;delete q.filters.group;q.offset=0;syncControls();await loadWorkspace();},'queue');};
$('activeFilters').onclick=event=>{const key=event.target.closest('[data-clear-filter]')?.dataset.clearFilter;if(key)action(async()=>{if(key==='queue')q.filters.queue='all';else delete q.filters[key];q.offset=0;syncControls();await loadWorkspace();});};
for(const [id,value] of [['gpsWith','with'],['gpsWithout','without']])$(id).onclick=()=>{const next=$('gps').value===value?'':value;$('gps').value=next;syncGpsControls(next);const controls=filterControls();navigate(()=>changeFilters(controls));};
for(const [id,nextView] of [['mapView','map'],['gridView','grid'],['mapFocusView','map-only']])$(id).addEventListener('click',event=>{event.preventDefault();view=nextView;workspaceLayout?.syncView(view,true);syncViewControls();remember();map?.invalidateSize(false);});
bind('fitScope',fitScope);bind('selectArea',()=>setMode(mode==='select'?'':'select'));bind('filterArea',()=>setMode(mode==='filter'?'':'filter'));bind('cancelMode',()=>setMode(''));
bind('mapOffline',()=>setStreetMode(false));bind('mapStreets',()=>setStreetMode(true));
window.addEventListener('offline',()=>streetFallback());window.addEventListener('online',()=>{if(mapPreference!=='offline')setStreetMode(true,false);});
$('setLocation').onclick=()=>navigate(()=>guard(async()=>{if(mode==='location'){setMode('');return;}if(view==='grid')view='map';workspaceLayout?.expand();syncViewControls();await ensureMap();setMode('location');remember();map.getContainer().focus({preventScroll:true});}),'location');
let searchPin;
const placeSearch=PhotoPlaceSearch.install({form:$('placeSearchForm'),input:$('placeSearch'),results:$('placeResults'),
  context:()=>state?.project?.id,localPlaces:()=>[...(state?.project?.settings.places||[]),...placeData.map(p=>({...p,name:p.name+(p.country?', '+p.country:''),zoom:12}))],
  search:async(query,signal,offline)=>{const response=await fetch('/api/places/search',{method:'POST',signal,headers:{'Content-Type':'application/json','X-PhotoReview-Token':token},body:JSON.stringify({project_id:state.project.id,query,offline,language:navigator.language.split('-')[0]})});const value=await response.json();if(!response.ok)throw new Error(value.error||'Search failed');return value;},
  onChoose:p=>goToPlace(p)
});
// Recent map searches: quick jump-to buttons, stored per project, newest first.
function goToPlace(p){searchPin?.remove();map.setView([p.latitude,p.longitude],p.zoom||14,{animate:false});searchPin=createLocationPin([p.latitude,p.longitude]);searchPin.getElement().title=p.name;rememberPlace(p);}
function recentPlaces(){return state?.project?.settings?.recent_places||[];}
function recentPlaceLabel(name){const first=name.split(',')[0].trim();return /^[\d\s.,;+-]+$/.test(name)||!first?name:first;}
function renderRecentPlaces(){
  const list=recentPlaces().slice(0,5),box=$('recentPlaces');box.hidden=!list.length;$('mapPanel').classList.toggle('has-recent-places',list.length>0);
  box.innerHTML=list.map((p,i)=>`<button type="button" data-recent-place="${i}" title="Go to ${esc(p.name)}" aria-label="Go to ${esc(p.name)}">${esc(recentPlaceLabel(p.name))}</button>`).join('')+(list.length?'<button type="button" class="recent-clear" data-clear-recent title="Clear recent searches" aria-label="Clear recent searches">×</button>':'');
}
function rememberPlace(p){
  const latitude=Number(p.latitude),longitude=Number(p.longitude);if(!state?.project||!p.name||!Number.isFinite(latitude)||!Number.isFinite(longitude))return;
  const place={name:String(p.name).slice(0,250),latitude,longitude,...(Number.isInteger(p.zoom)&&p.zoom>=1&&p.zoom<=19?{zoom:p.zoom}:{})};
  const key=x=>x.name.toLocaleLowerCase()+':'+x.latitude.toFixed(4)+':'+x.longitude.toFixed(4);
  saveRecentPlaces([place,...recentPlaces().filter(x=>key(x)!==key(place))].slice(0,8));
}
function saveRecentPlaces(list){
  const project=state.project;project.settings={...project.settings,recent_places:list};renderRecentPlaces();
  // Best effort and silent: a busy project keeps the list for this session only.
  fetch('/api/preferences',{method:'POST',headers:{'Content-Type':'application/json','X-PhotoReview-Token':token},body:JSON.stringify({project_id:project.id,settings:{recent_places:list}})}).catch(()=>{});
}
$('recentPlaces').addEventListener('click',event=>{
  const index=event.target.closest('[data-recent-place]')?.dataset.recentPlace;
  if(event.target.closest('[data-clear-recent]')){saveRecentPlaces([]);return;}
  if(index!==undefined){placeSearch.close();goToPlace(recentPlaces()[Number(index)]);}
});
let galleryPreviewClick=null;
function cancelGalleryPreviewClick(){if(!galleryPreviewClick)return;clearTimeout(galleryPreviewClick.timer);galleryPreviewClick.node?.classList.remove('preview-pending');galleryPreviewClick=null;}
async function enlargeGridItem(id){const photo=(await itemsFor([id]))[0];if(photo)showMedia(photo);}
document.addEventListener('click',event=>{if(!event.target.closest('#photos [data-open]'))cancelGalleryPreviewClick();},true);
$('photos').addEventListener('scroll',scheduleGalleryMonth,{passive:true});
$('photos').addEventListener('dragstart',event=>{
  const card=event.target.closest?.('.photo-card');if(!card||writing()||view==='grid'){event.preventDefault();return;}
  const ids=dragTargets(card.dataset.id),ghost=$('dragGhost');
  event.dataTransfer.setData(DROP_TYPE,JSON.stringify(ids));event.dataTransfer.setData('text/plain',`${ids.length} ${ids.length===1?'item':'items'}`);event.dataTransfer.effectAllowed='copy';
  ghost.textContent=`Drop on the map to set location · ${ids.length}`;event.dataTransfer.setDragImage?.(ghost,-12,-12);
  document.body.classList.add('dragging-media');
});
$('photos').addEventListener('dragend',endMapDrop);
$('photos').addEventListener('dblclick',event=>{
  const id=event.target.closest('[data-open]')?.dataset.open;if(!id||event.shiftKey)return;
  event.preventDefault();cancelGalleryPreviewClick();navigate(()=>enlargeGridItem(id),'large-preview');
});
$('photos').onclick=event=>{
  if(event.target.closest('[data-remove-item],[data-reject-duplicate]'))return;
  const checkbox=event.target.closest('[data-select]');
  if(checkbox&&event.shiftKey){event.preventDefault();const checked=checkbox.checked;action(()=>selectGalleryItem(checkbox.dataset.select,checked,true));return;}
  const id=event.target.closest('[data-open]')?.dataset.open;
  if(!id)return;
  cancelGalleryPreviewClick();
  if(event.shiftKey){event.preventDefault();action(()=>selectGalleryItem(id,true,true));return;}
  if(event.detail>1)return;
  galleryAnchor={id,key:gallerySelectionKey()};
  // Leave the card in place while the browser distinguishes a double-click.
  // Keyboard activation and touch taps retain their immediate detail action.
  if(!event.detail||event.pointerType==='touch'){navigate(()=>openItem(id),'item');return;}
  const node=event.target.closest('.photo-card'),project=state.project.id;
  node?.classList.add('preview-pending');
  galleryPreviewClick={node,timer:setTimeout(()=>{cancelGalleryPreviewClick();if(state?.project?.id===project&&result.items.some(p=>p.id===id))navigate(()=>openItem(id),'item');},250)};
};
$('photos').onchange=event=>{
  const target=event.target,id=target.dataset.select;
  if(id){action(()=>selectGalleryItem(id,target.checked));return;}
  if(target.dataset.selectDay){action(()=>selectGalleryGroup({day:target.dataset.selectDay},target.checked));return;}
  if(target.dataset.selectPeriod){action(()=>selectGalleryGroup({period:JSON.parse(target.dataset.selectPeriod)},target.checked));}
};
$('selectPage').onchange=()=>action(async()=>{for(const p of result.items.filter(p=>p.matching))$('selectPage').checked?selected.set(p.id,p):selected.delete(p.id);await loadWorkspace();});
bind('selectAll',async()=>{const value=await api('/api/selection',{scope:q.scope,filters:q.filters});value.items.forEach(p=>selected.set(p.id,selectionEntry(p)));await loadWorkspace();});
bind('clearSelection',async()=>{selected.clear();await loadWorkspace();});
bind('selectionCount',()=>guard(async()=>{await openBatch(await itemsFor([...selected.keys()]));}));
bind('editSelected',()=>guard(async()=>openBatch(await itemsFor([...selected.keys()]))));
bind('compareSelected',()=>guard(async()=>{if(selected.size>8)throw new Error('Select 2–8 items to compare');await compare(await itemsFor([...selected.keys()]));}));
bind('previous',async()=>{q.offset=Math.max(0,q.offset-q.limit);await loadWorkspace();$('photos').scrollTop=0;});bind('next',async()=>{q.offset+=q.limit;await loadWorkspace();$('photos').scrollTop=0;});
$('closeInspector').onclick=()=>navigate(()=>guard(closeEditor),'item');bind('discard',()=>renderEditor());
for(const [id,delta]of [['previousItem',-1],['nextItem',1]])$(id).onclick=()=>navigate(async()=>{const i=result.items.findIndex(p=>p.id===active?.id),p=result.items[i+delta];if(p)await openItem(p.id);},'item');
$('editForm').oninput=updateDirty;
$('editForm').onsubmit=event=>{event.preventDefault();action(async()=>{await api('/api/review/save',{updates:[{id:active.id,version:active.version,changes:editorValues()}]});active=(await itemsFor([active.id]))[0];renderEditor();await loadWorkspace();notify('Saved');});};
$('evidenceList').onclick=event=>{const i=event.target.closest('[data-use-evidence]')?.dataset.useEvidence;if(i===undefined)return;for(const [k,v]of Object.entries(active.evidence[i].values))if($('edit-'+k))$('edit-'+k).value=v;updateDirty();};
bind('compareDuplicates',async()=>{const group=await api(url('/api/duplicate',{id:active.duplicate_groups[0]}));await guard(()=>compare(group.items,group));});
$('notDuplicateItem').onclick=()=>{const id=active?.id;if(id)navigate(()=>rejectDuplicateItem(id),'duplicate-review');};
bind('notDuplicates',()=>markNotDuplicates(comparison?.group));
$('compareItems').addEventListener('click',event=>{const play=event.target.closest('[data-compare-play]')?.dataset.comparePlay;if(play){showMedia(comparison.items.find(p=>p.id===play));return;}const id=event.target.closest('[data-not-duplicate]')?.dataset.notDuplicate;if(id)navigate(()=>comparison?.group?markNotDuplicates(comparison.group,id):rejectDuplicateItem(id),'duplicate-review-'+id);});
bind('duplicateDecisionsButton',showDuplicateDecisions);
$('duplicateDecisionsList').onclick=event=>{const id=event.target.closest('[data-undo-duplicate]')?.dataset.undoDuplicate;if(id)action(async()=>{await api('/api/duplicates/rejections/undo',{id});await refreshDuplicateMatches();await showDuplicateDecisions();});};
bind('acceptReplacement',async()=>{const photo=(await api(url('/api/photos',{q:active.rel}))).items.find(p=>p.id===active.id);const value=await api('/api/replacement/accept',{id:active.id,sha256:photo.observed.sha256});closeEditor();await loadWorkspace();await openItem(value.id);});
bind('savePlace',async()=>{const values=editorValues();if(!values.city)throw new Error('Set a place name first');const places=state.project.settings.places||[];const place={name:values.city,country:values.country,latitude:values.latitude,longitude:values.longitude};await api('/api/preferences',{settings:{places:[...places.filter(p=>p.name!==place.name),place]}});await refresh();notify('Place saved');});
$('batchFields').onchange=event=>{const key=event.target.dataset.batchMode;if(key)$('batch-'+key).disabled=event.target.value!=='set';if(batchPreview)renderBatchMode();};
$('batchFields').oninput=()=>{if(batchPreview)renderBatchMode();};
$('batchDialog').addEventListener('close',()=>{pickPin?.remove();pickPin=null;pickedTargets=null;if(active)focusItem(active,false);});
bind('batchSuggestions',()=>{usingSuggestions=!usingSuggestions;usingCopy=false;renderBatchMode();});
bind('batchCopy',()=>{usingCopy=!usingCopy;usingSuggestions=false;renderBatchMode();});
$('batchCopyPanel').onchange=()=>renderBatchMode();
$('batchForm').onsubmit=event=>{event.preventDefault();action(async()=>{const changes={};for(const node of document.querySelectorAll('[data-batch-mode]'))if(node.value!=='keep')changes[node.dataset.batchMode]=node.value==='clear'?'':$('batch-'+node.dataset.batchMode).value;
  if(usingCopy){const plan=copyPlan();if(!plan.keys.length)throw new Error('Choose a field to copy');
    const updates=plan.targets.filter(t=>!t.blocked&&Object.keys(t.changes).length).map(t=>({id:t.item.id,version:t.item.version,changes:t.changes}));
    if(!updates.length)throw new Error('Every selected file already has these values');
    await api('/api/review/save',{updates});$('batchDialog').close();if(active){active=(await itemsFor([active.id]))[0];renderEditor();}await loadWorkspace();
    notify(`Copied to ${updates.length} ${updates.length===1?'file':'files'}`);return;}
  if(!usingSuggestions&&('latitude'in changes||'longitude'in changes)){if(!('latitude'in changes&&'longitude'in changes))throw new Error('Set or clear both coordinates');}
  const updates=usingSuggestions?batch.filter(p=>batchProposals.has(p.id)).map(p=>({id:p.id,version:p.version,changes:batchProposals.get(p.id)})):batch.map(p=>({id:p.id,version:p.version,changes}));
  await api('/api/review/save',{updates});$('batchDialog').close();if(active){active=(await itemsFor([active.id]))[0];renderEditor();}await loadWorkspace();notify('Saved');});};
$('compareItems').onchange=comparisonChange;$('compareRail').onchange=comparisonChange;
$('compareRail').onclick=event=>{const id=event.target.closest('[data-compare-candidate]')?.dataset.compareCandidate;if(id)chooseComparisonCandidate(id);};
$('compareZoom').oninput=()=>comparisonView?.zoom(Number($('compareZoom').value));
bind('compareFit',()=>comparisonView?.fit());bind('compareActual',()=>comparisonView?.actual());bind('compareZoomIn',()=>comparisonView?.zoomBy(1.5));bind('compareZoomOut',()=>comparisonView?.zoomBy(1/1.5));
$('compareLinked').onchange=()=>comparisonView?.setLinked($('compareLinked').checked);
bind('compareDetails',()=>{const show=$('compareDialog').classList.toggle('show-compare-details');$('compareDetails').setAttribute('aria-pressed',String(show));});
bind('compareSideBySide',()=>setComparisonLayout(false));bind('compareBlink',()=>setComparisonLayout(true));bind('compareSwap',switchComparisonImage);
bind('comparePrevious',()=>nextComparison(-1));bind('compareNext',()=>nextComparison(1));
$('compareDialog').addEventListener('keydown',event=>{if(event.code==='Space'&&$('compareDialog').classList.contains('is-blink')&&(event.target.closest('.compare-preview')||event.target===$('compareDialog'))){event.preventDefault();switchComparisonImage();}});
$('compareDialog').addEventListener('close',()=>{comparisonView?.destroy();comparisonView=null;$('compareItems').replaceChildren();$('compareRail').replaceChildren();$('compareDecision').replaceChildren();});
bind('copyLocation',()=>copyComparison(['city','country','latitude','longitude']));bind('copyDate',()=>copyComparison(['date','time']));
$('compareDecision').onchange=comparisonChange;
$('compareDecision').addEventListener('click',event=>{
  const keeper=event.target.closest('[data-decision-keeper]')?.dataset.decisionKeeper;if(keeper){chooseComparisonKeeper(keeper);return;}
  const unqueue=event.target.closest('[data-decision-unqueue]')?.dataset.decisionUnqueue;if(unqueue){navigate(()=>unqueueComparisonItem(unqueue),'unqueue-'+unqueue);return;}
  const reject=event.target.closest('[data-decision-not-duplicate]')?.dataset.decisionNotDuplicate;if(reject){navigate(()=>markNotDuplicates(comparison.group,reject),'duplicate-review-'+reject);return;}
  const row=event.target.closest('[data-decision-id]');if(row&&!event.target.closest('button,label,input'))chooseComparisonCandidate(row.dataset.decisionId);
});
bind('keepVersion',async()=>{if(comparisonConflict())throw new Error('Unqueue the keeper or choose another keeper first');const remove=[...comparison.targets];await api('/api/duplicates/keep',{group:comparison.group.id,signature:comparison.group.signature,keeper:comparison.source,remove});$('compareDialog').close();await loadWorkspace();notify('Duplicate choice saved');});
const videoPlayback=PhotoVideoPlayer.install({video:$('videoPlayer'),dialog:$('mediaDialog'),status:$('videoStatus'),text:$('videoStatusText'),progress:$('videoProgress'),retry:$('retryVideo'),api,url,getProject:()=>state?.project?.id});
let largePreviewView=null;
function showMedia(photo){
  if(!photo)return;cancelGalleryPreviewClick();const video=photo.media_type==='video';videoPlayback.stop();
  largePreviewView?.destroy();largePreviewView=null;
  const image=$('fullImage'),status=$('imageStatus'),viewport=$('imageViewport');image.hidden=video;viewport.hidden=video;viewport.classList.remove('loaded');$('videoPlayer').hidden=!video;status.hidden=video;
  image.onload=null;image.onerror=null;image.removeAttribute('src');
  $('mediaDialog').setAttribute('aria-label','Preview '+photo.name);if(!$('mediaDialog').open)$('mediaDialog').showModal();
  if(video){void videoPlayback.open(photo);return;}
  status.innerHTML='<progress aria-label="Loading photo"></progress><span>Loading photo…</span>';
  let fallback=false;
  image.onload=()=>{viewport.classList.add('loaded');if(fallback){status.textContent='Preview only';status.hidden=false;}else status.hidden=true;};
  image.onerror=()=>{if(fallback){status.textContent='Preview unavailable';status.hidden=false;return;}fallback=true;image.src=thumb(photo);};
  largePreviewView=PhotoComparisonView.create([viewport],{onExpand:()=>largePreviewView.snapshot().views[0].mode==='actual'?largePreviewView.fit():largePreviewView.actual()});
  image.alt=photo.name;image.src=url('/api/media',{id:photo.id});
}
function dismissOnBackground(dialog,isBackground){
  let start=null;
  dialog.addEventListener('pointerdown',event=>{start={outside:isBackground(event.target,event),x:event.clientX,y:event.clientY};});
  dialog.addEventListener('click',event=>{
    if(!isBackground(event.target,event)||start&&(!start.outside||Math.hypot(event.clientX-start.x,event.clientY-start.y)>6))return;
    event.preventDefault();event.stopPropagation();dialog.close();start=null;
  });
  dialog.addEventListener('close',()=>{start=null;});
}
dismissOnBackground($('mediaDialog'),(target,event)=>{
  if(target===$('mediaDialog'))return true;
  if(target!==$('imageViewport'))return false;
  const image=$('fullImage'),rect=image.getBoundingClientRect();
  return !image.naturalWidth||event.clientX<rect.left||event.clientX>rect.right||event.clientY<rect.top||event.clientY>rect.bottom;
});
dismissOnBackground($('compareDialog'),target=>target===$('compareDialog')||target===$('compareItems'));
bind('enlarge',()=>showMedia(active));
$('mediaDialog').addEventListener('close',()=>{largePreviewView?.destroy();largePreviewView=null;videoPlayback.stop();$('fullImage').onload=null;$('fullImage').onerror=null;$('fullImage').removeAttribute('src');$('imageStatus').hidden=true;});
bind('recoveryButton',showRecovery);bind('reconcile',async()=>{await api('/api/recovery/reconcile',{});await refresh(true);await showRecovery();});
$('recoveryList').onclick=event=>{const id=event.target.closest('[data-restore]')?.dataset.restore,deleted=event.target.closest('[data-delete-recovery]')?.dataset.deleteRecovery;if(deleted)return action(()=>reviewRecoveryDeletion(deleted));if(id)action(async()=>{try{await api('/api/recovery/restore',{id});notify('Restored');}finally{await showRecovery();await refresh(true);}});};
$('operationProgress').onclick=event=>action(async()=>{if(event.target.closest('#closeResults')){dismissedNotice=visibleNotice;$('operationProgress').hidden=true;return;}if(event.target.closest('#openRecoveryResult,#openReconcile'))return showRecovery();if(event.target.closest('#reviewErrors'))return showOperationResults(true);if(event.target.closest('#showWriteResults'))return showOperationResults();});
bind('settingsButton',()=>{$('menu').open=false;$('dependencies').innerHTML=Object.entries(state.dependencies).map(([k,v])=>`<div class="tool-state"><span>${esc(k)}</span><strong>${v?'Available':'Missing'}</strong></div>`).join('');$('projectSettings').hidden=!state.project;if(state.project)$('projectPaths').innerHTML=`<dt>Source</dt><dd>${esc(state.project.source)}</dd><dt>Project</dt><dd>${esc(state.project.folder)}</dd>`;$('settingsDialog').showModal();});
bind('relink',async()=>{await api('/api/project/relink',{source:$('relinkSource').value});$('settingsDialog').close();await refresh(true);notify('Library relinked');});
bind('savedViewsButton',showViews);
$('saveViewForm').onsubmit=event=>{event.preventDefault();action(async()=>{const name=$('viewName').value.trim(),views={...state.project.views};if(renamingView){const value=views[renamingView];delete views[renamingView];views[name]=value;}else views[name]={q,view};await api('/api/preferences',{views});renamingView=null;$('viewName').value='';await refresh();await showViews();notify('View saved');});};
$('viewsList').onclick=event=>{const load=event.target.closest('[data-view-name]')?.dataset.viewName,remove=event.target.closest('[data-delete-view]')?.dataset.deleteView,rename=event.target.closest('[data-rename-view]')?.dataset.renameView;action(async()=>{if(load){await guard(async()=>{const saved=state.project.views[load];q=saved.q?structuredClone(saved.q):{...q,filters:{queue:'all',search:saved.query||''},offset:0};view=saved.view||'map';selected.clear();closeEditor();syncControls();needsFit=true;await loadWorkspace();$('viewsDialog').close();});}if(remove){const views={...state.project.views};delete views[remove];await api('/api/preferences',{views});await refresh();await showViews();}if(rename){renamingView=rename;$('viewName').value=rename;$('viewName').focus();}});};
bind('exit',()=>guard(async()=>{await api('/api/exit',{});clearInterval(poll);message('Application stopped');document.querySelectorAll('button,input,select,textarea').forEach(n=>n.disabled=true);}));
$('stay').onclick=()=>{$('leaveDialog').close();leaveResolve?.(false);leaveResolve=null;};$('leave').onclick=()=>{$('leaveDialog').close();leaveResolve?.(true);leaveResolve=null;};$('leaveDialog').addEventListener('cancel',()=>{leaveResolve?.(false);leaveResolve=null;});
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!document.querySelector('dialog[open]')){if(mode)setMode('');else if(active)navigate(()=>guard(closeEditor),'item');}});
window.addEventListener('beforeunload',event=>{if(dirty){event.preventDefault();event.returnValue='';}});
window.addEventListener('resize',inspectorMode);
const poll=setInterval(async()=>{if(polling||pending||!state?.project)return;if(!busy()&&!jobsActive())return;polling=true;try{const wasWriting=state.operation?.job?.state==='running';await refresh();if(wasWriting&&state.operation?.job?.state!=='running'){if(active)closeEditor();await loadWorkspace();}}catch(error){message(error.message);}finally{polling=false;}},1000);
workspaceLayout=PhotoWorkspaceLayout.create({
  getState:()=>({view,mode,pending,busy:busy(),dirty,active:!!active}),
  onChange:()=>remember(),
  onMapResize:()=>map?.invalidateSize({pan:false,debounceMoveend:true}),
  onDismissPreview:()=>navigate(()=>guard(closeEditor),'item')
});
action(()=>refresh(true));
