/* Image-space zoom/pan, shared between the two comparison panes. */
(function(global){
  'use strict';
  const clamp=(n,a,b)=>Math.max(a,Math.min(b,n));
  function create(nodes,{snapshot,onChange,onExpand}={}){
    const controller=new AbortController(),options={signal:controller.signal};
    let active=0,linked=snapshot?.linked??true;
    const panes=[...nodes].map((node,index)=>({node,image:node.querySelector('.compare-image'),view:{mode:'fit',zoom:1,x:.5,y:.5,...snapshot?.views?.[index]}}));
    function scale(p){const {node,image,view}=p;return (view.mode==='actual'?1:Math.min(node.clientWidth/image.naturalWidth,node.clientHeight/image.naturalHeight,1))*view.zoom;}
    function bounds(p,view=p.view){
      const s=scale(p),w=p.image.naturalWidth*s,h=p.image.naturalHeight*s;
      return {...view,x:w>p.node.clientWidth?clamp(view.x,p.node.clientWidth/(2*w),1-p.node.clientWidth/(2*w)):.5,y:h>p.node.clientHeight?clamp(view.y,p.node.clientHeight/(2*h),1-p.node.clientHeight/(2*h)):.5};
    }
    function draw(){
      for(const p of panes){
        if(!p.image.naturalWidth||!p.node.clientWidth||!p.node.clientHeight)continue;
        const v=bounds(p),s=scale(p),w=p.image.naturalWidth*s,h=p.image.naturalHeight*s;
        Object.assign(p.image.style,{width:w+'px',height:h+'px',left:p.node.clientWidth/2-v.x*w+'px',top:p.node.clientHeight/2-v.y*h+'px'});
        p.node.classList.toggle('can-pan',w>p.node.clientWidth+1||h>p.node.clientHeight+1);
      }
      const v=panes[active]?.view;if(v)onChange?.({zoom:v.zoom,min:v.mode==='actual'?.01:1,label:v.mode==='actual'?Math.round(v.zoom*100)+'%':v.zoom===1?'Fit':Number(v.zoom.toFixed(1))+'× fit'});
    }
    function change(next,index=active){
      const view={...panes[index].view,...next};
      if(linked)panes.forEach(p=>p.view={...view});else panes[index].view=view;
      draw();
    }
    function zoom(value,point){
      const p=panes[active],oldScale=scale(p),old=bounds(p),next=clamp(value,p.view.mode==='actual'?.01:1,16);
      if(!p.image.naturalWidth){change({zoom:next});return;}
      const x=point?point.x-p.node.clientWidth/2:0,y=point?point.y-p.node.clientHeight/2:0;
      const ratio=next/p.view.zoom;
      change({zoom:next,x:old.x+x/(p.image.naturalWidth*oldScale)*(1-1/ratio),y:old.y+y/(p.image.naturalHeight*oldScale)*(1-1/ratio)});
    }
    panes.forEach((p,index)=>{
      const {node,image}=p;
      image.addEventListener('load',draw,options);
      node.addEventListener('focus',()=>{active=index;draw();},options);
      node.addEventListener('wheel',event=>{
        if(!image.naturalWidth)return;event.preventDefault();active=index;
        const r=node.getBoundingClientRect();zoom(p.view.zoom*Math.exp(-event.deltaY*.002),{x:event.clientX-r.left,y:event.clientY-r.top});
      },{...options,passive:false});
      node.addEventListener('dblclick',event=>{event.preventDefault();event.stopPropagation();active=index;onExpand?.(index);},options);
      let drag;
      node.addEventListener('pointerdown',event=>{
        if(event.button!==0||!image.naturalWidth)return;
        active=index;node.focus({preventScroll:true});
        drag={id:event.pointerId,x:event.clientX,y:event.clientY,view:bounds(p),scale:scale(p)};
        node.setPointerCapture(event.pointerId);node.classList.add('is-panning');event.preventDefault();
      },options);
      node.addEventListener('pointermove',event=>{
        if(!drag||drag.id!==event.pointerId)return;
        const view={...drag.view,x:drag.view.x-(event.clientX-drag.x)/(image.naturalWidth*drag.scale),y:drag.view.y-(event.clientY-drag.y)/(image.naturalHeight*drag.scale)};
        change(bounds(p,view),index);
      },options);
      const stop=()=>{drag=null;node.classList.remove('is-panning');};
      node.addEventListener('pointerup',stop,options);node.addEventListener('pointercancel',stop,options);node.addEventListener('lostpointercapture',stop,options);
      node.addEventListener('keydown',event=>{
        if(event.key==='Enter'){event.preventDefault();active=index;onExpand?.(index);return;}
        if(!image.naturalWidth)return;
        const directions={ArrowLeft:[-.05,0],ArrowRight:[.05,0],ArrowUp:[0,-.05],ArrowDown:[0,.05]};
        if(directions[event.key]){event.preventDefault();active=index;const [dx,dy]=directions[event.key];change(bounds(p,{...p.view,x:p.view.x+dx,y:p.view.y+dy}));}
        else if(['+','=','-'].includes(event.key)){event.preventDefault();active=index;zoom(p.view.zoom*(event.key==='-'?1/1.5:1.5));}
      },options);
    });
    const observer=new ResizeObserver(draw);panes.forEach(p=>observer.observe(p.node));draw();
    return {fit:()=>change({mode:'fit',zoom:1,x:.5,y:.5}),actual:()=>change({mode:'actual',zoom:1,x:.5,y:.5}),zoom,zoomBy:factor=>zoom(panes[active].view.zoom*factor),setLinked:value=>{linked=value;if(value)change(panes[active].view);},update:draw,snapshot:()=>({linked,views:panes.map(p=>({...p.view}))}),destroy:()=>{controller.abort();observer.disconnect();}};
  }
  global.PhotoComparisonView={create};
})(globalThis);
