/* Keep preparation, loading, playback errors, and cancellation visible. */
(function(root){
  function install({video,dialog,status,text,progress,retry,api,url,getProject}){
    let serial=0,ticket=null,current=null,listeners=null;
    async function release(value,project){if(value)try{await api('/api/playback/cancel',{ticket:value,project_id:project});}catch{}}
    function stop(){serial++;listeners?.abort();listeners=null;const previous=ticket,project=current?.project;ticket=null;current=null;video.pause();video.removeAttribute('src');video.load();status.hidden=true;void release(previous,project);}
    function display(label,value=null,error=false){status.hidden=false;text.textContent=label;retry.hidden=!error;progress.hidden=error;if(value==null)progress.removeAttribute('value');else progress.value=value;}
    async function open(photo,compatible=false){
      stop();const generation=serial,project=getProject();current={photo,project};video.hidden=true;video.poster='';display('Preparing video…');
      listeners=new AbortController();const options={signal:listeners.signal};
      video.addEventListener('loadeddata',()=>{if(generation===serial)status.hidden=true;},options);
      video.addEventListener('waiting',()=>{if(generation===serial&&video.currentSrc)display('Buffering…');},options);
      video.addEventListener('playing',()=>{if(generation===serial)status.hidden=true;},options);
      video.addEventListener('canplay',()=>{if(generation===serial)status.hidden=true;},options);
      video.addEventListener('error',()=>{if(generation===serial&&dialog.open){video.pause();video.removeAttribute('src');video.hidden=true;display('This video could not be played. Try a compatible preview.',null,true);}},options);
      try{
        let result=await api('/api/playback/prepare',{id:photo.id,compatible,project_id:project});
        if(generation!==serial||getProject()!==project){await release(result.ticket,project);return;}
        ticket=result.ticket;
        while(result.state!=='ready'){
          if(result.state==='error'||result.state==='cancelled')throw new Error(result.error||'Video preparation was cancelled.');
          display(result.stage+(result.progress==null?'…':` · ${result.progress}%`),result.progress);
          await new Promise(resolve=>setTimeout(resolve,250));
          if(generation!==serial||getProject()!==project)return;
          result=await api(url('/api/playback/status',{ticket}));
        }
        if(generation!==serial||getProject()!==project)return;
        display('Loading video…');video.hidden=false;video.src=url('/api/media',{id:photo.id,playback:ticket});video.load();
      }catch(error){if(generation===serial&&dialog.open){video.hidden=true;display(error.message,null,true);}}
    }
    retry.onclick=()=>{if(current)void open(current.photo,true);};
    return {open,stop};
  }
  if(typeof module!=='undefined')module.exports={install};else root.PhotoVideoPlayer={install};
})(typeof window==='undefined'?globalThis:window);
