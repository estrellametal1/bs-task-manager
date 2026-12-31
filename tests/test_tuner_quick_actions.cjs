/* Offline UI contract tests: all GPU scope is owned by the server coordinator. */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),test=require('node:test'),path=require('node:path');
const suite=fs.readFileSync(path.join(__dirname,'..','suite.js'),'utf8');
const source=suite.slice(suite.indexOf('function installTunerQuickActions(){'),suite.indexOf('// Keep everyday actions and profiles visible.'));
function element(id=''){
 return {id,disabled:false,hidden:false,checked:false,dataset:{},textContent:'',children:[],setAttribute(k,v){this[k]=v},append(...items){this.children.push(...items)},replaceChildren(...items){this.children=items}};
}
async function setup(options={}){
 const ids=['quick-ai-start','quick-fans-start','quick-action-cancel','quick-action-status','quick-gpu-results','quick-tune-progress','ancilla-hygiene','restore-all-stock','legacy-control'];
 const elements=Object.fromEntries(ids.map(id=>[id,element(id)]));
 const devices=options.devices||['A','B'].map((id,i)=>({uuid:'GPU-'+id,name:'RTX 4090 '+(i+1),eligible:true,fan_supported:true,profile:'Apex',plan:'450–480 W, measured core offsets',state:'READY'}));
 let data={request_token:'test-token',plan_id:'test-plan',devices,operation:options.operation||{active:false,phase:'IDLE'}};
 const calls=[],confirms=[];let failGet=options.failGet;
 const context={console,AbortSignal,setTimeout,setInterval:()=>0,document:{hidden:false,getElementById:id=>elements[id]||null,querySelectorAll:()=>Object.values(elements).filter(e=>e.id==='legacy-control'||e.id.endsWith('-start')||e.id==='restore-all-stock')},
  node:(tag,text='',className='')=>{const e=element();e.tag=tag;e.textContent=text;e.className=className;return e},
  latest:{},gpuPending:false,fanBusy:false,fanPending:false,controls:()=>{},confirm:text=>{confirms.push(text);return options.confirm!==false},
  fetch:async(url,request={})=>{
   if(request.method==='POST'){
    const body=JSON.parse(request.body);calls.push({url,headers:request.headers,body});
    if(options.reject)return {ok:false,json:async()=>({error:'Fixture rejected'})};
    if(options.networkFailure)throw Error('Connection lost after request');
    if(body.action==='cancel')data.operation={...data.operation,active:false,phase:'CANCELLED',summary:'Stopped. Completed GPUs retain their reported results.'};
    else data.operation={id:'operation-1',action:body.action,active:true,phase:'COOLING',summary:'Preparing every supported GPU'};
    return {ok:true,json:async()=>({ok:true,started:true,operation:data.operation})};
   }
   assert.equal(url,'/api/tuner');
   if(failGet)return {ok:false,json:async()=>({error:'Fixture offline'})};
   return {ok:true,json:async()=>structuredClone(data)};
  }
 };
 context.window={DEUS_READ_ONLY:options.remote||false,__tunerLegacyBusy:()=>options.legacyBusy||false};
 vm.createContext(context);vm.runInContext(source+'\ninstallTunerQuickActions();',context);
 await context.window.refreshAutomaticTuner(true);
 return {context,elements,calls,confirms,setData:next=>{data=next},getData:()=>data,setOffline:v=>{failGet=v},refresh:()=>context.window.refreshAutomaticTuner(true),click:kind=>elements[kind].onclick(),status:()=>elements['quick-action-status'].textContent};
}
test('one Start includes dual GPUs and never sends a selected-device command',async()=>{
 const x=await setup();await x.click('quick-ai-start');assert.equal(x.confirms.length,1);
 assert.match(x.confirms[0],/RTX 4090 1/);assert.match(x.confirms[0],/RTX 4090 2/);
 assert.equal(x.calls.length,1);assert.equal(x.calls[0].url,'/api/tuner/command');
 assert.deepEqual(x.calls[0].body,{action:'start',acknowledge_risk:true,plan_id:'test-plan',acknowledge_upper_power:true,include_hygiene:false});
 assert.equal(x.calls[0].headers['X-Deus-Tuner-Token'],'test-token');
 assert.equal(x.elements['legacy-control'].disabled,true);assert.equal(x.elements['quick-action-cancel'].hidden,false);
});
test('fan takeover commands every supported GPU with no extra confirmation',async()=>{
 const x=await setup();await x.click('quick-fans-start');assert.equal(x.confirms.length,0);
 assert.deepEqual(x.calls[0].body,{action:'fans',acknowledge_risk:true,plan_id:'test-plan'});assert.equal(x.calls.length,1);
});
test('declining overclock consent sends no mutation',async()=>{const x=await setup({confirm:false});await x.click('quick-ai-start');assert.equal(x.calls.length,0);assert.equal(x.elements['legacy-control'].disabled,false)});
test('legacy work disables both automatic actions',async()=>{const x=await setup({legacyBusy:true});assert.equal(x.elements['quick-ai-start'].disabled,true);assert.equal(x.elements['quick-fans-start'].disabled,true);await x.click('quick-ai-start');assert.equal(x.calls.length,0)});
test('a running operation survives reload with global cancel available',async()=>{const x=await setup({operation:{active:true,action:'start',phase:'TUNING'}});assert.equal(x.elements['quick-ai-start'].disabled,true);assert.equal(x.elements['quick-action-cancel'].hidden,false);await x.click('quick-action-cancel');assert.equal(x.calls[0].body.action,'cancel')});
test('coordinator outage never falls back to one selected GPU',async()=>{const x=await setup({failGet:true});assert.equal(x.elements['quick-ai-start'].disabled,true);await x.click('quick-ai-start');assert.equal(x.calls.length,0);assert.match(x.status(),/unavailable/)});
test('unconfirmed POST stays locked until server reconciliation and is never retried',async()=>{const x=await setup({networkFailure:true});await x.click('quick-ai-start');assert.equal(x.calls.length,1);assert.match(x.status(),/not completed/);assert.equal(x.elements['quick-action-status'].dataset.warn,'true');assert.equal(x.elements['legacy-control'].disabled,true);await x.refresh();assert.equal(x.elements['legacy-control'].disabled,false);assert.equal(x.calls.length,1)});
test('partial results retain a row and reason for every GPU',async()=>{
 const devices=[{uuid:'GPU-A',name:'RTX 4090',eligible:true,fan_supported:true,state:'APPLIED',result:{summary:'+45 MHz applied'}},{uuid:'GPU-B',name:'Other GPU',eligible:false,fan_supported:false,state:'SKIPPED',reason:'Fan control unsupported'}];
 const x=await setup({devices,operation:{active:false,phase:'PARTIAL',summary:'1 applied · 1 skipped'}});
 assert.equal(x.elements['quick-gpu-results'].children.length,2);assert.match(x.status(),/1 applied · 1 skipped/);
 assert.equal(x.elements['quick-gpu-results'].children[1].children[1].textContent,'Fan control unsupported');
});
test('finished work unlocks legacy controls only after status confirms completion',async()=>{
 const x=await setup();await x.click('quick-ai-start');assert.equal(x.elements['legacy-control'].disabled,true);
 x.setData({...x.getData(),operation:{active:false,phase:'COMPLETED',summary:'2 GPUs finished'}});await x.refresh();
 assert.equal(x.elements['legacy-control'].disabled,false);assert.equal(x.elements['quick-ai-start'].disabled,false);
});
test('Restore All routes through the multi-GPU coordinator',async()=>{const x=await setup();await x.click('restore-all-stock');assert.equal(x.confirms.length,1);assert.deepEqual(x.calls[0].body,{action:'reset',acknowledge_risk:true,plan_id:'test-plan'})});
test('read-only mode sends no hardware requests',async()=>{const x=await setup({remote:true});await x.click('quick-ai-start');await x.click('quick-fans-start');assert.equal(x.calls.length,0)});
test('connection recovery clears the stale outage message',async()=>{const x=await setup({failGet:true});x.setOffline(false);await x.refresh();assert.doesNotMatch(x.status(),/unavailable/);assert.equal(x.elements['quick-ai-start'].disabled,false)});
test('an execution failure takes priority over a static capability note',async()=>{const x=await setup({devices:[{uuid:'GPU-B',name:'A4000',eligible:true,fan_supported:true,state:'FAILED',reason:'Factory power only',result:{error:'Controller readback failed'}}]});assert.equal(x.elements['quick-gpu-results'].children[0].children[1].textContent,'Controller readback failed')});
test('changed live readback replaces a historical applied claim',async()=>{const x=await setup({devices:[{uuid:'GPU-A',name:'4090',eligible:true,fan_supported:true,state:'APPLIED',current_state:'CHANGED',current_fan_status:'AUTO',current_summary:'Settings changed after this test.',result:{summary:'+45 MHz applied'}}]});const row=x.elements['quick-gpu-results'].children[0];assert.equal(row.dataset.state,'CHANGED');assert.equal(row.children[1].textContent,'Settings changed after this test.');assert.equal(row.children[2].textContent,'Fans: Automatic')});
