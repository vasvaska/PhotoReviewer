// Behavior boundaries: no network, DOM, or media file operations.
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const context={};vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../photoreview/web/layout.js'),'utf8'),context);
const {nextScrollState,shouldDismissPreview}=context.PhotoWorkspaceLayout;
let state={collapsed:false,down:0,up:0,lastTime:0};
const step=(delta,scrollTop,now=100,enabled=true)=>state=nextScrollState(state,{enabled,delta,scrollTop,now});
step(100,0);assert.equal(state.collapsed,false,'No collapse before the grid actually scrolls');
step(80,80,120);assert.equal(state.collapsed,true,'Sustained downward scrolling gives the grid room');
step(-100,400,140);assert.equal(state.collapsed,true,'Browsing backward mid-grid does not restore map');
step(-20,0,160);assert.equal(state.collapsed,true,'Small top-edge movements do not change layout');
step(-60,0,180);assert.equal(state.collapsed,false,'Deliberate upward scrolling at the top restores map');
step(100,50,200,false);step(100,100,220,false);assert.equal(state.collapsed,false,'Pinned, editing, and explicit views can disable auto changes');
state={collapsed:false,down:0,up:0,lastTime:0};step(70,10,100);step(70,80,900);assert.equal(state.collapsed,false,'Unrelated gestures do not accumulate indefinitely');
assert.equal(shouldDismissPreview({closest:()=>null}),true,'Empty workspace dismisses preview');
assert.equal(shouldDismissPreview({closest:selector=>selector.includes('#inspector')?{}:null}),false,'Inspector fields and blank space inside the editor stay usable');
for(const protectedTarget of ['.photo-card','#mapPanel','button','input','select','textarea','label','summary','a','dialog']){
  assert.equal(shouldDismissPreview({closest:selector=>selector.includes(protectedTarget)?{}:null}),false,protectedTarget+' is protected');
}
assert.equal(shouldDismissPreview(null),false);
console.log('Layout behavior checks passed');
