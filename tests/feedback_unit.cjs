const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const scope={};vm.createContext(scope);vm.runInContext(fs.readFileSync('photoreview/web/feedback.js','utf8'),scope);
const feedback=scope.PhotoReviewFeedback;
const photo={media_type:'photo',values:{date:'2020-06-15',city:'',latitude:'48.2',longitude:'16.3'},evidence:[
  {source:'Filename',values:{date:'2020-06-15'},text:'IMG_20200615.jpg'},
  {source:'Place name',values:{city:'Vienna'}},
  {source:'Date stamp',values:{date:'2008-06-15'}},
  {source:'Duplicate',values:{latitude:'48.2000000',longitude:'16.30000'}}]};
const evidence=feedback.evidence(photo);
assert.equal(evidence.candidates[0].canUse,false,'Agreeing evidence does not invite a redundant edit');
assert.equal(evidence.candidates[1].effect,'Fills missing details');
assert.equal(evidence.candidates[2].effect,'Differs from saved details');
assert.equal(evidence.candidates[2].rows[0].saved,'2020-06-15');
assert.equal(evidence.candidates[2].rows[0].suggested,'2008-06-15');
assert.equal(evidence.candidates[3].canUse,false,'Equivalent GPS formatting is not a conflict');
assert.ok(evidence.summary.includes('date'));
assert.ok(evidence.candidates[2].reason.includes('recognized in the image'));
assert.equal(feedback.evidence({...photo,evidence:[]}).summary,'No additional date or place clues found.');
const state={project:{name:'Library'},operation:{job:{id:'write',state:'running',done:1,total:4,written:1,moved:0,failed:[]}}};
assert.match(feedback.title({state,ready:true}),/\[██░░░░░░\] 25% · Writing/);
assert.equal(feedback.operation(state.operation.job).percent,25);
state.operation.job={...state.operation.job,state:'completed',done:4,written:2,moved:1,failed:[{error:'Failed'}],elapsed_seconds:72,finished:'2026-11-29T12:00:00Z'};
assert.match(feedback.title({state}),/^⚠ .*100% · 1 failed/);
assert.match(feedback.operation(state.operation.job).summary,/2 updated and verified.*1 moved to recovery.*1 failed.*1m 12s/);
assert.match(feedback.title({state,dirty:true}),/^Editing/);
assert.match(feedback.title({state,saving:true}),/^Saving draft/);
assert.match(feedback.title({state,draft:{at:Date.parse('2026-11-29T12:01:00Z'),count:2}}),/^✔ Draft saved · 2 items/);
state.operation={};state.job={state:'running',processed:27,summary:{stage:'Inventory',total:0}};
assert.match(feedback.title({state}),/27 files · Inventory/);
state.job={state:'cancelling',processed:5,summary:{stage:'Locations',total:10}};
assert.match(feedback.title({state}),/50% · Cancelling/);
state.operation={interrupted:true};assert.match(feedback.title({state}),/^⚠ Recovery needed/);
fs.writeFileSync('demo/qa/feedback-results.json',JSON.stringify({passed:true,checks:['image-specific evidence comparisons','matching and missing values','GPS numeric equivalence','conflicting date explanations','empty evidence','determinate and indeterminate title progress','draft and dirty title states','partial write failure title','cancellation and recovery title states','completed verified counts and duration']},null,2));
console.log('Evidence, completion, and title checks passed');
