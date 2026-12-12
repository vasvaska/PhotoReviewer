/* Map search is independent of the editor/action queue and never writes metadata. */
(function(root){
  function coordinates(text){
    const match=text.match(/^([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*[,;\s]\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))$/);
    if(!match)return null;
    const latitude=Number(match[1]),longitude=Number(match[2]);
    return Math.abs(latitude)<=90&&Math.abs(longitude)<=180?{name:text,latitude,longitude,zoom:16,source:'coordinates'}:{error:'Latitude must be −90 to 90; longitude −180 to 180.'};
  }
  function combine(local,remote){
    const seen=new Set();return [...local,...remote].filter(p=>{const key=p.name.toLocaleLowerCase()+':'+Number(p.latitude).toFixed(4)+':'+Number(p.longitude).toFixed(4);if(seen.has(key))return false;seen.add(key);return true;}).slice(0,20);
  }
  function install({form,input,results,localPlaces,search,onChoose,context,online=()=>navigator.onLine}){
    let controller,serial=0,candidates=[],active=-1,chosen=-1;
    // Keyboard flow: arrows move the highlight, the first Enter selects the
    // highlighted place, and a second Enter on that place moves the map.
    function highlight(index,select=false){
      const buttons=[...results.querySelectorAll('button[data-place-index]')];
      active=buttons.length?Math.max(0,Math.min(index,buttons.length-1)):-1;if(select)chosen=active;else if(chosen!==active)chosen=-1;
      for(const [i,button] of buttons.entries()){button.classList.toggle('is-active',i===active);button.classList.toggle('is-chosen',i===chosen);button.setAttribute('aria-selected',String(i===chosen));}
      if(active>=0){input.setAttribute('aria-activedescendant',buttons[active].id);buttons[active].scrollIntoView?.({block:'nearest'});}else input.removeAttribute('aria-activedescendant');
      let hint=results.querySelector('.place-search-hint');
      if(chosen>=0){if(!hint){hint=document.createElement('div');hint.className='place-search-hint';hint.setAttribute('role','status');results.prepend(hint);}hint.textContent='Press Enter again to go to '+candidates[chosen].name;}
      else hint?.remove();
    }
    function close(){serial++;controller?.abort();active=chosen=-1;input.removeAttribute('aria-activedescendant');if(results.matches(':popover-open'))results.hidePopover();results.hidden=true;form.removeAttribute('aria-busy');}
    function position(){if(results.hidden)return;const rect=form.getBoundingClientRect();if(!rect.width){close();return;}results.style.left=rect.left+'px';results.style.top=(rect.bottom+2)+'px';results.style.width=rect.width+'px';results.style.maxHeight=Math.max(80,Math.min(300,innerHeight-rect.bottom-14))+'px';}
    function render(places,status='',attribution=false){
      candidates=places;results.replaceChildren();results.hidden=false;if(results.showPopover&&!results.matches(':popover-open'))results.showPopover();position();
      for(const [index,p] of places.entries()){
        const button=document.createElement('button');button.type='button';button.dataset.placeIndex=index;button.id='place-option-'+index;button.setAttribute('role','option');button.textContent=p.name;button.title=p.name;
        button.onclick=()=>{close();onChoose(p);};results.append(button);
      }
      active=chosen=-1;if(places.length)highlight(0);
      if(status){const text=document.createElement('div');text.className='place-search-status';text.setAttribute('role','status');text.textContent=status;results.append(text);}
      if(attribution){const link=document.createElement('a');link.className='place-attribution';link.href='https://www.openstreetmap.org/copyright';link.target='_blank';link.rel='noreferrer';link.textContent='© OpenStreetMap contributors · Photon';results.append(link);}
    }
    form.onsubmit=async event=>{
      event.preventDefault();close();const text=input.value.trim(),point=coordinates(text);
      if(!text)return;
      if(point){render(point.error?[]:[point],point.error||'');return;}
      if(text.length<2){render([],'Enter at least two characters');return;}
      const local=localPlaces().filter(p=>p.name.toLocaleLowerCase().includes(text.toLocaleLowerCase())).slice(0,8);
      const offline=!online();
      const request=++serial,project=context();controller=new AbortController();form.setAttribute('aria-busy','true');render(local,offline?'Searching saved results…':'Searching…');
      try{
        const data=await search(text,controller.signal,offline),places=combine(local,data.places||[]);
        if(request!==serial||context()!==project)return;
        render(places,data.error||(!places.length?'No places found':''),!!data.places?.length);
      }catch(error){if(error.name!=='AbortError'&&request===serial&&context()===project)render(local,'Online search unavailable. Try again or use coordinates.');}
      finally{if(request===serial)form.removeAttribute('aria-busy');}
    };
    input.addEventListener('input',close);
    form.addEventListener('keydown',event=>{
      if(event.key==='Escape'){event.preventDefault();event.stopPropagation();close();input.focus();}
      else if(event.key==='ArrowDown'||event.key==='ArrowUp'){
        const count=results.querySelectorAll('button[data-place-index]').length;if(!count||results.hidden)return;
        event.preventDefault();highlight(event.key==='ArrowDown'?(active+1)%count:(active<1?count:active)-1);
        if(document.activeElement!==input)input.focus();
      }
      else if(event.key==='Enter'&&!results.hidden&&active>=0&&candidates[active]){
        event.preventDefault();
        if(chosen===active){const place=candidates[active];close();onChoose(place);input.focus();}
        else highlight(active,true);
      }
    });
    document.addEventListener('pointerdown',event=>{if(!form.contains(event.target))close();});
    window.addEventListener('resize',position);new ResizeObserver(position).observe(form);
    return {close};
  }
  const api={coordinates,combine,install};if(typeof module!=='undefined')module.exports=api;else root.PhotoPlaceSearch=api;
})(typeof window==='undefined'?globalThis:window);
