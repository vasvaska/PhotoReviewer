/* Location picking keeps clicks, holds, and map drags separate. */
(function (global) {
  'use strict';
  function create({element, enabled, onPlace, onDetails}) {
    const doc=element.ownerDocument, pointers=new Set();
    const controls='button,a,input,select,textarea,.leaflet-control,.leaflet-popup';
    let gesture=null, timer=0;
    const clearTimer=()=>{clearTimeout(timer);timer=0;};
    const cancel=()=>{clearTimer();if(gesture)gesture.cancelled=true;};
    const eligible=event=>enabled()&&element.contains(event.target)&&!event.target.closest(controls);
    function details(event) {
      if(!enabled()||gesture?.fired)return;
      clearTimer();
      if(gesture)gesture.fired=true;
      else gesture={fired:true};
      onDetails(event);
    }
    doc.addEventListener('pointerdown',event=>{
      pointers.add(event.pointerId);
      if(pointers.size>1){cancel();return;}
      clearTimer();gesture=null;
      if(event.button!==0||!eligible(event))return;
      gesture={id:event.pointerId,x:event.clientX,y:event.clientY,cancelled:false,fired:false};
      timer=setTimeout(()=>{if(gesture&&!gesture.cancelled&&enabled())details(event);},550);
    },true);
    doc.addEventListener('pointermove',event=>{
      if(gesture?.id===event.pointerId&&Math.hypot(event.clientX-gesture.x,event.clientY-gesture.y)>8)cancel();
    },true);
    doc.addEventListener('pointerup',event=>{pointers.delete(event.pointerId);if(gesture?.id===event.pointerId)clearTimer();},true);
    doc.addEventListener('pointercancel',event=>{pointers.delete(event.pointerId);cancel();},true);
    element.addEventListener('pointerleave',event=>{if(gesture?.id===event.pointerId)cancel();});
    global.addEventListener('blur',()=>{pointers.clear();cancel();});
    doc.addEventListener('click',event=>{
      // A hold can open a dialog before release. Its trailing click must not
      // activate either the map or a dialog button under the pointer.
      if(gesture?.fired&&event.detail!==0){event.preventDefault();event.stopImmediatePropagation();gesture=null;return;}
      if(!eligible(event))return;
      event.preventDefault();event.stopImmediatePropagation();clearTimer();
      if(!gesture?.cancelled)onPlace(event);
      gesture=null;
    },true);
    element.addEventListener('contextmenu',event=>{
      if(gesture?.fired){event.preventDefault();event.stopImmediatePropagation();return;}
      if(!eligible(event))return;
      event.preventDefault();event.stopImmediatePropagation();
      if(!gesture?.cancelled)details(event);
    },true);
    element.addEventListener('keydown',event=>{
      if(event.key!=='Enter'||event.target!==element||!enabled())return;
      event.preventDefault();event.stopImmediatePropagation();
      (event.shiftKey?onDetails:onPlace)(null);
    },true);
    return {cancel};
  }
  global.PhotoMapLocation={create};
})(globalThis);
