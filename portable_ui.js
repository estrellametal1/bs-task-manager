/* BS Task Manager portable presentation layer.
 * Retains the shared hardware views, the Tuner 0-FX BENCH and the Settings
 * Color Theme controls; replaces only pages whose sources cannot exist on
 * another PC, and adds the portable identity + clean-exit panel. */
(() => {
 'use strict';
 document.title='BS Task Manager';
 // The portable build can inspect cooling but has no hardware write controller.
 const fanDetails=document.getElementById('perf-go-link');
 if(fanDetails){
  fanDetails.title='View cooling and sensor readings';
  fanDetails.onclick=()=>document.getElementById('perf-rig-toggle').click();
 }
 // Performance, Work & Agents and AI Evidence use the shared local views.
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
   ['Work integrations','Windows process counters and optional local inference telemetry. No remote work sources.'],
   ['Installation','Extract the ZIP anywhere and run BS Task Manager.exe; keep the _internal folder beside it.']
  ]){const dt=document.createElement('dt'),dd=document.createElement('dd');dt.textContent=label;dd.textContent=value;if(label==='CPU thermals')dd.id='suite-sensor-state';body.append(dt,dd)}}}
  const box=document.createElement('section');box.className='panel';
  const label=document.createElement('h3');label.textContent='Portable application';
  const value=document.createElement('p');value.className='note';value.textContent='BS Task Manager 0.12.4 · Windows x64 · local loopback server';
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
