/* BS Task Manager portable presentation layer.
 * Retains the shared hardware views, the Tuner 0-FX BENCH and the Settings
 * Color Theme controls; replaces only pages whose sources cannot exist on
 * another PC, and adds the portable identity + clean-exit panel. */
(() => {
 'use strict';
 document.title='BS Task Manager';
 function placeholder(id,title,message){
  const page=document.getElementById(id);if(!page)return;
  if(page.dataset.bsPortablePlaceholder==='1')return;
  const existing=document.createElement('div');existing.hidden=true;existing.style.display='none';
  while(page.firstChild)existing.append(page.firstChild);
  page.append(existing);
  const header=document.createElement('div');header.className='page-heading';
  const h=document.createElement('h2');h.textContent=title;header.append(h);
  const section=document.createElement('section');section.className='panel';
  const p=document.createElement('p');p.textContent=message;section.append(p);
  page.append(header,section);
  page.dataset.bsPortablePlaceholder='1';
 }
 // Science/Evidence sources cannot exist on another computer: say so plainly.
 placeholder('science-page','Tasks / Science','No local work sources are configured in this portable copy. Hardware monitoring is available without Hermes, a model, a project backlog or scheduled tasks.');
 placeholder('evidence-page','Evidence','No project evidence sources are configured on this computer. This portable package contains application code and clean defaults, without records from the originating PC.');
 // Tuner page is intentionally NOT replaced: the 0-FX BENCH bench control and
 // the local tuning views ship with suite.js and work on any PC.
 // Settings keeps its Color Theme controls; only the owner-specific policy
 // block is replaced with portable-safe copy.
 const settings=document.getElementById('settings-page');
 if(settings){
  const policy=settings.querySelector('.r9-policy-details');
  if(policy){const body=policy.querySelector('dl');if(body){body.replaceChildren();for(const [label,value] of [
   ['Platform','Windows x64; CPU, memory, process, disk and network monitoring use Windows counters.'],
   ['GPU readings','NVIDIA live readings require its installed driver. Other display-adapter identities remain available through Windows inventory.'],
   ['CPU thermals','Requires an existing readable LibreHardwareMonitor or OpenHardwareMonitor WMI provider. No sensor driver or scheduled helper is installed.'],
   ['Collection','CPU and process counters every second; optional GPU readback every 2 seconds; CPU sensor queries every 5 seconds.'],
   ['Work integrations','No scientific, model, peer or Command Center sources are configured.'],
   ['Installation','Extract the ZIP anywhere and run BS Task Manager.exe; keep the _internal folder beside it.']
  ]){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=label;dd.textContent=value;if(label==='CPU thermals')dd.id='suite-sensor-state';body.append(dt,dd)}}}
  const box=document.createElement('section');box.className='panel';
  const label=document.createElement('h3');label.textContent='Portable application';
  const value=document.createElement('p');value.className='note';value.textContent='BS Task Manager 0.12.0 · Windows x64 · local loopback server';
  const stop=document.createElement('button');stop.type='button';stop.classList.add('ancilla-only');stop.textContent='Exit this Task Manager';
  stop.onclick=async()=>{stop.disabled=true;try{
   const response=await fetch('/api/health',{cache:'no-store'});const health=await response.json();
   if(!response.ok||health.application_id!=='DEUS_TASK_MANAGER_PORTABLE')throw Error('Application identity changed');
   const result=await fetch('/api/app/exit',{method:'POST',headers:{'Content-Type':'application/json','X-Deus-App-Token':health.app_token},body:'{}'});
   if(!result.ok)throw Error('Exit request was not accepted');
   value.textContent='Task Manager is stopping. You can close this window.';
  }catch(error){value.textContent=error.message;stop.disabled=false}};
  box.append(label,value,stop);settings.append(box);
 }
 const footer=document.querySelector('footer');
 if(footer)footer.textContent='BS Task Manager portable · CPU/process counters 1 s · optional GPU 2 s · kernel is included in CPU activity';
})();
