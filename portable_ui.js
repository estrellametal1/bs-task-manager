/* BS Task Manager portable presentation layer.
 * Retains the shared hardware views, the Tuner 0-FX BENCH and the Settings
 * Color Theme controls; replaces only pages whose sources cannot exist on
 * another PC, and adds the portable identity + clean-exit panel. */
(() => {
 'use strict';
 document.title='BS Task Manager 0.14.2';
 // Performance, Work & Agents and AI Evidence use the shared local views.
 // Settings keeps its Color Theme controls; only the owner-specific policy
 // block is replaced with portable-safe copy.
 const settings=document.getElementById('settings-page');
 if(settings){
  const policy=settings.querySelector('.r9-policy-details');
  if(policy){const body=policy.querySelector('dl');if(body){body.replaceChildren();for(const [label,value] of [
   ['Platform','Windows x64; CPU, memory, process, disk and network monitoring use Windows counters.'],
   ['GPU readings','All NVIDIA GPUs are polled simultaneously via NVML by UUID; non-NVIDIA and secondary display adapters are enumerated via Windows Win32_VideoController with honest unavailable tags for NVML-only metrics.'],
   ['CPU thermals','Requires an existing readable LibreHardwareMonitor or OpenHardwareMonitor WMI provider. No sensor driver or scheduled helper is installed.'],
   ['Local sampling','CPU and process counters every second; optional GPU readback every 2 seconds; CPU sensor queries every 5 seconds.'],
   ['Privacy','No usage analytics or uploads. App history lives in RAM until Reset or server exit. Active session names are requested only in Users.'],
   ['AI history','Local minute summaries for up to 90 UTC days. No prompts, message content, user identities or lane names are saved by the chart.'],
   ['Installation','Extract the ZIP anywhere and run BS Task Manager.exe; keep the _internal folder beside it.']
  ]){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=label;dd.textContent=value;if(label==='CPU thermals')dd.id='suite-sensor-state';body.append(dt,dd)}}}
  const box=document.createElement('section');box.className='panel';
  const label=document.createElement('h3');label.textContent='Portable application';
  const value=document.createElement('p');value.className='note';value.textContent='BS Task Manager 0.14.2 · Windows x64 · local loopback server';
  const stop=document.createElement('button');stop.type='button';stop.classList.add('ancilla-only');stop.textContent='Exit this Task Manager';
  stop.onclick=async()=>{stop.disabled=true;try{
   const response=await fetch('/api/health',{cache:'no-store'});const health=await response.json();
   if(!response.ok||health.application_id!=='DEUS_TASK_MANAGER_PORTABLE')throw Error('Application identity changed');
   const result=await fetch('/api/app/exit',{method:'POST',headers:{'Content-Type':'application/json','X-Deus-App-Token':health.app_token},body:'{}'});
   if(!result.ok)throw Error('Exit request was not accepted');
   const receipt=await result.json();
   value.textContent=receipt.controller_released?'Task Manager is stopping. You can close this window.':'Controller release unconfirmed. Verify fan policy, clocks and power in the vendor utility.';
  }catch(error){value.textContent=error.message;stop.disabled=false}};
  box.append(label,value,stop);settings.append(box);
 }
 const grid=document.querySelector('#tuning-page .tuner-grid');
 if(grid&&!window.DEUS_READ_ONLY){
  const panel=document.createElement('section');
  panel.id='platform-review';panel.className='panel';panel.tabIndex=-1;
  panel.innerHTML='<h3>CPU and memory baseline</h3><p class="note" data-review="board"></p><div data-review="slots"></div><p class="note" data-review="events"></p><p data-review="changes"></p><div class="button-row"><button type="button" id="baseline-save" disabled>Save baseline</button><button type="button" id="baseline-compare">Compare</button></div><p class="note">Firmware review only. CPU voltage, multipliers, memory timings and XMP require a supported vendor interface. A configured DIMM voltage is a firmware value. Measured voltage and CPU VID are unavailable here. No UEFI writes. Compare again after reboot.</p>';
  grid.append(panel);
  const links=document.querySelector('#tuning-page .tuner-links');
  const button=document.createElement('button');button.textContent='CPU & RAM';button.type='button';
  button.onclick=()=>{panel.scrollIntoView({block:'start'});panel.focus({preventScroll:true});review(false)};
  links?.append(button);
  const field=name=>panel.querySelector('[data-review="'+name+'"]');
  const save=panel.querySelector('#baseline-save');
  let saved=false,pending=false;
  async function review(record){
   if(pending)return;
   pending=true;save.disabled=true;
   try{
    let response;
    if(record){
     const health=await (await fetch('/api/health',{cache:'no-store'})).json();
     response=await fetch('/api/platform/baseline',{method:'POST',headers:{'Content-Type':'application/json','X-Deus-App-Token':health.app_token},body:'{}'});
    }else response=await fetch('/api/platform',{cache:'no-store'});
    const result=await response.json();if(!response.ok)throw Error(result.error||response.status);
    const s=result.current;
    field('board').textContent=[s.processor,s.board,'BIOS '+(s.bios||'unknown'),'CPU update bytes '+(s.revision_bytes||'unknown')].filter(Boolean).join(' · ');
    const dimms=s.slots.filter(d=>d.capacity_bytes);
    const mixed=new Set(dimms.map(d=>d.capacity_bytes+'|'+d.part_number)).size>1;
    field('slots').replaceChildren(...s.slots.map(d=>{
     const el=document.createElement('div');el.className='note';
     el.textContent=(d.device_locator||'Slot')+' · '+(d.capacity_bytes?[d.capacity_bytes/2**30+' GiB',d.part_number,(d.configured_speed_raw||'?')+' '+(d.speed_unit||''),(d.configured_voltage_mv||'?')+' mV'].filter(Boolean).join(' · '):d.capacity_bytes===0?'Empty':'Unknown');return el;
    }));
    const ev=result.events||{};
    const evStatus=(ev.status||'unavailable').toUpperCase();
    const evFailClosed=ev.fail_closed||evStatus==='UNAVAILABLE';
    const evCounts=`WHEA ${ev.whea??'unavailable'} · nvlddmkm ${ev.nvlddmkm??'unavailable'} · Display 4101 ${ev.display_4101??'unavailable'} · Kernel-Power 41 ${(ev.kernel_power_41??ev.unexpected_restart)??'unavailable'}`;
    const evWindow=ev.window_start_utc?` (since ${new Date(ev.window_start_utc).toLocaleString()})`:'';
    const evAdvice=evFailClosed?`Event log gate ${evStatus}${ev.error?' ('+ev.error+')':''}; do not assume 0 faults.`:((ev.total_faults||ev.whea||ev.unexpected_restart)?'Investigate stability before tuning.':'0 faults in checked window.');
    field('events').textContent=(mixed?'Mixed modules. Validate at automatic settings first. ':'')+`Hardware Event Gate [${evStatus}]${evWindow} · ${evCounts}. ${evAdvice}`;
    saved=!!result.prior;
    field('changes').textContent=result.error||(!result.ready?'Waiting for firmware inventory.':!saved?'No local baseline saved.':
     (result.rebooted?'After restart · ':'Same boot · ')+(result.changes.length?'Changed '+result.changes.join(', '):'Recorded values match.')+' Baseline '+new Date(result.prior.captured*1000).toLocaleString());
    save.disabled=!result.ready;save.textContent=saved?'Replace baseline':'Save baseline';
   }catch(e){field('changes').textContent=e.message}
   finally{pending=false}
  }
  save.onclick=()=>{if(!saved||confirm('Replace your saved hardware baseline?'))review(true)};
  panel.querySelector('#baseline-compare').onclick=()=>review(false);
  setInterval(()=>{if(panel.getClientRects().length)review(false)},10000);
  panel.addEventListener('focusin',()=>{if(!field('board').textContent)review(false)});
  review(false);
 }
 const footer=document.querySelector('footer');
 if(footer)footer.textContent='BS Task Manager 0.14.2 · Local only · CPU 1 s · GPU 2 s · Multi-GPU, Vision & AI Workstation';
})();
