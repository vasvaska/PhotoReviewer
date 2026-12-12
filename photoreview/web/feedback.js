/* Presentation models shared by the inspector, result bar, and browser title. */
(function(global){
  'use strict';
  const labels={date:'Date',time:'Time',city:'Place',country:'Country',latitude:'Latitude',longitude:'Longitude'};
  function equal(key,a,b){
    if(['latitude','longitude'].includes(key)&&a!==''&&b!==''&&a!=null&&b!=null)return Math.abs(Number(a)-Number(b))<1e-7;
    return String(a??'')===String(b??'');
  }
  function evidence(photo){
    const reasons={Filename:'Date read from the filename.',Folder:'Date read from the folder name.',
      'Date stamp':`Date recognized in ${photo.media_type==='video'?'a video frame':'the image'}.`,
      'Place name':'Place named in this file’s folder.',GPS:'Nearest place to the recorded GPS coordinates.',
      Duplicate:'Details found in a matching copy.',
      'Nearby media':'Nearby captures in the same folder agree on this place.'};
    const candidates=(photo.evidence||[]).map(candidate=>{
      const rows=Object.entries(candidate.values||{}).filter(([key,value])=>key in labels&&value!==''&&value!=null)
        .map(([key,value])=>({key,label:labels[key],saved:String(photo.values[key]??''),suggested:String(value),same:equal(key,photo.values[key],value)}));
      const different=rows.filter(row=>!row.same),missing=different.filter(row=>!row.saved);
      const effect=!different.length?'Matches saved details':missing.length===different.length?'Fills missing details':'Differs from saved details';
      return {...candidate,rows,effect,reason:reasons[candidate.source]||'',canUse:!!different.length};
    });
    const conflicts=[];
    for(const key of Object.keys(labels)){
      const values=[photo.values[key],...candidates.flatMap(c=>c.rows.filter(row=>row.key===key).map(row=>row.suggested))].filter(v=>v!==''&&v!=null);
      if(values.some(v=>!equal(key,v,values[0])))conflicts.push(labels[key].toLowerCase());
    }
    const missing=[...new Set(candidates.flatMap(c=>c.rows.filter(row=>!row.same&&!row.saved).map(row=>row.label.toLowerCase())))];
    const summary=!candidates.length?'No additional date or place clues found.':conflicts.length?
      `Conflicting ${conflicts.join(', ')} values.`:
      missing.length?`Suggestions for missing ${missing.join(', ')}.`:`${candidates.length} ${candidates.length===1?'clue matches':'clues match'} saved details.`;
    return {candidates,summary,conflicts};
  }
  function operation(job){
    const failed=job.failed?.length||0,done=Number(job.done)||0,total=Number(job.total)||0;
    const running=job.state==='running',interrupted=job.state==='interrupted';
    const percent=total?Math.max(0,Math.min(100,Math.floor(done/total*100))):null;
    const headline=running?'Writing and verifying':interrupted?'Needs recovery':failed?'Completed with errors':'Completed';
    const parts=[`${done} / ${total} ${total===1?'item':'items'}`];
    if(job.written)parts.push(`${job.written} updated and verified`);
    if(job.moved)parts.push(`${job.moved} moved to recovery`);
    if(failed)parts.push(`${failed} failed`);
    if(job.elapsed_seconds!=null){const seconds=Math.max(0,Math.round(job.elapsed_seconds));parts.push(seconds<60?`${seconds}s`:`${Math.floor(seconds/60)}m ${seconds%60}s`);}
    return {headline,summary:parts.join(' · '),percent,failed,running,interrupted};
  }
  function bar(percent){const cells=8,filled=Math.floor(Math.max(0,Math.min(100,percent))/100*cells);return '['+'█'.repeat(filled)+'░'.repeat(cells-filled)+']';}
  function title({state,dirty=false,saving=false,draft=null,ready=false,error=false}){
    const name=state?.project?.name,tail=[name,'Photo Review'].filter(Boolean).join(' · ');
    const job=state?.operation?.job,analysis=state?.job;
    if(state?.operation?.interrupted||job?.state==='interrupted')return `⚠ Recovery needed · ${tail}`;
    if(job?.state==='running'){const p=operation(job).percent;return `${p==null?'[░░░░░░░░]':bar(p)} ${p==null?'':p+'% · '}Writing · ${tail}`;}
    if(saving)return `Saving draft… · ${tail}`;
    if(error)return `⚠ Action failed · ${tail}`;
    if(['running','cancelling'].includes(analysis?.state)){
      const total=Number(analysis.summary?.total)||0,p=total?Math.min(99,Math.floor((analysis.processed||0)/total*100)):null;
      const stage=analysis.state==='cancelling'?'Cancelling':analysis.summary?.stage||'Analyzing';
      return `${p==null?'[░░░░░░░░]':bar(p)} ${p==null?(analysis.processed||0)+' files · ':p+'% · '}${stage} · ${tail}`;
    }
    if(dirty)return `Editing · ${tail}`;
    if(draft&&(!job?.finished||draft.at>Date.parse(job.finished)))return `✔ Draft saved · ${draft.count} ${draft.count===1?'item':'items'} · ${tail}`;
    const analysisLatest=!job?.finished||Date.parse(analysis?.updated||analysis?.started||'')>Date.parse(job.finished);
    if(analysis?.state==='failed'&&analysisLatest)return `⚠ Analysis failed · ${tail}`;
    if(analysis?.state==='cancelled'&&analysisLatest)return `Analysis cancelled · ${tail}`;
    if(job?.state==='completed'){const m=operation(job);return `${m.failed?'⚠':'✔'} ${bar(100)} 100% · ${m.failed?m.failed+' failed':(job.written||0)+(job.moved||0)+' saved'} · ${tail}`;}
    return `${ready?'✔ Ready':'Loading…'} · ${tail}`;
  }
  global.PhotoReviewFeedback={evidence,operation,title};
})(globalThis);
