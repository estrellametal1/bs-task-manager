/* Plain local UI. textContent-only rendering for process/provider strings. */
if(typeof window.cssVar!=='function')window.cssVar=(name,fb)=>getComputedStyle(document.documentElement).getPropertyValue(name).trim()||fb;
const panel=(name,label,html)=>{const b=node('button',label);b.id=`tab-${name}`;b.role='tab';b.dataset.page=name;b.setAttribute('aria-controls',`${name}-page`);b.setAttribute('aria-selected','false');b.tabIndex=-1;document.querySelector('.tabs').append(b);const s=node('section','','page');s.id=`${name}-page`;s.role='tabpanel';s.setAttribute('aria-labelledby',b.id);s.hidden=true;s.innerHTML=html;$('pages').append(s);b.onclick=()=>{setGraphOnly(false);selectPage(name)}};
const heading=(label,right='')=>`<div class="page-heading"><h2>${label}</h2><span class="legend">${right}</span></div>`;
panel('processes','Processes',heading('Processes','1-second samples · CPU = fraction of whole machine')+'<div class="suite-summary" id="system-summary"></div><div class="toolbar"><input id="process-search" aria-label="Filter processes" placeholder="Filter by name or PID"><select id="process-sort" aria-label="Sort processes"><option value="cpu_percent">CPU</option><option value="ram_bytes">Memory</option><option value="kernel_percent">Kernel</option><option value="name">Name</option><option value="pid">PID</option></select><span class="note ancilla-only">Ancilla frozen-app controls execute immediately on this local PC; OS-critical, Deus and CEC science processes stay protected.</span></div><div class="table-wrap"><table><thead><tr><th>Name</th><th>PID</th><th class="num">CPU</th><th class="num">Kernel</th><th class="num">RAM</th><th class="num">Threads</th><th class="num">User time</th><th class="num">Kernel time</th><th class="ancilla-only">Actions</th></tr></thead><tbody id="process-rows"></tbody></table></div>');
panel('storage','Storage',heading('Storage','Blue: read · green: write · last 60 seconds · MiB/s')+'<div class="storage-grid"><section class="panel drive-panel"><h3>Drives</h3><div id="drive-cards"></div><p id="disk-mapping-state" class="note"></p></section><section class="chart overall-io"><h3>Overall IO · all drives</h3><dl id="disk-info"></dl><canvas id="disk-current-chart" aria-label="Overall IO read and write history"></canvas><div class="legend">Combined physical-disk throughput · not active-time %</div></section></div>');
panel('network','Network',heading('Network','Aggregate interfaces · excludes no adapter by assumption')+'<div class="charts"><div class="chart"><h3>Receive / send · MiB/s</h3><canvas id="net-chart"></canvas></div><div class="panel"><h3>Interfaces</h3><div id="network-interfaces"></div></div></div>');
panel('startup','Startup apps',heading('Startup apps','Changes take effect at your next Windows sign-in')+
 '<section class="startup-board"><div class="startup-actions"><input type="search" id="startup-search" placeholder="Find an app" aria-label="Filter startup apps">'+
 '<select id="startup-filter" aria-label="Filter by status"><option value="all">All apps</option><option value="on">Enabled</option><option value="off">Disabled</option></select>'+
 '<button type="button" id="startup-refresh">Refresh</button><a href="ms-settings:startupapps">Windows Startup settings</a></div>'+
 '<div class="startup-counts" id="startup-counts"></div><div class="note" id="startup-message" role="status" aria-live="polite"></div>'+
 '<div id="startup-list" aria-label="Sign-in entries"></div><p class="note">Includes Run entries, Startup folders and packaged task records. Change packaged and restricted entries in Windows Startup settings, then refresh. Existing processes keep running. Scheduled tasks and services stay unchanged.</p></section>');
(()=>{
 const list=$('startup-list'), notice=$('startup-message'), search=$('startup-search'), filter=$('startup-filter');
 let items=[],loading=false,sortKey='name',ascending=true,warnings=[];
 function say(message){notice.textContent=[message,...warnings].filter(Boolean).join(' ')}
 function status(x){return x.enabled==null?'Managed':x.enabled?'Enabled':'Disabled'}
 function origin(x){return x.source==='Package'?'Packaged app':x.source==='StartupFolder'?'Startup folder':x.source==='Run32'?'Run · 32-bit':'Run'}
 function scope(x){return x.scope==='user'?'Current user':'All users'}
 const columns=[['name','Application',x=>x.name],['enabled','Status',status],['scope','Scope',scope],['source','Source',origin]];
 function draw(){
  const term=search.value.trim().toLocaleLowerCase(), mode=filter.value;
  const rows=items.filter(x=>(mode==='all'||(mode==='on'?x.enabled===true:x.enabled===false))&&
    columns.some(([,,get])=>get(x).toLocaleLowerCase().includes(term)));
  const get=columns.find(([id])=>id===sortKey)[2];
  rows.sort((a,b)=>(ascending?1:-1)*get(a).localeCompare(get(b),undefined,{numeric:true,sensitivity:'base'})||a.name.localeCompare(b.name));
  const count=items.filter(x=>x.enabled===true).length,disabled=items.filter(x=>x.enabled===false).length;
  $('startup-counts').textContent=rows.length+' of '+items.length+' apps   ·   '+count+' enabled   ·   '+disabled+' disabled   ·   '+(items.length-count-disabled)+' unknown';
  const header=node('div','','startup-entry startup-head');
  for(const [key,label] of columns){
   const btn=node('button',label+(key===sortKey?(ascending?' ↑':' ↓'):''));
   btn.onclick=()=>{ascending=sortKey===key?!ascending:true;sortKey=key;draw()};header.append(btn);
  }
  header.append(node('span','Action'));
  list.replaceChildren(header);
  for(const entry of rows){
   const row=node('div','','startup-entry');
   row.dataset.state=entry.enabled==null?'managed':entry.enabled?'on':'off';
   const title=node('strong',entry.name);title.title=entry.name;
   const state=node('span',status(entry),'startup-status');
   const action=node('button',entry.enabled==null?'Managed':entry.enabled?'Disable':'Enable');
   action.type='button';action.disabled=loading||entry.enabled==null||!!window.DEUS_READ_ONLY;
   action.setAttribute('aria-label',action.textContent+' '+entry.name);
   action.onclick=()=>update(entry);
   const manage=node('a','Settings');
   manage.href='ms-settings:startupapps';manage.setAttribute('aria-label','Open Windows Startup settings for '+entry.name);
   row.append(title,state,node('span',scope(entry)),node('span',origin(entry)),entry.managed||entry.enabled==null?manage:action);list.append(row);
  }
  if(!rows.length)list.append(node('p',loading?'Checking Windows…':items.length?'No apps match this filter.':'No desktop startup entries found.','note'));
 }
 async function request(url,opts={}){
  const res=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(12000),...opts});
  const data=await res.json();
  if(!res.ok)throw Error(data.error||'Unable to read startup apps');
  return data;
 }
 async function reload(){
  if(loading||window.DEUS_READ_ONLY)return;
  loading=true;draw();say('Reading Windows startup choices…');
  try{const data=await request('/api/startup');items=data.items;warnings=data.warnings;say('')}
  catch(e){items=[];say(e.message)}finally{loading=false;draw()}
 }
 async function update(entry){
  if(loading||entry.enabled==null||window.DEUS_READ_ONLY)return;
  if(entry.scope==='machine'&&!confirm((entry.enabled?'Disable ':'Enable ')+entry.name+' at sign-in for all users?'))return;
  loading=true;draw();say('Checking '+entry.name+'…');
  try{
   const health=await request('/api/health');
   const result=await request('/api/startup/change',{method:'POST',headers:{'Content-Type':'application/json','X-Deus-App-Token':health.app_token},
    body:JSON.stringify({id:entry.id,revision:entry.revision,enabled:!entry.enabled})});
   if(result.item.id!==entry.id||result.item.enabled!==!entry.enabled||result.state!=='VERIFIED')throw Error('Refresh to check the current state.');
   items=items.map(x=>x.id===entry.id?result.item:x);
   say(entry.name+' · '+status(result.item)+' for the next sign-in. Windows readback verified.');
  }catch(e){say(e.message+' Refresh to check the current choice.')}
  finally{loading=false;draw()}
 }
 search.oninput=filter.onchange=draw;$('startup-refresh').onclick=reload;
 new MutationObserver(()=>{if(!$('startup-page').hidden)reload()}).observe($('startup-page'),{attributes:true,attributeFilter:['hidden']});
 if(window.DEUS_READ_ONLY){$('tab-startup').hidden=true;say('Startup changes require the local dashboard.')}
})();

// System tables share the existing one-second sample. Only Users & App history request extra data.
function managerPage(id,title,description,headers,options,extra=''){
 const select=options.map(([v,n])=>'<option value="'+v+'">'+n+'</option>').join('');
 panel(id,title,heading(title,description)+
  '<div class="toolbar mgr-tools"><input type="search" id="'+id+'-query" aria-label="Search '+title+'" placeholder="Search '+title.toLowerCase()+'">'+
  '<select id="'+id+'-sort" aria-label="Sort '+title+'">'+select+'</select>'+extra+
  '<span id="'+id+'-count" class="note"></span></div><div class="table-wrap mgr-table"><table><thead><tr>'+
  headers.map(h=>'<th scope="col">'+h+'</th>').join('')+'</tr></thead><tbody id="'+id+'-rows"></tbody></table></div>'+
  '<p id="'+id+'-msg" class="note mgr-note" role="status"></p>');
}
managerPage('apphistory','App history','Since the monitor started · in memory only',
 ['Application','CPU time','Peak memory','Seen','Running','Last seen'],
 [['cpu','CPU time'],['peak','Peak memory'],['name','Name'],['last','Last seen'],['running','Running']],
 '<button id="apphistory-reset" type="button">Reset history</button>');
managerPage('users','Users','Windows sign-in sessions · select a session to see its processes',
 ['User','Session ID','State','Processes','CPU','Memory','Inspect'],
 [['name','User name'],['cpu','CPU'],['ram','Memory'],['n','Processes']]);
managerPage('details','Details','Individual processes · select a PID to inspect hosted services',
 ['Image name','PID','Session','CPU','CPU time','Memory','Threads','Handles','Services'],
 [['name','Name'],['pid','PID'],['cpu_percent','CPU'],['seconds','CPU time'],['ram_bytes','Memory'],['threads','Threads'],['handles','Handles']],
 '<button type="button" hidden id="details-clear">Clear filter</button>');
managerPage('services','Services','Windows services · read only · select a PID for process details',
 ['Service','PID','Display name','State','Startup type'],
 [['name','Service name'],['display_name','Display name'],['pid','PID'],['status','State'],['start_type','Startup type']],
 '<select id="services-state" aria-label="Filter by state"><option value="">All states</option><option value="running">Running</option><option value="stopped">Stopped</option><option value="paused">Paused</option></select>'+
 '<button type="button" hidden id="services-clear">Clear filter</button>');
const managerTables=(()=>{
 const kinds=['users','apphistory','details','services'];
 const cache={users:null,apphistory:null},until={users:0,apphistory:0},busy={},failed={};
 const filters={details:null,services:null};
 const who=x=>x.name||'Unavailable', known=Number.isFinite;
 const mem=n=>!known(n)?'—':n>=1073741824?(n/1073741824).toFixed(2)+' GiB':(n/1048576).toFixed(1)+' MiB';
 const use=n=>known(n)?n.toFixed(1)+'%':'—';
 const elapsed=n=>{
  if(!known(n))return '—';
  if(n<60)return n.toFixed(2)+' s';
  return [Math.floor(n/3600),Math.floor(n/60)%60,Math.floor(n)%60].map(v=>String(v).padStart(2,'0')).join(':');
 };
 const time=n=>new Date(n*1000).toLocaleTimeString();
 function jump(id,by,value){
  filters[id]={by,value};$(id+'-query').value='';
  if(id==='services')$('services-state').value='';
  selectPage(id);$('tab-'+id).focus();
 }
 function link(label,page,key,value,title){
  const b=node('button',label,'mgr-link');b.type='button';b.title=title;
  b.setAttribute('aria-label',title);b.onclick=()=>jump(page,key,value);return b;
 }
 function refresh(){if(typeof latest!=='undefined'&&latest)draw(latest.system||{})}
 async function read(id,reset=false){
  if(busy[id]||document.hidden||window.DEUS_READ_ONLY)return;
  busy[id]=true;
  try{
   const get=async(url,args={})=>{
    const res=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(4500),...args});
    if(!res.ok)throw Error();return res.json();
   };
   if(reset){
    const h=await get('/api/health');
    cache[id]=await get('/api/app-history/reset',{method:'POST',headers:{'Content-Type':'application/json','X-Deus-App-Token':h.app_token},body:'{}'});
   }else cache[id]=await get(id==='users'?'/api/users':'/api/app-history');
   failed[id]=!Array.isArray(cache[id]?.items);
  }catch{failed[id]=true;cache[id]=null}
  finally{
   busy[id]=false;until[id]=Date.now()+(id==='users'?5000:1800);
   if(selectedPage===id)refresh();
  }
 }
 function draw(s){
  const id=selectedPage;if(!kinds.includes(id))return;
  if(id in until&&Date.now()>=until[id])read(id);
  const search=$(id+'-query').value.toLowerCase().trim(),sort=$(id+'-sort').value;
  const all=s.processes||[],svc=s.services||[],state=$('services-state').value;
  let rows=[],cells,foot='',match;
  const fil=filters[id];
  if(id in filters){
   const btn=$(id+'-clear');btn.hidden=!fil;
   if(fil)btn.textContent=(fil.by==='session_id'?'Session ':'PID ')+fil.value+'  ×';
  }
  if(id==='details'){
   const map=new Map();
   for(const v of svc)if(v.pid>0){if(!map.has(v.pid))map.set(v.pid,[]);map.get(v.pid).push(v.name)}
   rows=all.filter(x=>!fil||x[fil.by]===fil.value).map(x=>({...x,
    seconds:known(x.user_seconds)&&known(x.kernel_seconds)?x.user_seconds+x.kernel_seconds:null,
    services:map.get(x.pid)||[]}));
   match=x=>[x.name,x.pid,...x.services];
   cells=x=>[x.name,x.services.length?link(x.pid,'services','pid',x.pid,'Show services for PID '+x.pid):x.pid,
    x.session_id,use(x.cpu_percent),elapsed(x.seconds),mem(x.ram_bytes),x.threads,x.handles,
    x.services.length?link(x.services.length+' hosted','services','pid',x.pid,x.services.join(', ')):'—'];
   foot='CPU is a share of the whole PC. Unavailable counters show a dash. Service links use the latest Windows inventory.';
  }else if(id==='services'){
   const running=svc.filter(x=>x.status==='running').length;
   rows=svc.filter(x=>(!state||x.status===state)&&(!fil||x.pid===fil.value));
   match=x=>[x.name,x.display_name,x.pid,x.status,x.start_type];
   cells=x=>[x.name,x.pid>0?link(x.pid,'details','pid',x.pid,'Inspect PID '+x.pid+' in Details'):'—',
    x.display_name,node('span',x.status||'—',x.status==='running'?'mgr-active':''),x.start_type];
   foot=s.services_skipped==null?'Reading Windows service inventory…':running+' running · '+svc.length+' listed · '+s.services_skipped+' unavailable · refreshes with system inventory.';
  }else if(id==='users'){
   rows=(cache.users?.items||[]).map(v=>{
    const procs=all.filter(x=>x.session_id===v.id),sum=k=>{
     const n=procs.filter(x=>known(x[k]));return n.length?n.reduce((a,x)=>a+x[k],0):null;
    };
    return {...v,n:procs.length,cpu:sum('cpu_percent'),ram:sum('ram_bytes')};
   });
   match=x=>[x.name,x.id,x.state];
   cells=x=>[who(x),x.id,node('span',x.state,x.state==='Active'?'mgr-active':''),x.n,use(x.cpu),mem(x.ram),link('Details','details','session_id',x.id,'Show session '+x.id+' in Details')];
   foot='Totals include readable processes in each interactive session. Session 0 and background services are separate.';
  }else{
   const d=cache.apphistory;rows=d?.items||[];match=x=>[x.name];
   cells=x=>[x.name,elapsed(x.cpu),mem(x.peak),x.seen||'—',x.running,time(x.last)];
   foot=d?'From '+time(d.since)+' · Grouped by image name. Seen counts identifiable instances. Peak is combined working memory. Brief processes can be missed.'+(d.truncated?' Older entries expired.':''):'';
   $('apphistory-reset').disabled=!!busy.apphistory||!d;
  }
  if(id in until&&(failed[id]||!cache[id]))foot=failed[id]?'Windows data unavailable. Retrying…':'Reading local counters…';
  const filtered=rows.filter(x=>!search||match(x).join(' ').toLowerCase().includes(search));
  filtered.sort((a,b)=>{
   if(a[sort]==null||b[sort]==null)return Number(a[sort]==null)-Number(b[sort]==null);
   if(typeof a[sort]==='number')return sort==='pid'?a[sort]-b[sort]:b[sort]-a[sort];
   return String(a[sort]).localeCompare(String(b[sort]));
  });
  $(id+'-count').textContent=filtered.length+' / '+rows.length;
  $(id+'-msg').textContent=foot;
  const tbody=$(id+'-rows'),frag=document.createDocumentFragment();
  if(!filtered.length){
   const tr=node('tr',''),td=node('td',fil?'No current rows for this filter. Clear it to view all.':search||state&&id==='services'?'No matches.':id in until&&!cache[id]?foot:'No rows in this sample.','note');
   td.colSpan=10;tr.append(td);frag.append(tr);
  }
  for(const x of filtered){
   const tr=node('tr','');tr.dataset.row=String(id==='services'||id==='apphistory'?x.name:id==='users'?x.id:x.pid);
   for(const val of cells(x)){
    const td=node('td','');if(val instanceof Node)td.append(val);else td.textContent=val??'—';tr.append(td);
   }
   frag.append(tr);
  }
  const focused=tbody.contains(document.activeElement)?[document.activeElement.closest('tr')?.dataset.row,document.activeElement.closest('td')?.cellIndex]:null;
  tbody.replaceChildren(frag);
  if(focused)Array.from(tbody.rows).find(r=>r.dataset.row===focused[0])?.cells[focused[1]]?.querySelector('button')?.focus({preventScroll:true});
 }
 for(const id of kinds){
  $(id+'-query').addEventListener('input',refresh);$(id+'-sort').onchange=refresh;
  if(id in filters)$(id+'-clear').onclick=()=>{filters[id]=null;refresh()};
 }
 $('services-state').onchange=refresh;
 $('apphistory-reset').onclick=()=>{
  if(!busy.apphistory&&confirm('Clear this monitor’s in-memory app history? Running programs and AI history stay unchanged.'))read('apphistory',true);
 };
 return draw;
})();

panel('science','Tasks / Science',heading('Tasks / Science','Read-only jobs · publication ≠ private progress')+'<div class="suite-summary" id="science-summary"></div><div class="science-grid"><aside class="panel science-list"><h3>Scientific work</h3><div id="science-jobs" aria-label="Scientific jobs"></div><p class="note">Registered jobs only. This monitor never launches, pauses or restarts science.</p></aside><section class="panel science-detail"><div class="row"><h3 id="science-title"></h3><span id="science-state" class="badge"></span></div><p id="science-stage" class="note"></p><div id="science-progress" class="science-progress"></div><dl id="science-facts"></dl><div id="science-warning" class="science-warning" role="status"></div><h3 id="science-workers-heading">Worker results</h3><div id="science-workers" class="science-workers"></div><p id="science-note" class="note"></p></section></div>');
panel('tuning','Tuning & Controls','<div class="page-heading"><div class="heading-title-cluster"><h2>Tuner &amp; Fans</h2><span class="legend" id="tuner-scope">Local controls</span></div><div class="bs-tuning-bench-wrap"><button id="deus-bench-toggle" class="bench-btn" type="button" aria-pressed="false" title="Zero-Overhead Bench Mode: freezes decorative 3D motion, neon pulses, and unloads Ancilla during GPU tuning or benchmarks">0-FX BENCH</button></div></div>'+`<section id="tuner-gpu-selector-bar" class="panel tuner-gpu-selector-bar" aria-label="GPU target selector">
 <div class="tuner-gpu-selector-head">
  <h3>GPU Target Selector</h3>
  <span class="note" id="tuner-gpu-selector-summary">Detecting GPUs…</span>
 </div>
 <div class="tuner-gpu-tabs" id="tuner-gpu-tabs" role="group" aria-label="Select GPU to inspect or tune"></div>
 <div class="tuner-gpu-readonly-banner" id="tuner-gpu-readonly-banner" role="status" hidden></div>
</section>
<section id="gpu-cooling" class="panel" tabindex="-1" aria-labelledby="gpu-cooling-title">
 <div class="row">
  <h3 id="gpu-cooling-title">GPU fans</h3>
  <span id="gpu-cooling-mode" role="status">Reading fan policy…</span>
  <div class="button-row">
   <button type="button" id="fan-enable" hidden>Enable controller</button>
   <button type="button" id="fan-go" class="primary" disabled>GO · 100%</button>
   <button type="button" id="fan-auto" disabled>Firmware Auto</button>
  </div>
 </div>
 <div id="gpu-cooling-now"></div>
 <div id="gpu-cooling-status" class="note"></div>
 <div class="note">GO holds all GPU fans at 100% through AI Work and overclocking. Auto, Stock reset, controller exit or a safety stop ends GO. Fan buttons leave clocks and power alone.</div>
</section>
<section class="panel mode-board" id="mode-board" aria-labelledby="mode-title">
 <div class="row"><h3 id="mode-title">Tuning &amp; Overclocking Options</h3><span id="mode-state" class="legend">Checking controls…</span></div>
 <div class="mode-picker">
  <button id="mode-normal" type="button" disabled><strong>Normal</strong><small>Everyday use · Windows manages the CPU</small></button>
  <button id="mode-gaming" type="button" hidden><strong>Gaming OC</strong><small>Test graphics clock offsets</small></button>
  <button id="mode-apex" type="button" hidden><strong>Apex Tuning</strong><small>AI Work · test core boost and upper power</small></button>
 </div>
 <p id="mode-note" class="note">Normal restores the saved CPU baseline. GPU settings and fan curves have separate controls.</p>
 <details id="mode-hardware">
  <summary>Hardware limits &amp; cooling</summary>
  <div class="mode-readings">
   <div><b>CPU</b><span id="mode-cpu"></span>Windows scheduling only. CPU ratios and power limits require a supported hardware controller.</div>
   <div><b>System RAM</b><span id="mode-memory"></span>Memory profiles and timings are firmware settings.</div>
   <div><b>GPU</b><span id="mode-gpu"></span><span id="mode-cooling"></span></div>
   <div><b>Drives</b><span>Read and write activity only</span>No changes to disk firmware or write caching. <button id="mode-drives" type="button">View storage</button></div>
  </div>
 </details>
</section>
<div class="tuner-grid"><section class="panel" id="gpu-manual"><h3>Manual GPU control</h3><p id="gpu-control-device" class="note">Reading NVIDIA capabilities…</p><div class="button-row"><button id="gpu-enable" class="primary">Enable controller</button><button id="gpu-reset" class="danger" disabled>Restore Stock + Auto fans</button></div><div class="fields"><label for="core-offset">Core offset · MHz</label><input id="core-offset" type="number" min="-250" max="150" step="1" value="0"><label for="memory-offset">Memory offset · MHz</label><input id="memory-offset" type="number" min="-500" max="500" step="25" value="0"><label for="power-limit">Power budget · W (≤ factory)</label><input id="power-limit" type="number" min="150" max="450" value="450"><label for="gpu-fan-mode">Fan setting on apply</label><select id="gpu-fan-mode"><option value="go" disabled hidden>GO · 100% active</option><option value="automatic">Firmware automatic</option><option value="manual">Fixed manual duty</option></select><label for="gpu-fan-duty">Manual duty · % (50–100)</label><input id="gpu-fan-duty" type="number" min="50" max="100" value="70" disabled></div><label class="note"><input id="gpu-risk" type="checkbox"> I accept the risk of instability and data loss. Save work first. Manual power is limited to factory. Apex OC requires separate consent.</label><div class="button-row"><button id="gpu-apply" class="primary" disabled>Apply + verify readback</button></div><div id="gpu-settings-readback" class="note"></div><div id="gpu-controller-state" class="control-state" role="status"></div><p class="tune-note">Fixed manual duty expires after 15 minutes. GO has no timer. Helper restores firmware auto at 80 °C or dashboard exit. A host/driver crash can defeat this software guard; it is not hardware fail-safe protection.</p></section><section class="panel" id="gpu-profiles"><h3>Profiles &amp; Automatic Tuner</h3>
<div id="ancilla-profiles" class="ancilla-only">
 <p class="note" id="profile-mode">Reading Ancilla status…</p>
 <div class="ancilla-profile-row">
  <button type="button" data-stance="apex">Low Latency<small>CPU</small></button>
  <button type="button" data-stance="balanced">Balanced<small>Adaptive</small></button>
  <button type="button" data-stance="cryo">Cryo<small>Efficiency</small></button>
 </div>
 <div class="ancilla-opt-row" id="auto-controls"></div>
 <div class="control-state" role="status" id="profile-job"></div>
</div>
<div class="profile-section" id="gpu-workloads">
<h4>Manual GPU presets</h4>
<p class="note" id="preset-access">Controller and risk acknowledgement required.</p><div class="profile-list" id="gpu-presets"></div><p id="preset-description" class="note"></p><h4>Measured GPU tuning</h4><div class="fields"><label for="tune-profile">Tuning workload</label><select id="tune-profile" aria-describedby="tune-description tune-checks"><option>Gaming</option><option>Math &amp; Science</option><option>AI Work</option></select></div>
<div id="ai-options" hidden>
 <div class="fields"><label for="ai-goal">AI Work objective</label><select id="ai-goal"><option value="Apex">Apex OC · performance</option><option value="AI Work">Efficiency · lower power</option></select></div>
 <button type="button" id="show-gpu-risk">Review manual GPU risk</button>
 <div id="upper-ack" hidden>
  <label class="note"><input id="apex-risk" type="checkbox"> I accept the higher power, heat and instability risk for this test and any separately confirmed application.</label>
  <p class="tune-note" id="apex-plan"></p>
 </div>
</div>
<p class="note" id="tune-description"></p>
<p class="note">12 trials · up to 6 minutes · thermal stop at 75 °C. The test restores stock settings before reporting a result.</p>
<div id="tune-checks" class="control-state"></div><div class="button-row"><button id="gpu-tune" class="primary" disabled>Start measured tuning</button><button id="gpu-cancel" disabled>Cancel tuner</button></div><progress id="tune-progress" max="12" value="0"></progress><div id="tune-result" class="control-state"></div><p class="tune-note">Synthetic trials do not certify real-world throughput, accuracy or long-term stability. No candidate is applied automatically.</p><h3>Limits</h3><p class="note">No voltage, BIOS, driver or global scheduling changes. No background startup OC. Do not run MSI Afterburner or another tuning controller simultaneously. Synthetic trials run only after Start.</p></div></section></div>`);
panel('settings','Settings',heading('Settings','BS Task Manager · BrainSlayer OS — DNAi Task Manager Suite')+'<section class="panel bs-settings-theme-panel" id="bs-settings-theme-panel"><div class="row"><h3>Appearance &amp; Theme</h3><span class="badge">6 PRESETS</span></div><p class="note">Select the BrainSlayer OS command deck color theme. Persisted locally in this browser; voice &amp; Ancilla commands stay active.</p><div class="bs-settings-theme-row"><label class="theme-picker" for="deus-theme-select"><span>Color theme</span><select id="deus-theme-select" aria-label="Color theme"><option value="brainslayer">BrainSlayer · Forerunner</option><option value="cybermetal">Cyber-Metal · Neon Punk</option><option value="cryocore">Cryo-Core · Sub-Zero Venom</option><option value="hellforge">Hellforge · Thrash Crimson</option><option value="synthwave">Overdrive · Plasma Synth</option><option value="thermalsync">Thermal-Sync · Live Temp</option></select></label></div></section><details class="panel r9-policy-details"><summary>Collection and control policy</summary><dl><dt>System/GPU collection</dt><dd>1 Hz cached samples, not per-browser-client collection</dd><dt>CPU sensors</dt><dd id="suite-sensor-state">Checking helper</dd><dt>Wi-Fi</dt><dd>Read-only paired viewer. No fan, clock, power or tuning commands over LAN.</dd><dt>CEC</dt><dd>Evidence view only. No generation/restart/recoupling controls.</dd><dt>GPU control</dt><dd>Separate elevated helper. Driver readback required after writes; no startup writes.</dd><dt>Remaining hardware limits</dt><dd>Raw SPD, actual memory timings, DIMM/VRM sensors, true effective clocks and measured fan tachometers require qualified providers. Process GPU accounting is available for the verified local runner. Startup/service editing, voltage tuning and long-term tuning stability are not asserted.</dd></dl></details>');
// R2 hardware inventory: source-qualified, read-only, uses existing /api/status.
panel('hardware','PC-Z Specs',heading('PC-Z Specs','Read-only hardware identity and sensor data')+
 '<div class="inv-nav" role="group" aria-label="Hardware specification categories"><button data-inv="cpu" aria-pressed="true">CPU</button><button data-inv="board" aria-pressed="false">Mainboard / BIOS</button><button data-inv="gpu" aria-pressed="false">GPU</button><button data-inv="memory" aria-pressed="false">Memory / slots</button></div>'+
 '<div id="inv-status" class="note" role="status">Waiting for cached hardware inventory</div>'+
 '<div class="inv-scroll"><div id="inv-live" class="panel inv-live" aria-label="Live measurements"></div><div id="inv-slot-strip" class="inv-slot-strip" hidden aria-label="Physical memory slot overview"></div><div id="inv-body" class="inv-grid"></div><p id="inv-limit" class="note"></p></div>');
let inventoryView='cpu',inventorySignature='';
const invUnknown='Unavailable';
function invValue(v,unit=''){return v===null||v===undefined||v===''?invUnknown:String(v)+(unit?' '+unit:'')}
function invBytes(v){return perfNumber(v)&&v>=0?gi(v):invUnknown}
function invProvider(p){return p&&['READY','PARTIAL'].includes(p.status)&&perfFresh(p,360000)&&p.data?p.data:null}
function invSource(p){return p?String(p.source||'Provider')+' · '+(invProvider(p)?p.status:p.status==='READY'||p.status==='PARTIAL'?'STALE / unavailable':p.status||'UNAVAILABLE')+' · sample '+(p.sampled_at||'timestamp unavailable'):'Provider unavailable'}
function invCard(title,fields,source,extra){
 const c=node('section','','panel inv-card');c.append(node('h3',title),node('p',source,'note'));
 const dl=node('dl','');for(const [k,v] of fields)dl.append(node('dt',k),node('dd',v??invUnknown));c.append(dl);
 if(extra)c.append(node('p',extra,'note'));return c
}
function invGroup(data,name){const g=data?.[name];return g?.status==='READY'&&Array.isArray(g.data)?g.data:[]}
function invRate(m,k){return invValue(m[k],m.speed_unit||'reported units')}
// R9: concise hardware panes; detailed provenance remains expandable.
const r9InventoryExpanded=new Set();
function r9Has(v){if(typeof v==='number')return Number.isFinite(v);return v!==null&&v!==undefined&&String(v).trim()!==''&&!/^(?:unavailable|unknown|not acquired|not reported|version unavailable|—)(?:\s*\/\s*(?:unavailable|unknown|not acquired|—))*$/i.test(String(v).trim())}
function r9Fields(parent,fields,heading){
 const valid=fields.filter(([,v])=>r9Has(v));if(!valid.length)return;
 if(heading)parent.append(node('h4',heading,'r9-section-title'));
 const dl=node('dl','','r9-spec-fields');
 for(const [k,v] of valid){const pair=node('div','','r9-spec-pair');pair.append(node('dt',k),node('dd',String(v)));dl.append(pair)}
 parent.append(dl)
}
function r9Pane(box,title){const el=node('section','','panel inv-card r9-spec-pane');el.dataset.r9Pane=title+'|'+box.children.length;el.append(node('h3',title));box.append(el);return el}
function r9Details(parent,title){const d=node('details','','r9-details'),owner=parent.closest('.inv-card'),key=inventoryView+'|'+(owner?.dataset.r9Pane||owner?.querySelector('h3')?.textContent||'root')+'|'+title;d.open=r9InventoryExpanded.has(key);d.addEventListener('toggle',()=>{if(d.open)r9InventoryExpanded.add(key);else r9InventoryExpanded.delete(key)});d.append(node('summary',title));const body=node('div','','r9-details-body');d.append(body);parent.append(d);return body}
function r9Table(parent,headers,rows,label){
 if(!rows.length)return;
 const wrap=node('div','','r9-table-wrap');wrap.tabIndex=0;wrap.setAttribute('role','region');wrap.setAttribute('aria-label',label);
 const t=node('table','','r9-spec-table'),head=node('thead',''),hr=node('tr','');
 for(const h of headers){const th=node('th',h);th.scope='col';hr.append(th)}head.append(hr);t.append(head);
 const body=node('tbody','');
 for(const cells of rows){const tr=node('tr','');for(const cell of cells){const td=node('td','');if(Array.isArray(cell)){cell.filter(r9Has).forEach((v,i)=>td.append(node(i?'span':'strong',String(v),i?'note':'')))}else td.textContent=r9Has(cell)?String(cell):'—';tr.append(td)}body.append(tr)}
 t.append(body);wrap.append(t);parent.append(wrap)
}
function r9CacheSize(v){if(!Number.isFinite(v)||v<0)return null;const unit=v>=1048576?'MiB':'KiB',scale=v>=1048576?1048576:1024;return Number((v/scale).toFixed(3))+' '+unit}
function r9Notice(parent,sources){
 const issues=sources.filter(([,p,kind])=>!(kind==='inventory'?invProvider(p):extUsable(p))).map(([label,p,kind])=>label+': '+(p?(kind==='inventory'?(p.status==='READY'||p.status==='PARTIAL'?'stale':p.status):extStatus(p)):'waiting'));
 if(issues.length)parent.append(node('p',issues.join(' · '),'note r9-source-notice'))
}
function r9Sources(parent,sources,note){
 const body=r9Details(parent,'Sources & reading notes');
 for(const [label,p,kind] of sources){body.append(node('p',label+' · '+(kind==='inventory'?invSource(p):extSource(p)),'note'));if(p?.provider_version)body.append(node('p',p.provider_version,'note'))}
 if(note)body.append(node('p',note,'note'))
}
function r9CpuPane(box,cim,providers,ep){
 const cpus=invGroup(cim,'cpu'),identity=extUsable(ep.cpu_identity),top=extUsable(ep.topology),cache=extUsable(ep.cpu_cache);
 const pane=r9Pane(box,cpus.length===1?(cpus[0].Name||'Processor'):identity?.brand||'Processor');
 for(const [index,c] of cpus.entries())r9Fields(pane,[['Manufacturer',c.Manufacturer],['Socket',c.SocketDesignation],['Cores',c.NumberOfCores],['Logical processors',c.NumberOfLogicalProcessors]],cpus.length>1?(c.Name||'Processor '+(index+1)):null);
 if(!cpus.length)r9Fields(pane,[['Manufacturer',identity?.vendor],['Cores',top?.physical_cores],['Logical processors',top?.logical_processors]]);
 if(identity){
  const i=identity.identity||{},f=identity.nominal_frequency||{},family=[i.display_family,i.display_model,i.stepping];
  r9Fields(pane,[['Signature',i.signature_hex],['Family / model / stepping',family.every(v=>v!==null&&v!==undefined)?family.join(' / '):null],
   ['Advertised base',f.base_mhz>0?f.base_mhz+' MHz':null],['Advertised maximum',f.maximum_mhz>0?f.maximum_mhz+' MHz':null],['Reference clock',f.reference_mhz>0?f.reference_mhz+' MHz':null],['Microcode',identity.microcode_revision]],'CPUID');
 }
 if(top?.classes?.length)pane.append(node('p',top.classes.map(c=>'Class '+c.efficiency_class+': '+c.physical_cores+' cores / '+c.logical_processors+' logical').join(' · '),'note r9-core-groups'));
 if(cache){
  const block=node('section','','r9-cache-pane');block.append(node('h4','CPU cache','r9-section-title'));
  block.append(node('p',(cache.level_totals||[]).filter(r=>r9CacheSize(r.aggregate_bytes)!==null).map(r=>'L'+r.level+' '+r9CacheSize(r.aggregate_bytes)).join(' · '),'r9-cache-totals'));
  r9Table(block,['Cache','Each × count','Total','Shared logical','Line / ways'],(cache.groups||[]).map(r=>[
   ['L'+r.level+' '+r.kind,(r.efficiency_classes||[]).length?'Class '+r.efficiency_classes.join(', '):null],
   [r9CacheSize(r.size_bytes),r.instances!=null?'× '+r.instances:null].filter(r9Has).join(' '),r9CacheSize(r.aggregate_bytes),r.shared_logical_processors,
   [Number.isFinite(r.line_bytes)?r.line_bytes+' B lines':null,r.associativity===255?'Fully associative':Number.isFinite(r.associativity)?r.associativity+'-way':null]
  ]),'CPU cache sizes, instances and sharing');
  pane.append(block)
 }
 const sources=[['Processor',providers.cim,'inventory'],['CPUID',ep.cpu_identity],['Cache',ep.cpu_cache],['Core groups',ep.topology]];
 r9Notice(pane,sources);r9Sources(pane,sources,'Cache totals count each distinct shared cache once. Class numbers are Windows core groups, not a per-core benchmark. Advertised frequencies, when supplied, are not measured operating clocks.')
}
function allDetectedGpus(d){
 const h=d?.hardware||{},g=h.gpu||{};
 if(Array.isArray(h.gpus)&&h.gpus.length)return h.gpus;
 if(Array.isArray(g.gpus)&&g.gpus.length)return g.gpus;
 if(g.available||g.name)return [{...g,index:g.index??0,id:g.uuid||g.id||'gpu:0',vendor:g.vendor||'NVIDIA',inventory_only:g.available===false}];
 return [];
}
function shortGpuBadge(name,idx=0){
 const raw=String(name||('GPU '+idx)).trim();
 const rtx=/RTX\s+(A?\d{3,4}(?:\s*(?:Ti|SUPER|Ada))?)/i.exec(raw);
 if(rtx)return rtx[1].replace(/\s+/g,' ');
 const gtx=/GTX\s+(\d{3,4}(?:\s*Ti)?)/i.exec(raw);
 if(gtx)return 'GTX '+gtx[1].replace(/\s+/g,' ');
 const rad=/Radeon(?:\(TM\))?\s+([A-Za-z0-9 ]{2,18})/i.exec(raw);
 if(rad)return rad[1].trim().split(/\s+/).slice(0,3).join(' ');
 const intel=/Intel(?:\(R\))?\s+([A-Za-z0-9 ]{2,18})/i.exec(raw);
 if(intel)return 'Intel '+intel[1].trim().split(/\s+/).slice(0,2).join(' ');
 const cleaned=raw.replace(/^NVIDIA\s+GeForce\s+/i,'').replace(/^NVIDIA\s+/i,'').replace(/\s+Monitor$/i,'').trim();
 return cleaned.length>16?cleaned.slice(0,15)+'…':cleaned||('GPU '+idx);
}
function gpuPcieText(g){
 if(g?.pcie_current_gen!=null&&g?.pcie_current_width!=null){
  const maxTxt=g.pcie_max_gen!=null&&g.pcie_max_width!=null?` (max Gen${g.pcie_max_gen}×${g.pcie_max_width})`:'';
  return `Gen${g.pcie_current_gen}×${g.pcie_current_width}${maxTxt}`;
 }
 if(g?.pcie_max_gen!=null&&g?.pcie_max_width!=null)return `Max Gen${g.pcie_max_gen}×${g.pcie_max_width}`;
 return 'Unavailable';
}
function gpuVendorLabel(g){
 if(g?.vendor)return g.vendor;
 const n=String(g?.name||'').toLowerCase();
 if(n.includes('nvidia')||n.includes('geforce')||n.includes('rtx'))return 'NVIDIA';
 if(n.includes('intel'))return 'Intel';
 if(n.includes('amd')||n.includes('radeon'))return 'AMD';
 return 'Other';
}
function r9PciKey(value){
 const m=/^([0-9a-f]{4,8}):([0-9a-f]{2}):([0-9a-f]{2})\.([0-7])$/i.exec(String(value||''));
 return m&&parseInt(m[3],16)<=31?m[1].toLowerCase().padStart(8,'0')+':'+m[2].toLowerCase()+':'+m[3].toLowerCase()+'.'+m[4]:null
}
function r9GpuPane(box,nv,cim,providers,ep,d){
 const cap=extUsable(ep.gpu_capabilities),matches=new Set();
 const liveAll=allDetectedGpus(d);
 const liveByUuid=new Map(liveAll.filter(x=>x?.uuid).map(x=>[x.uuid,x]));
 const nvDevices=(nv?.devices?.length?nv.devices:liveAll.filter(x=>!x.inventory_only&&x.available)).map((g,i)=>({index:g.index??i,...g}));
 const matchedWmiKeys=new Set();
 const normName=v=>String(v||'').toLowerCase().replace(/\s+/g,' ').trim();
 for(const g of nvDevices){
  const live=g.uuid?liveByUuid.get(g.uuid):liveAll[g.index];
  const key=r9PciKey(g.pci_bus_id||live?.pci_bus_id),same=key?(cap?.devices||[]).filter(c=>r9PciKey(c.pci_bus_id)===key):[],c=same.length===1?same[0]:null;
  if(c)matches.add(c);
  if(live?.pnp_device_id)matchedWmiKeys.add('pnp:'+live.pnp_device_id.toUpperCase());
  if(g.name)matchedWmiKeys.add('name:'+normName(g.name));
  const curGen=g.pcie_current_generation??live?.pcie_current_gen,curW=g.pcie_current_width??live?.pcie_current_width;
  const maxGen=g.pcie_max_generation??live?.pcie_max_gen??c?.maximum_link_generation,maxW=g.pcie_max_width??live?.pcie_max_width??c?.maximum_link_width;
  const pane=r9Pane(box,`GPU ${g.index??'?'} · ${g.name||'NVIDIA GPU'}`);
  r9Fields(pane,[
   ['Vendor',gpuVendorLabel(g)],
   ['Hardware UUID',g.uuid||live?.uuid],
   ['Architecture',g.architecture],
   ['Subsystem vendor',g.subsystem_vendor],
   ['GPU cores (driver)',g.reported_gpu_cores],
   ['CUDA capability',g.cuda_compute_capability],
   ['VRAM available total',invBytes(g.framebuffer_total_bytes??live?.vram_total_bytes)],
   ['Memory bus',invValue(g.memory_bus_width_bits,'bit')],
   ['Factory power limit',invValue(g.factory_power_limit_w??live?.power_limit_w,'W')],
   ['Driver',g.driver||live?.driver],
   ['PCI bus',g.pci_bus_id||live?.pci_bus_id],
   ['PCIe link',curGen!=null&&curW!=null?'Gen '+curGen+' × '+curW+(maxGen!=null&&maxW!=null?' (max Gen '+maxGen+' × '+maxW+')':''):maxGen!=null&&maxW!=null?'Max Gen '+maxGen+' × '+maxW:null],
  ]);
  r9Fields(pane,[
   ['Maximum graphics',invValue(g.max_graphics_clock_mhz??c?.maximum_graphics_clock_mhz,'MHz')],
   ['Maximum memory',invValue(g.max_memory_clock_mhz??c?.maximum_memory_clock_mhz,'MHz')],
   ['Windows driver',live?.windows_driver_version],
   ['Display output',live?.display_resolution],
  ],'Clocks & Windows binding');
  pane.append(node('p','Maximum clocks are driver capabilities; live telemetry covers all NVIDIA GPUs simultaneously by UUID.','note'));
  const detail=r9Details(pane,'Firmware & device details');
  r9Fields(detail,[['VBIOS',g.vbios??c?.vbios_version],['PCI bus',g.pci_bus_id||live?.pci_bus_id],['PCI device / vendor',g.pci_device_vendor_id],['PCI subsystem',g.pci_subsystem_id||live?.pci_subsystem_id],['Subsystem vendor ID',g.subsystem_vendor_id],['PNP Device ID',live?.pnp_device_id],['Board part number',g.board_part_number],['NVML device',g.index],['Maximum SM clock',invValue(c?.maximum_sm_clock_mhz,'MHz')]]);
  if(c&&(g.max_graphics_clock_mhz!=null&&c.maximum_graphics_clock_mhz!=null&&g.max_graphics_clock_mhz!==c.maximum_graphics_clock_mhz||g.max_memory_clock_mhz!=null&&c.maximum_memory_clock_mhz!=null&&g.max_memory_clock_mhz!==c.maximum_memory_clock_mhz))
   r9Fields(detail,[['nvidia-smi maximum graphics',invValue(c.maximum_graphics_clock_mhz,'MHz')],['nvidia-smi maximum memory',invValue(c.maximum_memory_clock_mhz,'MHz')]],'Different provider snapshot');
  const sources=[['GPU inventory',providers.gpu,'inventory'],['Driver capabilities',ep.gpu_capabilities]];
  r9Notice(pane,sources);r9Sources(pane,sources,'Subsystem vendor is not a verified marketed board SKU. Live NVML telemetry covers all enumerated NVIDIA GPUs simultaneously by UUID; non-NVIDIA/other adapters report Windows CIM/WMI identity.')
 }
 // Render every non-NVIDIA / other display adapter (Intel, AMD, virtual, secondary) cleanly deduplicated
 const otherGpus=[];
 const seenOther=new Set();
 for(const g of liveAll.filter(x=>x&&x.inventory_only)){
  const k=(g.pnp_device_id||'').toUpperCase()||normName(g.name);
  if(!k||seenOther.has(k))continue;
  seenOther.add(k);otherGpus.push(g);
 }
 const adapters=invGroup(cim,'display_adapters');
 for(const a of adapters){
  const pnp=String(a.PNPDeviceID||'').toUpperCase();
  const nm=normName(a.Name);
  const isNv=/VEN_10DE/i.test(pnp)||/nvidia/i.test(String(a.AdapterCompatibility||''))||/nvidia|geforce|rtx/i.test(nm);
  if((pnp&&matchedWmiKeys.has('pnp:'+pnp))||matchedWmiKeys.has('name:'+nm)||(isNv&&nvDevices.length>0&&nvDevices.some(x=>normName(x.name)===nm||nm.includes(normName(x.name).replace(/^nvidia\s+/i,'')))))continue;
  const k=pnp||nm;
  if(!k||seenOther.has(k))continue;
  seenOther.add(k);
  otherGpus.push({
   index:nvDevices.length+otherGpus.length,
   name:a.Name,
   vendor:a.AdapterCompatibility||gpuVendorLabel({name:a.Name}),
   adapter_type:/^(ROOT|SWD|USB)\\/i.test(pnp)||/virtual|basic display|meta|remote/i.test(nm)?'virtual':/intel/i.test(String(a.AdapterCompatibility||a.Name||''))&&!/arc/i.test(nm)?'integrated':/^PCI\\/i.test(pnp)?'discrete':'other',
   driver:a.DriverVersion,
   windows_status:a.Status,
   pnp_device_id:a.PNPDeviceID,
   adapter_ram_bytes:a.AdapterRAM,
   vram_total_bytes:a.AdapterRAM,
   video_processor:a.VideoProcessor,
   display_resolution:a.CurrentHorizontalResolution&&a.CurrentVerticalResolution?`${a.CurrentHorizontalResolution}x${a.CurrentVerticalResolution}${a.CurrentRefreshRate?' @ '+a.CurrentRefreshRate+' Hz':''}`:null,
   inventory_only:true,
   source:'Windows CIM / Win32_VideoController',
  });
 }
 for(const o of otherGpus){
  const typeTag=(o.adapter_type||'other').toUpperCase();
  const pane=r9Pane(box,`GPU ${o.index??'?'} · ${o.name||'Display Adapter'} (${typeTag})`);
  const ramVal=perfNumber(o.vram_total_bytes??o.adapter_ram_bytes)&&(o.vram_total_bytes??o.adapter_ram_bytes)>0
   ?invBytes(o.vram_total_bytes??o.adapter_ram_bytes)+(o.vram_note?' · '+o.vram_note:''):'Unavailable (not reported by WMI)';
  r9Fields(pane,[
   ['Vendor',gpuVendorLabel(o)],
   ['Adapter type',o.adapter_type||'other'],
   ['Windows driver',o.driver||o.windows_driver_version],
   ['Adapter RAM',ramVal],
   ['Device status',o.windows_status||'Unknown'],
   ['PNP Device ID',o.pnp_device_id],
   ['PCI ID',o.pci_vendor_id&&o.pci_device_id?`VEN_${o.pci_vendor_id} & DEV_${o.pci_device_id}${o.pci_subsystem_id?' · SUBSYS_'+o.pci_subsystem_id:''}`:null],
   ['Video processor',o.video_processor],
   ['Display output',o.display_resolution],
   ['NVML live telemetry','Unavailable (non-NVIDIA / Windows display adapter)'],
  ]);
  pane.append(node('p','Enumerated via Windows Win32_VideoController. NVML temperature, fan, power, and clock sensors are unavailable for non-NVIDIA adapters.','note'));
 }
 if(!nvDevices.length&&!otherGpus.length){const pane=r9Pane(box,'GPU inventory');r9Notice(pane,[['GPU',providers.gpu,'inventory']])}
 const unmatched=(cap?.devices||[]).filter(c=>!matches.has(c));
 if(unmatched.length){const pane=r9Pane(box,'Additional GPU capability records');r9Table(pane,['PCI bus','Max graphics','Max memory','Maximum link'],unmatched.map(c=>[c.pci_bus_id,invValue(c.maximum_graphics_clock_mhz,'MHz'),invValue(c.maximum_memory_clock_mhz,'MHz'),c.maximum_link_generation!=null&&c.maximum_link_width!=null?'Gen '+c.maximum_link_generation+' × '+c.maximum_link_width:null]),'Unmatched driver capability records');pane.append(node('p','No unique PCI match to a current GPU inventory record.','note'))}
 if(adapters.length){const body=r9Details(box,'All Windows display adapters (raw CIM · '+adapters.length+')');r9Table(body,['Adapter','Vendor','Driver','Status','PNP Device ID'],adapters.map(a=>[a.Name,a.AdapterCompatibility,a.DriverVersion,a.Status,a.PNPDeviceID]),'Windows display adapters');body.append(node('p','Raw Win32_VideoController rows; NVIDIA entries above are deduplicated cleanly against NVML.','note'))}
}
function r9MemoryPane(box,mem,providers,ep){
 const pane=r9Pane(box,'Memory configuration');
 if(!mem){r9Notice(pane,[['Memory inventory',providers.memory,'inventory']]);return}
 r9Fields(pane,[['Known capacity',invBytes(mem.known_populated_capacity_bytes)],['Populated / reported slots',mem.populated_slots+' / '+mem.reported_slots],['Empty slots',mem.empty_slots],['SMBIOS',mem.smbios_version]]);
 if(mem.unknown_slots>0)pane.append(node('p',mem.unknown_slots+' slot record(s) have unknown occupancy.','note r9-source-notice'));
 const modules=(mem.slots||[]).filter(m=>m.occupancy!=='EMPTY');
 r9Table(pane,['Slot','Capacity / type','Module','Rate (firmware)','Voltage / structure'],modules.map(m=>[
  [m.device_locator||m.slot_id,m.occupancy==='POPULATED'?null:m.occupancy||'UNKNOWN'],
  [invBytes(m.capacity_bytes),[m.memory_type,m.form_factor].filter(r9Has).join(' · ')],
  [m.manufacturer,m.part_number],
  [m.configured_speed_raw!=null?invRate(m,'configured_speed_raw'):null,m.rated_speed_raw!=null&&m.rated_speed_raw!==m.configured_speed_raw?'Rated '+invRate(m,'rated_speed_raw'):null],
  [m.configured_voltage_mv!=null?m.configured_voltage_mv+' mV':null,m.ranks_reported!=null?m.ranks_reported+' rank'+(m.ranks_reported===1?'':'s'):null]
 ]),'Populated and unresolved memory slots');
 const details=r9Details(pane,'Module details & firmware mapping');
 for(const m of modules)r9Fields(details,[['Bank',m.bank_locator],['Slot ID',m.slot_id],['Data / total width',m.data_width_bits!=null&&m.total_width_bits!=null?m.data_width_bits+' / '+m.total_width_bits+' bit':null],['Rated rate',m.rated_speed_raw!=null?invRate(m,'rated_speed_raw'):null],['Voltage range',m.minimum_voltage_mv!=null&&m.maximum_voltage_mv!=null?m.minimum_voltage_mv+'–'+m.maximum_voltage_mv+' mV':null]],m.device_locator||m.slot_id);
 const map=extUsable(ep.memory_map);
 if(map){
  r9Fields(details,[['Mapped populated slots',map.mapped_populated_slots+' / '+map.populated_slots],['Array maps',map.system_array_map_count],['Unresolved records',map.unresolved_records]]);
  r9Table(details,['Slot / map','Array map','Width / row','Position / depth','Range length'],(map.records||[]).map(r=>[
   [r.device_locator||r.slot_id,r.slot_id,r.map_ref],r.array_map_ref,
   [r.partition_width!=null?'Width '+r.partition_width:null,r.partition_row_position!=null?'Row '+r.partition_row_position:null],
   [r.interleave_position!=null?'Position '+r.interleave_position:null,r.interleaved_data_depth!=null?'Depth '+r.interleaved_data_depth:null],invBytes(r.mapped_address_range_bytes)
  ]),'Firmware memory map records');
  details.append(node('p','Firmware address ranges can overlap. They are not additional capacity or measured controller channel mode.','note'))
 }
 if(mem.reported_slots!==(mem.slots||[]).length)pane.append(node('p','Reported slot count differs from enumerated records; missing slots are not assumed empty.','note r9-source-notice'));
 const sources=[['Memory inventory',providers.memory,'inventory'],['Firmware map',ep.memory_map]];
 r9Notice(pane,sources);r9Sources(pane,sources,'Rates and voltage are firmware configuration, not live measurements. Raw SPD profiles, running controller timings and per-DIMM temperatures are not collected.')
}
function r9BoardDetails(box){
 const cards=[...box.children],extra=cards.filter(c=>/^(?:BIOS release date|PCI |.*controller|.*Controller)/.test(c.querySelector('h3')?.textContent||''));
 for(const card of cards){
  const dl=card.querySelector('dl');if(dl){const rows=[...dl.querySelectorAll('dt')];for(const dt of rows){const dd=dt.nextElementSibling;if(dd&&dt.textContent!=='State'&&!r9Has(dd.textContent)){dd.remove();dt.remove()}}}
  const notes=[...card.querySelectorAll(':scope > p')];if(notes.length){const body=r9Details(card,'Source details');notes.forEach(p=>body.append(p))}
 }
 if(extra.length>1){const group=r9Details(box,'Controllers & firmware details ('+extra.length+')');for(const card of extra)group.append(card)}
}

function drawInventory(d){
 const inv=d?.system?.hardware_inventory||{},providers=inv.providers||{},cim=invProvider(providers.cim),mem=invProvider(providers.memory),nv=invProvider(providers.gpu);
 const allGpus=allDetectedGpus(d);
 const gpuTabBtn=document.querySelector('[data-inv="gpu"]');
 if(gpuTabBtn)gpuTabBtn.textContent=allGpus.length>1?`GPU (${allGpus.length})`:'GPU';
 if($('rail-inventory'))$('rail-inventory').textContent=inv.status==='COLLECTING'||!inv.status?'Collecting identity':inv.status==='UNAVAILABLE'?'Inventory unavailable':perfFresh(inv,360000)?`CPU · board · ${allGpus.length||1} GPU${allGpus.length===1?'':'s'} · `+(mem?mem.populated_slots+' populated DIMMs':'memory'):'Inventory stale';
 if(selectedPage!=='hardware')return;
 $('inv-status').textContent=inv.status==='COLLECTING'||!inv.status?'Collecting hardware inventory; live measurements are independent.':perfFresh(inv,360000)?'Inventory '+inv.status+' · '+perfAge(inv)+' · refreshed every 5 minutes':'Inventory stale / unavailable · waiting for provider refresh';
 const h=d.hardware||{},s=d.system||{},g=h.gpu||{},cpu=h.cpu_sensors||{},host=perfFresh(h,4000),sys=s.status==='READY'&&perfFresh(s,5000),gf=g.available===true&&perfFresh(g,20000),cf=cpu.available===true&&perfFresh(cpu,5000);
 const liveBox=$('inv-live');
 if(inventoryView==='gpu'){
  liveBox.replaceChildren(node('h3',allGpus.length>1?`Live measurements · All ${allGpus.length} Detected GPUs`:'Live measurements'));
  if(allGpus.length){
   const grid=node('div','','inv-live-gpu-grid');
   for(const [idx,dev] of allGpus.entries()){
    const fresh=dev.available===true&&perfFresh(dev,20000);
    const card=node('div','','inv-live-gpu-card'+(dev.inventory_only?' inv-live-gpu-other':''));
    const head=node('h4','');
    head.append(node('span',`GPU ${dev.index??idx} · ${dev.name||'GPU'}`),node('span',dev.inventory_only?`WMI · ${gpuVendorLabel(dev)}`:(dev.pstate||'NVML'),'badge'+(dev.inventory_only?' ws-badge-muted':'')));
    card.append(head);
    const kv=node('div','','inv-live-gpu-kv');
    const pairs=dev.inventory_only?[
     ['Vendor',gpuVendorLabel(dev)],
     ['Status',dev.windows_status||'OK'],
     ['Driver',dev.driver||dev.windows_driver_version||invUnknown],
     ['NVML metrics','Unavailable'],
    ]:[
     ['Utilization',perfPct(fresh?dev.utilization_percent:null)],
     ['Core temp',perfFmt(fresh?dev.temperature_c:null,'°C')],
     ['Board power',fresh&&perfNumber(dev.power_w)?`${perfFmt(dev.power_w,'W')}${perfNumber(dev.power_limit_w)?' / '+perfFmt(dev.power_limit_w,'W',0):''}`:invUnknown],
     ['VRAM',fresh?`${gi(dev.vram_used_bytes)} / ${gi(dev.vram_total_bytes)}`:invUnknown],
     ['Clocks',fresh&&(perfNumber(dev.core_clock_mhz)||perfNumber(dev.memory_clock_mhz))?`${perfFmt(dev.core_clock_mhz,'MHz',0)} / ${perfFmt(dev.memory_clock_mhz,'MHz',0)}`:invUnknown],
     ['PCIe link',gpuPcieText(dev)],
    ];
    for(const [k,v] of pairs){const row=node('div','');row.append(node('span',k+': '),node('strong',v));kv.append(row)}
    card.append(kv);grid.append(card);
   }
   liveBox.append(grid);
  }else{
   const el=node('div','','inv-reading');el.append(node('span','Monitored GPU','note'),node('strong',invUnknown));liveBox.append(el);
  }
 }else{
  const live=[];
  if(inventoryView==='cpu'){
   live.push(['CPU usage',perfPct(host?h.cpu_active_percent:null)],['OS-reported CPU clock',perfFmt(sys?s.cpu_frequency_mhz:null,'MHz',0)],['Package temperature',perfFmt(cf?cpu.package_temp_c:null,'°C')],['Core max / average',perfFmt(cf?cpu.core_max_temp_c:null,'°C')+' / '+perfFmt(cf?cpu.core_average_temp_c:null,'°C')],['Package power',perfFmt(cf?cpu.package_power_w:null,'W')],['Sensor source',cf?(cpu.source||'CPU helper')+' · '+perfAge(cpu):cpu.reason||invUnknown]);
  }else if(inventoryView==='memory'){
   live.push(['OS usable memory',host?invBytes(h.ram_total_bytes):invUnknown],['Used / available',host?gi(h.ram_used_bytes)+' / '+(sys?gi(s.memory?.available):invUnknown):invUnknown],['Page file used / total',sys?gi(s.memory?.pagefile_used)+' / '+gi(s.memory?.pagefile_total):invUnknown],['Live memory rate / timings',invUnknown]);
  }else live.push(['CPU package temperature',perfFmt(cf?cpu.package_temp_c:null,'°C')],['Board / VRM temperatures',invUnknown],['Measured motherboard fan RPM',invUnknown]);
  liveBox.replaceChildren(node('h3','Live measurements'),...live.filter(([,v])=>r9Has(v)).map(([k,v])=>{const el=node('div','','inv-reading');el.append(node('span',k,'note'),node('strong',v));return el}));
 }
 // Static specification DOM is replaced only when the snapshot, selected view
 // or provider freshness changes. No 1 Hz CIM or NVML inventory calls from UI.
 const ep=d?.system?.extended_observer?.providers||{};
 const extraKey=inventoryView==='cpu'?[r5Signature(ep.topology),r5Signature(ep.cpu_cache),r5Signature(ep.cpu_identity)]:inventoryView==='memory'?[r5Signature(ep.memory_map)]:inventoryView==='board'?[r5Signature(ep.platform_details)]:[r5Signature(ep.gpu_capabilities),allGpus.map(x=>x.id||x.uuid||x.name)];
 const key=JSON.stringify([inventoryView,inv.sampled_at,!!cim,!!mem,!!nv,inv.status,extraKey]);
 if(key===inventorySignature)return;inventorySignature=key;
 const box=$('inv-body');box.replaceChildren();box.classList.toggle('r9-condensed',['cpu','gpu','memory'].includes(inventoryView));
 const strip=$('inv-slot-strip');strip.replaceChildren();strip.hidden=inventoryView!=='memory'||!mem;
 if(!strip.hidden){for(const m of mem.slots||[]){const tile=node('div','','panel inv-slot');tile.append(node('strong',m.device_locator||m.slot_id),node('span',m.occupancy==='POPULATED'?invBytes(m.capacity_bytes)+' · '+invRate(m,'configured_speed_raw'):m.occupancy||'UNKNOWN','note'));strip.append(tile)}}
 const add=(title,fields,source,extra)=>box.append(invCard(title,fields,source,extra));
 const missing=(title,provider)=>add(title,[['State',provider?.reason||invUnknown]],invSource(provider));
 if(inventoryView==='cpu')r9CpuPane(box,cim,providers,ep);
 else if(inventoryView==='gpu')r9GpuPane(box,nv,cim,providers,ep,d);
 else if(inventoryView==='memory')r9MemoryPane(box,mem,providers,ep);
 else if(inventoryView==='board'){
  const boards=invGroup(cim,'baseboard'),bios=invGroup(cim,'bios');
  for(const b of boards)add(b.Product||'Mainboard',[['Manufacturer',invValue(b.Manufacturer)],['Product',invValue(b.Product)],['Revision',invValue(b.Version)],['PCI controllers / chipset','See OS inventory below'],['VRM / board sensors','Not acquired']],invSource(providers.cim));
  for(const b of bios)add('Firmware / BIOS',[['Vendor',invValue(b.Manufacturer)],['BIOS version',invValue(b.SMBIOSBIOSVersion)],['SMBIOS version',b.SMBIOSMajorVersion!=null&&b.SMBIOSMinorVersion!=null?b.SMBIOSMajorVersion+'.'+b.SMBIOSMinorVersion:invUnknown]],invSource(providers.cim));
  if(!boards.length&&!bios.length)missing('Mainboard and BIOS identity',providers.cim);
  r7Details('board',ep,add);r9BoardDetails(box);
 }
 $('inv-limit').textContent='Hardware identity refreshes every 5 minutes; live measurements update separately.';
}

function selectInventory(view){
 inventoryView=['cpu','board','gpu','memory'].includes(view)?view:'cpu';
 document.querySelectorAll('[data-inv]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.inv===inventoryView)));
 selectPage('hardware');if(latest)drawInventory(latest)
}
function initInventoryNavigation(){
 document.querySelectorAll('[data-inv]').forEach(b=>b.onclick=()=>selectInventory(b.dataset.inv));
 for(const name of ['cpu','gpu','memory']){
  const b=node('button','Specifications');b.type='button';b.onclick=()=>selectInventory(name);
  $(name+'-page').querySelector('.page-heading').append(b)
 }
}

// R7 browser-local passive monitoring preferences. No mutation endpoint.
const r7PrefKey='deus-task-manager.sensor-alerts.v1',r7RuleMax=64;
let r7StorageError=false,r7RuleSignature='',r7ProviderSignature='',r7SelectSignature='';
function r7RulesValidate(raw){
 if(!Array.isArray(raw))return [];
 const out=[],seen=new Set();
 for(const r of raw.slice(0,r7RuleMax)){
  if(!r||typeof r.id!=='string'||!r.id.length||r.id.length>256||typeof r.source!=='string'||!r.source.length||r.source.length>256||typeof r.unit!=='string'||!r.unit.length||r.unit.length>24||!['above','below'].includes(r.direction)||!Number.isFinite(r.threshold)||Math.abs(r.threshold)>1e15)continue;
  const k=JSON.stringify([r.id,r.source,r.unit,r.direction]);
  if(seen.has(k))continue;seen.add(k);
  out.push({id:r.id,source:r.source,unit:r.unit,direction:r.direction,threshold:r.threshold})
 }
 return out
}
function r7LoadRules(){try{return r7RulesValidate(JSON.parse(localStorage.getItem(r7PrefKey)||'[]'))}catch{r7StorageError=true;return []}}
let r7Rules=r7LoadRules();
function r7RuleKey(r){return JSON.stringify([r.id,r.source,r.unit,r.direction])}
function r7SaveRules(rules){
 r7Rules=r7RulesValidate(rules);
 try{localStorage.setItem(r7PrefKey,JSON.stringify(r7Rules));r7StorageError=false}catch{r7StorageError=true}
 r7RuleSignature='';r7RenderAlerts()
}
function r7Evaluate(rules,rows){
 const map=new Map(rows.map(r=>[r.id,r]));
 return rules.map(rule=>{
  const r=map.get(rule.id),valid=r&&r.source===rule.source&&r.unit===rule.unit&&r.status==='READY'&&Number.isFinite(r.value);
  const state=!valid?'UNAVAILABLE':(rule.direction==='above'?r.value>=rule.threshold:r.value<=rule.threshold)?'ACTIVE':'CLEAR';
  return {rule,row:r,state,label:r?.label||rule.id,value:valid?r.value:null}
 })
}
function r7RenderAlerts(){
 if(!$('r7-alert-summary'))return;
 const evals=r7Evaluate(r7Rules,sensorRows),active=evals.filter(r=>r.state==='ACTIVE').length,missing=evals.filter(r=>r.state==='UNAVAILABLE').length;
 const text=r7Rules.length?active+' active · '+missing+' unavailable · '+r7Rules.length+' configured':'No thresholds configured';
 $('r7-alert-summary').textContent=text;$('r7-alert-summary').className=active?'bad':missing?'note':'good';
 if(selectedPage!=='settings')return;
 $('r7-alert-note').textContent=(r7StorageError?'Browser storage unavailable; rules are session-only. ':'Saved in this browser only. ')+'Live view alerts are advisory, not safety interlocks. No hardware actions; monitoring requires an open, visible dashboard.';
 const sel=$('r7-alert-sensor'),options=sensorRows.filter(r=>typeof r.value==='number'&&Number.isFinite(r.value)&&r.status==='READY'&&r.unit&&r.source);
 const selectSignature=JSON.stringify(options.map(r=>[r.id,r.source,r.unit,r.label]));
 if(selectSignature!==r7SelectSignature){
  r7SelectSignature=selectSignature;
  const previous=sel.value;sel.replaceChildren();
  const placeholder=node('option','Select a valid numeric reading');placeholder.value='';sel.append(placeholder);
  for(const r of options){const o=node('option',r.device+' · '+r.label+' ('+r.unit+')');o.value=r.id;sel.append(o)}
  if(options.some(r=>r.id===previous))sel.value=previous
 }
 r8AlertUnitHint();
 const list=$('r7-alert-rules'),sig=JSON.stringify(evals.map(e=>[e.rule,e.state,e.value,e.row?.sampled_at]));
 if(sig===r7RuleSignature&&list.children.length)return;r7RuleSignature=sig;
 const focused=document.activeElement?.dataset?.r7Remove;list.replaceChildren();
 if(!evals.length)list.append(node('p','No alert rules. Choose a numeric sensor, direction and threshold.','note'));
 for(const e of evals){
  const div=node('div','','r7-rule'),desc=node('div','');desc.append(node('strong',e.label),node('div',(e.rule.direction==='above'?'At or above ':'At or below ')+sensorCanonicalFormat(e.rule.threshold,e.rule.unit,e.row||e.rule),'note'),node('div',e.rule.source,'note'));
  const status=node('span',e.state+(e.value===null?'':' · '+sensorCanonicalFormat(e.value,e.rule.unit,e.row||e.rule)),e.state==='ACTIVE'?'bad':'note');
  const b=node('button','Remove');b.type='button';b.dataset.r7Remove=r7RuleKey(e.rule);b.onclick=()=>r7SaveRules(r7Rules.filter(r=>r7RuleKey(r)!==r7RuleKey(e.rule)));
  div.append(desc,status,b);list.append(div);if(focused===b.dataset.r7Remove)b.focus({preventScroll:true})
 }
}
function r7CsvCell(v){
 let s=v===null||v===undefined?'':String(v);
 // Protect text from spreadsheet formula interpretation without changing
 // the numeric values (including legitimately negative measurements).
 if(typeof v==='string'&&/^\s*[=+\-@]/.test(s))s="'"+s;
 return '"'+s.replaceAll('"','""')+'"'
}
function r7Csv(view,seconds){
 const cols=['sensor_id','device','label','unit','source','qualification','record_type','sample_utc','value','status','provider_version','provider_version_status','provider_version_sample_utc','device_id','quantity_kind','freshness_scope'];
 const out=[cols.map(r7CsvCell).join(',')],cut=view.now-seconds*1000;
 for(const r of view.rows){
  const base=[r.id,r.device,r.label,r.unit,r.source,r.qualification],meta=[r.provider_version,r.provider_version_status,r.provider_version_sampled_at,r.device_id,r.quantity_kind,r.freshness_scope];
  out.push([...base,'current',r.sampled_at,r.value,r.status,...meta].map(r7CsvCell).join(','));
  for(const p of view.history.get(r.id)||[]){
   const at=Date.parse(p.at);if(!Number.isFinite(at)||at<cut||at>view.now+1000||!Number.isFinite(p.value))continue;
   out.push([...base,'historical valid sample',p.at,p.value,'READY_AT_SAMPLE',meta[0],meta[1],p.provider_version_sampled_at||null,...meta.slice(3)].map(r7CsvCell).join(','))
  }
 }
 return '\uFEFF'+out.join('\r\n')+'\r\n'
}
function r7Download(text,mime,suffix){
 const a=document.createElement('a'),url=URL.createObjectURL(new Blob([text],{type:mime}));
 a.href=url;a.download='deus-sensors-'+new Date().toISOString().replace(/[:.]/g,'-')+suffix;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)
}
function r7Details(view,p,add){
 const platform=extUsable(p.platform_details),groups=platform?.groups||{};
 if(view==='board'){
  add('BIOS release date',(groups.bios?.records||[]).map(b=>['Firmware release date',invValue(b.release_date)]).concat(groups.bios?.records?.length?[]:[['State','Unavailable']]),extSource(p.platform_details));
  for(const r of groups.pci?.records||[])add(r.name||'PCI controller',[['Device class',r.device_class],['Vendor / device ID',r.vendor_id+' / '+r.device_id],['Subsystem / revision',invValue(r.subsystem_id)+' / '+invValue(r.revision)],['Reported instances',invValue(r.reported_instances)],['OS status',invValue(r.reported_status)]],extSource(p.platform_details),'PCI hardware ID, not unique serial or device instance.');
  if(!groups.pci?.records?.length)add('PCI controller inventory',[['State','Unavailable']],extSource(p.platform_details));
  for(const r of groups.nic?.records||[])add(r.description,[['Media state',r.media_state],['Transmit link rate',Number.isFinite(r.transmit_bps)?perfFmt(r.transmit_bps/1e6,'Mb/s',1):invUnknown],['Receive link rate',Number.isFinite(r.receive_bps)?perfFmt(r.receive_bps/1e6,'Mb/s',1):invUnknown]],extSource(p.platform_details),'Negotiated/reported physical link rate, not actual transfer throughput.');
 }
}

// R8: observed provider versions from the existing cached slow collector.

function r8VersionMeta(d,provider){
 const unknown={provider_version:null,provider_version_status:'NOT_REPORTED',provider_version_sampled_at:null};
 if(!provider)return unknown;
 if(typeof provider.provider_version==='string'&&provider.provider_version){
  const label=(String(provider.source||'').includes('LibreHardwareMonitor')?'LibreHardwareMonitor ':'')+provider.provider_version+(provider.driver_version?' · PawnIO '+provider.driver_version:'');
  return {provider_version:label,provider_version_status:'REPORTED',provider_version_sampled_at:provider.sampled_at||null};
 }
 const record=d?.system?.extended_observer?.providers?.provider_versions;
 if(!record)return unknown;
 if(!extUsable(record))return {...unknown,provider_version_status:extStatus(record)==='STALE'?'STALE':'UNAVAILABLE',provider_version_sampled_at:record.sampled_at||null};
 const c=record.data?.components||{},get=k=>c[k]?.status==='READY'&&typeof c[k].version==='string'?c[k].version:null;
 const source=String(provider.source||'').toLowerCase(),parts=[];
 if(source.includes('nvml')||source.includes('nvidia')){
  if(source.includes('nvml')&&get('nvml'))parts.push('NVML '+get('nvml'));
  if(get('nvidia_driver'))parts.push('NVIDIA driver '+get('nvidia_driver'));
  if(source.includes('nvml')&&get('nvml_binding'))parts.push('Python binding '+get('nvml_binding'));
 }else if(source.includes('windows')||source.includes('smbios')||source.includes('cim')||source.includes('acpi')){
  if(get('windows'))parts.push('Windows '+get('windows'));
  if(source.includes('psutil')&&get('psutil'))parts.push('psutil '+get('psutil'));
 }
 return {provider_version:parts.length?parts.join(' · '):null,provider_version_status:parts.length?'REPORTED':'NOT_REPORTED',provider_version_sampled_at:parts.length?record.sampled_at:null};
}
function r8DeviceId(id,device,provider){
 if(provider?.sensor_mapping?.hardware_id)return provider.sensor_mapping.hardware_id;
 const disk=/^(?:storage|diskio):(PhysicalDrive\d+):/.exec(id);
 if(disk)return disk[1];
 const zone=/^(acpi:[^:]+):/.exec(id);if(zone)return zone[1];
 const pci=/^(gpu:pci:[^:]+:[^:]+:[^:]+):/.exec(id);if(pci)return pci[1];
 return device.toLowerCase()+':'+(device==='CPU'||device==='Memory'?'host':device==='GPU'?'primary':'aggregate');
}
function r8VersionLabel(r){
 return r.provider_version||'Version '+(r.provider_version_status==='STALE'?'stale':r.provider_version_status==='UNAVAILABLE'?'unavailable':'not reported');
}

function r7ProviderHealth(d){
 if(selectedPage!=='settings'||!$('r7-provider-body'))return;
 const p=d?.system?.extended_observer?.providers||{},h=d?.hardware||{},s=d?.system||{},inv=s.hardware_inventory||{},c=h.cpu_sensors||{},gpu=h.gpu||{};
 const rows=[['Host counters',{...h,source:'Windows psutil / host counters'},4000,!!h.sampled_at],['System counters',{...s,source:'Windows psutil / system counters'},5000,s.status==='READY'],['CPU temperature / power',c,5000,c.available===true],['GPU live telemetry',gpu,20000,gpu.available===true],
  ...Object.entries(inv.providers||{}).map(([k,v])=>['Inventory / '+k,v,360000,['READY','PARTIAL'].includes(v.status)]),
  ...['topology','processor_clocks','cpu_cache','memory_map','storage','nvidia_extended','acpi','cpu_features','platform_details','gpu_capabilities','cpu_identity'].map(k=>[k,p[k],(p[k]?.max_age_seconds||60)*1000,['READY','PARTIAL'].includes(p[k]?.status)])]
  .map(([label,v,age,available])=>({label,state:!v?'NOT_ACQUIRED':available?perfFresh(v,age)?v.status||'READY':'STALE':['READY','PARTIAL'].includes(v.status)?'UNAVAILABLE':v.status||'UNAVAILABLE',source:v?.source||label,sampled_at:v?.sampled_at||null,reason:v?.reason||null,...r8VersionMeta(d,v)}));
 const sig=JSON.stringify(rows);if(sig===r7ProviderSignature)return;r7ProviderSignature=sig;
 const current=rows.filter(r=>r.state==='READY').length,partial=rows.filter(r=>r.state==='PARTIAL').length;
 const quiet=new Set(['NOT_ACQUIRED','UNAVAILABLE','UNSUPPORTED','NOT_SUPPORTED','NOT_REPORTED']);
 const attention=rows.filter(r=>r.state!=='READY'&&r.state!=='PARTIAL'&&!quiet.has(r.state));
 const other=rows.length-current-partial-attention.length,parts=[current+' current of '+rows.length+' providers'];
 if(partial)parts.push(partial+' partial');if(attention.length)parts.push(attention.length+' need attention');if(other)parts.push(other+' without current data');
 const summary=$('r9-provider-summary');if(summary){summary.textContent=parts.join(' · ');summary.classList.toggle('r9-needs-attention',attention.length>0)}
 const issues=$('r9-provider-issues');if(issues){issues.hidden=!attention.length;issues.textContent=attention.slice(0,3).map(r=>r.label+': '+r.state.replaceAll('_',' ').toLowerCase()).join(' · ')+(attention.length>3?' · '+(attention.length-3)+' more in details':'')}
 const body=$('r7-provider-body');body.replaceChildren();
 for(const r of rows){const tr=node('tr','');tr.append(node('td',r.label),node('td',r.state,r.state==='READY'?'good':'note'),node('td',r.source),node('td',r8VersionLabel(r)),node('td',r.sampled_at||'No sample'),node('td',r.reason||'—'));body.append(tr)}
}
function initR7(){
 const link=node('button','Sensor alerts');link.type='button';link.onclick=()=>selectPage('settings');
 const status=node('span','No thresholds configured','note');status.id='r7-alert-summary';status.setAttribute('role','status');
 const block=node('div','','r7-alert-chip');block.append(status,link);$('perf-go-link').before(block);
 const page=$('settings-page'),p=node('section','','panel r7-settings-panel');
 p.innerHTML='<h3>Sensor alerts</h3><p id="r7-alert-note" class="note"></p><form id="r7-alert-form" class="r7-alert-form"><label>Sensor<select id="r7-alert-sensor" required><option value="">Waiting for valid readings</option></select></label><label>Condition<select id="r7-alert-direction"><option value="above">At or above</option><option value="below">At or below</option></select></label><label>Threshold<input id="r7-alert-threshold" type="number" step="any" required></label><button type="submit">Save alert</button></form><p id="r7-alert-message" role="status" class="note"></p><div id="r7-alert-rules"></div>';
 page.append(p);$('r7-alert-form').onsubmit=e=>{
  e.preventDefault();const r=sensorRows.find(r=>r.id===$('r7-alert-sensor').value),raw=$('r7-alert-threshold').value,threshold=Number(raw),direction=$('r7-alert-direction').value;
  if(!r||r.status!=='READY'||!Number.isFinite(r.value)||!r.unit||!raw.trim()||!Number.isFinite(threshold)||Math.abs(threshold)>1e15){$('r7-alert-message').textContent='Choose a valid reading and finite threshold.';return}
  const rule={id:r.id,source:r.source,unit:r.unit,direction,threshold},next=r7Rules.filter(x=>r7RuleKey(x)!==r7RuleKey(rule));
  if(next.length>=r7RuleMax){$('r7-alert-message').textContent='Remove a rule before adding another.';return}
  r7SaveRules([...next,rule]);$('r7-alert-message').textContent='Alert saved. No hardware setting changed.'
 };
 const health=node('section','','panel r7-settings-panel r9-provider-panel');health.innerHTML='<h3>Hardware providers</h3><p id="r9-provider-summary" class="note" role="status">Waiting for source status</p><p id="r9-provider-issues" class="note r9-needs-attention" role="status" hidden></p><details id="r9-provider-details" class="r9-provider-details"><summary>Source versions and diagnostics</summary><p class="note">Cached source status and sample times. Missing readings are not zero.</p><div class="r7-provider-wrap"><table class="r7-provider-table"><thead><tr><th>Provider</th><th>Status</th><th>Source</th><th>Version</th><th>Sample UTC</th><th>Reason</th></tr></thead><tbody id="r7-provider-body"></tbody></table></div></details>';page.append(health);
 const group=$('sensor-group'),actions=group.closest('.sensor-actions'),search=node('input','');search.id='r7-sensor-search';search.type='search';search.placeholder='Find sensor';search.setAttribute('aria-label','Find sensor');actions.prepend(search);search.oninput=()=>{if(latest)drawSensors(latest)};
 const moreLabel=node('label','','r9-sensor-more'),more=node('input',''),moreText=node('span','Show unavailable entries');more.id='r9-sensor-show-other';more.type='checkbox';more.setAttribute('aria-controls','sensor-rows');moreText.id='r9-sensor-other-label';moreLabel.append(more,moreText);actions.append(moreLabel);more.onchange=()=>{if(latest)drawSensors(latest)};
 const csv=node('button','Export CSV');csv.type='button';csv.onclick=()=>{const v=sensorPaused&&sensorFrozen?sensorFrozen:{now:Date.now(),rows:sensorRows,history:sensorHistory};r7Download(r7Csv(v,Number($('sensor-window').value)||60),'text/csv;charset=utf-8','.csv')};actions.append(csv);
 const alert=node('button','Set alert');alert.type='button';alert.onclick=()=>{const id=sensorSelected;selectPage('settings');if(latest)r7ProviderHealth(latest);r7RenderAlerts();if([...$('r7-alert-sensor').options].some(o=>o.value===id))$('r7-alert-sensor').value=id;r8AlertUnitHint();$('r7-alert-threshold').focus()};actions.append(alert);
}

// R3: Sensor explorer and Fabric observer, existing cached /api/status only.
panel('sensors','Sensors',heading('Sensors','Passive provider readings · no control actions')+
 '<div class="sensor-actions"><label>Device <select id="sensor-group"><option value="all">All devices</option><option>CPU</option><option>GPU</option><option>Memory</option><option>Storage</option><option>Network</option><option>Board</option><option>ACPI</option></select></label><label>Sort <select id="sensor-sort"><option value="important">Important first</option><option value="device">Device / sensor</option><option value="status">Status</option><option value="unit">Unit</option></select></label><label>Window <select id="sensor-window"><option value="60">60 seconds</option><option value="300">5 minutes</option></select></label><button id="sensor-pause" type="button">Pause view</button><button id="sensor-export" type="button">Export JSON</button></div>'+
 '<p id="sensor-state" class="note" role="status"></p><p id="r9-sensor-issues" class="note r9-needs-attention" role="status" hidden></p><div id="sensors-gpu-blocks" class="sensors-gpu-blocks" aria-label="Per-GPU thermal, fan, power, clock and PCIe sensor blocks" hidden></div><div class="sensor-layout"><div class="panel sensor-table-wrap"><table class="sensor-table"><thead><tr><th>Sensor</th><th>Current</th><th>Min / avg / max</th><th>Status / details</th></tr></thead><tbody id="sensor-rows"></tbody></table></div>'+
 '<section class="panel sensor-plot"><h3 id="sensor-plot-title">Select a numeric sensor</h3><p id="sensor-plot-info" class="note"></p><canvas id="sensor-chart" aria-label="Selected sensor history"></canvas><p class="note">Valid samples only · in memory · monitoring only.</p></section></div>');
panel('fabric','Fabric View',heading('Fabric View','Observed hardware, resident models and native work records')+
 '<div id="fabric-status" class="note" role="status">Waiting for cached observers</div><div class="fabric-scroll"><div id="fabric-metrics" class="fabric-metrics"></div><div id="fabric-body" class="inv-grid"></div><p class="note">Read-only local observer. No queue, model launch, resource reservation, dispatch, or inferred cloud-worker activity.</p></div>');
const sensorHistory=new Map(),sensorHistoryIdentity=new Map(),sensorMax=300,sensorMaxAge=300000,sensorLimit=512;
let sensorRows=[],sensorFrozen=null,sensorPaused=false,sensorSelected='cpu:package_temp',sensorLastCapture='',sensorRenderSignature='';
const sensorNames={sm_clock_mhz:'SM clock',configured_power_limit_w:'Configured power limit',enforced_power_limit_w:'Enforced power limit',pcie_generation:'PCIe generation',pcie_width:'PCIe width',pcie_tx_kbs:'PCIe TX',pcie_rx_kbs:'PCIe RX',encoder_percent:'Encoder utilization',decoder_percent:'Decoder utilization',clock_event:'Clock event reasons',memory_temperature_c:'Memory temperature field',hotspot_temperature_c:'Hotspot temperature',core_voltage_v:'Core voltage'};
const extendedProvider=(d,k)=>d?.system?.extended_observer?.providers?.[k];
function extAge(p){return p?perfAge(p):'timestamp unavailable'}
function extUsable(p){return p&&['READY','PARTIAL'].includes(p.status)&&perfFresh(p,(p.max_age_seconds||60)*1000)&&p.data?p.data:null}
function extStatus(p){return p?(extUsable(p)?p.status:['READY','PARTIAL'].includes(p.status)?'STALE':p.status||'UNAVAILABLE'):'NOT_ACQUIRED'}
function extSource(p){return (p?.source||'Provider not qualified')+' · '+extStatus(p)+' · '+(p?.sampled_at?'sample '+p.sampled_at:'timestamp unavailable')}
function sensorStatus(p,age,value){
 if(!p)return 'NOT_ACQUIRED';
 const v=p.status;
 if(p.available===false||v&&v!=='READY'&&v!=='PARTIAL'){
  return v==='STALE'?'STALE':v==='ELEVATION_REQUIRED'?'PERMISSION_DENIED':v==='PROCESS_UNVERIFIED'||v==='STOPPED'?'DEVICE_OFFLINE':v||'UNAVAILABLE'
 }
 if(!perfFresh(p,age))return 'STALE';
 return value===null||value===undefined?'UNAVAILABLE':'READY'
}
function sensorCollect(d){
 const h=d?.hardware||{},s=d?.system||{},g=h.gpu||{},c=h.cpu_sensors||{},rows=new Map();
 function add(id,device,label,v,unit,provider,maxAge,qual='Measured / provider readback',forced=null,reason=null,meta={}){
  if(rows.has(id)||rows.size>=sensorLimit)return;
  if(typeof v==='number'&&!Number.isFinite(v))v=null;
  if(v!==null&&v!==undefined&&typeof v!=='number'&&typeof v!=='string')v=null;
  const state=forced||sensorStatus(provider,maxAge,v);
  rows.set(id,{id,device,label,value:state==='READY'?v??null:null,unit,status:state,source:provider?.source||'Provider not qualified',sampled_at:provider?.sampled_at||null,qualification:qual,reason:reason||provider?.reason||null,...r8VersionMeta(d,provider),device_id:r8DeviceId(id,device,provider),quantity_kind:unit==='C'&&/^gpu:pci:.+:margin$/.test(id)?'temperature_difference':unit==='C'?'temperature':null,...meta})
 }
 const host={...h,source:'Windows psutil / host counters',available:!!h.sampled_at},sys={...s,source:'Windows system counters'},cpu=c.available===true?c:{...c,available:false},gp={...g,available:g.available===true};
 const cpuMap=c.sensor_mapping?.roles||{};
 // Reuse exact CPU helper sensor identities for role readings; deduplicate
 // matching raw rows rather than presenting them as independent sensors.
 const seen=new Set();
 for(const [k,label,unit] of [['package_temp_c','Package temperature','C'],['core_max_temp_c','Core maximum temperature','C'],['core_average_temp_c','Core average temperature','C'],['package_power_w','Package power','W']]){
  const id=cpuMap[k];if(id)seen.add(id);
  add(k==='package_temp_c'?'cpu:package_temp':'cpu:'+k,'CPU',label,c[k],unit,cpu,5000,'Identified CPU helper role')
 }
  const cpuTypes={Temperature:'C',Power:'W',Clock:'MHz',Load:'%',Voltage:'V'};
  for(const raw of (Array.isArray(c.sensors)?c.sensors:[])){
   if(typeof raw.identifier!=='string'||seen.has(raw.identifier)||!Object.hasOwn(cpuTypes,raw.type))continue;
   seen.add(raw.identifier);
   const label=String(raw.name||raw.identifier)+(raw.type==='Voltage'?' · reported VID':raw.type==='Clock'?' · reported clock':'');
   add('cpu:raw:'+raw.identifier,'CPU',label,raw.value,cpuTypes[raw.type],cpu,5000,raw.qualification||'CPU-only helper · '+raw.identifier,raw.status&&raw.status!=='READY'?raw.status:null,raw.reason,{device_id:raw.device_id||raw.parent||c.sensor_mapping?.hardware_id||'cpu:host',quantity_kind:raw.quantity_kind||(raw.type==='Temperature'?'temperature':null),freshness_scope:raw.freshness_scope||c.freshness_scope||null})
  }
 add('cpu:util','CPU','Host CPU utilization',h.cpu_active_percent,'%',host,4000);
 add('cpu:os_clock','CPU','OS-reported frequency',s.cpu_frequency_mhz,'MHz',sys,5000,'OS reported; not measured effective clock');
 const clocks=extendedProvider(d,'processor_clocks'),clockData=extUsable(clocks);
 for(const lp of (clockData?.processors||[])){
  add('cpu:lp:'+lp.processor,'CPU','Logical CPU '+lp.processor+' reported frequency',lp.reported_current_mhz,'MHz',clocks,(clocks.max_age_seconds||75)*1000,'Windows ProcessorInformation; not effective frequency');
  add('cpu:lp_limit:'+lp.processor,'CPU','Logical CPU '+lp.processor+' reported clock limit',lp.reported_limit_mhz,'MHz',clocks,(clocks.max_age_seconds||75)*1000,'OS-reported thermal-throttle limit');
 }
 const allGpus=allDetectedGpus(d);
 const multiGpu=allGpus.length>1;
 const ctrlByUuid=d?.gpu_control?.samples_by_uuid||{};
 const gpuList=allGpus.length?allGpus:[g];
 for(const [giIdx,dev] of gpuList.entries()){
  const idx=dev?.index??giIdx;
  const idPre=giIdx===0?'gpu':'gpu'+idx;
  const tag=multiGpu?`GPU ${idx} (${shortGpuBadge(dev?.name,idx)}) · `:'';
  const devId=dev?.uuid||dev?.id||('gpu:'+idx);
  const devProvider={...dev,sampled_at:dev?.sampled_at||g.sampled_at,available:dev?.available===true};
  if(dev?.inventory_only){
   add(idPre+':status','GPU',tag+'Adapter status',dev.windows_status||'OK','',devProvider,60000,'Windows Win32_VideoController (read-only)','READY',null,{device_id:devId});
   add(idPre+':temperature_c','GPU',tag+'Core temperature',null,'C',devProvider,60000,'Non-NVIDIA / Windows display adapter','UNAVAILABLE','NVML thermal sensors unavailable for non-NVIDIA adapter',{device_id:devId});
   add(idPre+':power_w','GPU',tag+'Board power',null,'W',devProvider,60000,'Non-NVIDIA / Windows display adapter','UNAVAILABLE','NVML power sensors unavailable for non-NVIDIA adapter',{device_id:devId});
   add(idPre+':fan_0','GPU',tag+'Fan speed',null,'%',devProvider,60000,'Non-NVIDIA / Windows display adapter','UNAVAILABLE','NVML fan sensors unavailable for non-NVIDIA adapter',{device_id:devId});
   continue;
  }
  for(const [k,label,unit] of [['temperature_c','Core temperature','C'],['power_w','Board power','W'],['power_limit_w','Power limit','W'],['utilization_percent','GPU utilization','%'],['core_clock_mhz','Graphics clock','MHz'],['memory_clock_mhz','Memory clock','MHz']])
   add(idPre+':'+k,'GPU',tag+label,dev?.[k],unit,devProvider,20000,'NVML driver readback',null,null,{device_id:devId});
  if(dev?.pcie_current_gen!=null)add(idPre+':pcie_gen','GPU',tag+'PCIe generation',dev.pcie_current_gen,'Gen',devProvider,20000,'NVML PCIe link readback',null,null,{device_id:devId});
  if(dev?.pcie_current_width!=null)add(idPre+':pcie_width','GPU',tag+'PCIe link width',dev.pcie_current_width,'x',devProvider,20000,'NVML PCIe link readback',null,null,{device_id:devId});
  if(dev?.pcie_rx_kbs!=null)add(idPre+':pcie_rx_kbs','GPU',tag+'PCIe RX',dev.pcie_rx_kbs,'kB/s',devProvider,20000,'NVML PCIe throughput',null,null,{device_id:devId});
  if(dev?.pcie_tx_kbs!=null)add(idPre+':pcie_tx_kbs','GPU',tag+'PCIe TX',dev.pcie_tx_kbs,'kB/s',devProvider,20000,'NVML PCIe throughput',null,null,{device_id:devId});
  if(dev?.pcie_replays!=null)add(idPre+':pcie_replays','GPU',tag+'PCIe replays',dev.pcie_replays,'count',devProvider,20000,'NVML PCIe replay counter',null,null,{device_id:devId});
  const ctrlSample=dev?.uuid?ctrlByUuid[dev.uuid]:(giIdx===0?d?.gpu_control?.sample:null);
  const ex=ctrlSample?.extended_sensors||dev?.extended_sensors,exSource=ex?{...ex,status:'READY'}:null;
  for(const [k,label] of Object.entries(sensorNames)){
   const f=ex?.fields?.[k],v=k==='clock_event'?f?.value?.text:f?.value;
   add(idPre+':ex:'+k,'GPU',tag+label,v,f?.unit||'',exSource,20000,f?.qualification||'No qualified reading',f&&f.status!=='READY'?f.status:null,f?.reason,{device_id:devId})
  }
  for(const f of (Array.isArray(dev?.fans?.values)?dev.fans.values:[])){
   add(idPre+':fan:'+f.index,'GPU',tag+'Fan '+f.index+' intended speed',f.duty,'%',devProvider,20000,'Driver-reported intended fan speed, not tachometer',null,null,{device_id:devId});
   add(idPre+':target:'+f.index,'GPU',tag+'Fan '+f.index+' target',f.target_duty,'%',devProvider,20000,'Control target, not measured speed',null,null,{device_id:devId})
  }
  for(const f of (ex?.fans||[])){
   const q=f.intended_rpm;
   add(idPre+':rpm:'+f.index,'GPU',tag+'Fan '+f.index+' intended RPM',q?.value,'RPM',exSource,20000,q?.qualification||'Driver intended speed',q&&q.status!=='READY'?q.status:null,q?.reason,{device_id:devId})
  }
  add(giIdx===0?'memory:vram_used':'memory:vram_used:'+idx,'Memory',tag+'GPU framebuffer used',dev?.vram_used_bytes,'bytes',devProvider,20000,'NVML framebuffer readback',null,null,{device_id:devId});
 }
 add('gpu:actual_rpm','GPU','Measured fan tachometer',null,'RPM',null,0,'No qualified tachometer source','NOT_ACQUIRED');
 add('memory:ram_used','Memory','Host RAM used',h.ram_used_bytes,'bytes',host,4000);
 add('memory:dimm_temp','Memory','DIMM temperature',null,'C',null,0,'No qualified DIMM sensor access','NOT_ACQUIRED');
 add('memory:spd','Memory','Raw SPD / JEDEC / XMP / EXPO',null,'',null,0,'SMBIOS inventory is not SPD','NOT_ACQUIRED');
 add('memory:timings','Memory','Measured memory timings / clock',null,'',null,0,'No qualified timing provider','NOT_ACQUIRED');
 add('board:vrm','Board','VRM temperature',null,'C',null,0,'Existing privileged CPU helper remains CPU-only','NOT_ACQUIRED');
 add('board:fan','Board','Measured motherboard fan RPM',null,'RPM',null,0,'Saved fan curves are targets only','NOT_ACQUIRED');
 add('board:voltage','Board','Board voltage',null,'V',null,0,'No qualified board voltage source','NOT_ACQUIRED');
 const sp=extendedProvider(d,'storage'),sd=sp?.data;
 for(const disk of (sd?.disks||[])){
  const prefix='Disk '+disk.disk_number+' · '+(disk.model||disk.key);
  for(const [k,label,unit] of [['temperature_c','temperature','C'],['maximum_reported_temperature_c','maximum reported temperature','C'],['wear_percent','wear','%'],['power_on_hours','power-on time','h'],['read_errors_total','read errors','count'],['write_errors_total','write errors','count']])
   add('storage:'+disk.key+':'+k,'Storage',prefix+' '+label,disk[k],unit,sp,(sp.max_age_seconds||150)*1000,'Storage driver-reported, not independent SMART validation',disk.status!=='READY'?'UNAVAILABLE':null)
 }
 if(!sd?.disks?.length)add('storage:reliability','Storage','Storage reliability counters',null,'',sp,150000,'Storage provider',extStatus(sp)==='READY'?'UNAVAILABLE':extStatus(sp));
 for(const disk of (s.disk_io||[])){
  for(const [k,label] of [['read_bps','read throughput'],['write_bps','write throughput']])add('diskio:'+disk.key+':'+k,'Storage','Disk '+(disk.index??'?')+' '+label,disk[k],'B/s',sys,5000,'Windows physical disk I/O counters')
 }
 add('net:rx','Network','Receive throughput',s.io?.net_recv_bps,'B/s',sys,5000);
 add('net:tx','Network','Transmit throughput',s.io?.net_sent_bps,'B/s',sys,5000);
 const nx=extendedProvider(d,'nvidia_extended');
 for(const dev of (nx?.data?.devices||[])){
  const prefix='PCI '+dev.pci_bus_id;
  add('gpu:pci:'+dev.pci_bus_id+':margin','GPU',prefix+' thermal margin',dev.thermal_margin_c,'C',nx,(nx.max_age_seconds||75)*1000,'Driver-reported temperature margin to maximum operating limit');
  add('gpu:pci:'+dev.pci_bus_id+':max','GPU',prefix+' maximum GPU temperature',dev.maximum_gpu_temperature_c,'C',nx,(nx.max_age_seconds||75)*1000,'Driver-reported temperature limit; not measured temperature');
  for(const [key,label] of [['board_limit','Board limit policy'],['reliability','Reliability policy']]){
   const value=dev.named_clock_events?.[key];
   add('gpu:pci:'+dev.pci_bus_id+':event:'+key,'GPU',prefix+' '+label,value===true?'Active':value===false?'Not Active':null,'',nx,(nx.max_age_seconds||75)*1000,'Named nvidia-smi clock event at sample; not a hardware fault diagnosis');
  }
 }
 const ac=extendedProvider(d,'acpi');
 for(const z of (ac?.data?.zones||[])){
  for(const [key,label] of [['temperature_c','temperature'],['critical_trip_c','critical trip'],['passive_trip_c','passive trip']])
   add('acpi:'+z.zone_ref+':'+key,'ACPI','Firmware zone '+z.zone_ref.slice(0,8)+' '+label,z[key],'C',ac,(ac.max_age_seconds||150)*1000,'ACPI thermal zone; physical sensor location NOT assigned');
 }
 if(!ac?.data?.zones?.length)add('acpi:provider','ACPI','Firmware thermal zones',null,'C',ac,150000,'No physical location inferred',extStatus(ac)==='READY'?'UNAVAILABLE':extStatus(ac));
 return [...rows.values()]
}
function captureSensors(d){
 const next=sensorCollect(d),now=Date.now(),keep=new Set(next.map(r=>r.id));sensorRows=next;
 for(const [id,series] of sensorHistory){if(!keep.has(id)&&(!series.length||Date.parse(series[series.length-1].at)<now-sensorMaxAge)){sensorHistory.delete(id);sensorHistoryIdentity.delete(id)}}
 for(const row of next){
  if(!sensorHistory.has(row.id)){if(sensorHistory.size>=sensorLimit)continue;sensorHistory.set(row.id,[])}
  const identity=JSON.stringify([row.device_id,row.device,row.label,row.unit,row.source,row.qualification,row.quantity_kind,row.provider_version,row.provider_version_status,row.freshness_scope]);
  if(sensorHistoryIdentity.get(row.id)!==identity){sensorHistory.set(row.id,[]);sensorHistoryIdentity.set(row.id,identity)}
  const series=sensorHistory.get(row.id),at=Date.parse(row.sampled_at);
  while(series.length&&(Date.parse(series[0].at)<now-sensorMaxAge||series.length>=sensorMax))series.shift();
  if(row.status==='READY'&&typeof row.value==='number'&&Number.isFinite(at)&&at<=now+1000&&at>=now-sensorMaxAge&&(!series.length||Date.parse(series[series.length-1].at)<at))series.push({at:row.sampled_at,value:row.value,provider_version_sampled_at:row.provider_version_sampled_at||null})
 }
}
// R8 display preferences affect only the Sensors table/chart.
// Source samples, alerts and exports keep their canonical values and units.
const r8UnitsKey='deus-task-manager.sensor-display-units.v1';
let r8UnitsStorageError=false,r8UnitsStored=false;
function r8UnitsValidate(raw){
 const p=raw&&typeof raw==='object'&&!Array.isArray(raw)?raw:{};
 return {temperature:['C','F'].includes(p.temperature)?p.temperature:'C',data:['binary','decimal'].includes(p.data)?p.data:'binary'}
}
function r8LoadUnits(){
 try{const text=localStorage.getItem(r8UnitsKey),raw=JSON.parse(text||'{}');r8UnitsStored=!!text&&!!raw&&['C','F'].includes(raw.temperature)&&['binary','decimal'].includes(raw.data);return r8UnitsValidate(raw)}
 catch{r8UnitsStorageError=true;return r8UnitsValidate(null)}
}
let r8Units=r8LoadUnits();
function r8TemperatureDifference(row){
 // This stable sensor identity is produced by the fixed thermal-margin
 // query. Do not infer dimensional meaning from user/provider labels.
 return ['temperature_difference','TEMPERATURE_DIFFERENCE'].includes(row?.quantity_kind)||/^gpu:pci:.+:margin$/.test(row?.id||'')
}
function sensorFormat(v,unit,row=null){
 if(v===null||v===undefined)return 'Unavailable';
 if(typeof v==='string')return v;
 if(typeof v!=='number'||!Number.isFinite(v))return 'Unavailable';
 if(unit==='C'){
  const delta=r8TemperatureDifference(row),f=r8Units.temperature==='F';
  return perfFmt(f?v*9/5+(delta?0:32):v,(delta?'Δ':'')+(f?'°F':'°C'),1)
 }
 if(unit==='bytes')return r8Units.data==='decimal'?perfFmt(v/1e9,'GB',2):gi(v);
 if(unit==='B/s')return r8Units.data==='decimal'?perfFmt(v/1e6,'MB/s',2):rate(v);
 return perfFmt(v,unit,Math.abs(v)>=1000?0:1)
}
function sensorCanonicalFormat(v,unit,row=null){
 if(v===null||v===undefined)return 'Unavailable';
 if(typeof v==='string')return v;
 if(typeof v!=='number'||!Number.isFinite(v))return 'Unavailable';
 return String(v)+(unit?' '+(unit==='C'?(r8TemperatureDifference(row)?'Δ°C':'°C'):unit):'')
}
function r8UnitsDescription(){
 return (r8Units.temperature==='F'?'°F':'°C')+' · '+(r8Units.data==='decimal'?'decimal GB / MB/s':'binary GiB / MiB/s')
}
function r8RenderUnitStatus(){
 const note=$('r8-unit-status');
 if(note)note.textContent=(r8UnitsStorageError?'Browser storage unavailable; these preferences apply for this session only. ':r8UnitsStored?'Preferences saved in this browser. ':'Using default display units. ')+'Applies to the Sensors table and chart. Alert thresholds and CSV/JSON downloads keep original source units.';
 const summary=$('r8-sensor-units');
 if(summary)summary.textContent='Display: '+r8UnitsDescription()+'. Temperature margins use Δ units. Alerts and exports use original source units.'
}
function r8SaveUnits(value){
 r8Units=r8UnitsValidate(value);
 try{localStorage.setItem(r8UnitsKey,JSON.stringify(r8Units));r8UnitsStorageError=false;r8UnitsStored=true}catch{r8UnitsStorageError=true}
 r8RenderUnitStatus();
 if(latest)drawSensors(latest)
}
function r8AlertUnitHint(){
 const row=sensorRows.find(r=>r.id===$('r7-alert-sensor')?.value),label=$('r8-alert-source-unit');
 if(label)label.textContent=row?'Threshold · '+(row.unit==='C'?(r8TemperatureDifference(row)?'Δ°C':'°C'):row.unit)+' (source unit)':'Threshold (source unit)'
}
function initR8Units(){
 const page=$('settings-page'),panel=node('section','','panel r7-settings-panel r8-unit-panel');
 panel.id='r8-unit-panel';
 panel.innerHTML='<h3>Sensor display units</h3><div class="r8-unit-fields"><label>Temperature<select id="r8-temperature-unit"><option value="C">Celsius (°C)</option><option value="F">Fahrenheit (°F)</option></select></label><label>Data size and transfer rate<select id="r8-data-unit"><option value="binary">Binary (GiB / MiB/s)</option><option value="decimal">Decimal (GB / MB/s)</option></select></label></div><p id="r8-unit-status" role="status" class="note"></p>';
 page.insertBefore(panel,page.querySelector('.r7-settings-panel'));
 $('r8-temperature-unit').value=r8Units.temperature;$('r8-data-unit').value=r8Units.data;
 for(const id of ['r8-temperature-unit','r8-data-unit'])$(id).onchange=()=>r8SaveUnits({temperature:$('r8-temperature-unit').value,data:$('r8-data-unit').value});
 const summary=node('p','','note');summary.id='r8-sensor-units';$('sensor-state').before(summary);
 const link=node('button','Display units');link.type='button';link.onclick=()=>{selectPage('settings');panel.scrollIntoView({block:'nearest'});$('r8-temperature-unit').focus({preventScroll:true})};$('sensors-page').querySelector('.page-heading').append(link);
 const threshold=$('r7-alert-threshold'),label=threshold.parentElement;label.firstChild.textContent='';const hint=node('span','Threshold (source unit)');hint.id='r8-alert-source-unit';label.prepend(hint);
 $('r7-alert-sensor').addEventListener('change',r8AlertUnitHint);
 r8AlertUnitHint();r8RenderUnitStatus()
}

function sensorSeries(id,now,history=sensorHistory){const seconds=Number($('sensor-window').value)||60;return (history.get(id)||[]).filter(p=>Date.parse(p.at)>=now-seconds*1000&&Date.parse(p.at)<=now+1000)}
function renderSensorChart(row,series,now){
 const el=$('sensor-chart'),w=el.clientWidth,h=el.clientHeight;if(!w||!h)return;
 const ratio=devicePixelRatio||1,rw=Math.round(w*ratio),rh=Math.round(h*ratio);if(el.width!==rw||el.height!==rh){el.width=rw;el.height=rh}
 const x=el.getContext('2d');x.setTransform(ratio,0,0,ratio,0,0);x.clearRect(0,0,w,h);
 if(!series.length){x.fillStyle='#8fa4c0';x.font='12px Bahnschrift, Segoe UI, sans-serif';x.fillText('No valid numeric samples in selected window',12,24);return}
 const values=series.map(v=>v.value);let lo=Math.min(...values),hi=Math.max(...values);if(hi===lo){const pad=Math.max(Math.abs(lo)*.05,1);lo-=pad;hi+=pad}
 const left=72,right=w-12,top=12,bottom=h-24,seconds=Number($('sensor-window').value)||60;
 x.font='10px Consolas, Bahnschrift, sans-serif';
 for(let i=0;i<=4;i++){let y=Math.floor(top+(bottom-top)*i/4)+.5;x.strokeStyle='rgba(56,92,132,0.28)';x.beginPath();x.moveTo(left,y);x.lineTo(right,y);x.stroke();x.fillStyle='#8fa4c0';x.fillText(sensorFormat(hi-(hi-lo)*i/4,row.unit,row),4,y+3.5)}
 const strokeCol=getComputedStyle(document.documentElement).getPropertyValue('--green').trim()||'#00ff9d';
 const segs=[];let cur=[],last=null;
 for(const p of series){const at=Date.parse(p.at),xx=left+(right-left)*(at-(now-seconds*1000))/(seconds*1000),yy=bottom-(bottom-top)*(p.value-lo)/(hi-lo);if(last!==null&&at-last>Math.max(5000,seconds*100)){if(cur.length)segs.push(cur);cur=[]}cur.push([xx,yy]);last=at}
 if(cur.length)segs.push(cur);
 const grad=x.createLinearGradient(0,top,0,bottom);grad.addColorStop(0,hexAlpha(strokeCol,0.26));grad.addColorStop(1,hexAlpha(strokeCol,0.0));
 x.fillStyle=grad;
 for(const seg of segs){if(seg.length<2)continue;x.beginPath();x.moveTo(seg[0][0],bottom);seg.forEach(([px,py])=>x.lineTo(px,py));x.lineTo(seg[seg.length-1][0],bottom);x.closePath();x.fill()}
 if(!document.body.classList.contains('bench-mode')){x.strokeStyle=hexAlpha(strokeCol,0.24);x.lineWidth=4.2;for(const seg of segs){x.beginPath();seg.forEach(([px,py],i)=>i?x.lineTo(px,py):x.moveTo(px,py));x.stroke()}}
 x.strokeStyle=strokeCol;x.fillStyle=strokeCol;x.lineWidth=1.8;
 for(const seg of segs){x.beginPath();seg.forEach(([px,py],i)=>{i?x.lineTo(px,py):x.moveTo(px,py);x.fillRect(px-1,py-1,2,2)});x.stroke()}
 x.fillStyle='#8fa4c0';x.fillText('-'+seconds+' s',left,bottom+15);x.fillText(sensorPaused?'PAUSED':'NOW',right-34,bottom+15)
}
// R9 presentation only: retain all source rows, history, alerts and exports.
const r9SensorExpanded=new Set(),r9SensorSeenCurrent=new Set();
const r9QuietSensorStates=new Set(['NOT_ACQUIRED','UNAVAILABLE','UNSUPPORTED','NOT_SUPPORTED','NOT_REPORTED']);
const r9SensorDeviceOrder={CPU:0,GPU:1,Memory:2,Storage:3,Network:4,Board:5,ACPI:6};
const r9SensorPriority=['cpu:util','cpu:package_temp','cpu:package_power_w','cpu:core_max_temp_c','cpu:core_average_temp_c','cpu:os_clock','gpu:utilization_percent','gpu:temperature_c','gpu:power_w','gpu:core_clock_mhz','gpu:memory_clock_mhz','gpu1:utilization_percent','gpu1:temperature_c','gpu1:power_w','gpu1:core_clock_mhz','gpu1:memory_clock_mhz','memory:ram_used','memory:vram_used','memory:vram_used:1','net:rx','net:tx'];
function r9SensorCurrent(r){
 return r.status==='READY'&&(typeof r.value==='number'?Number.isFinite(r.value):typeof r.value==='string'&&!!r.value.trim()&&!/^(?:unavailable|unknown|not acquired|not reported|not supported|n\/a)$/i.test(r.value.trim()));
}
function r9SensorIssue(r,history){
 return !r9SensorCurrent(r)&&(!r9QuietSensorStates.has(r.status)||r9SensorSeenCurrent.has(r.id)||(history.get(r.id)||[]).length>0||r7Rules.some(rule=>rule.id===r.id));
}
function r9SensorOrder(a,b,sort){
 if(sort==='status')return a.status.localeCompare(b.status)||a.label.localeCompare(b.label);
 if(sort==='unit')return a.unit.localeCompare(b.unit)||a.label.localeCompare(b.label);
 const device=(r9SensorDeviceOrder[a.device]??99)-(r9SensorDeviceOrder[b.device]??99);
 const rank=r=>{const i=r9SensorPriority.indexOf(r.id);return i<0?999:i};
 return (sort==='important'?rank(a)-rank(b):0)||device||a.label.localeCompare(b.label);
}
function drawSensors(d){
 // Keep the existing collection path and distinct-source-sample history.
 captureSensors(d);r7RenderAlerts();r7ProviderHealth(d);
 const sourceRows=sensorPaused&&sensorFrozen?sensorFrozen.rows:sensorRows,present=new Set(sourceRows.map(r=>r.id));
 for(const id of r9SensorSeenCurrent)if(!present.has(id))r9SensorSeenCurrent.delete(id);
 for(const r of sourceRows)if(r9SensorCurrent(r))r9SensorSeenCurrent.add(r.id);
 if(selectedPage!=='sensors')return;
 const gpuBlocksHost=$('sensors-gpu-blocks');
 if(gpuBlocksHost){
  const allGpus=allDetectedGpus(d);
  gpuBlocksHost.hidden=!allGpus.length;
  gpuBlocksHost.replaceChildren();
  for(const [i,dev] of allGpus.entries()){
   const idx=dev.index??i;
   const block=node('section','','panel sensor-gpu-block'+(dev.inventory_only?' sensor-gpu-other':i===1?' sensor-gpu-secondary':''));
   block.dataset.gpuIndex=String(idx);
   const head=node('div','','sensor-gpu-head');
   head.append(node('strong',`GPU ${idx} · ${dev.name||'GPU'}`),node('span',dev.inventory_only?`WMI · ${gpuVendorLabel(dev)}`:`${dev.pstate||'NVML'}${dev.pci_bus_id?' · '+dev.pci_bus_id:''}`,'badge'+(dev.inventory_only?' ws-badge-muted':'')));
   block.append(head);
   const metrics=node('div','','sensor-gpu-metrics');
   const cells=dev.inventory_only?[
    ['Vendor / Type',`${gpuVendorLabel(dev)} · ${dev.adapter_type||'other'}`],
    ['Driver',dev.driver||dev.windows_driver_version||'Unavailable'],
    ['Status',dev.windows_status||'OK'],
    ['Thermal / Fan','Unavailable (non-NVIDIA)'],
    ['Power / Clocks','Unavailable (non-NVIDIA)'],
    ['PCIe / VRAM',dev.adapter_ram_bytes?gi(dev.adapter_ram_bytes)+' (WMI)':'Unavailable'],
   ]:[
    ['Thermal',perfNumber(dev.temperature_c)?sensorFormat(dev.temperature_c,'C'):'Unavailable'],
    ['Fan',Array.isArray(dev.fans?.values)&&dev.fans.values.length?dev.fans.values.map(f=>perfFmt(f.duty,'%',0)).join(' / '):perfNumber(dev.fan_percent)?perfFmt(dev.fan_percent,'%',0):'Unavailable'],
    ['Power',perfNumber(dev.power_w)?`${perfFmt(dev.power_w,'W')}${perfNumber(dev.power_limit_w)?' / '+perfFmt(dev.power_limit_w,'W',0):''}`:'Unavailable'],
    ['Clocks',perfNumber(dev.core_clock_mhz)||perfNumber(dev.memory_clock_mhz)?`${perfFmt(dev.core_clock_mhz,'MHz',0)} / ${perfFmt(dev.memory_clock_mhz,'MHz',0)}`:'Unavailable'],
    ['PCIe Link',gpuPcieText(dev)],
    ['Util / VRAM',`${perfPct(dev.utilization_percent)} · ${perfNumber(dev.vram_used_bytes)?gi(dev.vram_used_bytes)+' / '+gi(dev.vram_total_bytes):'—'}`],
   ];
   for(const [k,v] of cells){const c=node('div','','sensor-gpu-cell');c.append(node('span',k),node('strong',v));metrics.append(c)}
   block.append(metrics);
   gpuBlocksHost.append(block);
  }
 }
 const now=sensorPaused&&sensorFrozen?sensorFrozen.now:Date.now(),history=sensorPaused&&sensorFrozen?sensorFrozen.history:sensorHistory;
 const search=($('r7-sensor-search')?.value||'').trim().toLowerCase(),showOther=!!$('r9-sensor-show-other')?.checked;
 const matching=sourceRows.filter(r=>($('sensor-group').value==='all'||r.device===$('sensor-group').value)&&(!search||[r.device,r.label,r.id,r.source,r.unit,r.status].join(' ').toLowerCase().includes(search)));
 const currentCount=matching.filter(r9SensorCurrent).length,issues=matching.filter(r=>r9SensorIssue(r,history));
 const secondary=matching.length-currentCount-issues.length;
 // An explicit search reaches all states; hidden rows remain in exports.
 const rows=matching.filter(r=>showOther||!!search||r9SensorCurrent(r)||r9SensorIssue(r,history));
 rows.sort((a,b)=>r9SensorOrder(a,b,$('sensor-sort').value));
 const current=rows.find(r=>r.id===sensorSelected)||rows[0];if(current)sensorSelected=current.id;
 const state=[sensorPaused?'Paused at '+new Date(now).toLocaleTimeString():'Live cached display',currentCount+' current readings'];
 if(issues.length)state.push(issues.length+' need attention');
 if(secondary)state.push(secondary+' other entries'+(showOther||search?' shown':' hidden'));
 if(search)state.push('search covers all states');
 state.push(rows.length+' of '+matching.length+' matching entries shown');
 $('sensor-state').textContent=state.join(' · ');
 const otherLabel=$('r9-sensor-other-label');if(otherLabel)otherLabel.textContent='Show unavailable entries'+(secondary?' ('+secondary+')':'');
 const issueBox=$('r9-sensor-issues');if(issueBox){issueBox.hidden=!issues.length;issueBox.textContent=issues.slice(0,3).map(r=>r.device+' · '+r.label+': '+r.status.replaceAll('_',' ').toLowerCase()).join(' · ')+(issues.length>3?' · '+(issues.length-3)+' more in the table':'')}
 const body=$('sensor-rows'),focused=document.activeElement,focusId=focused?.dataset?.sensor,focusDetails=focused?.dataset?.sensorDetails,tableScroll=body.closest('.sensor-table-wrap'),priorScroll=tableScroll?.scrollTop||0;
 for(const details of body.querySelectorAll('details[data-sensor-details]')){if(details.open)r9SensorExpanded.add(details.dataset.sensorDetails);else r9SensorExpanded.delete(details.dataset.sensorDetails)}
 for(const id of r9SensorExpanded)if(!present.has(id))r9SensorExpanded.delete(id);
 body.replaceChildren();
 for(const r of rows){
  const tr=node('tr',''),label=node('button',r.device+' · '+r.label,'sensor-pick');label.type='button';label.dataset.sensor=r.id;label.setAttribute('aria-pressed',String(r.id===sensorSelected));label.onclick=()=>{sensorSelected=r.id;drawSensors(latest)};
  if(r9SensorIssue(r,history))tr.classList.add('r9-sensor-issue');
  const col=node('td','');col.append(label);tr.append(col,node('td',sensorFormat(r.value,r.unit,r)));
  const series=sensorSeries(r.id,now,history),v=series.map(p=>p.value),stats=v.length?[Math.min(...v),v.reduce((a,b)=>a+b,0)/v.length,Math.max(...v)].map(q=>sensorFormat(q,r.unit,r)).join(' / '):'—';
  tr.append(node('td',stats));
  const status=node('td',''),details=node('details','','r9-sensor-details'),summary=node('summary','','r9-sensor-summary');
  details.dataset.sensorDetails=r.id;details.open=r9SensorExpanded.has(r.id);summary.dataset.sensorDetails=r.id;
  summary.setAttribute('aria-label',r.device+' '+r.label+': '+r.status+'; source details');
  summary.append(node('strong',r.status,'sensor-'+r.status.toLowerCase()),node('span','Details','note'));
  details.append(summary,node('div',r.source,'note'),node('div',r8VersionLabel(r),'note'),node('div',r.sampled_at?'Sample '+r.sampled_at:'No sample','note'),node('div',r.qualification+(r.freshness_scope?' · '+r.freshness_scope:'')+(r.reason?' · '+r.reason:''),'note'));
  status.append(details);tr.append(status);body.append(tr);if(focusId===r.id)label.focus({preventScroll:true});if(focusDetails===r.id)summary.focus({preventScroll:true})
 }
 if(!rows.length){const tr=node('tr',''),td=node('td',secondary?'No current readings in this view. Use “Show unavailable entries” to inspect the remaining source states.':'No matching sensor entries.');td.colSpan=4;td.className='note';tr.append(td);body.append(tr)}
 if(tableScroll)tableScroll.scrollTop=priorScroll;
 $('sensor-plot-title').textContent=current?current.label:'No matching readings';$('sensor-plot-info').textContent=current?current.device+' · '+current.source+' · '+current.qualification+' · Source unit: '+current.unit:'';
 renderSensorChart(current||{unit:''},current?sensorSeries(current.id,now,history):[],now)
}
function initSensorControls(){
 for(const id of ['sensor-group','sensor-sort','sensor-window'])$(id).onchange=()=>{if(latest)drawSensors(latest)};
 $('sensor-pause').onclick=()=>{sensorPaused=!sensorPaused;sensorFrozen=sensorPaused?{now:Date.now(),rows:sensorRows.map(r=>({...r})),history:new Map([...sensorHistory].map(([id,series])=>[id,series.map(p=>({...p}))]))}:null;$('sensor-pause').textContent=sensorPaused?'Resume view':'Pause view';if(latest)drawSensors(latest)};
 $('sensor-export').onclick=()=>{const view=sensorPaused&&sensorFrozen?sensorFrozen:{now:Date.now(),rows:sensorRows,history:sensorHistory};const blob=new Blob([JSON.stringify({schema:'deus-task-manager/sensor-export/v3',captured_at:new Date(view.now).toISOString(),paused:sensorPaused,rows:view.rows,history:Object.fromEntries(view.history),qualification:'Distinct numeric source samples retained in this browser; no hardware safety guarantee'},null,2)],{type:'application/json'});const a=document.createElement('a'),url=URL.createObjectURL(blob);a.href=url;a.download='deus-sensors-'+new Date(view.now).toISOString().replace(/[:.]/g,'-')+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)};
}
function fabricCounts(rows){return Array.isArray(rows)&&rows.length?rows.map(r=>r.status+': '+r.count).join(' · '):'No records'}
function fabricEpoch(t){return perfNumber(t)?new Date(t*1000).toLocaleString():'Unavailable'}
// R6: task/run identities, observed artifact bytes and native receipt metadata.
// Source paths, message bodies and private transcripts never enter this view.
function r6State(value){return typeof value==='string'?value.replaceAll('_',' ').toLowerCase():'unavailable'}
function r6ReceiptText(value){
 const r=value||{};
 if(r.state==='MATCHED_NATIVE_RECORDED_RECEIPT')return 'Native recorded receipt'+(r.decision?' · '+r.decision:'');
 if(r.state==='UNBOUND_RECORD')return 'Unbound record · not linked to this run';
 return 'No native receipt recorded';
}
function r6VerificationText(value){
 const r=value||{};
 if(r.state==='RECORDED_BOUND_EVENT')return 'Bound native event'+(r.classification?' · '+r.classification:'');
 if(r.state==='UNBOUND_RECORD')return 'Unbound record · not linked to this run';
 return 'No native verification event recorded';
}
function r6ArtifactText(a){
 return ({MATCH:'Hash matches pinned version',MISMATCH:'Hash differs from pinned version',UNPINNED:'Observed bytes · no pinned hash',MISSING:'File missing',OUTSIDE_SCOPE:'Outside observer scope',INVALID_REFERENCE:'Invalid reference',BUSY_OR_DENIED:'File busy or access denied',CHANGED:'File changed during check',TOO_LARGE:'File exceeds observer size limit',BUDGET_EXCEEDED:'Not checked in this sample'})[a?.status]||'Unavailable';
}
function r6ArtifactLinkText(state){
 return ({RUN_AND_COMPLETION_EVENT:'Run metadata and completion event agree',RUN_METADATA_ONLY:'Run metadata only · no completion event link',COMPLETION_EVENT_ONLY:'Completion event only · no run metadata link',REFERENCE_CONFLICT:'Reference conflict · native sources disagree',NO_ARTIFACT_REFERENCES:'No artifact references',METADATA_UNAVAILABLE:'Run metadata unavailable · references cannot be established'})[state]||'Unavailable';
}
function r6Fields(parent,fields){
 const dl=node('dl','','r6-fields');
 for(const [label,value] of fields)dl.append(node('dt',label),node('dd',String(value??'Unavailable')));
 parent.append(dl);
}
function r6Stage(parent,label,value,state,details=[]){
 const section=node('section','','r6-stage');section.dataset.stage=state||'NOT_RECORDED';
 section.append(node('h5',label),node('p',value,'r6-stage-value'));
 if(details.length)r6Fields(section,details);
 parent.append(section);return section;
}
function drawR6Results(p,body,add){
 const provider=p.work_results,data=extUsable(provider),section=node('section','','panel inv-card r6-results');section.id='r6-results';
 section.append(node('h3','Result evidence'),node('p',extSource(provider),'note'));
 if(!data){
  r6Fields(section,[['Source state',extStatus(provider)],['Reason',provider?.reason||'No current result evidence available']]);
  section.append(node('p','This source does not currently support task, artifact or acceptance claims. Other Fabric sources retain their own status.','note'));
  body.append(section);return;
 }
 const coverage=data.coverage||{},summary=node('div','','r6-summary');
 const values=[['Native runs shown',invValue(coverage.selected_runs)+' / '+invValue(coverage.latest_runs_total)],['Artifact references',invValue(coverage.artifact_references)],['Current hash matches',invValue(coverage.hash_matches)],['Hash mismatches',invValue(coverage.hash_mismatches)],['Native review receipts',invValue(coverage.native_review_receipts)],['Native parent receipts',invValue(coverage.native_parent_receipts)]];
 for(const [label,value] of values){const el=node('div','','inv-reading');el.append(node('span',label,'note'),node('strong',value));summary.append(el)}
 section.append(summary,node('p','Active runs and latest runs recorded within '+invValue(data.window_hours)+' hours'+(data.truncated?' · display limited':'')+'. File hashes verify the observed bytes. Native event and receipt records do not independently authenticate review or prove portfolio completion.','note'));
 const list=node('div','','r6-run-list');
 for(const run of data.runs||[]){
  const card=node('article','','r6-run');card.dataset.runId=String(run.run_id);card.dataset.taskRef=run.task_ref||'';card.dataset.artifactLinkState=run.artifact_link_state||'UNAVAILABLE';
  card.append(node('h4','Run '+invValue(run.run_id)+' · '+invValue(run.task_ref)));
  r6Fields(card,[['Task / run state',invValue(run.task_state)+' / '+invValue(run.run_state)],['Outcome',invValue(run.outcome)],['Started / ended',fabricEpoch(run.started_at_epoch)+' / '+fabricEpoch(run.ended_at_epoch)]]);
  const stages=node('div','','r6-stages'),admission=run.admission||{};
  const assignment=r6Stage(stages,'Assignment',run.assignment_state==='NATIVE_TASK_RUN'?'Native task/run record':'Assignment unavailable',run.assignment_state,[['Task reference',invValue(run.task_ref)],['Run ID',invValue(run.run_id)]]);
  assignment.dataset.evidenceKind='assignment';
  const admissionText=admission.state==='EXACT_NATIVE_JOIN'?'Exact native admission link':admission.state==='CONFLICT'?'Conflicting admission records':admission.state==='MISSING'?'No matching native admission':'Admission unavailable';
  const admissionCard=r6Stage(stages,'Admission',admissionText,admission.state,[['Recorded state',invValue(admission.recorded_state)],['Admission outcome',invValue(admission.outcome)],['Sequence',invValue(admission.sequence)],['Admission / session',invValue(admission.admission_ref)+' / '+invValue(admission.session_ref)]]);admissionCard.dataset.evidenceKind='admission';
  const verification=run.verification||{},review=run.review||{},supervisor=run.supervisor||{};
  const verificationCard=r6Stage(stages,'Verification',r6VerificationText(verification),verification.state,[['Event reference',invValue(verification.event_ref)],['Phase',invValue(verification.phase)],['Recorded',fabricEpoch(verification.recorded_at_epoch)]]);verificationCard.dataset.evidenceKind='verification';
  if(verification.manifest_sha256){const line=node('p','','r6-hash');line.append(node('span','Manifest SHA-256','note'),node('code',verification.manifest_sha256));verificationCard.append(line)}
  const reviewCard=r6Stage(stages,'Reviewer receipt',r6ReceiptText(review),review.state,[['Event / session',invValue(review.event_ref)+' / '+invValue(review.session_ref)],['Recorded',fabricEpoch(review.recorded_at_epoch)]]);reviewCard.dataset.evidenceKind='review';
  const parentCard=r6Stage(stages,'Parent receipt',r6ReceiptText(supervisor),supervisor.state,[['Event / session',invValue(supervisor.event_ref)+' / '+invValue(supervisor.session_ref)],['Recorded',fabricEpoch(supervisor.recorded_at_epoch)]]);parentCard.dataset.evidenceKind='supervisor';
  card.append(stages);
  const artifacts=node('section','','r6-artifacts');artifacts.append(node('h5','Artifact checks'));
  r6Fields(artifacts,[['Artifact references',r6ArtifactLinkText(run.artifact_link_state)]]);
  if(run.artifacts_truncated===true)artifacts.append(node('p','Artifact list limited · additional references were not shown or checked in this sample.','note r6-artifact-limit'));
  if(!(run.artifacts||[]).length)artifacts.append(node('p',run.artifact_link_state==='METADATA_UNAVAILABLE'?'No usable artifact references in this sample.':'No artifact references recorded for this run.','note'));
  for(const a of run.artifacts||[]){
   const item=node('section','','r6-artifact');item.dataset.artifactStatus=a.status||'UNAVAILABLE';item.dataset.artifactRef=a.artifact_ref||'';
   item.append(node('h6',invValue(a.role)+' · '+invValue(a.artifact_ref)),node('strong',r6ArtifactText(a),'r6-artifact-status'));
   for(const [label,value] of [['Pinned SHA-256',a.expected_sha256],['Observed SHA-256',a.observed_sha256]]){const line=node('p','','r6-hash');line.append(node('span',label,'note'),node('code',value||'Not available'));item.append(line)}
   item.append(node('p','Size '+invValue(a.size_bytes,'bytes')+' · checked '+invValue(a.checked_at),'note'));artifacts.append(item);
  }
  card.append(artifacts,node('p','Overall completion: '+(run.completion_assessment==='NOT_ASSERTED'?'Not asserted':'Unqualified')+'. Native task state, a matching file hash and recorded review are separate observations.','note'));
  list.append(card);
 }
 if(!(data.runs||[]).length)list.append(node('p','No qualifying native runs in this source window.','note'));
 section.append(list,node('p',data.qualification||'Read-only native evidence projection.','note'));body.append(section);
}
function initR6Results(){
 const button=node('button','Result evidence');button.type='button';button.id='r6-results-jump';
 button.onclick=()=>{const target=$('r6-results'),scroll=document.querySelector('.fabric-scroll');if(target&&scroll){r9FabricReveal(target);scroll.scrollTop+=target.getBoundingClientRect().top-scroll.getBoundingClientRect().top}};
 $('fabric-page').querySelector('.page-heading').append(button);
}

// R5 live source projections. Never equate a peer's receipt with execution.
function r5Signature(p){return p?[p.status,p.sampled_at,extStatus(p),p.reason||'']:null}
let fabricBodySignature='';
function r5CacheBytes(v){return perfNumber(v)?v>=1048576?perfFmt(v/1048576,'MiB',1):perfFmt(v/1024,'KiB',1):invUnknown}

function r5RunnerCards(p,add){
 const v=extUsable(p.runner_process),runner=extUsable(p.runner);
 if(!v){add('Runner process accounting',[['State','Unavailable']],p.runner_process);return}
 const match=runner?.runner_ref&&v.runner_ref===runner.runner_ref;
 add('Verified runner process accounting',[['Process PID',invValue(v.process_pid)],['Runner reference',invValue(v.runner_ref)],['Matches current runner observation',match?'Yes · same native process identity':'Not currently joined'],['Engine query',invValue(v.engine_query_status)],['Out-of-range engine samples',invValue(v.invalid_engine_samples)]],p.runner_process,v.qualification);
 for(const m of v.memory||[])add('Runner WDDM allocation · '+m.adapter_ref.slice(0,8),[
  ['Dedicated usage',invBytes(m.dedicated_usage_bytes)],['Shared usage',invBytes(m.shared_usage_bytes)],['Total committed',invBytes(m.total_committed_bytes)],['Local usage',invBytes(m.local_usage_bytes)],['Nonlocal usage',invBytes(m.nonlocal_usage_bytes)]
 ],p.runner_process,'Process allocation, not model-weight residency. Shared memory is not evidence of a CPU inference model.');
 for(const r of v.nonzero_engine_records||[])add('Runner engine · '+r.engine_type+' '+r.engine_index,[['Adapter reference',r.adapter_ref],['Utilization',perfNumber(r.utilization_percent)?perfPct(r.utilization_percent):'Unavailable'],['Status',r.status],['Invalid raw counter',invValue(r.raw_out_of_range_value)]],p.runner_process,'Individual WDDM counter only; engines are not summed or clamped.');
}
function drawR5Evidence(p,body,add){
 const b=extUsable(p.broker_evidence),disp=extUsable(p.device_evidence);
 if(b){
  const rows=b.peers||[],c=node('section','','panel inv-card r5-live-workforce');c.id='r5-live-workforce';
  c.append(node('h3','Live workforce · broker evidence'),node('p',extSource(p.broker_evidence),'note'));
  const summary=node('div','','fabric-workforce-summary');
  const sum=(f)=>rows.reduce((a,r)=>a+(f(r)||0),0);
  for(const [label,value] of [['Registered peers',rows.filter(r=>r.registered===true).length+' / '+b.expected_peer_count],['Recent authenticated contact',rows.filter(r=>r.presence_state==='recent_authenticated_contact').length],['Result messages · 24h',sum(r=>r.outbound_24h?.results)],['Matched review acceptances · 24h',sum(r=>r.outbound_24h?.accepted_results)],['Unacknowledged inbound · 24h',sum(r=>r.inbound_24h?.queued)],['Execution / artifact proof','Not asserted']]){
   const el=node('div','','inv-reading');el.append(node('span',label,'note'),node('strong',String(value)));summary.append(el)
  }
  c.append(summary);
  const grid=node('div','','r5-peer-grid');
  for(const r of rows){
   const v=r.latest_result,el=node('section','','r5-peer');
   el.append(node('h4',r.peer_id.replace('gpt-peer','Peer ').replace('hermes-local-coordinator','Hermes coordinator')),
     node('p',r.presence_state==='recent_authenticated_contact'?'Recent authenticated contact':'Offline or unobserved','note'),
     node('p','Contact '+fabricEpoch(r.last_contact_epoch),'note'));
   const table=node('dl','','r5-peer-readings');
   const lines=[['Received / queued · 24h',invValue(r.inbound_24h?.received)+' / '+invValue(r.inbound_24h?.queued)],['Processing declarations',invValue(r.inbound_24h?.processing)],['Result messages · 24h',invValue(r.outbound_24h?.results)],['Accepted review receipts · 24h',invValue(r.outbound_24h?.accepted_results)],['Latest result review',v?invValue(v.review_state)+(v.matched_acceptance_receipt?' · matched receipt':''):'No result record'],['Latest result delivery / process',v?invValue(v.delivery_state)+' / '+invValue(v.process_state):invUnknown],['Artifact references in result',invValue(v?.artifact_reference_count)],['Last result',v?fabricEpoch(v.sent_at_epoch):invUnknown]];
   for(const [label,value] of lines)table.append(node('dt',label),node('dd',value));el.append(table);grid.append(el)
  }
  c.append(grid,node('p',b.qualification,'note'));body.append(c)
 }else{
  const c=invCard('Live workforce · broker evidence',[['State','Unavailable'],['Reason',p.broker_evidence?.reason||invUnknown]],extSource(p.broker_evidence),'No execution or review inference from unavailable source.');c.id='r5-live-workforce';body.append(c)
 }
 if(disp){
  for(const d of disp.devices||[])add('Live device record · '+d.device_id,[['Recorded grant','Enabled in native ledger'],['Observed online',r4Flag(d.observed_online,'Online','Offline')],['Administrative hold',r4Flag(d.administrative_hold,'Latched','Clear')],['Effective online (recorded)',r4Flag(d.effective_online,'Online','Offline')],['Stop',r4Flag(d.stop_latched,'LATCHED','Clear')],['Configured logical lanes',invValue(d.logical_concurrency)],['Remote heartbeat age',invValue(d.remote_heartbeat_age_seconds,'s')],['Owner job states',Object.entries(d.owner_job_states||{}).map(([k,v])=>k+': '+v).join(' · ')||'No records']],p.device_evidence,disp.qualification);
  add('Owner dispatcher job records',[['Nonterminal records',(disp.owner_nonterminal_jobs||[]).length+(disp.truncated?'+':'')]],p.device_evidence,disp.qualification);
  for(const j of disp.owner_nonterminal_jobs||[])add('Job '+j.job_ref,[['Device',invValue(j.device_id)],['Work class',invValue(j.work_class)],['Recorded state',j.recorded_state],['Lifecycle',j.lifecycle],['Submitted',fabricEpoch(j.submitted_at_epoch)],['Start record',fabricEpoch(j.started_at_epoch)]],p.device_evidence)
 }else add('Live device records',[['State','Unavailable'],['Reason',p.device_evidence?.reason||invUnknown]],p.device_evidence);
 r5RunnerCards(p,add)
}

// R4 live native observers and time-scoped connector receipts.
// All data enters through the existing cached status API, not browser requests
// to the runner, cloud, Command Center or remote machines.
function r4Flag(v,yes='Yes',no='No'){return v===true?yes:v===false?no:'Unavailable'}
function r4Snapshot(p){return p?.status==='SNAPSHOT'&&p.data&&Number.isFinite(Date.parse(p.sampled_at))?p.data:null}
function r4SnapshotLabel(p){return r4Snapshot(p)?(p.source||'Connector receipt')+' · captured '+p.sampled_at+' · '+extAge(p)+' · NOT LIVE':extSource(p)}
function r4Rate(s){return perfNumber(s?.observed_decode_tps)?perfFmt(s.observed_decode_tps,'tokens/s',2):'Unavailable'}
function r4AddMetrics(metrics,p){
 const cc=extUsable(p.command_center),runner=extUsable(p.runner),slots=runner?.slots||[];
 const single=slots.length===1?slots[0]:null;
 const data=[['CC work lanes',cc?cc.active_execution+' / '+cc.global_slots:'Unavailable',cc?cc.reserved_work_slots+' reserved · '+cc.queued+' queued':'Native dispatcher'],
 ['Runner decode',single?r4Rate(single):slots.length?slots.length+' slots':'Unavailable',single?single.rate_state.replaceAll('_',' ').toLowerCase():'Matched native slot progress']];
 for(const [label,value,sub] of data){
  const c=node('div','','panel fabric-metric');c.append(node('span',label,'note'),node('strong',value),node('span',sub,'note'));metrics.append(c)
 }
}
function drawR4Fabric(p,body,add){
 const cc=extUsable(p.command_center),runner=extUsable(p.runner);
 if(cc){
  add('Command Center dispatcher',[
   ['Native logical work lanes',invValue(cc.global_slots)],['Started work executions',invValue(cc.active_execution)],
   ['Reserved work lanes',invValue(cc.reserved_work_slots)],['Reserved, awaiting executor start',invValue(cc.awaiting_executor_start)],['Queued jobs',invValue(cc.queued)],
   ['Ledger states',Object.entries(cc.states||{}).map(([k,v])=>k+': '+v).join(' · ')||'No records'],
   ['Dispatcher running',r4Flag(cc.dispatcher_running)],['Global Stop',r4Flag(cc.stops?.global,'LATCHED','Clear')],['Owner actor Stop',r4Flag(cc.stops?.owner_actor,'LATCHED','Clear')],
   ['Local parity',invValue(cc.local_parity_state)],['Local Stop',r4Flag(cc.local_stop_latched,'LATCHED','Clear')],
   ['Service instance / version',invValue(cc.instance_ref)+' / '+invValue(cc.service_version)]
  ],p.command_center,cc.qualification);
  if(cc.active_by_device_class?.length)add('Started work by device and class',cc.active_by_device_class.map(r=>[r.device_id+' / '+r.work_class,invValue(r.active)]),p.command_center,'Actual started dispatcher work; not inference or model placement.');
 }else add('Command Center dispatcher',[['State','Unavailable'],['Command Center reservations','Not connected to this dashboard / unavailable']],p.command_center);
 if(runner){
  if(!runner.slots?.length)add('Native runner',[['State','No qualified slot records']],p.runner,runner.qualification);
  for(const slot of runner.slots||[])add('Native runner · slot '+slot.slot_id,[
   ['Runner identity',invValue(runner.runner_ref)],['Task reference',invValue(slot.task_ref)],['Processing',r4Flag(slot.is_processing)],
   ['Context capacity',invValue(slot.context_capacity,'tokens')],['Decoded counter',invValue(slot.decoded_tokens,'tokens')],
   ['Matched interval',invValue(slot.interval_seconds,'s')],['Decoded advance',invValue(slot.decoded_delta,'tokens')],
   ['Observed decode progress',r4Rate(slot)],['Rate state',invValue(slot.rate_state)]
  ],p.runner,runner.qualification);
 }else add('Native runner',[['Observed decode progress','Unavailable'],['Raw inference throughput','Not acquired']],p.runner,'Requires a qualified same-process, same-task slot counter interval.');
 const devices=r4Snapshot(p.cc_devices);
 if(devices){
  body.append(invCard('Device inventory receipt',(devices.devices||[]).map(r=>[r.device_id,
   r4Flag(r.online_at_capture,'Online at capture','Offline at capture')+' · '+invValue(r.logical_concurrency_at_capture,'logical lanes')+' · hold '+r4Flag(r.administrative_hold_at_capture,'latched','clear')+' · Stop '+r4Flag(r.stop_latched_at_capture,'latched','clear')]),r4SnapshotLabel(p.cc_devices),devices.qualification))
 }else add('Device inventory receipt',[['State','No connector receipt']],p.cc_devices);
 const wf=r4Snapshot(p.gpt_workforce);
 if(wf){
  const c=node('section','','panel inv-card fabric-workforce');c.append(node('h3','GPT workforce · last connector observation'),node('p',r4SnapshotLabel(p.gpt_workforce),'note'));
  const rows=wf.peers||[],summary=node('div','','fabric-workforce-summary');
  for(const [label,value] of [['Registered at capture',rows.filter(r=>r.registered_at_capture===true).length+' / '+wf.expected_peers],['Enabled schedules at capture',rows.filter(r=>r.schedule_enabled_at_capture===true).length+' / '+wf.expected_peers],['Last recorded completed',String(rows.filter(r=>r.last_run_status_at_capture==='completed').length)]]){const el=node('div','','inv-reading');el.append(node('span',label,'note'),node('strong',value));summary.append(el)}
  c.append(summary);
  const wrap=node('div','','fabric-workforce-wrap'),table=node('table','','fabric-workforce-table'),head=node('thead',''),h=node('tr','');
  for(const label of ['Peer','Schedule at capture','Last recorded run','Run times','Contact at capture'])h.append(node('th',label));
  head.append(h);table.append(head);const tb=node('tbody','');
  for(const r of rows){
   const tr=node('tr',''),times=node('td',''),run=node('td','');
   run.append(node('strong',invValue(r.last_run_status_at_capture)),node('div',invValue(r.run_surface)+' · '+invValue(r.run_ref),'note'));
   times.append(node('div','Start '+invValue(r.last_started_at)),node('div','End '+invValue(r.last_completed_at),'note'));
   tr.append(node('td',r.peer_id.replace('gpt-peer','Peer ')),node('td',r4Flag(r.schedule_enabled_at_capture,'Enabled','Paused')),run,times,node('td',invValue(r.presence_at_capture).replaceAll('_',' ')));tb.append(tr)
  }
  table.append(tb);wrap.append(table);c.append(wrap,node('p',wf.qualification,'note'));body.append(c);
 }else add('GPT workforce receipt',[['Cloud worker activity','Not connected to this dashboard / no connector receipt']],p.gpt_workforce);
 body.append(invCard('Observation boundaries',[['True per-request eval_duration','Not acquired'],['Cloud peer live execution','Not asserted'],['Device/model scheduling','Read-only · no dispatch'],['Cloud receipt refresh','Only a new authorized connector observation']], 'Read-only integration','Native runner rate is measured counter advance over an interval. No new authentication, paid API, task scheduler or inference request is used.'));
}

// R9 Fabric presentation only: existing evidence nodes and source gates are retained.
const r9FabricExpanded=new Set();
function r9FabricRemember(body){
 const groups=[...body.querySelectorAll(':scope > details[data-fabric-group]')];
 for(const group of groups){if(group.open)r9FabricExpanded.add(group.dataset.fabricGroup);else r9FabricExpanded.delete(group.dataset.fabricGroup)}
 const focused=document.activeElement?.closest?.('details[data-fabric-group]');
 return {open:new Set(r9FabricExpanded),focus:focused&&body.contains(focused)?focused.dataset.fabricGroup:null}
}
function r9FabricGroup(provider,p){
 for(const key of ['models','topology','runner_process'])if(provider&&provider===p[key])return 'resources';
 for(const key of ['admissions','kanban','cron','command_center','runner'])if(provider&&provider===p[key])return 'work';
 for(const key of ['broker_evidence','device_evidence'])if(provider&&provider===p[key])return 'workforce';
 return 'receipts'
}
function r9FabricReveal(target){
 for(let parent=target?.parentElement;parent;parent=parent.parentElement)if(parent.tagName==='DETAILS')parent.open=true
}
function r9FabricOverview(p){
 const section=node('section','','panel r9-fabric-overview');section.id='r9-fabric-overview';
 section.append(node('h3','Current work'));
 const cc=extUsable(p.command_center),devices=extUsable(p.device_evidence),tasks=extUsable(p.kanban);
 const states=node('div','','r9-fabric-state');
 const state=(label,value,alert)=>{const el=node('span','',alert?'r9-fabric-alert':'r9-fabric-state-item');el.append(node('span',label+': '),node('strong',value));states.append(el)};
 for(const [label,value] of [['Global Stop',cc?.stops?.global],['Owner Stop',cc?.stops?.owner_actor],['Local Stop',cc?.local_stop_latched]]){
  state(label,cc?r4Flag(value,'Latched','Clear'):extStatus(p.command_center),value===true||!cc||typeof value!=='boolean')
 }
 if(cc)state('Dispatcher',r4Flag(cc.dispatcher_running,'Running','Stopped'),cc.dispatcher_running!==true);
 if(devices){
  for(const d of devices.devices||[]){
   const held=d.administrative_hold===true,stopped=d.stop_latched===true;
   const value=[r4Flag(d.effective_online,'Recorded online','Recorded offline'),'Stop '+r4Flag(d.stop_latched,'latched','clear'),'hold '+r4Flag(d.administrative_hold,'latched','clear')].join(' · ');
   state(d.device_id||'Device',value,held||stopped||d.effective_online!==true||typeof d.administrative_hold!=='boolean'||typeof d.stop_latched!=='boolean')
  }
  if(!(devices.devices||[]).length)state('Devices','No device records',true);
 }else state('Devices',extStatus(p.device_evidence),true);
 section.append(states);
 if(tasks){
  const rows=tasks.worker_records||[],current=rows.filter(task=>task.recorded_state==='running'&&task.run_state==='running'&&Number.isInteger(task.run_id));
  if(current.length){
   const list=node('ul','','r9-fabric-work-list');
   for(const task of current){
    const item=node('li',''),name=node('strong','Task '+invValue(task.task_ref));
    name.title='Full task reference: '+invValue(task.task_ref);
    const run='Run '+task.run_id+' · recorded running';
    const processLabel={PROCESS_PRESENT:'Process present',IDENTITY_UNVERIFIED:'Process identity unverified',PROCESS_ABSENT:'Process not present',NO_CURRENT_VERIFIED_RUN:'No verified current run'}[task.process_identity]||invValue(task.process_identity).replaceAll('_',' ');
    const process=processLabel+(perfNumber(task.heartbeat_age_seconds)?' · heartbeat '+perfFmt(task.heartbeat_age_seconds,'s',1):'');
    item.append(name,node('span',run),node('span',process,task.process_identity==='PROCESS_PRESENT'?'note':'note r9-fabric-alert'));list.append(item)
   }
   section.append(list)
  }else section.append(node('p','No current run records in this Kanban sample.','note'));
  const other=rows.filter(task=>!current.includes(task)),counts=new Map();
  for(const task of other){const label=task.recorded_state||'unclassified';counts.set(label,(counts.get(label)||0)+1)}
  if(other.length)section.append(node('p','Other sampled task records: '+[...counts].map(([label,count])=>count+' '+label).join(' · ')+'. Full records are in Work details.','note'));
  if(tasks.truncated)section.append(node('p','This sample is limited; additional records may exist.','note'));
  section.append(node('p','Recorded task and process observations. Result verification and acceptance remain separate.','note'));
 }else section.append(node('p','Task observer '+extStatus(p.kanban)+(p.kanban?.reason?' · '+p.kanban.reason:''),'note'));
 return section
}
function r9FabricArrange(body,p,state){
 const cards=[...body.children];
 const definitions=[
  ['work','Work details','Tasks, admissions, native runner and dispatcher'],
  ['resources','Models & resources','Residency, processor layout and process accounting'],
  ['workforce','Live workforce & devices','Peer contact, delivery and device records'],
  ['results','Result evidence','Artifacts, hashes, verification and acceptance'],
  ['receipts','Receipts & source details','Historical connector observations and limits']
 ];
 body.replaceChildren(r9FabricOverview(p));
 const sections=new Map();
 for(const [key,title,note] of definitions){
  const fold=node('details','','panel r9-fabric-group');fold.dataset.fabricGroup=key;fold.id='r9-fabric-group-'+key;
  const summary=node('summary',''),labels=node('span','','r9-fabric-group-label');
  labels.append(node('strong',title),node('span',note,'note'));summary.append(labels);
  const content=node('div','','inv-grid r9-fabric-group-body');fold.append(summary,content);fold.open=state.open.has(key);
  fold.addEventListener('toggle',()=>{if(fold.open)r9FabricExpanded.add(key);else r9FabricExpanded.delete(key)});
  sections.set(key,{fold,content});body.append(fold)
 }
 for(const card of cards){
  const key=card.id==='r6-results'?'results':card.id==='r5-live-workforce'?'workforce':card.dataset.r9FabricGroup||'receipts';
  (sections.get(key)||sections.get('receipts')).content.append(card)
 }
 for(const {fold,content} of sections.values())if(!content.children.length)fold.remove();
 if(state.focus)sections.get(state.focus)?.fold.querySelector('summary')?.focus({preventScroll:true})
}


function drawFabric(d){
 if(selectedPage!=='fabric')return;
 const h=d.hardware||{},g=h.gpu||{},s=d.system||{},p=d.system?.extended_observer?.providers||{};
 const models=extUsable(p.models),admissions=extUsable(p.admissions),kanban=extUsable(p.kanban),cron=extUsable(p.cron),top=extUsable(p.topology);
 const hOk=perfFresh(h,4000),gOk=g.available===true&&perfFresh(g,20000);
 $('fabric-status').textContent='Local observers · Ollama '+extStatus(p.models)+' · Hermes '+extStatus(p.admissions)+' · Kanban '+extStatus(p.kanban)+' · Cron '+extStatus(p.cron)+' · CC '+extStatus(p.command_center)+' · runner '+extStatus(p.runner)+' · broker '+extStatus(p.broker_evidence)+' · device ledger '+extStatus(p.device_evidence)+' · results '+extStatus(p.work_results)+' · GPT schedule '+(r4Snapshot(p.gpt_workforce)?'receipt only':'no receipt');
 const metrics=$('fabric-metrics');metrics.replaceChildren();
 for(const [label,value,sub] of [['Resident models',models?String(models.resident_count):'Unavailable','Ollama reported'],['GPU usage',perfPct(gOk?g.utilization_percent:null),gOk?gi(g.vram_used_bytes)+' / '+gi(g.vram_total_bytes):'Framebuffer unavailable'],['Host resources',hOk?perfPct(h.cpu_active_percent)+' CPU':'Unavailable',hOk?gi(h.ram_used_bytes)+' / '+gi(h.ram_total_bytes)+' RAM':'RAM unavailable'],['Native admissions',admissions?String(admissions.nonterminal_admissions.length)+(admissions.truncated?'+':''):'Unavailable','Nonterminal records, not execution proof']]){
  const c=node('div','','panel fabric-metric');c.append(node('span',label,'note'),node('strong',value),node('span',sub,'note'));metrics.append(c)
 }
 r4AddMetrics(metrics,p);
 for(const card of metrics.children)card.classList.toggle('r9-metric-muted',!r9Has(card.querySelector('strong')?.textContent));
 const body=$('fabric-body'),scroll=document.querySelector('.fabric-scroll');
 const signature=JSON.stringify(['topology','models','admissions','kanban','cron','command_center','runner','gpt_workforce','cc_devices','broker_evidence','device_evidence','runner_process','work_results'].map(k=>r5Signature(p[k])));
 // Hardware tiles keep updating; rebuild expensive evidence cards only on
 // changed source samples or validity transitions. Preserve user scroll.
 if(signature===fabricBodySignature&&body.children.length)return;
 fabricBodySignature=signature;const priorScroll=scroll?.scrollTop||0,presentation=r9FabricRemember(body);
 body.replaceChildren();const add=(title,fields,provider,qual)=>{const card=invCard(title,fields,extSource(provider),qual);card.dataset.r9FabricGroup=r9FabricGroup(provider,p);body.append(card)};
 if(top)add('Processor fabric',top.classes.map(c=>['Windows efficiency class '+c.efficiency_class,c.physical_cores+' physical cores · '+c.logical_processors+' logical']),p.topology,top.qualification);
 else add('Processor fabric',[['State','Unavailable']],p.topology);
 if(models){
  if(!models.models.length)add('Ollama residency',[['State','No resident models reported']],p.models,models.qualification);
  for(const m of models.models)add(m.name,[['Reported model allocation',invBytes(m.allocated_bytes)],['Reported VRAM allocation',invBytes(m.vram_allocated_bytes)],['Reported non-VRAM allocation',invBytes(m.reported_non_vram_bytes)],['Configured context',invValue(m.configured_context_tokens,'tokens')],['Observed identity',m.model_ref],['Observed runner progress','See native slot below; not model attribution'],['Scheduler reservation','See dispatcher; not model placement']],p.models,models.qualification)
 }else add('Ollama residency',[['State','Unavailable']],p.models);
 if(admissions){
  add('Native admission ledger',[['Recorded states',fabricCounts(admissions.admission_counts)],['Unexpired lease records',invValue(admissions.unexpired_lease_records)]],p.admissions,admissions.qualification);
  for(const a of admissions.nonterminal_admissions)add('Admission '+a.sequence,[['Recorded state',invValue(a.recorded_state)],['Admission / session reference',a.admission_ref+' / '+a.session_ref],['Generation / epoch',invValue(a.generation)+' / '+invValue(a.owner_epoch)],['Session model',invValue(a.model)],['Exact resident model-name match',models?models.models.some(m=>m.name===a.model)?'Yes · not process attribution':'No':'Unknown'],['Last ledger activity',fabricEpoch(a.last_activity_epoch)],['Accounted input / output tokens',invValue(a.input_tokens_accounted)+' / '+invValue(a.output_tokens_accounted)],['Accounted API / tool calls',invValue(a.api_calls_accounted)+' / '+invValue(a.tool_calls_accounted)],['Interval-accounted output rate',invValue(a.accounted_output_tokens_per_second,'tokens/s')]],p.admissions,'Ledger delta includes time between calls and accounting delays. Not raw decode speed; zero does not prove idle.')
 }else add('Native admission ledger',[['State','Unavailable']],p.admissions);
 if(kanban){
  add('Kanban tasks',[['Recorded task states',fabricCounts(kanban.task_counts)],['Observed worker records',String(kanban.worker_records.length)],['Identity-matched processes',String(kanban.worker_records.filter(r=>r.process_identity==='PROCESS_PRESENT').length)]],p.kanban,kanban.qualification);
  for(const a of kanban.worker_records)add('Task '+a.task_ref,[['Recorded state',a.recorded_state],['Current run',invValue(a.run_id)],['Run state',invValue(a.run_state)],['Process identity',a.process_identity],['Heartbeat age at sample',invValue(a.heartbeat_age_seconds,'s')],['Session reference',invValue(a.session_ref)]],p.kanban)
 }else add('Kanban tasks',[['State','Unavailable']],p.kanban);
 if(cron){add('Native cron',[['Unfinalized records',String(cron.unfinalized_records.length)]],p.cron,cron.qualification);for(const a of cron.unfinalized_records)add('Cron '+a.execution_ref,[['Recorded state',a.recorded_state],['Job reference',a.job_ref],['Start',invValue(a.started_at)],['Progress',invValue(a.progress_at)]],p.cron)}
 else add('Native cron',[['State','Unavailable']],p.cron);
 drawR6Results(p,body,add);
 drawR5Evidence(p,body,add);
 drawR4Fabric(p,body,add);
 r9FabricArrange(body,p,presentation);
 if(scroll)scroll.scrollTop=priorScroll;
}
function initR3(){
 initSensorControls();
 const b=node('button','Sensor explorer');b.type='button';b.onclick=()=>selectPage('sensors');$('cooling-page').querySelector('.page-heading').append(b);
 const f=node('button','Fabric View');f.type='button';f.onclick=()=>selectPage('fabric');$('science-page').querySelector('.page-heading').append(f);
 const w=node('button','Live workforce');w.type='button';w.onclick=()=>{const t=$('r5-live-workforce'),s=document.querySelector('.fabric-scroll');if(t&&s){r9FabricReveal(t);s.scrollTop+=t.getBoundingClientRect().top-s.getBoundingClientRect().top}};$('fabric-page').querySelector('.page-heading').append(w);
 initR6Results();
}

// R1: one shared snapshot, no added provider polling or hardware setter.
const perfDetailPages=['cpu','gpu','memory','storage','network','cooling','hardware','sensors','fabric'];
const perfHiddenTabs=['cpu','gpu','memory','storage','network','cooling','fabric','overview'];
const perfPrimary=['performance','processes','apphistory','startup','users','details','services','hardware','sensors','tuning','lighting','workstation','science','evidence','settings'];
function perfText(id,value){$(id).textContent=value??'Unavailable'}
function perfNumber(value){return typeof value==='number'&&Number.isFinite(value)}
function perfFresh(sample,maxAge){const at=Date.parse(sample?.sampled_at);const age=Date.now()-at;return Number.isFinite(at)&&age>=-1000&&age<=maxAge}
function perfAge(sample){const at=Date.parse(sample?.sampled_at);return Number.isFinite(at)?Math.max(0,(Date.now()-at)/1000).toFixed(1)+' s old':'timestamp unavailable'}
function perfFmt(value,unit,digits=1){return perfNumber(value)?value.toFixed(digits)+(unit?' '+unit:''):'Unavailable'}
function perfPct(value){return perfNumber(value)&&value>=0&&value<=100?value.toFixed(1)+'%':'Unavailable'}
function perfRatio(used,total){return perfNumber(used)&&perfNumber(total)&&total>0&&used>=0&&used<=total?used/total*100:null}
function perfMeter(id,value){const el=$(id);el.hidden=!perfNumber(value);if(!el.hidden)el.value=value;else el.removeAttribute('value')}
function perfSpark(id,history,key,color){
 const c=$(id);if(!c)return;const w=c.clientWidth,h=c.clientHeight;if(!w||!h)return;
 const ratio=devicePixelRatio||1,rw=Math.round(w*ratio),rh=Math.round(h*ratio);if(c.width!==rw||c.height!==rh){c.width=rw;c.height=rh}
 const x=c.getContext('2d');x.setTransform(ratio,0,0,ratio,0,0);x.clearRect(0,0,w,h);
 const end=Date.parse(history[history.length-1]?.at);if(!Number.isFinite(end))return;
 const segs=[];let cur=[],last=null;
 for(const row of history){const at=Date.parse(row.at),v=row[key];if(!Number.isFinite(at)||!perfNumber(v)||at<end-60000||v<0||v>100){if(cur.length){segs.push(cur);cur=[]}last=null;continue}const xx=(at-end+60000)/60000*w,yy=(1-v/100)*(h-3)+1.5;if(last!==null&&at-last>15000){if(cur.length)segs.push(cur);cur=[]}cur.push([xx,yy]);last=at}
 if(cur.length)segs.push(cur);
 const grad=x.createLinearGradient(0,0,0,h);grad.addColorStop(0,hexAlpha(color,0.28));grad.addColorStop(1,hexAlpha(color,0.02));
 x.fillStyle=grad;
 for(const seg of segs){if(seg.length<2)continue;x.beginPath();x.moveTo(seg[0][0],h);seg.forEach(([px,py])=>x.lineTo(px,py));x.lineTo(seg[seg.length-1][0],h);x.closePath();x.fill()}
 x.strokeStyle=color;x.lineWidth=1.5;
 for(const seg of segs){if(seg.length===1){x.fillStyle=color;x.fillRect(seg[0][0]-1,seg[0][1]-1,2,2);continue}x.beginPath();seg.forEach(([px,py],i)=>i?x.lineTo(px,py):x.moveTo(px,py));x.stroke()}
}
let perfDiskKey='',perfDiskRows=[];
function perfDrawDisks(s,fresh){
 const disks=Array.isArray(s.disk_io)?s.disk_io.filter(d=>d?.key):[];
 const sig=JSON.stringify(disks.map(d=>[d.key,d.index,d.model,d.volumes]));
 if(sig!==perfDiskKey){
  perfDiskKey=sig;perfDiskRows=[];$('perf-disks').replaceChildren();
  disks.forEach(d=>{const button=node('button','','resource');button.type='button';button.dataset.detail='storage';const title=node('strong','Disk '+(d.index??'?')+' · '+((d.volumes||[]).join(' ')||d.key||'Unmapped'));title.title=String(d.model||'Mapping unavailable');const cap=node('span',''),io=node('span','');button.append(title,cap,io);button.onclick=()=>selectPage('storage');$('perf-disks').append(button);perfDiskRows.push({key:d.key,cap,io})})
 }
 perfDiskRows.forEach(r=>{
  const disk=disks.find(d=>d.key===r.key);if(!disk)return;
  const mapped=(disk.volumes||[]).map(letter=>{const v=(s.drives||[]).find(x=>String(x.mount).replace(/[\\/]+$/,'').toUpperCase()===String(letter).toUpperCase());return String(letter)+' '+(v&&fresh?gi(v.used)+' / '+gi(v.total):'capacity unavailable')});
  r.cap.textContent=mapped.join(' · ')||'No verified volume mapping';
  r.io.textContent=fresh?'R '+rate(disk.read_bps)+' · W '+rate(disk.write_bps):'Throughput unavailable / stale';
 });
 perfText('perf-disk-state',!fresh?'Disk sampler unavailable or stale':!disks.length?'Physical disk counters unavailable':s.disk_inventory?.status==='READY'?'':s.disk_inventory?.error||'Physical mapping unavailable')
}
// R10 Performance CPU views: existing timestamped host telemetry, no acquisition.
let r10CpuExpiryTimer=null;
function r10CpuPercent(value){return typeof value==='number'&&Number.isFinite(value)&&value>=0&&value<=100?value:null}
function r10CpuText(value){const v=r10CpuPercent(value);return v===null?'—':v.toFixed(1)+'%'}
function r10CpuWindow(h,now=Date.now()){
 const cadence=h?.refresh_policy?.CPU_RAM_process_seconds;
 const gapMs=(typeof cadence==='number'&&Number.isFinite(cadence)&&cadence>0?cadence*1000:1000)*1.8+100;
 const points=[];let previous=null;
 for(const sample of Array.isArray(h?.history)?h.history:[]){
  const at=Date.parse(sample?.at);
  if(!Number.isFinite(at)||at<now-60000||at>now){previous=null;continue}
  if(previous!==null&&at<=previous){previous=null;points.push({at,breakBefore:true,sample:null});continue}
  points.push({at,breakBefore:previous===null||at-previous>gapMs,sample});previous=at;
 }
 return {now,points}
}
function r10CpuSeries(windowData,index,count,key){
 let previousAvailable=false,lastCountChange=-1;
 if(index!==null)windowData.points.forEach((point,i)=>{if(Array.isArray(point.sample?.logical_cpus)&&point.sample.logical_cpus.length!==count)lastCountChange=i});
 return windowData.points.map((point,position)=>{
  const row=point.sample;
  const core=index===null?null:position>lastCountChange&&Array.isArray(row?.logical_cpus)&&row.logical_cpus.length===count?row.logical_cpus[index]:null;
  const value=r10CpuPercent(index===null?row?.[key==='active'?'cpu_active':'cpu_kernel']:core?.[key]);
  const result={at:point.at,value,breakBefore:point.breakBefore||!previousAvailable};
  previousAvailable=value!==null;return result;
 })
}
function r10PaintCpu(canvas,windowData,index,count,showKernel){
 const width=canvas.clientWidth,height=canvas.clientHeight,ratio=window.devicePixelRatio||1;
 if(width<=0||height<=0)return;
 const rw=Math.round(width*ratio),rh=Math.round(height*ratio);if(canvas.width!==rw||canvas.height!==rh){canvas.width=rw;canvas.height=rh}
 const ctx=canvas.getContext('2d');if(!ctx)return;ctx.setTransform(ratio,0,0,ratio,0,0);ctx.clearRect(0,0,width,height);
 const compact=index!==null,left=compact?2:26,top=compact?3:8,right=width-2,bottom=height-(compact?3:18),plotWidth=Math.max(1,right-left),plotHeight=Math.max(1,bottom-top);
 ctx.strokeStyle='rgba(56,92,132,0.28)';ctx.lineWidth=1;ctx.setLineDash([]);
 for(let i=0;i<=4;i++){const y=Math.floor(top+plotHeight*i/4)+.5;ctx.beginPath();ctx.moveTo(left,y);ctx.lineTo(right,y);ctx.stroke()}
 for(let i=0;i<=6;i++){const x=Math.floor(left+plotWidth*i/6)+.5;ctx.beginPath();ctx.moveTo(x,top);ctx.lineTo(x,bottom);ctx.stroke()}
 if(!compact){ctx.fillStyle='#8fa4c0';ctx.font='10px Consolas, Bahnschrift, sans-serif';ctx.fillText('100',0,top+4);ctx.fillText('0',13,bottom);ctx.fillText('−60 s',left,height-3);ctx.textAlign='right';ctx.fillText('NOW',right,height-3);ctx.textAlign='left'}
 const activeHex=getComputedStyle(document.documentElement).getPropertyValue('--cyan').trim()||'#00e5ff';
 const bench=document.body.classList.contains('bench-mode');
 for(const [key,color,dash] of [['active',activeHex,[]],...(showKernel?[['kernel','#ff9e2c',[4,2]]]:[])]){
  const points=r10CpuSeries(windowData,index,count,key);
  const segs=[];let cur=[];
  for(const point of points){
   if(point.value===null){if(cur.length){segs.push(cur);cur=[]}continue}
   const x=left+((point.at-(windowData.now-60000))/60000)*plotWidth,y=bottom-point.value*plotHeight/100;
   if(point.breakBefore&&cur.length){segs.push(cur);cur=[]}
   cur.push([x,y]);
  }
  if(cur.length)segs.push(cur);
  if(key==='active'&&segs.length){
   const grad=ctx.createLinearGradient(0,top,0,bottom);grad.addColorStop(0,hexAlpha(color,compact?0.22:0.28));grad.addColorStop(1,hexAlpha(color,0.01));
   ctx.fillStyle=grad;ctx.setLineDash([]);
   for(const seg of segs){if(seg.length<2)continue;ctx.beginPath();ctx.moveTo(seg[0][0],bottom);seg.forEach(([px,py])=>ctx.lineTo(px,py));ctx.lineTo(seg[seg.length-1][0],bottom);ctx.closePath();ctx.fill()}
  }
  if(!bench&&!compact&&dash.length===0){
   ctx.strokeStyle=hexAlpha(color,0.24);ctx.lineWidth=4.4;ctx.setLineDash([]);
   for(const seg of segs){ctx.beginPath();seg.forEach(([px,py],i)=>i?ctx.lineTo(px,py):ctx.moveTo(px,py));ctx.stroke()}
  }
  ctx.strokeStyle=color;ctx.fillStyle=color;ctx.lineWidth=compact?1.45:1.95;ctx.setLineDash(dash);
  for(const seg of segs){ctx.beginPath();seg.forEach(([px,py],i)=>i?ctx.lineTo(px,py):ctx.moveTo(px,py));ctx.stroke()}
  ctx.setLineDash([]);
  for(let i=0;i<points.length;i++){
   const point=points[i];if(point.value===null)continue;
   const hasPrevious=i>0&&points[i-1].value!==null&&!point.breakBefore;
   const hasNext=i+1<points.length&&points[i+1].value!==null&&!points[i+1].breakBefore;
   if(!hasPrevious&&!hasNext){const x=left+((point.at-(windowData.now-60000))/60000)*plotWidth,y=bottom-point.value*plotHeight/100;ctx.beginPath();ctx.arc(x,y,compact?1.2:1.8,0,Math.PI*2);ctx.fill()}
  }
 }
 ctx.setLineDash([]);
}
function r10CpuCards(grid,count){
 if(grid.children.length===count)return;
 const fragment=document.createDocumentFragment();
 for(let i=0;i<count;i++){
  const card=node('div','','r10-cpu-card');card.setAttribute('role','listitem');
  const header=node('div','','r10-cpu-card-heading'),name=node('span','CPU '+i),active=node('strong','—','r10-cpu-active');
  header.append(name,active);const canvas=node('canvas','');canvas.setAttribute('role','img');canvas.setAttribute('aria-describedby','perf-cpu-definition perf-cpu-state');
  const kernel=node('span','Kernel —','r10-cpu-kernel-value');card.append(header,canvas,kernel);fragment.append(card);
 }
 grid.replaceChildren(fragment);
}
function r10DrawCpuGraphs(h,host){
 const view=$('perf-cpu-view'),toggle=$('perf-cpu-kernel'),grid=$('perf-cpu-grid'),canvas=$('perf-cpu-chart'),pane=$('perf-cpu-pane');
 if(!view||!toggle||!grid||!canvas||!pane)return;
 clearTimeout(r10CpuExpiryTimer);r10CpuExpiryTimer=null;
 const now=Date.now(),logical=view.value==='logical',showKernel=toggle.checked,sourceAt=Date.parse(h?.sampled_at);
 const fresh=host===true&&Number.isFinite(sourceAt)&&now-sourceAt>=-1000&&now-sourceAt<=4000;
 const cores=Array.isArray(h?.logical_cpus)?h.logical_cpus:[],count=cores.length;
 const declared=h?.logical_cpu_count,aligned=Number.isInteger(declared)&&declared===count&&count>0;
 const liveCores=fresh&&aligned;
 const windowData=r10CpuWindow(fresh?h:{},now),visibleWindow=liveCores?windowData:{now,points:[]};
 pane.closest('.perf-charts')?.classList.add('r10-cpu-charts');
 pane.closest('.perf-charts')?.classList.toggle('r10-logical-view',logical&&!pane.hidden);
 canvas.hidden=logical;grid.hidden=!logical;
 $('perf-cpu-kernel-key').hidden=!showKernel;
 const active=fresh?r10CpuPercent(h?.cpu_active_percent):null,kernel=fresh?r10CpuPercent(h?.cpu_kernel_percent):null;
 if(!logical){
  canvas.setAttribute('aria-label','Overall CPU activity '+r10CpuText(active)+(showKernel?', kernel time '+r10CpuText(kernel):'')+'; past 60 seconds, 0 to 100 percent. Activity includes kernel time.');
  r10PaintCpu(canvas,windowData,null,0,showKernel);
 }else{
  r10CpuCards(grid,count);
  for(let i=0;i<count;i++){
   const card=grid.children[i],current=liveCores?cores[i]:null,activeValue=r10CpuPercent(current?.active),kernelValue=r10CpuPercent(current?.kernel),graph=card.querySelector('canvas');
   card.querySelector('.r10-cpu-active').textContent=r10CpuText(activeValue);
   const kernelLabel=card.querySelector('.r10-cpu-kernel-value');kernelLabel.hidden=!showKernel;kernelLabel.textContent='Kernel '+r10CpuText(kernelValue);
   graph.setAttribute('aria-label','CPU '+i+' activity '+r10CpuText(activeValue)+(showKernel?', kernel time '+r10CpuText(kernelValue):'')+'; past 60 seconds, 0 to 100 percent. Activity includes kernel time.');
   r10PaintCpu(graph,visibleWindow,i,count,showKernel);
  }
 }
 const state=$('perf-cpu-state');let status='';
 if(!fresh)status='CPU sample stale or unavailable · graphs cleared.';
 else if(logical&&!aligned)status='Logical processor data unavailable or count changed · awaiting a consistent sample.';
 else{
  const values=logical?cores:[{active,kernel}],missingActive=values.filter(value=>r10CpuPercent(value?.active)===null).length,missingKernel=showKernel?values.filter(value=>r10CpuPercent(value?.kernel)===null).length:0;
  const sampleTime=new Date(sourceAt).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'});
  status=(logical?count+' logical processors · ':'')+'sample '+sampleTime;
  if(missingActive)status+=' · '+missingActive+' activity '+(missingActive===1?'reading':'readings')+' unavailable';
  if(missingKernel)status+=' · '+missingKernel+' kernel '+(missingKernel===1?'reading':'readings')+' unavailable';
  if(logical&&count>64)status+=' · CPU labels are telemetry indices; processor groups are not identified';
  status+=' · gaps indicate missing samples.';
 }
 state.textContent=status;state.classList.toggle('r9-needs-attention',!fresh||(logical&&!aligned));
 if(fresh){clearTimeout(r10CpuExpiryTimer);r10CpuExpiryTimer=setTimeout(()=>{if(latest&&selectedPage==='performance')r10DrawCpuGraphs(latest.hardware,perfFresh(latest.hardware,4000))},Math.max(1,sourceAt+4001-Date.now()));}
}
function initR10CpuGraphs(){
 const view=$('perf-cpu-view'),kernel=$('perf-cpu-kernel');if(!view||!kernel)return;
 const update=()=>{if(latest&&selectedPage==='performance')drawPerformance(latest)};
 view.addEventListener('change',update);kernel.addEventListener('change',update);
 $('perf-cpu-pane').closest('.perf-charts')?.classList.add('r10-cpu-charts');
}

function performanceDialog(button,title,content){
 const box=node('dialog','','perf-details'),bar=node('div','','row'),close=node('button','Close');
 box.setAttribute('aria-label',title);
 button.setAttribute('aria-haspopup','dialog');
 bar.append(node('h2',title),close);box.append(bar,content);document.body.append(box);
 close.onclick=()=>box.close();
 box.addEventListener('click',e=>{if(e.target.closest('[data-detail],[data-rig-jump]'))box.close()});
 button.onclick=()=>{box.showModal();box.scrollTop=0;if(latest)scheduleRender(latest)};
 return box;
}

function initChartLayout(){
 const rail=$('perf-resources'),hardware=node('button','Hardware');
 hardware.id='perf-hardware';$('perf-spec-open').before(hardware);
 rail.open=true;
 performanceDialog(hardware,'Hardware & details',rail);
 const strip=node('div','','perf-strip'),fans=node('button','GPU fans');
 fans.id='perf-go-link';fans.onclick=()=>{
  selectPage('tuning');
  const target=$('gpu-cooling')||$('gpu-manual');
  target?.scrollIntoView({block:'start'});target?.focus({preventScroll:true});
 };
 strip.append($('perf-health'),fans);document.querySelector('.perf-main').append(strip);
 const key='bs.performance.layout.v1',grid=$('perf-cpu-pane').closest('.perf-charts');
 const standard=['cpu','gpu','ram','network'];
 for(const id of standard)$('perf-'+id+'-chart').closest('.chart').dataset.chartKey=id;
 const legend=$('perf-cpu-pane').querySelector('.r10-cpu-legend');
 for(const [i,text] of ['Activity','Kernel time'].entries())legend.children[i].lastChild.textContent=text;
 const group=node('section','','chart disk-group'),header=node('div','','row');
 const drives=node('div','','disk-traces'),storage=node('button','Storage details');
 drives.id='disk-traces';group.dataset.chartKey='disks';group.id='perf-disk-group';
 storage.onclick=()=>selectPage('storage');
 const diskTitle=node('h3','Disk activity');
 diskTitle.id='disk-group-title';group.setAttribute('aria-labelledby',diskTitle.id);
 const sub=node('span','','legend');
 sub.append(node('span','Read','perf-read'),node('span','Write','perf-write'),node('span','60 s · per drive'));
 header.append(diskTitle,sub,storage);
 group.append(header,drives);grid.append(group);
 const stored=deusLoadJson(key,{})||{};
 const safeKeys=values=>Array.isArray(values)?[...new Set(values.filter(v=>typeof v==='string'&&(standard.includes(v)||v==='disks'||/^disk:PhysicalDrive\d+$/i.test(v))))]:[];
 let order=safeKeys(stored.order),hidden=new Set(safeKeys(stored.hidden));
 // Migrate v1 layouts. Place the group at the first drive, keeping drive order and visibility.
 const isDrive=id=>id.startsWith('disk:');
 if(!order.includes('disks')&&order.some(isDrive))order.splice(order.findIndex(isDrive),0,'disks');
 const trigger=node('button','Customize','primary');
 trigger.id='perf-customize';trigger.type='button';trigger.setAttribute('aria-haspopup','dialog');
 $('perf-rig-toggle').before(trigger);
 const dialog=document.createElement('dialog');
 dialog.id='chart-layout';dialog.setAttribute('aria-labelledby','chart-layout-title');
 dialog.innerHTML='<h2 id="chart-layout-title">Customize charts</h2>'+
  '<p class="note">Select charts to show on Performance. Use the arrows to change their order.</p>'+
  '<div class="chart-options"></div><div class="chart-actions">'+
  '<button type="button" data-op="reset">Reset layout</button><button type="button" data-op="cancel">Cancel</button>'+
  '<button type="button" class="primary" data-op="save">Save layout</button></div>';
 document.body.append(dialog);
 const list=dialog.querySelector('.chart-options');
 const empty=node('div','All charts are hidden. Choose Customize to add charts.','panel note');
 empty.hidden=true;grid.after(empty);
 function arranged(parent,reset=false){
  const map=new Map(Array.from(parent.children,el=>[el.dataset.chartKey,el]));
  const rank=id=>standard.includes(id)?standard.indexOf(id):standard.length;
  const defaults=[...map.keys()].sort((a,b)=>rank(a)-rank(b)||a.localeCompare(b,undefined,{numeric:true}));
  const keys=reset?defaults:[...new Set([...order,...defaults])].filter(k=>map.has(k));
  return keys.map(k=>map.get(k));
 }
 function sync(){
  for(const parent of [drives,grid]){
   for(const [i,el] of arranged(parent).entries()){
    el.hidden=hidden.has(el.dataset.chartKey);
    if(el===group)el.hidden||=!drives.querySelector(':scope > :not([hidden])');
    if(parent.children[i]!==el)parent.insertBefore(el,parent.children[i]);
   }
  }
  const shown=[...grid.children].filter(el=>!el.hidden);
  grid.hidden=!shown.length;empty.hidden=!grid.hidden;
  // A full-width disk row splits the layout into independently paired rows.
  let odd=null;
  for(const el of [...shown,null]){
   if(!el||el===group){odd?.classList.add('wide-chart');odd=null;continue}
   el.classList.remove('wide-chart');
   odd=odd?null:el;
  }
  grid.classList.toggle('r10-logical-view',!hidden.has('cpu')&&$('perf-cpu-view').value==='logical');
 }
 window.syncPerformanceLayout=sync;
 sync();
 function updateButtons(container){
  for(const row of container.children){
   row.querySelector('[data-step="-1"]').disabled=!row.previousElementSibling;
   row.querySelector('[data-step="1"]').disabled=!row.nextElementSibling;
  }
 }
 function populate(reset){
  list.replaceChildren();
  for(const parent of [grid,drives]){
   if(parent===drives&&!drives.children.length)continue;
   const container=node('div','','layout-list');
   if(parent===drives)list.append(node('h3','Drives in Disk activity'));
   list.append(container);
   for(const card of arranged(parent,reset)){
   const id=card.dataset.chartKey,name=card.querySelector('h3').textContent;
   const row=node('div','','chart-option'),label=node('label',''),check=document.createElement('input');
   row.dataset.key=id;
   check.type='checkbox';check.checked=reset||!hidden.has(id);
   label.append(check,document.createTextNode(name));row.append(label);
   for(const step of [-1,1]){
    const move=node('button',step<0?'↑':'↓');
    move.type='button';move.dataset.step=String(step);
    move.setAttribute('aria-label','Move '+name+(step<0?' up':' down'));
    move.onclick=()=>{
     const sibling=step<0?row.previousElementSibling:row.nextElementSibling;
     if(!sibling)return;
     if(step<0)container.insertBefore(row,sibling);else container.insertBefore(sibling,row);
     updateButtons(container);
     (move.disabled?check:move).focus();
     row.scrollIntoView({block:'nearest'});
    };
    row.append(move);
   }
   container.append(row);
   }
   updateButtons(container);
  }
 }
 trigger.onclick=()=>{populate(false);dialog.showModal();list.scrollTop=0};
 dialog.querySelector('[data-op="cancel"]').onclick=()=>dialog.close();
 dialog.querySelector('[data-op="reset"]').onclick=()=>populate(true);
 dialog.querySelector('[data-op="save"]').onclick=()=>{
  const rows=[...list.querySelectorAll('.chart-option')];
  const keys=rows.map(row=>row.dataset.key);
  order=[...keys,...order.filter(k=>isDrive(k)&&!keys.includes(k))];
  for(const row of rows){
   if(row.querySelector('input').checked)hidden.delete(row.dataset.key);else hidden.add(row.dataset.key);
  }
  try{localStorage.setItem(key,JSON.stringify({order,hidden:[...hidden]}))}
  catch{trigger.textContent='Customize (session only)'}
  dialog.close();sync();
  if(latest)scheduleRender(latest);
 };
}

function initPerformanceHistory(){
 const grid=$('perf-gpu-chart').closest('.perf-charts');
 for(const [id,name,description] of [
  ['ram','RAM usage','Physical memory used, 0–100%, last 60 seconds'],
  ['network','Network','Receive and transmit rates, last 60 seconds']
 ]){
  const pane=node('section','','chart perf-history'),head=node('div','','row');
  const title=node('h3',name),legend=node('span','','legend'),canvas=node('canvas','');
  title.id='perf-'+id+'-title';legend.id='perf-'+id+'-legend';canvas.id='perf-'+id+'-chart';
  canvas.setAttribute('role','img');canvas.setAttribute('aria-label',description);
  canvas.setAttribute('aria-describedby',legend.id);
  pane.setAttribute('aria-labelledby',title.id);
  head.append(title,legend);pane.append(head,canvas);grid.append(pane);
 }
}

function drawPerformanceHistory(memory,ram,system,fresh){
 perfText('perf-ram-legend',perfPct(ram)+' · 60 s');
 chart('perf-ram-chart',memory,[['ram',cssVar('--c-ram','#ffaa33')]]);
 // The Network detail page reports all interfaces. Only call this graph
 // Wi-Fi when independent wireless counters are actually available.
 const io=system.io||{},wireless=fresh&&io.wifi_count>0;
 const prefix=wireless?'wifi_':'net_',rx=prefix+'recv_bps',tx=prefix+'sent_bps';
 const rows=fresh&&Array.isArray(system.history)?system.history.filter(p=>{
  const age=Date.parse(system.sampled_at)-Date.parse(p.at);
  return age>=0&&age<=60000;
 }):[];
 const peak=Math.max(0,...rows.flatMap(p=>[p[rx],p[tx]]).filter(perfNumber))*8;
 // psutil counters are bytes per second. Plot decimal bits per second
 // with an integer axis and a shared dynamic scale for both traces.
 const [scale,unit]=peak>=1e9?[1e9,'Gb/s']:peak>=1e6?[1e6,'Mb/s']:[1e3,'kb/s'];
 const bits=value=>perfNumber(value)&&value>=0?value*8/scale:null;
 const data=rows.map(p=>({at:p.at,rx:bits(p[rx]),tx:bits(p[tx])}));
 const label=value=>value===null?'—':value.toLocaleString(undefined,{maximumFractionDigits:2});
 const heading=wireless?'Wi-Fi':fresh?'Network · all adapters':'Network';
 perfText('perf-network-title',heading);
 const legend=$('perf-network-legend');
 if(!fresh)legend.textContent='Telemetry unavailable';
 else legend.replaceChildren(node('span','↓ RX '+label(bits(io[rx])),'perf-rx'),
  node('span','↑ TX '+label(bits(io[tx])),'perf-tx'),node('span',unit+' · 60 s'));
 $('perf-network-chart').setAttribute('aria-label',heading+' receive and transmit rates in '+unit+', last 60 seconds');
 chart('perf-network-chart',data,[['rx',cssVar('--c-cpu','#58d5ff')],['tx',cssVar('--c-gpu','#2ef2c8')]],Math.max(4,4*Math.ceil(peak/scale/4)));
}

// Keep each physical drive's layout key independent of drive letters and order.
const perfDiskPanes=new Map();

function drawDiskHistory(system,fresh){
 const active=new Map();
 if(fresh&&Array.isArray(system.disk_io)){
  for(const disk of system.disk_io){
   if(typeof disk?.key==='string'&&/^PhysicalDrive\d+$/i.test(disk.key))active.set(disk.key,disk);
  }
 }
 const grid=$('disk-traces');
 let changed=false;
 // A stale sampler cannot establish that a disk has been removed.
 if(fresh&&Array.isArray(system.disk_io)){
  for(const [key,card] of perfDiskPanes){
   if(active.has(key))continue;
   card.pane.remove();perfDiskPanes.delete(key);changed=true;
  }
 }
 for(const [key,disk] of active){
  if(!perfDiskPanes.has(key)){
   const pane=node('section','','perf-disk-history'),head=node('div','','row');
   const title=node('h3',''),legend=node('span','','legend'),canvas=node('canvas','');
   const id='perf-disk-'+key;
   pane.dataset.chartKey='disk:'+key;
   pane.id=id+'-pane';title.id=id+'-title';legend.id=id+'-legend';canvas.id=id+'-chart';
   pane.setAttribute('aria-labelledby',title.id);
   canvas.setAttribute('role','img');canvas.setAttribute('aria-describedby',legend.id);
   head.append(title,legend);pane.append(head,canvas);grid.append(pane);
   perfDiskPanes.set(key,{pane,title,legend,canvas});changed=true;
  }
  const {title,canvas}=perfDiskPanes.get(key);
  const letters=Array.isArray(disk.volumes)?disk.volumes.join(' '):'';
  title.textContent='Disk '+key.slice('PhysicalDrive'.length)+(letters?' · '+letters:'');
  title.title=disk.model||'Drive model unavailable';
  canvas.setAttribute('aria-label',title.textContent+' read and write throughput, last 60 seconds');
 }
 if(changed)window.syncPerformanceLayout?.();
 const history=fresh&&Array.isArray(system.history)?system.history.filter(sample=>{
  const age=Date.parse(system.sampled_at)-Date.parse(sample?.at);
  return age>=0&&age<=60000;
 }):[];
 const series=[['read',cssVar('--c-cpu','#58d5ff')],['write',cssVar('--c-ram','#ffaa33')]];
 for(const [key,{pane,legend,canvas}] of perfDiskPanes){
  if(pane.hidden||$('perf-disk-group').hidden)continue;
  const disk=active.get(key);
  const valid=v=>perfNumber(v)&&v>=0;
  const samples=disk?history.map(p=>({at:p.at,read:p.disks?.[key]?.read_bps,write:p.disks?.[key]?.write_bps})):[];
  const peak=Math.max(0,...samples.flatMap(p=>[p.read,p.write]).filter(valid));
  const [scale,unit]=peak>=2**30?[2**30,'GiB/s']:peak>=2**20?[2**20,'MiB/s']:[1024,'KiB/s'];
  const value=v=>valid(v)?v/scale:null;
  const label=v=>valid(v)?value(v).toLocaleString(undefined,{maximumFractionDigits:2}):'—';
  if(!disk)legend.textContent='Telemetry unavailable';
  else if(!valid(disk.read_bps)&&!valid(disk.write_bps))legend.textContent='Waiting for disk counters';
  else legend.replaceChildren(node('span','R '+label(disk.read_bps),'perf-read'),
   node('span','W '+label(disk.write_bps),'perf-write'),node('span',unit));
  const rows=samples.map(p=>({at:p.at,read:value(p.read),write:value(p.write)}));
  chart(canvas.id,rows,series,Math.max(4,4*Math.ceil(peak/scale/4)));
 }
}

function drawPerformanceGpuStrip(d){
 const strip=$('perf-gpu-strip');if(!strip)return;
 const gpus=allDetectedGpus(d);
 strip.hidden=!gpus.length;
 if(!gpus.length){strip.replaceChildren();return}
 strip.replaceChildren();
 for(const [i,dev] of gpus.entries()){
  const idx=dev.index??i;
  const fresh=dev.available===true&&perfFresh(dev,20000);
  const btn=node('button','','perf-gpu-card'+(dev.inventory_only?' perf-gpu-other':i===1?' perf-gpu-secondary':''));
  btn.type='button';btn.dataset.gpuIndex=String(idx);if(dev.uuid)btn.dataset.gpuUuid=dev.uuid;
  btn.title=`Inspect GPU ${idx} (${dev.name||'GPU'}) details`;
  btn.onclick=()=>{setGraphOnly(false);selectPage('gpu')};
  const head=node('div','','perf-gpu-card-head');
  head.append(node('strong',`GPU ${idx} · ${dev.name||'GPU'}`),node('span',dev.inventory_only?`WMI · ${(dev.adapter_type||gpuVendorLabel(dev)).toUpperCase()}`:(dev.pstate||'NVML'),'perf-gpu-pill'));
  btn.append(head);
  const stats=node('div','','perf-gpu-card-stats');
  if(dev.inventory_only){
   stats.append(
    node('span',`Vendor: ${gpuVendorLabel(dev)}`),
    node('span',`Driver: ${dev.driver||'Unavailable'}`,'muted'),
    node('span',`Status: ${dev.windows_status||'OK'}`,'muted'),
    node('span',dev.adapter_ram_bytes?`VRAM: ${gi(dev.adapter_ram_bytes)} (WMI)`:'NVML metrics unavailable','muted')
   );
   btn.append(stats);
  }else{
   const vramRatio=fresh?perfRatio(dev.vram_used_bytes,dev.vram_total_bytes):null;
   stats.append(
    node('span',`Util ${fresh?perfPct(dev.utilization_percent):'—'}`),
    node('span',`VRAM ${fresh?gi(dev.vram_used_bytes)+' / '+gi(dev.vram_total_bytes):'—'}`),
    node('span',`Temp ${fresh?perfFmt(dev.temperature_c,'°C',0):'—'}`),
    node('span',`Power ${fresh&&perfNumber(dev.power_w)?perfFmt(dev.power_w,'W',0)+(perfNumber(dev.power_limit_w)?'/'+perfFmt(dev.power_limit_w,'W',0):''):'—'}`),
    node('span',`PCIe ${gpuPcieText(dev)}`,'muted')
   );
   btn.append(stats);
   const bar=document.createElement('progress');bar.max=100;bar.value=Number.isFinite(vramRatio)?vramRatio:0;
   bar.setAttribute('aria-label',`GPU ${idx} VRAM usage`);
   btn.append(bar);
  }
  strip.append(btn);
 }
}

function drawGpuDetailPage(d){
 const host=$('gpu-page-cards');if(!host)return;
 const gpus=allDetectedGpus(d);
 const liveGpus=gpus.filter(x=>x&&x.available);
 if($('gpu-detail')&&gpus.length>1){
  $('gpu-detail').textContent=gpus.map((x,i)=>`GPU ${x.index??i} ${shortGpuBadge(x.name,i)}: ${x.available?`${perfPct(x.utilization_percent)} · ${perfFmt(x.temperature_c,'°C',0)} · ${perfFmt(x.power_w,'W',0)}`:'WMI read-only'}`).join('  |  ');
 }
 if($('temp-current')&&liveGpus.length>1){
  $('temp-current').textContent=liveGpus.map((x,i)=>`GPU ${x.index??i} ${shortGpuBadge(x.name,i)}: ${perfNumber(x.temperature_c)?x.temperature_c.toFixed(0)+' °C':'—'}`).join(' · ');
 }
 if(selectedPage!=='gpu')return;
 host.hidden=!gpus.length;
 host.replaceChildren();
 for(const [i,dev] of gpus.entries()){
  const idx=dev.index??i;
  const card=node('section','','panel gpu-detail-card');
  const head=node('div','','row');
  head.append(node('h3',`GPU ${idx} · ${dev.name||'GPU'}`),node('span',dev.inventory_only?`WMI · ${gpuVendorLabel(dev)}`:(dev.pstate||'NVML'),'badge'+(dev.inventory_only?' ws-badge-muted':'')));
  card.append(head);
  card.append(node('div',dev.uuid||dev.pnp_device_id||'Identifier unavailable','ws-uuid-mono'));
  const grid=node('div','','gpu-detail-grid');
  const cells=dev.inventory_only?[
   ['Vendor',gpuVendorLabel(dev)],['Driver',dev.driver||'Unavailable'],['Status',dev.windows_status||'OK'],
   ['Type',dev.adapter_type||'other'],['Adapter RAM',dev.adapter_ram_bytes?gi(dev.adapter_ram_bytes):'Unavailable'],['NVML Metrics','Unavailable']
  ]:[
   ['Utilization',perfPct(dev.utilization_percent)],['Temperature',perfFmt(dev.temperature_c,'°C')],['Power',perfNumber(dev.power_w)?`${perfFmt(dev.power_w,'W')} / ${perfFmt(dev.power_limit_w,'W',0)}`:'Unavailable'],
   ['VRAM',`${gi(dev.vram_used_bytes)} / ${gi(dev.vram_total_bytes)}`],['PCIe Link',gpuPcieText(dev)],['Fan / Clocks',`${perfNumber(dev.fan_percent)?perfFmt(dev.fan_percent,'%',0):'—'} · ${perfNumber(dev.core_clock_mhz)?perfFmt(dev.core_clock_mhz,'MHz',0):'—'}`]
  ];
  for(const [k,v] of cells){const c=node('div','','gpu-detail-cell');c.append(node('span',k),node('strong',v));grid.append(c)}
  card.append(grid);host.append(card);
 }
 if(liveGpus.length>1){
  const uLeg=$('gpu-page-util-legend'),vLeg=$('gpu-page-vram-legend');
  const names=liveGpus.slice(0,4).map((x,i)=>`GPU ${x.index??i} (${shortGpuBadge(x.name,i)})`).join(' · ');
  if(uLeg)uLeg.textContent=`Simultaneous multi-GPU utilization · ${names} · 0–100%`;
  if(vLeg)vLeg.textContent=`Simultaneous multi-GPU VRAM · ${names} · 0–100%`;
 }
}

function drawPerformance(d){
 if(selectedPage!=='performance')return;
 const h=d?.hardware||{},s=d?.system||{},g=h.gpu||{},c=h.cpu_sensors||{},hist=Array.isArray(h.history)?h.history:[];
 const allGpus=allDetectedGpus(d),liveGpus=allGpus.filter(x=>x&&x.available===true&&perfFresh(x,20000)),otherGpus=allGpus.filter(x=>x&&x.inventory_only);
 const host=perfFresh(h,4000),sys=s.status==='READY'&&perfFresh(s,5000),gpu=g.available===true&&perfFresh(g,20000),cpu=c.available===true&&perfFresh(c,5000);
 const cv=host?h.cpu_active_percent:null,gv=gpu?g.utilization_percent:null,ram=host?perfRatio(h.ram_used_bytes,h.ram_total_bytes):null,vram=gpu?perfRatio(g.vram_used_bytes,g.vram_total_bytes):null;
 const ct=cpu?c.package_temp_c:null,gt=gpu?g.temperature_c:null;
 perfText('perf-health',host?'Host '+perfAge(h)+' · '+(gpu?`${liveGpus.length||1} GPU${liveGpus.length===1?'':'s'} `+perfAge(g)+(otherGpus.length?` (+${otherGpus.length} other)`:''):otherGpus.length?`${otherGpus.length} WMI adapter(s)`:'GPU unavailable')+' · '+(cpu?'CPU sensors '+perfAge(c):'CPU sensors unavailable'):'Host sample stale / unavailable');
 $('perf-health').className='legend '+(host?'':'bad');
 perfText('perf-cpu',perfPct(cv));perfText('perf-gpu',perfPct(gv));perfText('perf-ram',perfPct(ram));perfText('perf-vram',perfPct(vram));
 $('perf-cpu-info').title='Logical processors, kernel time and reported CPU clock';
 perfText('perf-cpu-info',(host?(h.logical_cpu_count??'?')+' logical · kernel '+perfPct(h.cpu_kernel_percent):'Host sample unavailable')+' · '+(sys&&perfNumber(s.cpu_frequency_mhz)?perfFmt(s.cpu_frequency_mhz,'MHz',0).replace(' MHz','\u00a0MHz'):'clock unavailable'));
 const extraGpuSuffix=allGpus.length>1?` · +${allGpus.length-1} more below`:'';
 perfText('perf-gpu-info',gpu?[g.name||'GPU',g.pstate,perfNumber(g.core_clock_mhz)?perfFmt(g.core_clock_mhz,'MHz',0):null].filter(Boolean).join(' · ')+extraGpuSuffix:(otherGpus.length?`${otherGpus[0].name} (WMI only)`:'GPU provider unavailable'));
 perfText('perf-cpu-temp','Package '+perfFmt(ct,'°C'));
 perfText('perf-gpu-temp',liveGpus.length>1?liveGpus.slice(0,2).map((x,i)=>`G${x.index??i} ${perfFmt(x.temperature_c,'°C',0)}`).join(' · '):'Core '+perfFmt(gt,'°C'));
 perfText('perf-ram-info',host?gi(h.ram_used_bytes)+' / '+gi(h.ram_total_bytes)+' · '+(sys&&perfNumber(s.memory?.available)?gi(s.memory.available)+' available':'available memory not reported'):'Capacity unavailable / stale');
 const totalVramUsed=liveGpus.reduce((a,x)=>a+(perfNumber(x.vram_used_bytes)?x.vram_used_bytes:0),0);
 const totalVramCap=liveGpus.reduce((a,x)=>a+(perfNumber(x.vram_total_bytes)?x.vram_total_bytes:0),0);
 perfText('perf-vram-info',liveGpus.length>1?`${gi(g.vram_used_bytes)} / ${gi(g.vram_total_bytes)} · All: ${gi(totalVramUsed)} / ${gi(totalVramCap)}`:(gpu?gi(g.vram_used_bytes)+' / '+gi(g.vram_total_bytes):'Capacity unavailable / stale'));
 perfMeter('perf-ram-bar',ram);perfMeter('perf-vram-bar',vram);
 drawPerformanceGpuStrip(d);
 perfText('perf-cpu-cores',cpu?perfFmt(c.core_max_temp_c,'°C')+' / '+perfFmt(c.core_average_temp_c,'°C'):'Unavailable');
 const totalGpuPower=liveGpus.length>1?liveGpus.reduce((a,x)=>a+(perfNumber(x.power_w)?x.power_w:0),0):(gpu?g.power_w:null);
 perfText('perf-power',perfFmt(cpu?c.package_power_w:null,'W')+' / '+perfFmt(totalGpuPower,'W'));
 perfText('perf-cpu-source',cpu?(c.source||'CPU provider')+' · '+perfAge(c):c.reason||'CPU provider unavailable or stale');
 perfText('perf-gpu-source',gpu?(g.source||'GPU provider')+' · '+perfAge(g):g.reason||'GPU provider unavailable or stale');
 const fans=gpu?(g.fans?.values||[]):[],duty=fans.map(f=>'Fan '+(Number.isInteger(f.index)?f.index+1:'?')+' · '+perfFmt(f.duty,'%',0)+(perfNumber(f.target_duty)?' (target '+f.target_duty+'%)':'')+(f.policy===1?' manual':f.policy===0?' firmware':'')).join(' · ');
 const fanLink=$('perf-go-link');
 fanLink.hidden=Boolean(window.DEUS_READ_ONLY||d.phone_view_read_only);
 const maxFans=d.gpu_control?.controller?.go_cooling&&fans.length&&fans.every(f=>f.policy===1&&f.target_duty===100);
 fanLink.textContent=(maxFans?'GPU fans · GO · ':'GPU fans · ')+(fans.length?fans.map(f=>perfFmt(f.duty,'%',0)).join(' / '):'unavailable');
 perfText('perf-fan',duty||(gpu&&perfNumber(g.fan_percent)?'GPU fan '+g.fan_percent+'%':'GPU fan unavailable'));
 const rpm=(cpu&&Array.isArray(c.sensors)?c.sensors:[]).filter(x=>x.type==='Fan'&&perfNumber(x.value)).map(x=>String(x.name)+': '+x.value+' RPM');
 perfText('perf-fan-rpm',rpm.length?rpm.join(' · '):'Fan RPM unavailable · no inferred RPM');
 const remote=Boolean(window.DEUS_READ_ONLY||d.phone_view_read_only);
 const saved=remote?'Motherboard target curves unavailable in remote view.':$('fan-curves').textContent||'Motherboard curve readback unavailable';
 perfText('perf-thermal-status',saved+' · Passive observations only. No thermal safety guarantee.');
 perfText('rail-cpu',perfPct(cv));
 perfText('rail-gpu-name',allGpus.length>1?`GPUs (${allGpus.length})`:(gpu?g.name||'GPU':'GPU'));
 perfText('rail-gpu',liveGpus.length>1?liveGpus.map((x,i)=>`G${x.index??i} ${shortGpuBadge(x.name,i)} ${perfPct(x.utilization_percent)} ${perfFmt(x.temperature_c,'°C',0)}`).join(' · '):(perfPct(gv)+' · '+perfFmt(gt,'°C')));
 perfText('rail-memory',host?gi(h.ram_used_bytes)+' / '+gi(h.ram_total_bytes):'Unavailable');
 perfText('rail-network',sys?'RX '+rate(s.io?.net_recv_bps)+' · TX '+rate(s.io?.net_sent_bps):'Unavailable');
 perfText('rail-cooling','CPU '+perfFmt(ct,'°C')+' · '+(liveGpus.length>1?liveGpus.map((x,i)=>`G${x.index??i} ${perfFmt(x.temperature_c,'°C',0)}`).join(' · '):'GPU '+perfFmt(gt,'°C')));
 perfDrawDisks(s,sys);
 drawDiskHistory(s,sys);
 const safeHistory=host?hist:[];
 const gh=gpu?(d.gpu_control?.history||[]).filter(p=>Number.isFinite(Date.parse(p.sampled_at))).map(p=>({at:p.sampled_at,gpu:p.utilization_percent,vram:perfRatio(p.vram_used_bytes,p.vram_total_bytes)})):[];
 const gpuHist=gh.length?gh:gpu?safeHistory:[];
 r10DrawCpuGraphs(h,host);
 drawPerformanceHistory(safeHistory,ram,s,sys);
 if(liveGpus.length>1&&safeHistory.length){
  const multiRows=safeHistory.map(p=>{
   const row={at:p.at};
   liveGpus.slice(0,2).forEach((dev,i)=>{
    const found=Array.isArray(p.gpus)?p.gpus.find(item=>item.id===(dev.uuid||dev.id)||item.index===dev.index):null;
    row['g'+i]=found?found.util:(i===0?p.gpu:null);
    row['v'+i]=found?found.vram:(i===0?p.vram:null);
   });
   return row;
  });
  const leg=$('perf-gpu-chart-legend');
  if(leg)leg.textContent=`G0 ${shortGpuBadge(liveGpus[0].name,0)} (em/vio) · G1 ${shortGpuBadge(liveGpus[1].name,1)} (amb/rose)`;
  chart('perf-gpu-chart',multiRows,[['g0',cssVar('--c-gpu','#2ef2c8')],['v0',cssVar('--c-vram','#8c7bff')],['g1',cssVar('--c-ram','#ffaa33')],['v1','#ff5c8a']]);
 }else{
  const leg=$('perf-gpu-chart-legend');
  if(leg)leg.textContent='Emerald: GPU · Violet: VRAM';
  chart('perf-gpu-chart',gpuHist,[['gpu',cssVar('--c-gpu','#2ef2c8')],['vram',cssVar('--c-vram','#8c7bff')]]);
 }
 perfSpark('mini-cpu',safeHistory,'cpu_active',cssVar('--c-cpu','#58d5ff'));perfSpark('mini-gpu',gpuHist,'gpu',cssVar('--c-gpu','#2ef2c8'));perfSpark('mini-ram',safeHistory,'ram',cssVar('--c-ram','#ffaa33'));
 if(typeof updateBrainSlayerTelemetry==='function')updateBrainSlayerTelemetry(d,{cv,gv,ram,vram,ct,gt,host,gpu,cpu,sys});
}
function initPerformanceNavigation(){
 document.body.classList.toggle('read-only',Boolean(window.DEUS_READ_ONLY));
 perfHiddenTabs.forEach(name=>{$('tab-'+name).hidden=true});
 perfPrimary.forEach(name=>document.querySelector('.tabs').append($('tab-'+name)));
 for(const name of [...perfDetailPages,'overview']){
  const parent=['overview','fabric'].includes(name)?'science':'performance',b=node('button','← '+(parent==='performance'?'Performance':parent==='science'?'Tasks / Science':'Processes'),'detail-return');b.type='button';b.onclick=()=>{setGraphOnly(false);selectPage(parent);$('tab-'+parent).focus()};const page=$(name+'-page'),heading=page.querySelector('.page-heading');if(heading)heading.append(b);else page.prepend(b)
 }
 document.querySelectorAll('[data-detail]').forEach(b=>b.onclick=()=>{setGraphOnly(false);selectPage(b.dataset.detail);$(b.dataset.detail+'-page').querySelector('.detail-return')?.focus()});
 for(const [parent,detail,label] of [['processes','services','Services inventory'],['science','overview','CEC evidence']]){
  const b=node('button',label);b.type='button';b.onclick=()=>selectPage(detail);$(parent+'-page').querySelector('.page-heading').append(b)
 }
 const fanPanel=$('fan-control-status').closest('section');fanPanel.classList.add('fan-control-panel');$('tuning-page').querySelector('.tuner-grid').append(fanPanel);
 const remoteNote=node('p','Paired viewer: monitoring only. Tuning requires an intentional local PC action.','note read-only-note');remoteNote.style.display='none';$('tuning-page').querySelector('.page-heading').after(remoteNote);
 if(matchMedia('(max-width:700px)').matches)$('perf-resources').open=false;
 $('perf-resources').addEventListener('toggle',()=>{if(latest&&selectedPage==='performance')drawPerformance(latest)});
}

const originalRender=render;
const rate=n=>Number.isFinite(n)?`${(n/1048576).toFixed(2)} MiB/s`:'Collecting…';
function rows(target,items,fields){const frag=document.createDocumentFragment();for(const item of items){const tr=node('tr','');for(const field of fields){const v=typeof field==='function'?field(item):item[field];tr.append(node('td',v??'—'))}frag.append(tr)}$(target).replaceChildren(frag)}
const mib=n=>Number.isFinite(n)?n/1048576:null;
let diskLayoutKey='',diskCards=[];
function drawStorage(s){
 const disks=s.disk_io||[],signature=JSON.stringify(disks.map(v=>[v.key,v.model,v.volumes]));
 if(signature!==diskLayoutKey){
  diskLayoutKey=signature;diskCards=[];$('drive-cards').replaceChildren();$('drive-cards').style.setProperty('--drive-count',Math.max(1,disks.length));
  disks.forEach((disk,i)=>{
   const card=node('article','','drive-card'),head=node('div','','drive-heading');
   head.append(node('strong',(disk.volumes||[]).join(' · ')||disk.key),node('span',`Disk ${disk.index??'?'} · ${disk.model||'Mapping unavailable'}`,'note'));card.append(head);
   const capacities=(disk.volumes||[]).map(volume=>{const box=node('div','','drive-capacity'),bar=document.createElement('progress'),label=node('div','','note');bar.setAttribute('aria-label',`${volume} used capacity`);box.append(bar,label);card.append(box);return{volume,bar,label}});
   const info=node('div','','drive-throughput'),canvas=document.createElement('canvas');canvas.id=`disk-drive-${i}`;canvas.setAttribute('aria-label',`${(disk.volumes||[]).join(', ')||disk.key} read and write history`);card.append(info,canvas);$('drive-cards').append(card);diskCards.push({key:disk.key,capacities,info,canvas});
  });
 }
 diskCards.forEach(card=>{
  const disk=disks.find(d=>d.key===card.key);
  card.capacities.forEach(c=>{const volume=(s.drives||[]).find(v=>v.mount.replace(/[\\/]+$/,'').toUpperCase()===c.volume);c.bar.hidden=!volume;if(volume){c.bar.max=volume.total;c.bar.value=volume.used;c.label.textContent=`${gi(volume.used)} used · ${gi(volume.free)} available · ${gi(volume.total)} total`}else c.label.textContent=`${c.volume} capacity unavailable`});
  card.info.replaceChildren(node('span',`Read ${rate(disk.read_bps)}`,'read-rate'),node('span',`Write ${rate(disk.write_bps)}`,'write-rate'));
  const h=(s.history||[]).map(p=>({at:p.at,read:mib(p.disks?.[card.key]?.read_bps),write:mib(p.disks?.[card.key]?.write_bps)}));chart(card.canvas.id,h,[['read','#50b5ce'],['write','#79e4b3']],Math.max(1,...h.map(p=>Math.max(p.read||0,p.write||0))));
 });
 $('disk-mapping-state').textContent=s.disk_inventory?.status==='READY'?'':`Physical-disk mapping: ${s.disk_inventory?.error||'collecting…'}`;$('disk-mapping-state').hidden=!$('disk-mapping-state').textContent;
 if(!disks.length){$('disk-mapping-state').textContent='Waiting for physical-disk counters';$('disk-mapping-state').hidden=false}
 $('disk-info').replaceChildren(node('dt','Read'),node('dd',rate(s.io?.disk_read_bps)),node('dt','Write'),node('dd',rate(s.io?.disk_write_bps)));
 const h=(s.history||[]).map(p=>({at:p.at,read:mib(p.disk_read_bps),write:mib(p.disk_write_bps)}));chart('disk-current-chart',h,[['read','#50b5ce'],['write','#79e4b3']],Math.max(1,...h.map(p=>Math.max(p.read||0,p.write||0))));
}
function drawSystem(d){
 const s=d.system||{},filter=$('process-search').value.toLowerCase(),sort=$('process-sort').value,ramTotal=d.hardware?.ram_total_bytes||0;
 const processes=selectedPage!=='processes'?[]:(s.processes||[]).filter(p=>`${p.name} ${p.pid}`.toLowerCase().includes(filter));processes.sort((a,b)=>sort==='name'?a.name.localeCompare(b.name):(b[sort]??-1)-(a[sort]??-1));
 if(selectedPage==='processes'){
  const frag=document.createDocumentFragment();
  for(const p of processes){
   const tr=node('tr','');
   tr.append(node('td',p.name??'—'),node('td',String(p.pid??'—')));
   const cpuTd=node('td','','num heat-cell');
   if(typeof p.cpu_percent==='number'&&p.cpu_percent>0.1){const bar=node('span','','heat-bar'+(p.cpu_percent>=25?' heat-bar-hot':''));bar.style.width=Math.min(48,Math.max(3,Math.round(p.cpu_percent*0.75)))+'px';cpuTd.append(bar)}
   cpuTd.append(document.createTextNode(pct(p.cpu_percent)));
   const kernTd=node('td',pct(p.kernel_percent),'num');
   const ramTd=node('td','','num heat-cell');
   if(typeof p.ram_bytes==='number'&&ramTotal>0&&p.ram_bytes/ramTotal>0.004){const rbar=node('span','','heat-bar heat-bar-ram');rbar.style.width=Math.min(44,Math.max(3,Math.round((p.ram_bytes/ramTotal)*140)))+'px';ramTd.append(rbar)}
   ramTd.append(document.createTextNode(gi(p.ram_bytes)));
   tr.append(cpuTd,kernTd,ramTd,node('td',String(p.threads??'—'),'num'),node('td',duration(p.user_seconds),'num'),node('td',duration(p.kernel_seconds),'num'));
   const remoteView=Boolean(window.DEUS_READ_ONLY||d.phone_view_read_only);
   document.body.classList.toggle('ancilla-remote',remoteView);
   const actTd=node('td','','ancilla-act ancilla-only'),anc=window.deusAncilla;
   if(anc&&!remoteView){
    const stem=String(p.name||'').toLowerCase().replace(/\.exe$/,'');
    if(anc.frozenPids.has(p.pid))actTd.append(node('span','FROZEN','ancilla-frozen-badge'));
    const xrayB=node('button','X-Ray');xrayB.type='button';xrayB.className='ancilla-row-btn xray';xrayB.title='Inspect PID '+p.pid+' — publisher, parent tree, sockets, affinity/EcoQoS, plain-English role & kill impact (read-only; works on protected processes too)';xrayB.onclick=()=>{if(window.__ancillaXray)window.__ancillaXray(p.pid,p.name)};
    actTd.append(xrayB);
    if(!anc.protectedStems.has(stem)&&stem!=='explorer'&&typeof p.pid==='number'&&p.pid>4){
     const endB=node('button','End');endB.type='button';endB.className='ancilla-row-btn danger';endB.title='Terminate PID '+p.pid+' now — no approval click; protected processes are refused locally';endB.onclick=()=>anc.direct('kill_pid',p.pid);
     const trimB=node('button','Trim');trimB.type='button';trimB.className='ancilla-row-btn';trimB.title='Trim PID '+p.pid+' working set now';trimB.onclick=()=>anc.direct('trim_memory',p.pid);
     actTd.append(endB,trimB);
    }
   }
   tr.append(actTd);
   frag.append(tr);
  }
  $('process-rows').replaceChildren(frag);
 }
 $('system-summary').replaceChildren(...[`${s.process_count??'—'} processes`,`${s.thread_count??'—'} threads`,`Uptime ${duration(s.uptime_seconds)}`,`Page file ${gi(s.memory?.pagefile_used)} / ${gi(s.memory?.pagefile_total)}`,`Sampler ${s.status||'unknown'}`].map(v=>node('span',v)));
 managerTables(s);
 if(selectedPage==='storage')drawStorage(s);
 if(selectedPage==='network'){$('network-interfaces').replaceChildren(...(s.interfaces||[]).map(v=>{const el=node('p',`${v.name} · ${v.up?'Connected':'Down'} · link ${v.speed_mbps} Mbps`);el.append(node('div',(v.addresses||[]).join(' · '),'note'));return el}));const h=(s.history||[]).map(p=>({at:p.at,recv:mib(p.net_recv_bps),sent:mib(p.net_sent_bps)}));chart('net-chart',h,[['recv','#00e5ff'],['sent','#00ff9d']],Math.max(1,...h.map(p=>Math.max(p.recv||0,p.sent||0))))}
 $('suite-sensor-state').textContent=d.hardware?.cpu_sensors?.available?'Active and fresh':d.hardware?.cpu_sensors?.reason||'Unavailable';
}
render=function(d){originalRender(d);drawSystem(d);drawScience(d);window.drawAIWork?.();drawPerformance(d);drawGpuDetailPage(d);drawInventory(d);drawSensors(d);drawFabric(d);if(selectedPage==='tuning'&&typeof window.updateThreePillars==='function')window.updateThreePillars();if(typeof updateTopbarAndLighting==='function')updateTopbarAndLighting(d);if(d.closure_audit?.verified){$('headline').textContent='CG closure complete · audited';$('state').textContent='Verified complete · recoupling not started';$('coordinator').textContent='Scientific workers exited successfully. The dashboard does not run CEC.'}};
// CPU counters describe local processes. Inference rates come only from a fresh engine sample.
// Token history is independent of the live refresh. Never turn a missing reading into zero.
function mountTokenChart(parent){
 const panel=node('section','','panel tm-history');panel.id='tm-history';
 const head=node('div','','tm-head'),names=node('div','','tm-title');
 const heading=node('h3','Token history'),source=node('span','','tm-src');
 names.append(heading,source);
 const choices=node('div','','tm-controls'),ranges=node('div','','tm-switch'),metrics=node('div','','tm-switch');
 ranges.role=metrics.role='group';
 ranges.setAttribute('aria-label','Time range');metrics.setAttribute('aria-label','Chart metric');
 const tags={'1h':'Last hour','24h':'Last 24 hours','7d':'Last week','14d':'Last two weeks','30d':'Last month (30 days)','90d':'Last 90 days'};
 const saved=(k)=>{try{return localStorage.getItem('bs-history-'+k)}catch{return null}};
 const save=(k,v)=>{try{localStorage.setItem('bs-history-'+k,v)}catch{}};
 let span=Object.hasOwn(tags,saved('range'))?saved('range'):'14d';
 let curves=saved('metric')==='curves',compare=['compare','curves'].includes(saved('metric')),speed=saved('metric')==='speed',data=null,next=0,serial=0,focus=-1,locked=false;
 const status=node('div','','tm-status');status.setAttribute('role','status');
 const stats=node('div','','tm-stats'),plot=node('div','','tm-plot');
 const axis=node('div','','tm-axis'),grid=node('div','','tm-grid'),bars=node('div','','tm-bars');
 const xaxis=node('div','','tm-xaxis'),cursor=node('div','','tm-cursor');
 const empty=node('div','','tm-empty'),legend=node('div','','tm-legend');
 const detail=node('div','','tm-detail'),tools=node('div','','tm-tools');
 // Bars share a time axis, never a unit. Each series has its own labeled maximum.
 const series=[
  ['lanes','Active lanes','lanes','#36e0ff',b=>b.lanes],
  ['rate','Decode','tok/s','#58eda4',b=>b.mean??(b.samples&&b.active===0?0:null)],
  ['queued','Queued','waiting','#ffae50',b=>b.queued],
  ['requests','Requests','new','#c092ff',b=>b.requests]
 ];
 const enabled=new Set(series.map(x=>x[0]));
 const multikey=node('div','','mgr-key');multikey.hidden=true;
 for(const [key,label,unit,color] of series){
  const chip=node('button','');chip.style.setProperty('--series',color);chip.type='button';
  chip.setAttribute('aria-pressed','true');chip.dataset.series=key;
  chip.append(node('span',label),node('strong','—'),node('small',unit));
  chip.onclick=()=>{
   if(!data)return;
   if(enabled.has(key)){if(enabled.size===1)return;enabled.delete(key)}else enabled.add(key);
   chip.setAttribute('aria-pressed',String(enabled.has(key)));draw();
  };
  multikey.append(chip);
 }
 function compareBars(){
  const list=data.bars,n=list.length;
  const defs=series.filter(([key])=>enabled.has(key));
  const high=defs.map(x=>Math.max(0,...list.map(b=>x[4](b)??0)));
  const any=list.some(b=>defs.some(x=>Number.isFinite(x[4](b))));
  heading.textContent='Workload';source.textContent=curves?'Local engine · lines':'Local engine · grouped bars';
  stats.replaceChildren();legend.replaceChildren();axis.replaceChildren();bars.replaceChildren();xaxis.replaceChildren();
  for(let j=4;j>=0;j--)axis.append(node('span',j*25+'%'));
  for(let j=0;j<4;j++){
   const i=Math.round(j*(n-1)/3),v=node('span',timestamp(list[i].at));
   v.style.left=(i+.5)*100/n+'%';xaxis.append(v);
  }
  for(const c of multikey.children){
   const i=defs.findIndex(x=>x[0]===c.dataset.series);
   const has=i>=0&&list.some(b=>Number.isFinite(defs[i][4](b)));
   c.querySelector('strong').textContent=i<0?'Hidden':has?num(high[i]):'—';
   c.querySelector('small').textContent=i<0?'Show':has?'max · '+defs[i][2]:'No samples';
  }
  bars.tabIndex=0;bars.setAttribute('aria-valuemax',String(n));bars.style.setProperty('--bars',n);
  bars.classList.toggle('tm-dense',n>=60);
  list.forEach(b=>{
   const wrap=node('div','','tm-col mgr-bucket');wrap.setAttribute('aria-hidden','true');
   defs.forEach(([key,label,unit,color,value],j)=>{
    const v=value(b),bar=node('i','','mgr-bar');
    bar.dataset.key=key;bar.style.setProperty('--series',color);
    if(Number.isFinite(v)){
     bar.dataset.raw=String(v);bar.style.height=v>0?Math.max(.5,100*v/high[j])+'%':'2px';
     if(v===0)bar.classList.add('mgr-zero');
    }else bar.classList.add('mgr-absent');
    if(!curves)wrap.append(bar);
   });bars.append(wrap);
  });
  if(curves){
   const svgNS='http://www.w3.org/2000/svg',layer=document.createElementNS(svgNS,'svg');
   layer.classList.add('wa-curves');layer.setAttribute('aria-hidden','true');
   layer.setAttribute('viewBox','0 0 1000 240');layer.setAttribute('preserveAspectRatio','none');
   defs.forEach(([key,label,unit,color,value],j)=>{
    const path=document.createElementNS(svgNS,'path');
    let d='',previous=false;
    list.forEach((b,i)=>{
     const v=value(b);
     if(!Number.isFinite(v)){previous=false;return}
     const x=(i+.5)*1000/n,y=238-236*v/(high[j]||1);
     d+=(previous?' L':' M')+x+' '+y;
     if(!previous&&!Number.isFinite(value(list[i+1]||{})))d+=' l0.01 0';
     previous=true;
    });
    path.setAttribute('stroke',color);path.setAttribute('d',d);path.dataset.key=key;layer.append(path);
   });
   grid.append(layer);
  }
  if(focus<0||focus>=n)focus=n-1;
  empty.hidden=any;cursor.hidden=!any;empty.textContent='No samples in this range.';
  legend.append(node('span','100% = each color’s own maximum. Select a color to hide or show it.'),
    node('span',data.size===86400000?'UTC days · today partial':'Local time · latest interval partial','tm-zone'));
  status.textContent=data.storage_error?'Local history unavailable.':
    'Peak active and queued lanes, mean active decode speed, and new requests observed per interval. A dash marks unavailable data.';
  inspect(focus);
 }

 const expand=node('button','Expand','tm-expand');expand.type='button';expand.title='Enlarge the chart. Escape restores the dashboard.';
 function zoom(on){
  panel.classList.toggle('tm-expanded',on);expand.textContent=on?'Restore':'Expand';
  expand.setAttribute('aria-pressed',String(on));panel.scrollIntoView({block:'nearest'});
 }
 expand.onclick=()=>zoom(!panel.classList.contains('tm-expanded'));
 panel.addEventListener('keydown',ev=>{if(ev.key==='Escape'){locked=false;zoom(false);expand.focus()}});
 function group(target,items,change){
  for(const [key,text,title] of items){
   const btn=node('button',text);btn.type='button';btn.dataset.value=key;btn.title=title;
   btn.setAttribute('aria-label',title);btn.onclick=()=>change(key);target.append(btn);
  }
 }
 group(ranges,Object.entries(tags).map(([k,v])=>[k,k.toUpperCase(),v]),v=>{
  if(v===span&&data)return;
  span=v;save('range',span);data=null;focus=-1;locked=false;select();reset();refresh(true);
 });
 group(metrics,[['output','Output','Output tokens'],['speed','Speed','Active decode speed'],['curves','Lines','Combined lines'],['compare','Combined bars','Compare active lanes, decode, queued and requests']],v=>{
  curves=v==='curves';compare=curves||v==='compare';speed=v==='speed';save('metric',v);locked=false;focus=-1;select();if(data)draw();
 });
 function select(){
  for(const b of ranges.children)b.setAttribute('aria-pressed',String(b.dataset.value===span));
  for(const b of metrics.children)b.setAttribute('aria-pressed',String(b.dataset.value===(curves?'curves':compare?'compare':speed?'speed':'output')));
  panel.classList.toggle('tm-speed',speed);
  panel.classList.toggle('mgr-compare',compare);multikey.hidden=!compare;
  heading.textContent=compare?'Workload':'Token history';
 }
 choices.append(metrics,ranges);tools.append(choices,expand);head.append(names,tools);
 grid.append(bars,cursor,empty);plot.append(axis,grid,xaxis);
 panel.append(head,multikey,stats,plot,detail,legend,status);parent.append(panel);select();
 const nf=new Intl.NumberFormat(undefined,{maximumFractionDigits:1});
 const compact=new Intl.NumberFormat('en-US',{notation:'compact',maximumFractionDigits:2});
 const num=n=>nf.format(n),short=n=>compact.format(n);
 function timestamp(t,full=false){
  const opt=data.size===86400000?{month:'short',day:'numeric',timeZone:'UTC'}:
   {hour:'2-digit',minute:'2-digit',hourCycle:'h23',...(full?{month:'short',day:'numeric',timeZoneName:'short'}:{})};
  return new Date(t).toLocaleString(undefined,opt);
 }
 const getValue=b=>speed?b.mean:data.daily?b.output:b.estimated;
 function caption(b){
  const v=getValue(b);
  if(speed)return Number.isFinite(v)?num(v)+' tok/s avg  ·  '+num(b.peak)+' peak':b.samples?'Idle · no active decode':'No samples';
  if(!Number.isFinite(v))return data.daily?'No recorded total':'No measured interval';
  return (data.daily?'':'≈ ')+num(v)+' tokens';
 }
 function explain(b){
  if(speed)return num(b.active)+' active samples';
  if(data.daily)return b===data.bars.at(-1)?'Today so far · UTC':'Daily total · UTC';
  return num(b.seconds)+' s observed';
 }
 function inspect(i){
  const b=data?.bars[i];if(!b)return;
  if(focus>=0)bars.children[focus]?.classList.remove('is-current');
  focus=i;const el=bars.children[i];el.classList.add('is-current');
  cursor.style.left=((i+.5)*100/data.bars.length)+'%';
  if(compare){
   detail.replaceChildren(node('span',timestamp(b.at,true)));
   for(const [key,label,unit,color,value] of series){
    if(!enabled.has(key))continue;
    const v=value(b),tag=node('strong',label+' '+(Number.isFinite(v)?num(v)+(key==='rate'?' tok/s':''):'—'));
    tag.style.setProperty('--series',color);detail.append(tag);
   }
   bars.setAttribute('aria-valuenow',String(i+1));
   bars.setAttribute('aria-valuetext',Array.from(detail.children,x=>x.textContent).join(' · '));
   return;
  }
  detail.replaceChildren(node('span',timestamp(b.at,true)),node('strong',caption(b)),node('span',explain(b)));
  bars.setAttribute('aria-valuenow',String(i+1));
  bars.setAttribute('aria-valuetext',timestamp(b.at,true)+' · '+caption(b)+' · '+explain(b));
 }
 bars.tabIndex=0;bars.role='slider';bars.setAttribute('aria-valuemin','1');
 bars.setAttribute('aria-label','Inspect interval. Use arrow keys, Home or End.');
 bars.onkeydown=e=>{
  if(!data)return;
  const last=data.bars.length-1;
  const keys={ArrowRight:focus+1,ArrowUp:focus+1,ArrowLeft:focus-1,ArrowDown:focus-1,Home:0,End:last};
  if(!Object.hasOwn(keys,e.key))return;
  e.preventDefault();locked=true;inspect(Math.min(last,Math.max(0,keys[e.key])));
 };
 function hit(e){
  const r=bars.getBoundingClientRect(),n=data.bars.length;
  return Math.max(0,Math.min(n-1,Math.floor((e.clientX-r.left)/r.width*n)));
 }
 bars.onpointermove=e=>{if(data&&!locked&&e.pointerType!=='touch')inspect(hit(e))};
 bars.onclick=e=>{if(data){const i=hit(e);locked=!(locked&&focus===i);inspect(i)}};
 function stat(title,value,unit,tip){
  const box=node('div','','tm-stat');if(tip)box.title=tip;
  box.append(node('span',title),node('strong',value),node('small',unit));stats.append(box);
 }
 function reset(){
  grid.querySelector('.wa-curves')?.remove();
  for(const x of [stats,bars,detail,axis,xaxis,legend])x.replaceChildren();
  source.textContent='';cursor.hidden=true;empty.hidden=false;empty.textContent='Reading local counters…';
  status.textContent='';bars.tabIndex=-1;
 }
 function draw(){
  grid.querySelector('.wa-curves')?.remove();
  if(compare)return compareBars();
  const list=data.bars,n=list.length,values=list.map(getValue);
  const found=list.filter(b=>Number.isFinite(getValue(b)));
  const measured=list.filter(b=>b.samples>0);
  const recorded=speed?measured.length:found.length;
  const total=found.reduce((s,b)=>s+getValue(b),0);
  const active=found.reduce((s,b)=>s+b.active,0);
  const avg=speed?found.reduce((s,b)=>s+b.mean*b.active,0)/(active||1):total/(found.length||1);
  const top=found.reduce((best,b)=>!best||(speed?b.peak>best.peak:getValue(b)>getValue(best))?b:best,null);
  const peak=top?(speed?top.peak:getValue(top)):0;
  const daily=data.size===86400000;
  const unit=daily?'days':span==='1h'?'minutes':'hours';
  const exact=!speed&&data.daily;
  source.textContent=exact?'Hermes · daily output':speed?'Local engine · active decode':'Local engine · estimated output';
  stats.replaceChildren();
  stat(speed?'Active average':exact?'Output tokens':'Estimated output',
       found.length?(speed?num(avg):short(total)):'—',speed?'tok/s':'tokens',!speed&&found.length?num(total)+' tokens':'');
  stat(speed?'Peak rate':'Busiest interval',top?(speed?num(peak):short(peak)):'—',top?timestamp(top.at):'',top?num(peak)+(speed?' tok/s':' tokens'):'');
  stat('Intervals seen',recorded+' / '+n,unit);
  const magnitude=10**Math.floor(Math.log10(Math.max(1,peak)/4));
  const step=[1,2,2.5,5,10].find(k=>k*magnitude>=peak/4)||10;
  const max=Math.max(4,4*step*magnitude);
  axis.replaceChildren();xaxis.replaceChildren();bars.replaceChildren();
  for(let j=4;j>=0;j--)axis.append(node('span',short(max*j/4)));
  const ticks=n>=14?5:4;
  for(let j=0;j<ticks;j++){
   const idx=Math.round(j*(n-1)/(ticks-1)),label=node('span',timestamp(list[idx].at));
   label.style.left=((idx+.5)*100/n)+'%';xaxis.append(label);
  }
  bars.tabIndex=0;bars.setAttribute('aria-valuemax',String(n));
  bars.style.setProperty('--bars',n);bars.classList.toggle('tm-dense',n>=60);
  list.forEach((b,i)=>{
   const v=values[i],col=node('div','','tm-col');
   col.setAttribute('aria-hidden','true');
   if(Number.isFinite(v)){
    const fill=node('i','','tm-fill');fill.style.height=(v/max*100)+'%';
    col.classList.toggle('tm-high',b===top&&peak>0);
    if(v>0)col.append(fill);else col.classList.add('tm-idle');
    if(speed){const tick=node('b','','tm-peak');tick.style.bottom=(b.peak*100/max)+'%';col.append(tick)}
   }else col.classList.add(speed&&b.samples?'tm-idle':'tm-missing');
   bars.append(col);
  });
  cursor.hidden=recorded===0;empty.hidden=recorded>0;
  empty.textContent=speed?'No speed readings in this range.':'Waiting for the first measured interval.';
  if(focus<0||focus>=n)focus=top?list.indexOf(top):n-1;
  inspect(focus);
  legend.replaceChildren();
  const key=(kind,label)=>{const k=node('span',label,kind);legend.append(k)};
  key('tm-key-main',speed?'Active mean':exact?'Output':'Estimated tokens');
  if(speed)key('tm-key-peak','Peak');
  if(top&&peak>0)key('tm-key-top','Highest');
  if(list.some(b=>speed?(b.samples>0&&!b.active):getValue(b)===0))key('tm-key-idle',speed?'Idle':'Zero');
  key('tm-key-gap','No data');
  legend.append(node('span',daily?'UTC days · today partial':'Local time · latest interval partial','tm-zone'));
  status.textContent=data.storage_error?'Local history unavailable. Check local storage permissions.':
    !speed&&data.daily_error?(data.daily?'Hermes unavailable. Showing the last recorded daily totals.':'Hermes daily totals unavailable. Showing local estimates only.'):
    speed?'Mean excludes idle readings. Peaks are sampled across all active lanes.':
    exact?'All Hermes routes. Input and separate reasoning counters are excluded.':
    'Estimated from sampled decode rates. Only intervals up to five seconds apart count.';
 }
 async function refresh(force=false){
  if(window.DEUS_READ_ONLY||(!force&&(document.hidden||selectedPage!=='science'||Date.now()<next)))return;
  next=Date.now()+15000;
  const id=++serial;
  try{
   const r=await fetch('/api/ai/history/'+span,{cache:'no-store',signal:AbortSignal.timeout(4500)});
   if(!r.ok)throw Error('history unavailable');
   const d=await r.json();if(id!==serial)return;
   if(d.period!==span||!Array.isArray(d.bars)||!d.bars.length)throw Error('period');
   if(!data&&!saved('range')&&span==='14d'&&!d.daily&&!d.daily_error){
    span='1h';select();refresh(true);return;
   }
   if(data&&d.start!==data.start){focus=-1;locked=false}
   data=d;draw();
  }catch{
   if(id!==serial)return;
   if(!data){reset();empty.textContent='History unavailable'}
   status.textContent=data?'Update failed. Showing the last successful reading.':'Waiting for a local history source.';
  }
 }
 reset();if(window.DEUS_READ_ONLY)panel.hidden=true;
 return refresh;
}

function initAIWork(){
 const work=$('science-page'),proof=$('evidence-page');
 const log=[];
 let sample=null,reading=false,lastEvent='',lastApps='';
 const fmt=value=>perfNumber(value)?value.toLocaleString(undefined,{maximumFractionDigits:1}):'—';
 const when=stamp=>new Date(stamp).toLocaleTimeString();
 function view(page,title,other,link){
  const old=node('div','');old.hidden=true;
  while(page.firstChild)old.append(page.firstChild);
  const heading=node('div','','page-heading'),jump=node('button',link);
  jump.type='button';jump.onclick=()=>selectPage(other);
  heading.append(node('h2',title),jump);
  const body=node('div','','ai-content');page.append(heading,body,old);
  page.classList.add('ai-page');
  return {old,body,heading};
 }
 const activity=view(work,'Work & Agents','evidence','AI evidence');
 const evidence=view(proof,'AI evidence','science','Work & Agents');
 const engine=node('section','','panel'),summary=node('div','','ai-stats'),lanes=node('div','','ai-lanes');
 const apps=node('section','','panel'),processList=node('div','','ai-scroll');
 const title=node('h3','Local inference'),state=node('span','','note');
 const top=node('div','','row');top.append(title,state);
 const message=node('p','','note');
 engine.classList.add('tm-engine');
 const viewBar=node('div','','mgr-view'),buttons=node('div','','tm-switch'),rates=node('div','','mgr-lanes');
 const live=node('div','','wa-live'),plot=node('canvas',''),key=node('div','','wa-key');
 const readout=node('div','','wa-readout'),unit=node('small','Live · 60 s');
 plot.id='wa-trend';plot.tabIndex=0;plot.role='img';
 plot.setAttribute('aria-label','Live activity over the last 60 seconds. New samples enter on the right.');
 readout.id='wa-readout';plot.setAttribute('aria-describedby',readout.id);
 const modes=[['work','Workload'],['lines','Lane lines'],['bars','Lane bars'],['cards','Cards']];
 const palette=['#36e0ff','#58eda4','#ffae50','#c092ff','#ff6888','#729dff'];
 const workload=[['active','Active lanes','lanes'],['decode','Decode','tok/s'],['queue','Queued','waiting'],
  ['requests','New requests','new'],['free','Free VRAM','GiB'],['watts','GPU power','W']];
 const excluded=new Set(['free','watts']),stream=[];
 let mode='work',engineID='',pinnedAt=null,lastLegend='',shown=[],lastEnd=0;
 try{const pick=localStorage.getItem('bs-live-view');if(modes.some(([k])=>k===pick))mode=pick}catch{}
 // The overview and Work & Agents share one in-memory 60 s sample buffer.
 const deck=node('section','','perf-ai');
 deck.setAttribute('aria-label','Local AI activity');
 const panels={};
 const summaryBar=node('button','','perf-feed'),model=node('strong','Work & Agents'),gpuInfo=node('span','');
 summaryBar.type='button';summaryBar.append(model,gpuInfo,node('span','Work & Agents  ›'));
 summaryBar.onclick=()=>selectPage('science');deck.append(summaryBar);
 const spotlight=node('div','','perf-context');spotlight.setAttribute('aria-label','Lane context usage');
 for(const [id,label] of [['busy','Active lanes'],['speed','Decode'],['requests','Requests'],['tokens','Token history']]){
  const tile=node('button','','panel'),head=node('span','','ai-brief'),name=node('strong',label);
  const value=node('b','—'),canvas=node('canvas',''),info=node('span','','ai-caption');
  tile.type='button';tile.title='Open Work & Agents';canvas.id='perf-ai-'+id;canvas.setAttribute('aria-hidden','true');
  tile.onclick=()=>selectPage('science');
  head.append(name,value);tile.append(head,canvas,info);deck.append(tile);
  panels[id]={value,canvas,info};
 }
 deck.append(spotlight);
 if(!window.DEUS_READ_ONLY)document.querySelector('.perf-main').append(deck);
 let hour=[],nextHour=0,hourBusy=false,hourError=false,lastPaint='';
 async function readHour(){
  if(hourBusy||Date.now()<nextHour)return;
  hourBusy=true;nextHour=Date.now()+15000;
  try{
   const res=await fetch('/api/ai/history/1h',{cache:'no-store',signal:AbortSignal.timeout(4500)});
   if(!res.ok)throw Error();
   const d=await res.json();
   if(d.period!=='1h'||!Array.isArray(d.bars)||d.storage_error)throw Error();
   hour=d.bars.filter(r=>perfNumber(r.at)).slice(-60).map(r=>({at:new Date(r.at).toISOString(),
    count:r.samples>0&&perfNumber(r.estimated)?r.estimated:null}));
   hourError=false;
  }catch{hourError=true}
  finally{hourBusy=false;lastPaint='';if(selectedPage==='performance')overview()}
 }
 function overview(){
  if(document.hidden||!deck.clientWidth)return;
  readHour();
  const end=Math.max(Date.now(),stream.at(-1)?.ms||0),list=stream.filter(r=>r.ms>=end-60000);
  const stamp=[Math.floor(end/1000),list.at(-1)?.ms,deck.clientWidth,deck.clientHeight,devicePixelRatio].join('/');
  if(lastPaint===stamp)return;
  lastPaint=stamp;
  const now=list.length&&end-list.at(-1).ms<=8000?list.at(-1):null;
  const text=(item,val,details)=>{item.value.textContent=val;item.info.textContent=details;item.info.title=details};
  const high=(rows,keys)=>4*Math.max(1,Math.ceil(Math.max(0,...rows.flatMap(r=>keys.map(k=>r[k])).filter(perfNumber))/4));
  const line=(item,series,keys,rows=list,span=60000)=>{
   item.canvas.dataset.points=String(rows.length);
   chart(item.canvas.id,rows,series,high(rows,keys),end,span);
  };
  const {busy,speed,requests,tokens}=panels;
  model.textContent=now?[sample?.service?.toUpperCase(),sample?.model].filter(Boolean).join(' · ')||'Local inference':'Local inference · waiting for readings';
  gpuInfo.textContent=[perfNumber(now?.free)?fmt(now.free)+' GiB free VRAM':'',perfNumber(now?.watts)?fmt(now.watts)+' W GPU':''].filter(Boolean).join('  ·  ');
  if(matchMedia('(min-height:1110px),(min-height:850px) and (max-height:989px)').matches){
   const slots=(now&&sample?.available?sample.slots:[]).slice(0,8);
   while(spotlight.childElementCount>slots.length)spotlight.lastChild.remove();
   slots.forEach((v,i)=>{
    let lane=spotlight.children[i];
    if(!lane){
     lane=node('button','','lane-chip');lane.type='button';
     lane.onclick=()=>{laneView('cards');selectPage('science');paint()};
     const head=node('span',''),bar=node('progress','');
     head.append(node('b',''),node('span',''));bar.max=100;
     lane.append(head,bar,node('span',''));spotlight.append(lane);
    }
    const [head,bar,caption]=lane.children;
    const tint=palette[i%palette.length];
    head.firstChild.style.color=tint;head.firstChild.textContent='Lane '+fmt(v.id);
    head.lastChild.textContent=v.is_processing?fmt(currentRate(v))+' tok/s':v.state==='idle'?'Idle':v.state||'—';
    const pct=perfNumber(v.ctx_used)&&perfNumber(v.n_ctx)&&v.n_ctx>0?Math.min(100,Math.max(0,100*v.ctx_used/v.n_ctx)):null;
    bar.setAttribute('aria-label','Lane '+fmt(v.id)+' context usage');bar.style.accentColor=tint;
    bar.value=pct??0;bar.style.visibility=pct==null?'hidden':'visible';
    caption.textContent=pct!=null?(v.is_processing?'Context ':'Last context ')+fmt(pct)+'%':'Context unavailable';
    lane.title=caption.textContent+(pct!=null?' · '+fmt(v.ctx_used)+' / '+fmt(v.n_ctx)+' tokens':'');
   });
  }
  text(busy,now?fmt(now.active)+' / '+fmt(now.capacity):'—',now?'Active · '+fmt(now.queue)+' queued':'Waiting for local engine');
  line(busy,[['queue',palette[2]],['active',palette[0]]],['queue','active','capacity']);
  const ids=[...new Set(list.flatMap(r=>Object.keys(r).filter(k=>k.startsWith('slot'))))].sort((a,b)=>+a.slice(4)-+b.slice(4));
  const traces=ids.map((k,i)=>[k,palette[i%palette.length]]);
  if(!ids.length||list.some(r=>!ids.some(k=>perfNumber(r[k]))&&perfNumber(r.decode)))traces.unshift(['decode','#e1e8ff']);
  traces.sort(([a],[b])=>high(list,[a])-high(list,[b]));
  text(speed,fmt(now?.decode)+' tok/s',ids.length?'Lane speeds · '+ids.length+' lanes':'Aggregate speed');
  if(ids.length){
   speed.info.replaceChildren(...ids.map((k,i)=>{
    const tag=node('span','L'+k.slice(4)+' '+fmt(now?.[k]));tag.style.color=palette[i%palette.length];return tag;
   }));
   if(speed.info.scrollWidth>speed.info.clientWidth) speed.info.textContent=ids.length+' lanes · '+fmt(now?.active)+' active · details ›';
   speed.info.title=ids.map(k=>'Lane '+k.slice(4)+' · '+fmt(now?.[k])+' tok/s').join('  /  ');
  }
  line(speed,traces,traces.map(t=>t[0]));
  const changes=list.filter(r=>perfNumber(r.requests));
  text(requests,fmt(now?.total)+' total',changes.length?fmt(changes.reduce((s,r)=>s+r.requests,0))+' observed in 60 s · new per sample':'Waiting for request counts');
  line(requests,[['requests',palette[3]]],['requests']);
  const measured=hour.filter(r=>perfNumber(r.count)&&Date.parse(r.at)>=end-3600000);
  text(tokens,measured.length?'≈ '+fmt(measured.reduce((s,r)=>s+r.count,0)):'—',hourError?'History unavailable · last readings only':'Estimated output per minute · 1 h');
  line(tokens,[['count',palette[1]]],['count'],hour,3600000);
  if(now)busy.info.replaceChildren(node('span','Active '+fmt(now.active),'busy-label'),node('span','Queued '+fmt(now.queue),'queue-label'));
 }
 new ResizeObserver(()=>{if(selectedPage==='performance')overview()}).observe(deck);
 const currentRate=v=>v.is_processing?v.tok_s:v.state==='idle'?0:null;
 function remember(e){
  if(!e?.available||!perfNumber(e.sampled_at_ms))return;
  const ms=e.sampled_at_ms,age=Date.now()-ms;
  if(age>8000||age< -1000)return;
  const identity=JSON.stringify([e.service,e.model,e.engine]);
  if(identity!==engineID){stream.length=0;pinnedAt=null;engineID=identity}
  const prev=stream.at(-1);
  if(prev&&ms<=prev.ms)return;
  const val=e.requests_total;
  const change=prev&&ms-prev.ms<=5000&&perfNumber(prev.total)&&perfNumber(val)&&val>=prev.total?val-prev.total:null;
  const row={at:new Date(ms).toISOString(),ms,total:val,active:e.active_slots,capacity:e.slots_total,
   decode:e.aggregate_decode_tok_s??(e.active_slots===0?0:null),queue:e.slots_queued,requests:change};
  for(const v of e.slots)if(Number.isInteger(v.id))row['slot'+v.id]=currentRate(v);
  const gpu=latest?.hardware?.gpu;
  if(gpu?.available&&perfFresh(gpu,16000)){
   if(perfNumber(gpu.vram_total_bytes)&&perfNumber(gpu.vram_used_bytes)&&gpu.vram_total_bytes>=gpu.vram_used_bytes)
    row.free=(gpu.vram_total_bytes-gpu.vram_used_bytes)/1073741824;
   row.watts=gpu.power_w;
  }
  stream.push(row);
  while(stream.length>64||stream[0].ms<ms-60000)stream.shift();
 }
 function laneView(v){
  mode=v;pinnedAt=null;lastLegend='';
  lanes.hidden=v!=='cards';rates.hidden=v!=='bars';live.hidden=v==='cards'||v==='bars';
  for(const b of buttons.children)b.setAttribute('aria-pressed',String(b.dataset.view===v));
  unit.textContent=live.hidden?'Live lanes':'Live · 60 s';
  try{localStorage.setItem('bs-live-view',v)}catch{}
 }
 for(const [v,label] of modes){
  const b=node('button',label);b.type='button';b.dataset.view=v;
  b.onclick=()=>{laneView(v);paint()};buttons.append(b);
 }
 viewBar.append(unit,buttons);live.append(plot,key,readout);
 engine.append(top,message,summary,viewBar,live,lanes,rates);laneView(mode);
 function traces(){
  if(live.hidden||document.hidden||selectedPage!=='science')return;
  const end=lastEnd=Math.max(Date.now(),stream.at(-1)?.ms||0);
  const list=stream.filter(r=>r.ms>=end-60000),single=mode==='lines';
  const ids=[...new Set(list.flatMap(r=>Object.keys(r).filter(k=>k.startsWith('slot')).map(k=>Number(k.slice(4)))))].sort((a,b)=>a-b);
  const defs=single?ids.map(id=>['slot'+id,'Lane '+id,'tok/s']):workload;
  if(defs.length&&defs.every(([k])=>excluded.has(k)))excluded.delete(defs[0][0]);
  const chosen=defs.filter(([k])=>!excluded.has(k));
  const maxFor=k=>Math.max(0,...list.map(r=>r[k]).filter(perfNumber));
  const peak=Math.max(1,...chosen.map(([k])=>maxFor(k)));
  const laneMax=4*Math.ceil(peak/4),levels={};
  for(const [k] of defs)levels[k]=single?laneMax:Math.max(1,maxFor(k),k==='active'?maxFor('capacity'):0);
  const lines=defs.map(([k,label,u],i)=>[k,palette[i%palette.length],label,u]);
  const visible=lines.filter(([k])=>!excluded.has(k));
  // Draw active traces over the shared zero baseline for idle lanes.
  visible.sort(([a],[b])=>maxFor(a)-maxFor(b));
  const points=list.map(r=>{
   const row={at:r.at};
   for(const [k] of visible)if(perfNumber(r[k]))row[k]=single?r[k]:100*r[k]/levels[k];
   return row;
  });
  chart(plot.id,points,visible,single?laneMax:100,end);
  shown=list;
  const signature=JSON.stringify([mode,defs]);
  if(signature!==lastLegend){
   lastLegend=signature;key.replaceChildren();
   for(const [k,c,label] of lines){
    const b=node('button','');b.type='button';b.dataset.trace=k;b.style.setProperty('--ink',c);
    b.append(node('i',''),node('span',label),node('b',''));
    b.onclick=()=>{
     if(excluded.has(k))excluded.delete(k);
     else if(lines.some(([id])=>id!==k&&!excluded.has(id)))excluded.add(k);
     traces();
    };
    key.append(b);
   }
  }
  const stale=!list.length||end-list.at(-1).ms>8000;
  if(pinnedAt!=null&&(!list.length||pinnedAt<list[0].ms))pinnedAt=null;
  const chosenRow=pinnedAt==null?(stale?null:list.at(-1)):list.find(r=>r.ms===pinnedAt);
  const labels=[];
  for(const [i,[k,c,label,u]] of lines.entries()){
   const b=key.children[i],on=!excluded.has(k),v=chosenRow?.[k];
   const value=perfNumber(v)?fmt(v)+(['tok/s','GiB','W'].includes(u)?' '+u:''):'—';
   b.setAttribute('aria-pressed',String(on));
   b.lastChild.textContent=value;
   b.title=label+' · '+(on?'Hide':'Show')+' · scale 0–'+fmt(levels[k])+' '+u;
   if(on)labels.push(label+' '+value);
  }
  plot.setAttribute('aria-label',(single?'Lane speeds':'Workload')+' · 60 s · '+labels.join(' · '));
  plot.dataset.points=String(list.length);plot.dataset.traces=String(visible.length);
  const lead=pinnedAt!=null?when(pinnedAt):stale?'Waiting for feed':'Now';
  readout.textContent=lead+'  ·  '+(single?'Shared tok/s scale':'Independent scales · lanes use capacity · new requests per sample')+
   (list.length===1?'  Collecting the next reading…':'');
  if(pinnedAt!=null&&chosenRow){
   const ctx=plot.getContext('2d'),x=34+(plot.clientWidth-44)*(1-(end-pinnedAt)/60000);
   ctx.save();ctx.strokeStyle='#b7d1ed';ctx.lineWidth=1;ctx.setLineDash([3,3]);ctx.beginPath();ctx.moveTo(x,10);ctx.lineTo(x,plot.clientHeight-20);ctx.stroke();ctx.restore();
  }
 }
 function inspectLive(e){
  if(!shown.length)return;
  const r=plot.getBoundingClientRect(),at=lastEnd-60000+60000*(e.clientX-r.left-34)/Math.max(1,r.width-44);
  const row=shown.reduce((a,b)=>Math.abs(a.ms-at)<=Math.abs(b.ms-at)?a:b);
  const target=Math.abs(row.ms-at)<3000?row.ms:null;
  if(target!==pinnedAt){pinnedAt=target;traces()}
 }
 plot.onpointermove=inspectLive;plot.onclick=inspectLive;
 plot.onpointerleave=()=>{if(pinnedAt!=null){pinnedAt=null;traces()}};
 plot.onkeydown=e=>{
  if(!shown.length)return;
  const cur=pinnedAt==null?shown.length-1:shown.findIndex(r=>r.ms===pinnedAt);
  const ops={ArrowLeft:Math.max(0,cur-1),ArrowRight:Math.min(shown.length-1,cur+1),Home:0,End:-1,Escape:-1};
  if(!Object.hasOwn(ops,e.key))return;
  e.preventDefault();pinnedAt=shown[ops[e.key]]?.ms??null;traces();
 };
 new ResizeObserver(()=>{if(plot.clientWidth>0)traces()}).observe(plot);
 apps.append(node('h3','Local AI applications'),node('p','Windows process groups and memory usage. An open app alone does not establish active inference.','note'),processList);
 activity.body.append(engine);
 const historyRefresh=mountTokenChart(activity.body);
 activity.body.append(apps);
 const info=node('p','','note'),events=node('div','','ai-scroll'),logPanel=node('section','','panel');
 logPanel.append(node('h3','Session observations'),info,events);
 evidence.body.append(logPanel);
 function table(head,rows){
  const t=node('table','','ai-table'),h=t.createTHead().insertRow(),b=t.createTBody();
  for(const label of head)h.append(node('th',label));
  for(const fields of rows){
   const line=b.insertRow();
   for(const value of fields)line.insertCell().textContent=value;
  }
  return t;
 }
 function record(at,source,detail){
  log.unshift([when(at),source,detail]);if(log.length>120)log.pop();
 }
 function observations(){
  const s=latest?.system;
  const groups=new Map();
  if(perfFresh(s,5000))for(const p of s.processes||[]){
   const name=(p.name||'').replace(/\.exe$/i,'');
   if(!/^(hermes|basalt|codex|chatgpt|ollama( app)?|llama-server|lm studio|claude|antigravity|deus_ancilla|jan|vllm|koboldcpp|open-webui)$/i.test(name))continue;
   const g=groups.get(name)||{count:0,ram:0,cpu:0};
   g.count++;
   for(const [k,val] of [['ram',p.ram_bytes],['cpu',p.cpu_percent]])g[k]=perfNumber(val)&&g[k]!==null?g[k]+val:null;
   groups.set(name,g);
  }
  const rows=[...groups].sort((a,b)=>b[1].ram-a[1].ram).map(([app,g])=>[app,g.count,perfPct(g.cpu),gi(g.ram)]);
  const signature=JSON.stringify(rows.map(r=>r.slice(0,2)).sort());
  if(rows.length&&signature!==lastApps){
   lastApps=signature;
   record(Date.parse(s.sampled_at),'Windows',rows.map(r=>r[0]+' × '+r[1]).join(' · '));
  }
  return rows;
 }
 function paint(){
  const rows=observations();
  if(selectedPage==='performance'){overview();return}
  if(selectedPage==='evidence'){
   info.textContent='Up to 120 samples while this window is open. These show engine activity and process changes. They do not prove task completion or output quality.';
   events.replaceChildren(log.length?table(['Time','Source','Observation'],log):node('p','Waiting for observations.','note'));
   return;
  }
  if(selectedPage!=='science'||activity.body.hidden)return;
  historyRefresh();traces();
  processList.replaceChildren(rows.length?table(['Application','Processes','CPU','Memory'],rows):node('p',perfFresh(latest?.system,5000)?'No recognized AI applications in this sample.':'Windows counters unavailable.','note'));
  const e=sample,ok=e?.available&&Date.now()-e.sampled_at_ms<8000;
  if(!ok){
   title.textContent='Local inference';state.textContent=e?.stale?'Stale sample':'No live feed';
   message.textContent='Connect a local engine sampler to see per-lane speeds and queue depth. Windows process readings are shown separately.';
   summary.replaceChildren();lanes.replaceChildren();rates.replaceChildren();viewBar.hidden=!stream.length;return;
  }
  title.textContent=[e.service?.toUpperCase(),e.model].filter(Boolean).join(' · ')||'Local inference';
  state.textContent='Sampled '+when(e.sampled_at_ms);
  message.textContent=e.loading?'Loading model':!e.loaded?'Model not loaded':e.active_slots>0?'Processing requests':e.active_slots===0?'Idle · no active lanes':'Activity unknown';
  if(mode==='work')message.textContent+=' · '+fmt(e.active_slots)+' / '+fmt(e.slots_total)+' lanes · '+fmt(e.requests_total)+' requests';
  const liveRate=e.aggregate_decode_tok_s??(e.active_slots===0?0:null);
  const values=[['Active lanes',fmt(e.active_slots)+' / '+fmt(e.slots_total)],['Decode',fmt(liveRate)+' tok/s'],['Queued',fmt(e.slots_queued)],['Requests',fmt(e.requests_total)]];
  const gpu=latest?.hardware?.gpu;
  if(gpu?.available&&perfFresh(gpu,16000)){
   if(perfNumber(gpu.vram_total_bytes)&&perfNumber(gpu.vram_used_bytes)&&gpu.vram_total_bytes>0&&gpu.vram_used_bytes<=gpu.vram_total_bytes)
    values.push(['Free VRAM',((gpu.vram_total_bytes-gpu.vram_used_bytes)/1073741824).toFixed(2)+' GiB']);
   if(perfNumber(gpu.power_w))values.push(['GPU power',fmt(gpu.power_w)+' W']);
  }
  summary.replaceChildren(...values.map(([k,v])=>{
   const block=node('div','');block.append(node('span',k,'note'),node('strong',v));return block;
  }));
  viewBar.hidden=false;
  const liveValue=currentRate;
  const maxRate=Math.max(1,...e.slots.map(v=>liveValue(v)||0));
  const colors=['#36e0ff','#58eda4','#ffae50','#c092ff','#ff6888','#69a0ff'];
  if(!rates.hidden)rates.replaceChildren(...e.slots.map((v,i)=>{
   const rate=liveValue(v),row=node('div','','mgr-lane'),track=node('div','','mgr-track'),bar=node('i','');
   bar.style.width=(perfNumber(rate)?rate/maxRate*100:0)+'%';bar.style.setProperty('--series',colors[i%colors.length]);track.append(bar);
   row.append(node('span','Lane '+fmt(v.id)),track,node('strong',perfNumber(rate)?fmt(rate)+' tok/s':v.is_processing?'Measuring':'—'));
   row.title=(v.state||'Unknown')+' · shared scale up to '+fmt(maxRate)+' tok/s';return row;
  }));
  if(!rates.hidden&&!e.slots.length)rates.append(node('p','No individual lane readings supplied.','note'));
  if(!lanes.hidden)lanes.replaceChildren(...e.slots.map(lane=>{
   const box=node('div','','ai-lane');
   const mode=lane.is_processing?(lane.state==='unknown'?'Processing':lane.state):lane.state==='idle'?'Idle':lane.state;
   box.append(node('strong','Lane '+fmt(lane.id)+' · '+(mode||'Unknown')));
   if(lane.is_processing){
    box.classList.add('tm-lane-live');
    const parts=[perfNumber(lane.tok_s)?fmt(lane.tok_s)+' tok/s':'Measuring'];
    if(perfNumber(lane.generated))parts.push(fmt(lane.generated)+' generated');
    if(perfNumber(lane.draft_accept_pct)&&lane.draft_accept_pct<=100&&lane.state==='decoding')
     parts.push(fmt(lane.draft_accept_pct)+'% drafts accepted');
    if(perfNumber(lane.ttft_s))parts.push(fmt(lane.ttft_s)+' s to first token');
    box.append(node('div',parts.join(' · '),'tm-lane-rate'));
   }else if(lane.state==='idle')box.append(node('div','No active request','tm-lane-note'));
   if((lane.is_processing||lane.state==='idle')&&perfNumber(lane.ctx_used)&&perfNumber(lane.n_ctx)&&lane.n_ctx>0){
    const pct=Math.min(100,Math.max(0,lane.ctx_used*100/lane.n_ctx));
    const meter=node('div','','tm-lane-meter'+(pct>=95?' tm-full':pct>=80?' tm-near':''));
    const fill=node('i','');fill.style.width=pct+'%';meter.append(fill);
    const label=lane.is_processing?'Context '+fmt(pct)+'% · '+fmt(Math.max(0,lane.n_ctx-lane.ctx_used))+' tokens left':'Last context '+fmt(pct)+'% · '+fmt(lane.ctx_used)+' tokens';
    meter.title=fmt(lane.ctx_used)+' / '+fmt(lane.n_ctx)+' tokens';
    box.append(meter,node('div',label,'tm-lane-note'));
   }
   return box;
  }));
 }
 async function poll(){
  if(document.hidden||window.DEUS_READ_ONLY||reading)return;
  reading=true;
  try{
   const r=await fetch('/api/ai/activity',{cache:'no-store',signal:AbortSignal.timeout(3500)});
   sample=r.ok?await r.json():null;
   remember(sample);
   if(sample?.available&&sample.sampled_at_ms!==lastEvent){
    lastEvent=sample.sampled_at_ms;
    const active=sample.slots.filter(x=>x.is_processing).map(x=>'Lane '+fmt(x.id)+' · '+fmt(x.tok_s)+' tok/s');
    record(lastEvent,sample.service||'Engine',[sample.model,fmt(sample.active_slots)+' active',fmt(sample.slots_queued)+' queued',fmt(sample.requests_total)+' requests',...active].filter(Boolean).join(' · '));
   }
  }catch{sample=null}
  finally{reading=false;paint()}
 }
 window.drawAIWork=paint;
 setInterval(poll,2000);poll();
}

let scienceSelected='cec-cg';
function drawScience(d){
 const science=d.science||{},jobs=science.jobs||[];
 const running=jobs.filter(j=>['RUNNING','RUNNING_WITH_WARNING'].includes(j.state)).length;
 const complete=jobs.filter(j=>j.state==='COMPLETED').length;
 const attention=jobs.filter(j=>['EVIDENCE_ERROR','STALE_EVIDENCE','PROCESS_UNCONFIRMED','FAILED','TERMINAL_FAILURE'].includes(j.state)).length;
 $('science-summary').replaceChildren(...[`${running} running`,`${complete} completed`,`${attention} need attention`,`Evidence ${science.sampled_at?new Date(science.sampled_at).toLocaleTimeString():'unavailable'} · 5 s cache`].map(v=>node('span',v)));
 if(selectedPage!=='science'||$('science-summary').parentElement.hidden)return;
 const current=jobs.find(j=>j.id===scienceSelected)||jobs[0];
 $('science-jobs').replaceChildren(...jobs.map(j=>{const b=node('button','','science-job');b.setAttribute('aria-pressed',String(current?.id===j.id));b.append(node('strong',j.name),node('span',j.state.replaceAll('_',' '),'note'));b.onclick=()=>{scienceSelected=j.id;drawScience(latest)};return b}));
 if(!current){$('science-title').textContent='No science evidence available';$('science-warning').textContent=science.registry_error||'Observer has not supplied scientific job evidence yet.';return}
 $('science-title').textContent=current.name;$('science-state').textContent=current.state.replaceAll('_',' ');
 $('science-state').className='badge'+(current.state==='COMPLETED'?' good':attention&&['EVIDENCE_ERROR','STALE_EVIDENCE','PROCESS_UNCONFIRMED','FAILED','TERMINAL_FAILURE'].includes(current.state)?' bad':'');
 $('science-stage').textContent=current.stage;
 $('science-progress').replaceChildren(...(current.progress||[]).map(p=>{const box=node('div','','science-progress-row');box.append(node('span',p.unit),node('b',`${p.completed} / ${p.total}`));const bar=document.createElement('progress');bar.max=p.total;bar.value=p.completed;bar.setAttribute('aria-label',`${p.unit}: ${p.completed} of ${p.total}`);box.append(bar);return box}));
 const active=(current.processes||[]).filter(p=>p.alive);
 const facts=[['Evidence',current.evidence],['Observed live processes',String(active.length)],['Run elapsed (recorded)',duration(current.elapsed_seconds)],['ETA',current.state==='COMPLETED'?'Finished':Number.isFinite(current.eta_seconds)?duration(current.eta_seconds)+' · producer estimate':'Not enough measured progress'],['Checkpoint',current.checkpoint||'None reported'],['Live matched-process RAM',active.length?gi(active.reduce((n,p)=>n+(p.rss_bytes||0),0)):'No live scientific process'],['Recorded CPU time',duration(current.historical_cpu_seconds)],['Recorded peak RAM',current.peak_rss_bytes?gi(current.peak_rss_bytes):'Not recorded']];
 if(current.manifest)facts.push(['Authority',current.manifest]);if(Number.isFinite(current.worst_residual))facts.push(['Worst accepted residual',`${sci(current.worst_residual)} / ${sci(current.gate)}`]);
 $('science-facts').replaceChildren(...facts.flatMap(([k,v])=>[node('dt',k),node('dd',v??'Unknown')]));
 $('science-warning').textContent=[science.registry_error,...(current.warnings||[])].filter(Boolean).join('\n');$('science-warning').hidden=!$('science-warning').textContent;
 const workers=current.published_workers||[];$('science-workers-heading').textContent=workers.length?'Published worker results':'Process identities';
 $('science-workers').replaceChildren(...(workers.length?workers.map(w=>workerCard(w,true)):(current.processes||[]).map(p=>{const row=node('article','','worker');row.append(node('h3',`${p.role} · PID ${p.pid}`),node('p',p.alive?`Identity verified · CPUs ${(p.cpus||p.affinity||[]).join(', ')}`:p.issue||'Process not confirmed'),node('p',p.alive?`${gi(p.rss_bytes)} · user ${duration(p.user_seconds)} · kernel ${duration(p.kernel_seconds)}`:'No live resource claim'));return row})));
 $('science-note').textContent=current.note||science.policy;
}
['process-search','process-sort'].forEach(id=>$(id).addEventListener('input',()=>latest&&drawSystem(latest)));
let gpuToken=null,gpuState={},gpuPending=false;
const gpuCanEnable=new Set(['NOT_ENABLED','UNAVAILABLE','STOPPED','CONTROLLER_FAILED','ENABLE_CANCELLED_OR_FAILED']);
const gpuReady=new Set(['READY','IDLE','APPLIED_READBACK_VERIFIED','CANDIDATE_MEASURED','NO_CONSISTENT_GAIN','FIRMWARE_FANS_RESTORED','BASELINE_RESTORED']);
let lastGpuError='';

function selectedWorkload(){
 return $('tune-profile').value==='AI Work'&&$('ai-goal').value==='Apex'?'Apex':$('tune-profile').value;
}
function apexLimits(){
 const limits=gpuState.apex_limits_w,p=gpuState.sample?.power;
 return gpuState.apex_available===true&&Array.isArray(limits)&&limits.length===4&&
  limits[0]===p?.default_w&&limits.every((v,i)=>Number.isInteger(v)&&v>0&&(!i||v>limits[i-1]))&&
  limits[3]<=Math.min(p.limits_w?.[1],480,p.default_w+30,Math.floor(p.default_w*1.07))?limits:[];
}
function apexPlan(){
 return apexLimits().map((w,i)=>w+' W / '+(i?'+'+15*i+' MHz':'stock')).join(' · ');
}
function clearApexConsent(){
 $('apex-risk').checked=false;
}
function chooseWorkload(name){
 window.revealTest?.();
 if(gpuPending||gpuState.controller?.state==='TUNING'||!gpuToken)return;
 clearApexConsent();
 $('tune-profile').value=name==='Apex'?'AI Work':name;
 if(name==='Apex')$('ai-goal').value='Apex';
 controls();
 $('tune-profile').scrollIntoView({block:'center'});
 $('tune-profile').focus({preventScroll:true});
}
$('mode-gaming').onclick=()=>chooseWorkload('Gaming');
$('mode-apex').onclick=()=>chooseWorkload('Apex');
$('mode-drives').onclick=()=>selectPage('storage');
$('ai-goal').onchange=()=>{clearApexConsent();controls()};
$('apex-risk').onchange=controls;
function modeReadings(){
 const p=gpuState.sample,inv=latest?.system?.hardware_inventory?.providers||{};
 const cpu=invProvider(inv.cim)?.cpu?.data?.[0],sensor=latest?.hardware?.cpu_sensors;
 const slots=(invProvider(inv.memory)?.slots||[]).filter(m=>m.occupancy==='POPULATED');
 const t=sensor?.available&&Number.isFinite(sensor.package_temp_c)?sensor.package_temp_c+' °C':'temperature unavailable';
 $('mode-cpu').textContent=(cpu?.Name||'CPU identity unavailable')+' · '+t;
 $('mode-memory').textContent=slots.length?slots.map(m=>invBytes(m.capacity_bytes)+' at '+invRate(m,'configured_speed_raw')).join(' · '):'Configured speed unavailable';
 $('mode-gpu').textContent=p?.available&&p.power?p.power.current_w+' W set · '+p.power.default_w+' W factory · '+(p.power.limits_w?.[1]??'—')+' W driver maximum':'Live limits unavailable';
 $('mode-cooling').textContent=p?.fans?.values?.length?'GPU fan readback · '+p.fans.values.map(f=>f.duty+'% '+(f.policy===1?'manual':'auto')).join(' / '):'Fan data unavailable';
}
const workloadNotes={
 'Apex':'FP16 prompt processing and decoding. Pair higher core clocks with higher power limits. Three rounds, zero memory offset, GPU fans at 100% during testing. No changes to CPU or RAM clocks.',
 'Gaming':'Gaming OC · compare stock with +15, +30 and +45 MHz GPU core offsets. This FP32 calculation tests graphics clocks. Game FPS and stability require in-game testing.',
 'Math & Science':'FP64 double-precision calculations. Test factory clocks and +15, +30 and +45 MHz. Results are advisory. Keep production calculations at stock.',
 'AI Work':'Sustained FP16 prompt processing and decoding. Compare 100%, 95%, 90% and 85% of factory power at stock clocks. Recommend a lower limit only if measured draw falls and both phases stay within the timing limits.'
};
function goActive(p=gpuState.sample){
 const values=p?.fans?.values;
 return gpuState.controller?.go_cooling===true&&values?.length>0&&
  values.every(f=>f.policy===1&&(f.target_duty??f.duty)===100);
}
function showCooling(available,ready){
 const c=gpuState.controller||{},p=gpuState.sample,fans=p?.fans?.values||[];
 const go=goActive(),auto=fans.length>0&&fans.every(f=>f.policy===0);
 const connected=Boolean(gpuToken&&p?.available&&fans.length);
 const supported=typeof c.go_cooling==='boolean';
 const busy=gpuPending||['PREPARED','TUNING'].includes(c.state);
 const enabled=available&&connected&&supported&&!busy&&!gpuState.competing_controllers?.length&&
  (ready||c.state==='FAILED');
 const full=p?.fans?.limits_percent?.[1]>=100;
 $('fan-go').disabled=!enabled||go||!full||!(p.temperature_c>0&&p.temperature_c<80);
 $('fan-auto').disabled=!enabled||(auto&&!c.go_cooling);
 $('fan-enable').hidden=!gpuCanEnable.has(c.state);
 $('fan-enable').disabled=$('gpu-enable').disabled;
 $('fan-go').setAttribute('aria-pressed',String(connected&&go));
 $('fan-auto').setAttribute('aria-pressed',String(connected&&auto));
 const remaining=c.manual_lease_expires?Math.max(0,Math.ceil(c.manual_lease_expires-Date.now()/1000)):null;
 $('gpu-cooling-mode').textContent=!connected?'Unavailable':go?'GO · 100% target · no timer':
  auto?'Firmware Auto':remaining!==null?'Fixed duty · '+Math.floor(remaining/60)+'m '+remaining%60+'s left':
  c.go_cooling?'Awaiting GO readback':'Manual fan control';
 $('gpu-cooling-now').textContent=connected?[p.temperature_c+' °C',...fans.map(f=>
  'Fan '+(f.index+1)+' · '+(Number.isFinite(f.duty)?f.duty+'%':'unavailable')+
  (f.policy===1&&Number.isFinite(f.target_duty)&&f.duty!==f.target_duty?' → '+f.target_duty+'% target':''))].join('     '):'Waiting for live GPU readback';
 $('gpu-cooling-status').textContent=lastGpuError||c.error||c.reason||
  (busy?'Controller busy · awaiting readback':gpuState.competing_controllers?.length?'Blocked by '+gpuState.competing_controllers.join(', '):
  !supported?(c.note||(gpuCanEnable.has(c.state)?'Enable GPU Controller below to unlock GPU fan controls.':'Enable the updated GPU controller to use fan controls.')):
  !full?'100% fan support unavailable':!(p.temperature_c>0&&p.temperature_c<80)?'GO requires a valid temperature below 80 °C.':'');
 const mode=$('gpu-fan-mode');
 if(c.go_cooling===true)mode.value='go';
 else if(mode.value==='go')mode.value='automatic';
 mode.disabled=c.go_cooling===true;
}
$('fan-enable').onclick=()=>gpuCommand({action:'enable'});
$('fan-go').onclick=()=>gpuCommand({action:'fan_max',acknowledge_risk:true});
$('fan-auto').onclick=()=>gpuCommand({action:'fan_auto',acknowledge_risk:true});
function isIdleUtilization(p){
 if(!p)return false;
 const u=p.utilization_percent;
 if(typeof u!=='number'||!Number.isFinite(u)||u<0||u>100)return false;
 if(p.power_w!==undefined&&p.power_w!==null){
  const pw=p.power_w;
  if(typeof pw!=='number'||!Number.isFinite(pw)||pw<=0)return false;
 }
 const ps=p.pstate;
 if(ps==='P8'||ps==='P10'||ps==='P12'){
  if(p.power_w!==undefined&&p.power_w!==null){
   const defW=(Number.isFinite(p.power?.default_w)&&p.power.default_w>0)?p.power.default_w:450;
   if(p.power_w>Math.max(90,0.25*defW))return false;
  }
  return u<=60;
 }
 return u<=10;
}
function isNonStockForTune(p){
 if(!p?.available)return false;
 if(!Number.isFinite(p.power?.default_w))return true;
 if(Math.abs(p.power.current_w-p.power.default_w)>0.5)return true;
 if(p.core_offset?.current!==0||p.memory_offset?.current!==0)return true;
 if(gpuState.controller?.fan_curve)return true;
 if(p.fans?.values?.length&&!goActive(p)&&p.fans.values.some(f=>f.policy!==0))return true;
 return false;
}
function tuneBlockers(p,ai){
 if(!p?.available)return ['Waiting for GPU readback'];
 const reasons=[];
 if(!isIdleUtilization(p)){
  const u=p.utilization_percent,ps=p.pstate,pw=p.power_w;
  const validU=typeof u==='number'&&Number.isFinite(u)&&u>=0&&u<=100;
  const hasPw=pw!==undefined&&pw!==null;
  const validPw=!hasPw||(typeof pw==='number'&&Number.isFinite(pw)&&pw>0);
  const defW=(Number.isFinite(p.power?.default_w)&&p.power.default_w>0)?p.power.default_w:450;
  if(!validU)
   reasons.push('GPU utilization reading invalid');
  else if(!validPw)
   reasons.push('GPU board power reading invalid');
  else if(['P8','P10','P12'].includes(ps)&&hasPw&&pw>Math.max(90,0.25*defW))
   reasons.push(`GPU must be idle (board power ${Math.round(pw)} W above idle ceiling)`);
  else if(['P8','P10','P12'].includes(ps)&&u>60)
   reasons.push(`GPU must be idle (desktop ${Math.round(u)}% > 60% in ${ps})`);
  else
   reasons.push('GPU must be idle (10% or less)');
 }
 if(!(p.temperature_c>0&&p.temperature_c<65))reasons.push('GPU must be below 65 °C');
 if((ai||Number.isFinite(p.vram_total_bytes))&&(!(p.vram_total_bytes-p.vram_used_bytes>=2*1024**3)||p.vram_used_bytes>=p.vram_total_bytes*.8))
  reasons.push('Unload resident models before testing (under 80% VRAM used and at least 2 GiB free)');
 if(!Number.isFinite(p.power?.default_w)||!p.fans?.values?.length)
  reasons.push('Missing GPU power or fan telemetry');
 return reasons;
}
function measuredAllowed(c,p){
 if(!p?.available||!p.uuid||!p.driver||c.uuid!==p.uuid||c.driver!==p.driver||
    c.state!=='CANDIDATE_MEASURED'||c.stock_restored!==true||!c.settings||
    c.profile!==selectedWorkload())return false;
 if(c.profile==='Apex'){
  const limits=apexLimits(),index=limits.indexOf(c.selected_power_w),s=c.settings;
  return index>0&&s.power_limit_w===limits[index]&&s.core_offset_mhz===index*15&&
   c.selected_core_offset_mhz===index*15&&s.memory_offset_mhz===0&&s.fan_mode==='automatic';
 }
 if(c.profile==='Gaming')return c.settings.power_limit_w===p.power?.default_w&&c.settings.memory_offset_mhz===0&&c.settings.fan_mode==='automatic'&&[15,30,45].includes(c.selected_core_offset_mhz)&&c.settings.core_offset_mhz===c.selected_core_offset_mhz;
 if(c.profile!=='AI Work')return false;
 const s=c.settings;
 return [85,90,95].includes(c.selected_cap_percent)&&s.core_offset_mhz===0&&s.memory_offset_mhz===0&&
  s.fan_mode==='automatic'&&s.power_limit_w>0&&s.power_limit_w<p.power?.default_w&&
  Math.abs(s.power_limit_w-p.power.default_w*c.selected_cap_percent/100)<=.5;
}
function workloadStatus(c){
 const progress=$('tune-progress'),result=$('tune-result');
 progress.max=c.total_trials||12;
 progress.value=0;
 if(c.state==='TUNING'){
  progress.value=c.completed_trials||0;
  const step=c.profile==='Apex'?String(c.power_limit_w??'—')+' W · +'+(c.offset_mhz??0)+' MHz':c.profile==='AI Work'?`${c.power_limit_w??'—'} W ceiling`:`+${c.offset_mhz??0} MHz`;
  result.textContent=c.profile?`${c.profile} · Trial ${progress.value+1} / ${progress.max} · ${step} · ${Math.round(c.elapsed_seconds||0)} s · ${c.temperature_c??'—'} °C`:'Starting trial…';
 }else if(['CANDIDATE_MEASURED','NO_CONSISTENT_GAIN'].includes(c.state)){
  progress.value=progress.max;
  const win=c.state==='CANDIDATE_MEASURED';
  const restored=c.stock_restored?(c.go_cooling?'Stock clocks and power verified. GO cooling active.':'Stock restoration verified.'):'Stock restoration unverified.';
  if(c.profile==='Apex'){
   const summary=Object.entries(c.cap_results||{}).map(([watts,x])=>watts+' W · '+(Number.isFinite(x.kernel_speedup)?x.kernel_speedup.toFixed(3)+'×':'—')).join(' / ');
   result.textContent=(win?'Apex OC candidate · '+c.selected_power_w+' W · +'+c.selected_core_offset_mhz+' MHz':'Apex OC · no consistent speedup. Keep stock clocks and power.')+
    '\n'+summary+'\n'+restored+' No candidate was applied.';
  }else if(c.profile==='AI Work'){
   const chosen=c.selected_cap_percent;
   const fmt=n=>Number.isFinite(n)?n.toFixed(1):'—';
   const draw=Object.entries(c.cap_results||{}).sort(([a],[b])=>Number(b)-Number(a))
    .map(([cap,v])=>cap+'% → '+fmt(v.mean_power_w_median)+' W').join(' · ');
   result.textContent=(win?`AI Work candidate: ${c.settings.power_limit_w} W (${chosen}%), stock clocks.`:'AI Work: no qualifying lower cap. Keep stock power.')+
    '\nMedian board draw: '+draw+'\n'+restored+' No candidate was applied.';
  }else{
   result.textContent=(c.profile||'GPU')+' · '+(win?`Candidate +${c.selected_core_offset_mhz} MHz`:'No consistent gain')+
    ` · Synthetic kernel ratio ${c.kernel_speedup?.toFixed(3)}×\n${restored} No candidate was applied.`;
  }
 }else result.textContent=c.error||'';
}

let selectedReadOnlyGpu=null;
function controls(){
 const c=gpuState.controller||{}, state=c.state;
 const remote=Boolean(window.DEUS_READ_ONLY||latest?.phone_view_read_only);
 const roSelected=Boolean(selectedReadOnlyGpu);
 const portable=gpuState.controls_available===false||state==='NOT_CONFIGURED'||state==='NO_BROKER';
 const available=Boolean(!remote&&!roSelected&&gpuToken&&!gpuPending);
 const controllerReady=available&&gpuReady.has(state)&&!gpuState.competing_controllers?.length;
 const ready=controllerReady&&!c.fan_curve, risk=$('gpu-risk').checked;
 const showEnable=!remote&&!roSelected&&!portable&&gpuCanEnable.has(state)&&!gpuState.competing_controllers?.length;
 $('gpu-enable').hidden=!showEnable;
 $('gpu-enable').disabled=!gpuState.sample?.available||!available||!showEnable;
 showCooling(available,ready);
 $('gpu-reset').disabled=!available||!!gpuState.competing_controllers?.length||(!gpuReady.has(state)&&!['RECOVERY_REQUIRED','FAILED'].includes(state));
 const profile=$('tune-profile');
 if(state==='TUNING'&&c.profile){
  const test=c.profile==='Apex'?'AI Work':c.profile;
  if(profile.value!==test)profile.value=test;
  if(test==='AI Work')$('ai-goal').value=c.profile;
 }
 const ai=profile.value==='AI Work',apex=selectedWorkload()==='Apex';
 const running=state==='TUNING'||gpuPending;
 profile.disabled=running;
 $('ai-goal').disabled=running;
 $('ai-options').hidden=!ai;
 $('upper-ack').hidden=!apex;
 const plan=apexPlan();
 $('apex-plan').textContent=plan||'This controller has no verified upper power range. Select Efficiency to test lower limits.';
 $('apex-risk').disabled=running||!plan||!risk;
 const apexSpan=document.getElementById('apex-risk-text');
 if(apexSpan){
  const limits=apexLimits();
  apexSpan.textContent=limits.length?`Allow >${limits[0]} W Apex GPU power sweep up to ${limits[limits.length-1]} W`:'Allow >450 W Apex GPU power sweep up to 480 W';
 }
 $('show-gpu-risk').hidden=true;
 $('show-gpu-risk').onclick=()=>{$('gpu-risk').scrollIntoView({block:'center'});$('gpu-risk').focus({preventScroll:true})};
 $('mode-apex').disabled=running;
 $('mode-gaming').disabled=running;
 if(!gpuToken||!risk||!plan||gpuState.competing_controllers?.length||state==='FAILED')clearApexConsent();
 $('tune-description').textContent=workloadNotes[selectedWorkload()];
 modeReadings();
 const blockers=tuneBlockers(gpuState.sample,ai);
 if(apex&&!plan)blockers.push('Upper power testing unavailable');
 const upperOK=!apex||!!(plan&&$('apex-risk').checked);
 const statusNotes=[];
 if(blockers.length===0&&gpuState.sample?.available){
  if(['P8','P10','P12'].includes(gpuState.sample.pstate)&&gpuState.sample.utilization_percent>10)
   statusNotes.push(`Idle ${gpuState.sample.pstate} · desktop ${Math.round(gpuState.sample.utilization_percent)}%`);
  if(isNonStockForTune(gpuState.sample))
   statusNotes.push('Non-Stock settings active · Start Tune prepares Stock automatically');
 }
 $('tune-checks').textContent=state==='TUNING'?'':(blockers.length?blockers.join(' · '):statusNotes.join(' · '));
 const powerBox=$('power-limit'),factory=gpuState.sample?.power?.default_w;
 if(Number.isFinite(factory)&&powerBox.dataset.limits!==String(factory)){
  powerBox.min=String(Math.ceil(gpuState.sample.power.limits_w?.[0]??0));
  powerBox.max=String(Math.floor(factory));
  powerBox.value=powerBox.max;
  powerBox.dataset.limits=String(factory);
 }
 const caps=gpuState.sample?.capabilities;
 const incomplete=caps&&['core_offset','memory_offset','fans','power'].some(k=>!caps[k]?.readback_supported);
 $('gpu-apply').disabled=!ready||!risk||!!incomplete;
 $('gpu-tune').disabled=!controllerReady||!risk||!upperOK||blockers.length>0;
 $('gpu-tune').textContent=apex?'Start Apex OC test':profile.value==='Gaming'?'Test gaming overclock':'Start measured tuning';
 $('gpu-cancel').disabled=remote||!gpuToken||state!=='TUNING';
 document.querySelectorAll('[data-gpu-preset]').forEach(b=>b.disabled=!ready||!risk);
 $('gpu-fan-duty').disabled=$('gpu-fan-mode').value!=='manual';
 const measured=$('gpu-apply-measured');
 if(measured){
  measured.hidden=!measuredAllowed(c,gpuState.sample);
  measured.disabled=measured.hidden||!ready||!risk||!upperOK;
  measured.textContent=apex?'Apply measured Apex OC':ai?'Apply measured AI power limit':'Apply measured Gaming candidate';
 }
 const access=$('preset-access');
 if(access)access.textContent=!gpuToken?'GPU commands unavailable.':gpuState.competing_controllers?.length?'Blocked by '+gpuState.competing_controllers.join(', ')+'.':!gpuReady.has(state)?
  'Controller · '+(state||'unknown'):!risk?
  'Check "Allow GPU clock, power & fan controls" in the Permissions bar above.':
  'Manual GPU jobs lock out automatic GPU changes. CPU tuning stays independent.';
 window.refreshGpuLink?.();window.syncCoolingPanel?.();window.syncUnifiedControls?.();window.updateThreePillars?.();window.syncTunerQuickActions?.();
}
async function gpuCommand(value){if(gpuPending||!gpuToken)return;lastGpuError='';gpuPending=true;controls();try{const r=await fetch('/api/gpu/command',{method:'POST',headers:{'Content-Type':'application/json','X-Deus-Token':gpuToken},body:JSON.stringify(value),signal:AbortSignal.timeout(10000)}),d=await r.json();if(!r.ok)throw Error(d.error||r.status);$('gpu-controller-state').textContent=`${d.state} · no success claim until driver readback`;return d; }catch(e){lastGpuError='Command rejected: '+e.message;$('gpu-controller-state').textContent=lastGpuError;window.setTimeout(()=>gpuRefresh(),5000);return}finally{gpuPending=false;controls()}}
const deviceChoice=node('select');
deviceChoice.id='gpu-device';
const deviceLabel=node('label','NVIDIA adapter ');
deviceLabel.append(deviceChoice);
$('gpu-control-device').before(deviceLabel);
deviceChoice.onchange=()=>{
 selectedReadOnlyGpu=null;
 $('gpu-risk').checked=false;
 $('apex-risk').checked=false;
 for(const id of ['core-offset','memory-offset','power-limit'])$(id).value='';
 gpuCommand({action:'select',device:deviceChoice.value}).then(()=>gpuRefresh());
};
function renderTunerGpuSelector(d){
 const host=$('tuner-gpu-tabs'),sum=$('tuner-gpu-selector-summary'),banner=$('tuner-gpu-readonly-banner');
 if(!host)return;
 const inactiveStates=new Set(['NOT_ENABLED','UNAVAILABLE','STOPPED','CONTROLLER_FAILED','ENABLE_CANCELLED_OR_FAILED',undefined,'']);
 const ctrlState=d.controller?.state;
 const canSwitch=!window.bsTunerQuickBusy&&!gpuPending&&inactiveStates.has(ctrlState)&&Boolean(gpuToken);
 const nvList=Array.isArray(d.devices)&&d.devices.length?d.devices:(d.sample?.available?[{index:0,uuid:d.sample.uuid||d.selected||'nvml:0',id:d.sample.uuid||'nvml:0',name:d.sample.name||'NVIDIA GPU',vendor:'NVIDIA',tunable:true,read_only:false,temperature_c:d.sample.temperature_c,utilization_percent:d.sample.utilization_percent,power_w:d.sample.power_w,power_limit_w:d.sample.power?.current_w}]:[]);
 const otherList=Array.isArray(d.other_devices)&&d.other_devices.length?d.other_devices:allDetectedGpus(latest).filter(x=>x&&x.inventory_only).map((o,i)=>({
  index:nvList.length+i,id:o.id||('wmi:'+i),uuid:null,name:o.name,vendor:gpuVendorLabel(o),adapter_type:o.adapter_type||'other',driver:o.driver,windows_status:o.windows_status,pnp_device_id:o.pnp_device_id,adapter_ram_bytes:o.adapter_ram_bytes,tunable:false,read_only:true,reason:o.reason
 }));
 const allDevs=Array.isArray(d.all_devices)&&d.all_devices.length?d.all_devices:[...nvList,...otherList];
 if(selectedReadOnlyGpu){
  const still=allDevs.find(x=>x.read_only&&(x.id===selectedReadOnlyGpu.id||x.name===selectedReadOnlyGpu.name));
  if(still)selectedReadOnlyGpu=still;
  else selectedReadOnlyGpu=null;
 }
 const nvCount=allDevs.filter(x=>!x.read_only).length,roCount=allDevs.length-nvCount;
 if(sum){
  if(!allDevs.length)sum.textContent='No GPUs detected yet';
  else sum.textContent=`${nvCount} tunable NVIDIA GPU${nvCount===1?'':'s'}${roCount?` · ${roCount} read-only adapter${roCount===1?'':'s'}`:''}${!canSwitch&&nvCount>1?' · stop controller session to switch GPU':''}`;
 }
 host.replaceChildren();
 for(const [i,dev] of allDevs.entries()){
  const idx=dev.index??i;
  const isRo=Boolean(dev.read_only||dev.tunable===false);
  const isSelected=isRo?(selectedReadOnlyGpu&&(selectedReadOnlyGpu.id===dev.id||selectedReadOnlyGpu.name===dev.name)):(!selectedReadOnlyGpu&&(dev.uuid?(dev.uuid===(d.selected||d.sample?.uuid)||nvList.length===1):i===0));
  const btn=node('button','','tuner-gpu-tab'+(isRo?' tuner-gpu-readonly':''));
  btn.type='button';
  btn.dataset.tunerGpuId=dev.uuid||dev.id||String(idx);
  btn.dataset.tunerGpuIndex=String(idx);
  btn.setAttribute('aria-pressed',String(Boolean(isSelected)));
  const top=node('div','','tuner-gpu-tab-top');
  top.append(node('strong',`GPU ${idx}: ${dev.name||'GPU'}`),node('span',isRo?'READ-ONLY':(isSelected?'ACTIVE TARGET':'NVML'),'badge'+(isRo?' ws-badge-muted':'')));
  const metaTxt=isRo
   ?`${gpuVendorLabel(dev)} · Driver ${dev.driver||'Unavailable'} · ${dev.windows_status||'OK'} · Non-tunable`
   :[
     perfNumber(dev.temperature_c)?`${Math.round(dev.temperature_c)} °C`:null,
     perfNumber(dev.utilization_percent)?`${Math.round(dev.utilization_percent)}% util`:null,
     perfNumber(dev.power_w)?`${dev.power_w.toFixed(0)} W`:null,
     dev.uuid?dev.uuid.slice(0,14)+'…':null
    ].filter(Boolean).join(' · ')||'NVIDIA NVML target';
  btn.append(top,node('div',metaTxt,'tuner-gpu-tab-meta'));
  btn.disabled=Boolean(window.bsTunerQuickBusy)||(!isRo&&!isSelected&&!canSwitch&&nvCount>1);
  btn.onclick=()=>{
   if(window.bsTunerQuickBusy)return;
   if(isRo){
    selectedReadOnlyGpu=dev;
    renderTunerGpuSelector(d);
    controls();
    return;
   }
   selectedReadOnlyGpu=null;
   if(dev.uuid&&dev.uuid!==d.selected&&d.devices?.some(x=>x.uuid===dev.uuid)){
    if(!canSwitch)return;
    $('gpu-risk').checked=false;$('apex-risk').checked=false;
    for(const id of ['core-offset','memory-offset','power-limit'])$(id).value='';
    deviceChoice.value=dev.uuid;
    gpuCommand({action:'select',device:dev.uuid}).then(()=>gpuRefresh());
   }else{
    renderTunerGpuSelector(d);
    controls();
   }
  };
  host.append(btn);
 }
 if(banner){
  if(selectedReadOnlyGpu){
   banner.hidden=false;
   banner.textContent=`Read-Only Adapter: ${selectedReadOnlyGpu.name} (${gpuVendorLabel(selectedReadOnlyGpu)} · Driver ${selectedReadOnlyGpu.driver||'Unavailable'} · Status ${selectedReadOnlyGpu.windows_status||'OK'}). Clock, power, and fan tuning controls require an NVIDIA NVML GPU. Select an NVIDIA GPU above to enable tuning.`;
  }else{
   banner.hidden=true;banner.textContent='';
  }
 }
}
function presentDevice(d){
 const devices=d.devices||[];
 deviceLabel.hidden=!devices.length;
 const inactiveStates=new Set(['NOT_ENABLED','UNAVAILABLE','STOPPED','CONTROLLER_FAILED','ENABLE_CANCELLED_OR_FAILED',undefined,'']);
 deviceChoice.disabled=devices.length<2||gpuPending||!inactiveStates.has(d.controller?.state)||!gpuToken;
 const sig=JSON.stringify(devices.map(x=>[x.index,x.uuid,x.name]));
 if(deviceChoice.dataset.signature!==sig){
  deviceChoice.dataset.signature=sig;
  deviceChoice.replaceChildren(...devices.map(x=>new Option('GPU '+x.index+': '+x.name,x.uuid)));
 }
 if(d.selected)deviceChoice.value=d.selected;
 renderTunerGpuSelector(d);
 const p=d.sample||{};
 const bounds=[];
 for(const [id,cap,lo,hi] of [['core-offset',p.core_offset,-250,150],['memory-offset',p.memory_offset,-500,500]]){
  if(cap&&Number.isFinite(cap.min)&&Number.isFinite(cap.max)){
   const field=$(id);field.min=Math.max(lo,cap.min);field.max=Math.min(hi,cap.max);
   bounds.push((id==='core-offset'?'Core ':'Memory ')+field.min+' to '+field.max+' MHz');
  }
 }
 const power=$('power-limit');
 if(p.power?.limits_w){
  power.min=p.power.limits_w[0];power.max=Math.min(p.power.default_w,p.power.limits_w[1]);
  if(!power.matches(':focus')&&power.dataset.initialized!==p.uuid){
   power.value=p.power.current_w;power.dataset.initialized=p.uuid;
  }
  bounds.push('Power '+power.min+' to '+power.max+' W');
 }
 const unsupported=Object.entries(p.capabilities||{}).filter(([k,v])=>!v.readback_supported).map(([k,v])=>k+' · '+v.error);
 if(d.competing_controllers?.length)bounds.unshift('Writes blocked by '+d.competing_controllers.join(', '));
 $('device-bounds').textContent=bounds.concat(unsupported).join(' / ');
}
const boundsText=node('p','','note');boundsText.id='device-bounds';$('gpu-control-device').after(boundsText);
async function gpuRefresh(){if(window.DEUS_READ_ONLY||latest?.phone_view_read_only){$('gpu-controller-state').textContent='Phone viewer is read-only. GPU changes require a local click.';gpuToken=null;controls();return}try{const r=await fetch('/api/gpu',{cache:'no-store',signal:AbortSignal.timeout(5000)}),d=await r.json();if(!r.ok)throw Error(d.error||r.status);gpuState=d;gpuToken=d.request_token;presentDevice(d);const p=d.sample||{},c=d.controller||{};$('gpu-control-device').textContent=p.available?`${p.name} · driver ${p.driver} · ${p.temperature_c} °C · ${p.elevated?'elevated':'dashboard unprivileged'}`:(p.error||p.reason||'GPU telemetry unavailable');$('gpu-settings-readback').textContent=p.core_offset?`Live readback: core ${p.core_offset.current} MHz offset · memory ${p.memory_offset?.current??'?'} MHz offset · power ${p.power?.current_w??'?'} W · fans ${(p.fans?.values||[]).map(f=>`${f.index+1} · ${f.duty}% ${f.policy===1?'manual':'firmware'}`).join(', ')}`:'Driver capabilities unavailable';$('gpu-controller-state').textContent=`Controller: ${c.state}\n${c.error||c.note||c.reason||''}${c.rollback?'\nRollback: '+c.rollback.state:''}`;workloadStatus(c);controls()}catch(e){gpuToken=null;$('gpu-controller-state').textContent=`GPU controls unavailable: ${e.message}`;controls()}}
$('gpu-risk').onchange=controls;$('gpu-fan-mode').onchange=controls;$('gpu-enable').onclick=()=>gpuCommand({action:'enable'});$('gpu-reset').onclick=()=>gpuCommand({action:'reset',acknowledge_risk:true});$('gpu-apply').onclick=()=>{
 const fields=['core-offset','memory-offset','power-limit'];
 if($('gpu-fan-mode').value==='manual')fields.push('gpu-fan-duty');
 for(const id of fields){const field=$(id);field.required=true;if(!field.reportValidity())return}
 const settings={core_offset_mhz:Number($('core-offset').value),memory_offset_mhz:Number($('memory-offset').value),power_limit_w:Number($('power-limit').value),fan_mode:$('gpu-fan-mode').value==='go'?'automatic':$('gpu-fan-mode').value};if(settings.fan_mode==='manual')settings.fan_percent=Number($('gpu-fan-duty').value);gpuCommand({action:'apply',settings,acknowledge_risk:$('gpu-risk').checked})};$('tune-profile').onchange=()=>{clearApexConsent();controls()};
$('gpu-tune').onclick=()=>{
 const profile=selectedWorkload();
 const prepField=isNonStockForTune(gpuState.sample)?{prepare_stock:true}:{};
 if(profile==='Apex'){
  if(!apexPlan()||!$('apex-risk').checked||!$('gpu-risk').checked||$('gpu-tune').disabled)return;
  if(confirm('Start Apex OC for AI Work? '+apexPlan()+'. GPU fans will run at 100%. This can cause instability, data loss or increased heat. Save work first. The controller attempts to restore stock after testing.'))
   gpuCommand({action:'tune',profile,acknowledge_risk:true,acknowledge_upper_power:true,...prepField});
  return;
 }
 const mode=profile==='AI Work'?'temporary reductions in the power ceiling at stock clocks':'temporary GPU core offsets';
 if(confirm(`Start ${profile} tuning? Save work and close GPU applications. This runs up to six minutes of synthetic load with ${mode}. Stock settings are restored afterward.`))
  gpuCommand({action:'tune',profile,acknowledge_risk:$('gpu-risk').checked,...prepField});
};
$('gpu-cancel').onclick=()=>gpuCommand({action:'cancel'});
for(const name of ['Stock','Developing','Math & Science','AI Work','Quiet']){const b=node('button',name==='AI Work'?'AI Work baseline':name);b.dataset.gpuPreset=name;b.disabled=true;b.onclick=()=>{
 if(name==='AI Work'&&gpuState.presets?.[name]?.power_fraction!==1){lastGpuError='AI Work requires the updated controller.';controls();return}
 if(name==='AI Work'&&!confirm('Set the AI Work baseline at stock clocks and factory power? Active GO cooling stays on. For an overclock, choose AI Work → Apex OC.'))return;
 gpuCommand({action:'preset',profile:name,acknowledge_risk:$('gpu-risk').checked});
};b.onfocus=b.onmouseenter=()=>$('preset-description').textContent=gpuState.presets?.[name]?.description||'Policy preset; no measured speed claim';$('gpu-presets').append(b)}
// Register Lighting Studio before navigation initialization so it joins the Win11 vertical rail.
panel('lighting','Lighting Studio',heading('Lighting Studio','BrainSlayer Neon & Chassis RGB · local HUD active · zero driver writes')+
 '<div class="lighting-grid">'+
  '<section class="panel lighting-stage-card">'+
   '<div class="row"><h3>3D Chassis RGB Stage</h3><span class="badge" id="lighting-mode-badge">HUD + 3D RIG LIVE</span></div>'+
   '<div class="lighting-preview-box" id="lighting-preview-box"><div id="lighting-rig-preview" style="width:100%;display:flex;justify-content:center"></div><div class="note" id="lighting-live-readout">Zone sync ready · click any zone below or on the 3D rig</div></div>'+
   '<h4>Lighting zones</h4><div class="zone-pills" id="lighting-zones" role="group" aria-label="Lighting zones"></div>'+
  '</section>'+
  '<section class="panel">'+
   '<h3>Neon Effects &amp; Palette</h3>'+
   '<p class="note">Controls Deus OS HUD rails and 2.5D Cyber-Rig zones in real time. Zero background daemon or GPU shader tax.</p>'+
   '<div class="effect-grid" id="lighting-effects" role="group" aria-label="Lighting effects"></div>'+
   '<h4>Heavy Metal &amp; Cyberpunk Swatches</h4>'+
   '<div class="swatch-bar" id="lighting-swatches"></div>'+
   '<div class="fader-row"><label for="lighting-custom-color">Custom zone hex</label><input id="lighting-custom-color" type="color" value="#00e5ff"><span id="lighting-hex-label" class="small muted">#00E5FF</span></div>'+
   '<div class="fader-row"><label for="lighting-intensity">Neon intensity</label><input id="lighting-intensity" type="range" min="25" max="140" value="100"><span id="lighting-intensity-val" class="small">100%</span></div>'+
   '<div class="button-row"><button id="lighting-reset" type="button">Reset BrainSlayer Defaults</button></div>'+
  '</section>'+
  '<div class="rgb-adapters" aria-label="Hardware RGB adapter slots">'+
   '<section class="adapter-card"><div class="adapter-head"><strong>OpenRGB SDK Bridge</strong><span class="badge" style="color:var(--orange)">Unconfigured</span></div><span class="note">Endpoint 127.0.0.1:6742 · Opt-in local socket bridge not enabled in this build. No unsolicited port probes.</span></section>'+
   '<section class="adapter-card"><div class="adapter-head"><strong>Windows Dynamic Lighting</strong><span class="badge" style="color:var(--orange)">Unconfigured</span></div><span class="note">HID LampArray provider slot · Passive HUD preview active; no OS lighting override applied.</span></section>'+
   '<section class="adapter-card"><div class="adapter-head"><strong>Mainboard / GPU ARGB</strong><span class="badge" style="color:var(--orange)">Unconfigured</span></div><span class="note">ASUS Aura / SMBus writes disabled by safety policy to prevent memory-bus contention during science &amp; OC sweeps.</span></section>'+
  '</div>'+
 '</div>');
panel('workstation','AI Workstation',
 '<div class="page-heading">'+
  '<div class="heading-title-cluster"><h2>AI Workstation</h2><span class="sub-tag">MULTI-GPU UUID · 12-STEP PROFILES · VERDANT VISION (:8772) · VERDANT MIND v1.5</span></div>'+
  '<div class="ws-head-actions">'+
   '<span class="badge" id="ws-active-badge">Profile: loading…</span>'+
   '<span class="badge ws-badge-muted" id="ws-readiness-badge">Readiness: —</span>'+
   '<span class="badge ws-badge-muted" id="ws-intensity-badge">Learning: —</span>'+
   '<button type="button" id="ws-open-work-agents">Work &amp; Agents Charts ›</button>'+
   '<button type="button" id="ws-refresh-btn">Refresh</button>'+
  '</div>'+
 '</div>'+
 '<section class="panel ws-permissions-bar" id="ws-permissions-bar" aria-label="Workstation switch permissions and controls">'+
  '<div class="ws-perm-row">'+
   '<label class="ws-perm-check"><input type="checkbox" id="ws-ack-switch"><span>Allow 12-step transactional profile switch (managed inference engines only; unrelated user apps untouched)</span></label>'+
   '<label class="ws-perm-check"><input type="checkbox" id="ws-dry-run"><span>Dry-run validation mode</span></label>'+
   '<div class="ws-perm-controls">'+
    '<label class="ws-intensity-label" for="ws-learning-intensity">Learning intensity '+
     '<select id="ws-learning-intensity" aria-label="Verdant Mind learning intensity">'+
      '<option value="research">research</option><option value="creative">creative</option><option value="gaming">gaming</option><option value="idle">idle</option>'+
     '</select>'+
    '</label>'+
    '<button type="button" id="ws-apply-intensity">Apply</button>'+
    '<button type="button" id="ws-rollback-btn" disabled>Rollback Previous</button>'+
   '</div>'+
  '</div>'+
  '<p class="note" id="ws-status-line" role="status" aria-live="polite">Reading workstation profile state…</p>'+
 '</section>'+
 '<section class="ws-section" aria-label="Selectable workstation profiles">'+
  '<div class="ws-profiles-grid" id="ws-profiles"></div>'+
  '<div class="panel ws-tx-panel" id="ws-tx-strip" aria-label="12-step transaction progress"></div>'+
 '</section>'+
 '<section class="ws-section" aria-label="Simultaneous Dual-GPU Resource Deck">'+
  '<div class="ws-deck-head"><h3>Simultaneous Dual-GPU Resource Deck (Hardware UUID)</h3><span class="note" id="ws-gpu-summary">Collecting multi-GPU telemetry…</span></div>'+
  '<div class="ws-gpu-grid" id="ws-gpu-deck"></div>'+
  '<div class="ws-other-gpu-deck" id="ws-other-gpu-deck" hidden></div>'+
 '</section>'+
 '<section class="panel ws-section" aria-label="Multi-Endpoint Inference Deck">'+
  '<div class="ws-deck-head"><h3>Multi-Endpoint Inference Deck</h3><span class="note" id="ws-inference-summary">Probing loopback endpoints…</span></div>'+
  '<div class="ws-kpi-strip" id="ws-inference-kpis"></div>'+
  '<div class="ws-table-wrap" id="ws-inference-deck"></div>'+
 '</section>'+
 '<div class="ws-split-decks">'+
  '<section class="panel ws-section" id="ws-vision-panel" aria-label="Verdant Vision Perception Service (:8772)">'+
   '<div class="ws-deck-head">'+
    '<h3>Verdant Vision (:8772)</h3>'+
    '<div class="ws-profile-tags">'+
     '<span class="badge ws-badge-muted" id="ws-vision-state">CHECKING…</span>'+
     '<span class="badge ws-badge-muted" id="ws-vision-redaction-badge">Redaction: —</span>'+
    '</div>'+
   '</div>'+
   '<div class="ws-vision-grid" id="ws-vision-deck"></div>'+
   '<p class="note ws-vision-summary" id="ws-vision-summary">Probing loopback 127.0.0.1:8772…</p>'+
  '</section>'+
  '<section class="panel ws-section" id="ws-verdant-panel" aria-label="Verdant Mind v1.5 Continual Learning Deck">'+
   '<div class="ws-deck-head">'+
    '<h3>Verdant Mind v1.5</h3>'+
    '<div class="ws-profile-tags">'+
     '<span class="badge ws-badge-muted" id="ws-verdant-safety">Weights: —</span>'+
     '<span class="badge ws-badge-muted" id="ws-verdant-state">Checking…</span>'+
    '</div>'+
   '</div>'+
   '<div class="ws-verdant-grid" id="ws-verdant-deck"></div>'+
   '<p class="note" id="ws-verdant-note"></p>'+
  '</section>'+
 '</div>'+
 '<section class="panel ws-section" aria-label="Agents Deck">'+
  '<div class="ws-deck-head"><h3>Agents Deck</h3><span class="badge ws-badge-muted">Read-Only (?mode=ro)</span></div>'+
  '<div class="ws-kpi-strip" id="ws-agents-kpis"></div>'+
  '<div class="note" id="ws-agents-verify"></div>'+
  '<div class="ws-table-wrap" id="ws-agents-tasks"></div>'+
 '</section>'+
 '<section class="panel ws-section" aria-label="Workstation Anomaly Monitors and Hardware Health Gate">'+
  '<div class="ws-deck-head"><h3>Workstation Anomaly Monitors &amp; Fail-Closed Hardware Health Gate</h3><span class="badge" id="ws-anomaly-badge">Checking…</span></div>'+
  '<div class="ws-hw-health-bar" id="ws-hw-health-bar"></div>'+
  '<div class="ws-hooks-row" id="ws-hooks-row"></div>'+
  '<div id="ws-anomalies-list" class="ws-anomalies-list"></div>'+
 '</section>'
);
// Preserve explicit legacy URLs; performance is the new default.
initPerformanceNavigation();initR10CpuGraphs();initPerformanceHistory();initChartLayout();initInventoryNavigation();initR3();initR7();initR8Units();$('perf-spec-open').onclick=()=>selectInventory('cpu');document.body.classList.remove('graph-only');
selectPage((typeof requestedPage==='undefined'?new URLSearchParams(location.search).get('tab'):requestedPage)||'performance');
initAIWork();
initWorkstation();
for(const page of document.querySelectorAll('#pages>.page'))page.tabIndex=0;
if(new URLSearchParams(location.search).get('view')==='graphs')setGraphOnly(true);
gpuRefresh();setInterval(()=>{if(!document.hidden)gpuRefresh()},2000);
// Keyboard navigation also applies to the vertical Windows 11 sidebar tabs.
document.querySelectorAll('[role="tab"]').forEach(button=>button.onkeydown=e=>{const tabs=[...document.querySelectorAll('[role="tab"]:not([hidden])')],i=tabs.indexOf(button);let next;if(e.key==='ArrowRight'||e.key==='ArrowDown')next=tabs[(i+1)%tabs.length];if(e.key==='ArrowLeft'||e.key==='ArrowUp')next=tabs[(i+tabs.length-1)%tabs.length];if(e.key==='Home')next=tabs[0];if(e.key==='End')next=tabs[tabs.length-1];if(next){e.preventDefault();next.click();next.focus()}});
const applyMeasured=node('button','Apply measured Gaming candidate');applyMeasured.id='gpu-apply-measured';applyMeasured.hidden=true;applyMeasured.disabled=true;$('tune-result').after(applyMeasured);
applyMeasured.onclick=()=>{
 const c=gpuState.controller||{},p=gpuState.sample;
 if(!measuredAllowed(c,p)||!$('gpu-risk').checked||applyMeasured.disabled)return;
 if(c.profile==='Apex'){
  if(!$('apex-risk').checked||!apexPlan())return;
  if(confirm('Apply measured Apex OC at '+c.settings.power_limit_w+' W and +'+c.settings.core_offset_mhz+' MHz? Active GO cooling stays on. Only synthetic FP16 work was tested.'))
   gpuCommand({action:'apply',profile:'Apex',settings:c.settings,acknowledge_risk:true,acknowledge_upper_power:true});
  return;
 }
 const candidate=c.profile==='AI Work'?`${c.settings.power_limit_w} W at stock clocks`:`+${c.selected_core_offset_mhz} MHz core`;
 if(confirm(`Apply the measured ${c.profile} candidate of ${candidate}? Only synthetic performance was tested.`))
  gpuCommand({action:'apply',settings:c.settings,acknowledge_risk:true});
};

/* ==========================================================================
   R11 BRAINSLAYER OS // WIN11 SIDEBAR, 3D ARC GAUGES, 2.5D CYBER-RIG & RGB
   ========================================================================== */
const deusUiPrefKey='deus-task-manager.brainslayer-ui.v1';
const deusLightingKey='deus-task-manager.lighting.v1';
const deusDefaultLighting={
 activeZone:'all',
 effect:'static',
 intensity:100,
 customOverride:false,
 zones:{cpu:'#58d5ff',gpu:'#2ef2c8',ram:'#ffaa33',hud:'#8c7bff'}
};
function deusLoadJson(key,fallback){
 try{const v=JSON.parse(localStorage.getItem(key)||'null');return v&&typeof v==='object'?v:fallback}catch{return fallback}
}
function deusSaveJson(key,val){
 try{localStorage.setItem(key,JSON.stringify(val))}catch{}
}
let deusUiState={theme:'brainslayer',bench:false,navCollapsed:false,rigOpen:true,...deusLoadJson(deusUiPrefKey,{})};
let deusLight=(()=>{
 const raw=deusLoadJson(deusLightingKey,null);
 if(!raw)return JSON.parse(JSON.stringify(deusDefaultLighting));
 return {
  activeZone:['all','cpu','gpu','ram','hud'].includes(raw.activeZone)?raw.activeZone:'all',
  effect:['static','thermal','load','pulse','dualtone'].includes(raw.effect)?raw.effect:'static',
  intensity:Number.isFinite(Number(raw.intensity))?Math.min(140,Math.max(25,Number(raw.intensity))):100,
  customOverride:Boolean(raw.customOverride),
  zones:{...deusDefaultLighting.zones,...(raw.zones||{})}
 };
})();

function deusTempHex(tempC){
 if(!Number.isFinite(tempC))return '#00e5ff';
 if(tempC<46)return '#00e5ff';
 if(tempC<58)return '#38bdf8';
 if(tempC<68)return '#b366ff';
 if(tempC<78)return '#ff9e2c';
 return '#ff2a6d';
}

function initWin11Sidebar(){
 const nav=$('primary-nav')||document.querySelector('.tabs');if(!nav)return;
 const icons={
  performance:['Performance','<svg viewBox="0 0 20 20" width="17" height="17"><path d="M2.5 14.5a7.5 7.5 0 1 1 15 0" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/><path d="M10 11.5 L14.2 6.8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><circle cx="10" cy="12" r="1.8" fill="currentColor"/><path d="M3 16.5h14" stroke="currentColor" stroke-width="1.4" opacity=".6"/></svg>'],
  processes:['Processes','<svg viewBox="0 0 20 20" width="17" height="17"><rect x="2.5" y="3" width="15" height="3.6" rx="1" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="2.5" y="8.2" width="15" height="3.6" rx="1" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="2.5" y="13.4" width="15" height="3.6" rx="1" fill="none" stroke="currentColor" stroke-width="1.5"/><circle cx="5" cy="4.8" r=".9" fill="currentColor"/><circle cx="5" cy="10" r=".9" fill="currentColor"/><circle cx="5" cy="15.2" r=".9" fill="currentColor"/></svg>'],
  apphistory:['App history','<svg viewBox="0 0 20 20" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3 9a7 7 0 1 1 1 5M3 4v5h5M10 6v4l3 2"/></svg>'],
  users:['Users','<svg viewBox="0 0 20 20" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M11 6a3 3 0 1 1-6 0 3 3 0 1 1 6 0M2 17v-2a6 4 0 0 1 12 0v2M14 4a3 3 0 0 1 0 6M16 12q3 1 2 5"/></svg>'],
  details:['Details','<svg viewBox="0 0 20 20" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3 4h14v12H3zM3 8h14M3 12h14M8 4v12"/></svg>'],
  services:['Services','<svg viewBox="0 0 20 20" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M8 2h4l1 3 3-1 2 4-2 2 2 2-2 4-3-1-1 3H8l-1-3-3 1-2-4 2-2-2-2 2-4 3 1zM13 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0"/></svg>'],
  startup:['Startup apps','<svg viewBox="0 0 20 20" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M10 2v8M5.5 4.8a7 7 0 1 0 9 0"/></svg>'],
  hardware:['PC-Z Specs','<svg viewBox="0 0 20 20" width="17" height="17"><rect x="5" y="5" width="10" height="10" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.6"/><rect x="7.6" y="7.6" width="4.8" height="4.8" fill="currentColor" opacity=".8"/><path d="M7.5 2v3M12.5 2v3M7.5 15v3M12.5 15v3M2 7.5h3M2 12.5h3M15 7.5h3M15 12.5h3" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>'],
  sensors:['Thermals · Sensors','<svg viewBox="0 0 20 20" width="17" height="17"><path d="M10 2.5a2.3 2.3 0 0 0-2.3 2.3v6.6a3.8 3.8 0 1 0 4.6 0V4.8A2.3 2.3 0 0 0 10 2.5Z" fill="none" stroke="currentColor" stroke-width="1.6"/><circle cx="10" cy="14.2" r="1.7" fill="currentColor"/><path d="M10 7.2v5.6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>'],
  tuning:['Tuner & Fans','<svg viewBox="0 0 20 20" width="17" height="17"><path d="M4 5h12M4 10h12M4 15h12" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><circle cx="8" cy="5" r="2" fill="#0d131f" stroke="currentColor" stroke-width="1.6"/><circle cx="13" cy="10" r="2" fill="#0d131f" stroke="currentColor" stroke-width="1.6"/><circle cx="7" cy="15" r="2" fill="#0d131f" stroke="currentColor" stroke-width="1.6"/></svg>'],
  lighting:['Lighting Studio','<svg viewBox="0 0 20 20" width="17" height="17"><polygon points="10,2 17.5,7.5 14.6,16.5 5.4,16.5 2.5,7.5" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M10 5.5 L12.6 10 L9.4 10.6 L11.4 14.8 L7.6 10 L10.3 9.4 Z" fill="currentColor"/></svg>'],
  workstation:['AI Workstation','<svg viewBox="0 0 20 20" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"><rect x="2.5" y="3" width="6.5" height="6.5" rx="1.2"/><rect x="11" y="3" width="6.5" height="6.5" rx="1.2"/><rect x="2.5" y="11" width="15" height="6" rx="1.2"/><circle cx="5.7" cy="6.2" r="1.2" fill="currentColor"/><circle cx="14.2" cy="6.2" r="1.2" fill="currentColor"/><path d="M5.5 14h9" stroke-linecap="round"/></svg>'],
  science:['Work & Agents','<svg viewBox="0 0 20 20" width="17" height="17"><circle cx="10" cy="10" r="2.4" fill="currentColor"/><circle cx="4" cy="5" r="1.7" fill="none" stroke="currentColor" stroke-width="1.4"/><circle cx="16" cy="5" r="1.7" fill="none" stroke="currentColor" stroke-width="1.4"/><circle cx="4" cy="15" r="1.7" fill="none" stroke="currentColor" stroke-width="1.4"/><circle cx="16" cy="15" r="1.7" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M5.5 6.1 8.2 8.5M14.5 6.1 11.8 8.5M5.5 13.9 8.2 11.5M14.5 13.9 11.8 11.5" stroke="currentColor" stroke-width="1.3"/></svg>'],
  evidence:['AI Evidence','<svg viewBox="0 0 20 20" width="17" height="17"><path d="M10 2.2 16.5 5v4.8c0 4.1-2.7 6.9-6.5 8.1-3.8-1.2-6.5-4-6.5-8.1V5L10 2.2Z" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="m7.3 10.1 1.9 2 3.7-3.9" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>'],
  settings:['Settings','<svg viewBox="0 0 20 20" width="17" height="17"><circle cx="10" cy="10" r="2.7" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M10 2.3v2.1M10 15.6v2.1M2.3 10h2.1M15.6 10h2.1M4.5 4.5l1.5 1.5M14 14l1.5 1.5M15.5 4.5 14 6M6 14l-1.5 1.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>']
 };
 const groups={performance:'SYSTEM',hardware:'HARDWARE',workstation:'COMMAND & AUDIT'};
 for(const [page,[label,svg]] of Object.entries(icons)){
  const btn=$('tab-'+page);if(!btn)continue;
  if(groups[page]){const g=node('div',groups[page],'nav-group-label');btn.before(g)}
  btn.title=label;btn.setAttribute('aria-label',label);
  btn.innerHTML=`<span class="nav-ico" aria-hidden="true">${svg}</span><span class="nav-txt"></span>`;
  btn.querySelector('.nav-txt').textContent=label;
 }
 const storedPref=deusLoadJson(deusUiPrefKey,{});
 if(typeof storedPref.navCollapsed!=='boolean')deusUiState.navCollapsed=false;
 const collapseBtn=$('nav-collapse');
 const applyNavCollapsed=(collapsed)=>{
  deusUiState.navCollapsed=Boolean(collapsed);
  document.body.classList.toggle('nav-collapsed',deusUiState.navCollapsed);
  if(collapseBtn){
   collapseBtn.setAttribute('aria-expanded',String(!deusUiState.navCollapsed));
   collapseBtn.setAttribute('aria-pressed',String(deusUiState.navCollapsed));
  }
 };
 // A collapsed desktop rail becomes invisible in the phone layout.
 // Keep the phone toggle independent so resizing never strands navigation.
 const narrow=matchMedia('(max-width:700px)');
 let desktopCollapsed=deusUiState.navCollapsed;
 const resizeNav=()=>applyNavCollapsed(narrow.matches?false:desktopCollapsed);
 narrow.addEventListener('change',resizeNav);
 resizeNav();
 if(collapseBtn){
  collapseBtn.addEventListener('click',e=>{
   e.preventDefault();
   applyNavCollapsed(!document.body.classList.contains('nav-collapsed'));
   if(!narrow.matches){
    desktopCollapsed=deusUiState.navCollapsed;
    deusSaveJson(deusUiPrefKey,deusUiState);
   }
   if(latest){scheduleRender(latest);setTimeout(()=>latest&&scheduleRender(latest),180)}
  });
 }
 document.querySelectorAll('.vital-chip[data-jump]').forEach(chip=>{
  chip.onclick=()=>{
   if(!latest)return;setGraphOnly(false);selectPage(chip.dataset.jump)};
 });
}

function buildGpuFanRotor(prefix,idx,cx,cy){
 const blades=[0,51.4,102.8,154.3,205.7,257.1,308.6].map(a=>`<path d="M0,-3.5 C4.5,-7 7,-13 4,-18.5 C0.5,-19.5 -2,-14 -2.2,-4 Z" transform="rotate(${a.toFixed(1)})"/>`).join('');
 return `<g transform="translate(${cx},${cy}) matrix(0.998,0.061,-0.629,0.777,0,0)">
  <circle r="22.2" fill="#05080f" stroke="#3e5b85" stroke-width="1.35"/>
  <circle r="20.2" fill="none" stroke="var(--rig-gpu)" stroke-opacity="0.34" stroke-width="0.9"/>
  <g class="rig-rotor" id="${prefix}-rotor-${idx}">
   <circle r="19.5" fill="none" stroke="none"/>
   <g fill="var(--rig-gpu)" opacity="0.82">${blades}</g>
   <circle r="5.2" fill="#101827" stroke="var(--rig-gpu)" stroke-width="1.1"/>
   <circle r="2.1" fill="#e6fbff"/>
  </g>
 </g>`;
}

function buildCyberRigMarkup(prefix){
 const dimms=[0,1,2,3].map(i=>{
  const x=232+i*17,y=(31+i*1.1);
  return `<g id="${prefix}-dimm-${i}">
   <polygon points="${x},${y.toFixed(1)} ${x+8},${(y+0.5).toFixed(1)} ${x-2},${(y+54.5).toFixed(1)} ${x-10},${(y+54).toFixed(1)}" fill="#121b2c" stroke="#2c4162" stroke-width="0.9"/>
   <polygon class="dimm-rgb" points="${x-3},${(y+1.8).toFixed(1)} ${x+3.5},${(y+2.2).toFixed(1)} ${x-6.5},${(y+55.8).toFixed(1)} ${x-13},${(y+55.4).toFixed(1)}" fill="var(--rig-ram)" opacity="${i%2===0?'0.95':'0.26'}"/>
  </g>`;
 }).join('');
 const finTicks=[];
 for(let k=0;k<=16;k++){
  const fx=144+k*13,fy=142.6+k*0.8;
  finTicks.push(`<line x1="${fx}" y1="${(fy+2).toFixed(1)}" x2="${fx}" y2="${(fy+10.5).toFixed(1)}" stroke="#2c4363" stroke-width="1"/>`);
 }
 return `<svg class="rig-svg" id="${prefix}-svg" viewBox="0 0 460 186" role="img" aria-label="2.5D Upright Hardware Telemetry Rig">
  <defs>
   <linearGradient id="${prefix}-pcbTop" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#18273f"/><stop offset="55%" stop-color="#0d1524"/><stop offset="100%" stop-color="#070c15"/></linearGradient>
   <linearGradient id="${prefix}-gpuTop" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#263854"/><stop offset="52%" stop-color="#172338"/><stop offset="100%" stop-color="#0e1624"/></linearGradient>
   <linearGradient id="${prefix}-metalSide" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stop-color="#1f2e47"/><stop offset="100%" stop-color="#090e17"/></linearGradient>
  </defs>

  <!-- Chassis Floor Underglow -->
  <ellipse cx="238" cy="160" rx="188" ry="20" fill="var(--rig-glow)" opacity="0.14"/>
  <g class="rig-zone" data-rig-jump="lighting">
   <title>Chassis Neon Underglow · Click to open Lighting Studio</title>
   <polygon points="54,142 330,158 323,165 47,149" fill="#070c14" stroke="var(--rig-glow)" stroke-width="1.25" opacity="0.92"/>
  </g>

  <!-- Upright 3D Motherboard Slab (Standing steeply upright facing viewer) -->
  <polygon points="85,18 92,14 68,138 61,142" fill="#0c1526" stroke="#283e5e" stroke-width="1"/>
  <polygon points="61,142 68,138 324,152 317,156" fill="#080e1a" stroke="#1f324d" stroke-width="1"/>
  <polygon points="92,14 348,28 324,152 68,138" fill="url(#${prefix}-pcbTop)" stroke="#38567f" stroke-width="1.4"/>
  <!-- Corner Standoffs -->
  <circle cx="98" cy="21" r="1.8" fill="#4f729e"/><circle cx="340" cy="34" r="1.8" fill="#4f729e"/>
  <circle cx="75" cy="132" r="1.8" fill="#4f729e"/>

  <!-- Upright PCB Data Bus Traces -->
  <polyline id="${prefix}-bus-ram" class="rig-bus-active" points="196,62 216,63 226,56" fill="none" stroke="var(--rig-cpu)" stroke-width="1.5" opacity="0.85"/>
  <polyline id="${prefix}-bus-gpu" class="rig-bus-active" points="164,89 162,102 186,104" fill="none" stroke="var(--rig-gpu)" stroke-width="1.6" opacity="0.9"/>
  <polyline id="${prefix}-bus-io" points="136,76 118,88 114,98" fill="none" stroke="#38bdf8" stroke-width="1.35" opacity="0.72"/>

  <!-- Upright VRM Heatsink Armor Towers -->
  <g opacity="0.95">
   <polygon points="89,34 95,31 87,77 81,80" fill="#101929"/>
   <polygon points="95,31 123,33 115,79 87,77" fill="#22334e" stroke="#456491" stroke-width="1"/>
   <line x1="96" y1="42" x2="120" y2="43.5" stroke="#0d1524" stroke-width="1.2"/>
   <line x1="94" y1="53" x2="118" y2="54.5" stroke="#0d1524" stroke-width="1.2"/>
   <line x1="92" y1="64" x2="116" y2="65.5" stroke="#0d1524" stroke-width="1.2"/>
   <polygon points="134,20 214,24.5 211,37.5 131,33" fill="#22334e" stroke="#456491" stroke-width="0.95"/>
  </g>

  <!-- 3D Upright CPU Cryo-Reactor Block -->
  <g class="rig-zone" data-rig-jump="cpu">
   <title>CPU Die &amp; Cryo Block · Click for CPU Details</title>
   <!-- Socket & 3D Extruded Side Walls -->
   <polygon points="143,45 201,48.5 193,87.5 135,84" fill="#0d1524" stroke="#2c4466" stroke-width="1"/>
   <polygon points="137,49 143,45 135,84 129,88" fill="#121d30" stroke="var(--rig-cpu)" stroke-width="0.9"/>
   <polygon points="129,88 135,84 193,87.5 187,91.5" fill="#0b121f" stroke="var(--rig-cpu)" stroke-width="0.9"/>
   <!-- Front Upright Pump Face -->
   <polygon points="137,49 195,52.5 187,91.5 129,88" fill="#1a2840" stroke="var(--rig-cpu)" stroke-width="1.5"/>
   <ellipse cx="162" cy="70" rx="18.5" ry="15" fill="#050911" stroke="var(--rig-cpu)" stroke-width="1.8"/>
   <ellipse cx="162" cy="70" rx="10.5" ry="8.5" fill="none" stroke="var(--rig-cpu)" stroke-width="1.2" stroke-dasharray="5 3"/>
   <ellipse cx="162" cy="70" rx="5.5" ry="4.4" fill="var(--rig-cpu)" opacity="0.65"/>
   <text x="172" y="13" text-anchor="middle" fill="#ecf4ff" font-family="Bahnschrift,Consolas,sans-serif" font-size="10.5" font-weight="700" id="${prefix}-cpu-label">CPU —</text>
  </g>

  <!-- 4x Standing Upright DDR5 DIMM Sticks + Vertical RGB Lightbars -->
  <g class="rig-zone" data-rig-jump="memory-spec">
   <title>DDR5 Physical Memory Bank · Click for Slot &amp; SMBIOS Specs</title>
   ${dimms}
   <text x="274" y="19" text-anchor="middle" fill="#e9d5ff" font-family="Bahnschrift,Consolas,sans-serif" font-size="10" font-weight="700" id="${prefix}-ram-label">DDR5 —</text>
  </g>

  <!-- 3D M.2 NVMe Heatsink Bay (Lower-Left of Upright Motherboard) -->
  <g class="rig-zone" data-rig-jump="storage">
   <title>NVMe / Physical Disk Array · Click for Storage Throughput</title>
   <polygon points="82,96 146,100 143,116 79,112" fill="#17273d" stroke="#38bdf8" stroke-width="1.15"/>
   <polygon points="79,112 143,116 140,121 76,117" fill="#0b1422" stroke="#25486b" stroke-width="0.9"/>
   <line id="${prefix}-nvme-led" x1="88" y1="104" x2="136" y2="107" stroke="#38bdf8" stroke-width="2.2" stroke-linecap="round"/>
   <text x="95" y="133" text-anchor="middle" fill="#7dd3fc" font-family="Bahnschrift,Consolas,sans-serif" font-size="9.5" font-weight="700" id="${prefix}-disk-label">NVMe READY</text>
  </g>

  <!-- 3D Protruding RTX GPU — 3 Large Fans on the BROAD TOP FACE, Sleek Finned Thin Side Profile -->
  <g class="rig-zone" data-rig-jump="gpu">
   <title>RTX Graphics Accelerator · Click for GPU Telemetry</title>
   <!-- Thin Left I/O Bracket Profile (13px thick, no fans) -->
   <polygon points="168,100 134,142 134,155 168,113" fill="url(#${prefix}-metalSide)" stroke="#354e73" stroke-width="1.1"/>
   <!-- Thin Front Side Profile (13px thick heatsink fin stack + RGB edge rail, NO fans on thin side) -->
   <polygon points="134,142 362,156 362,169 134,155" fill="#0d1421" stroke="#3b5880" stroke-width="1.2"/>
   ${finTicks.join('')}
   <!-- Right Endcap Profile -->
   <polygon points="362,156 396,114 396,127 362,169" fill="#131e30" stroke="#354e73" stroke-width="1.1"/>

   <!-- BROAD TOP FAN SHROUD FACE (228px wide x 54px deep jutting out from motherboard) -->
   <polygon points="168,100 396,114 362,156 134,142" fill="url(#${prefix}-gpuTop)" stroke="#5376a6" stroke-width="1.35"/>
   <!-- Shroud Bevel Trim Lines -->
   <line x1="224" y1="104.5" x2="192" y2="144.5" stroke="#344d70" stroke-width="1"/>
   <line x1="306" y1="109.5" x2="274" y2="149.5" stroke="#344d70" stroke-width="1"/>

   <!-- 3 Large Perspective-Projected 7-Blade Turbine Fans ON THE BROAD TOP FACE -->
   ${buildGpuFanRotor(prefix,0,197,123.8)}
   ${buildGpuFanRotor(prefix,1,265,128.0)}
   ${buildGpuFanRotor(prefix,2,333,132.2)}

   <!-- Glowing Neon RGB Edge Lightbars along Front & Left Shroud Chamfer -->
   <line x1="135" y1="142.5" x2="361" y2="156.5" stroke="var(--rig-gpu)" stroke-width="2.8" stroke-linecap="round"/>
   <line x1="168" y1="100.5" x2="135" y2="142.5" stroke="var(--rig-gpu)" stroke-width="2.2" stroke-linecap="round"/>

   <text x="252" y="181" text-anchor="middle" fill="#a7f3d0" font-family="Bahnschrift,Consolas,sans-serif" font-size="10.5" font-weight="700" id="${prefix}-gpu-label">GPU —</text>
  </g>
 </svg>`;
}

function wireRigClicks(container){
 if(!container)return;
 container.querySelectorAll('[data-rig-jump]').forEach(el=>{
  el.onclick=()=>{
   const dest=el.dataset.rigJump;
   setGraphOnly(false);
   if(dest==='memory-spec')selectInventory('memory');
   else selectPage(dest);
  };
 });
}

function initCyberRig(){
 const stage=$('cyber-rig-stage');
 if(stage){stage.innerHTML=buildCyberRigMarkup('perf-rig');wireRigClicks(stage)}
 const preview=$('lighting-rig-preview');
 if(preview){preview.innerHTML=buildCyberRigMarkup('studio-rig');wireRigClicks(preview)}
 const toggle=$('perf-rig-toggle'),deck=$('perf-lower-deck');
 if(toggle&&deck){
  toggle.textContent='Cooling & 3D Rig';
  toggle.title='Inspect temperatures, power, fans and the hardware diagram';
  toggle.removeAttribute('aria-pressed');
  const dialog=performanceDialog(toggle,'Cooling & sensors',deck);
  // Keep sensors and the diagram on the dashboard when they fit below all five panes.
  const room=matchMedia('(min-width:1400px) and (min-height:990px)');
  const dock=()=>{
   if(dialog.open)return;
   if(room.matches)document.querySelector('.perf-strip').before(deck);
   else dialog.append(deck);
   deusUiState.rigOpen=room.matches;
   if(latest)scheduleRender(latest);
  };
  toggle.onclick=()=>{
   dialog.append(deck);deusUiState.rigOpen=true;dialog.showModal();dialog.scrollTop=0;
   if(latest)scheduleRender(latest);
  };
  dialog.addEventListener('close',dock);
  room.addEventListener('change',dock);
  dock();
 }
}

function updateArcGauge(circleId,txtId,pctVal,shortTxt,isHot=false){
 const c=$(circleId),t=$(txtId);if(!c)return;
 const clamped=Number.isFinite(pctVal)?Math.max(0,Math.min(100,pctVal)):0;
 const dash=(clamped/100)*118;
 c.setAttribute('stroke-dasharray',`${dash.toFixed(1)} 160`);
 if(isHot)c.style.stroke='var(--red)';else c.style.removeProperty('stroke');
 if(t&&shortTxt)t.textContent=shortTxt;
}

let deusPulseTick=0;
function applyLightingVariables(d){
 const root=document.documentElement;
 const h=d?.hardware||{},g=h.gpu||{},c=h.cpu_sensors||{};
 const cpuT=c.available&&Number.isFinite(c.package_temp_c)?c.package_temp_c:null;
 const gpuT=g.available&&Number.isFinite(g.temperature_c)?g.temperature_c:null;
 const maxT=Math.max(cpuT??-1,gpuT??-1);
 const cpuLoad=Number.isFinite(h.cpu_active_percent)?h.cpu_active_percent:0;
 const gpuLoad=g.available&&Number.isFinite(g.utilization_percent)?g.utilization_percent:0;

 deusPulseTick=(deusPulseTick+1)%6;
 const themeCpu=cssVar('--c-cpu','#58d5ff'),themeGpu=cssVar('--c-gpu','#2ef2c8'),themeRam=cssVar('--c-ram','#ffaa33'),themeHud=cssVar('--accent-hard','#8c7bff');
 let cpuCol=deusLight.customOverride?deusLight.zones.cpu:themeCpu;
 let gpuCol=deusLight.customOverride?deusLight.zones.gpu:themeGpu;
 let ramCol=deusLight.customOverride?deusLight.zones.ram:themeRam;
 let hudCol=deusLight.customOverride?deusLight.zones.hud:themeHud;
 let mult=deusLight.intensity/100;

 if(deusUiState.theme==='thermalsync'||deusLight.effect==='thermal'){
  cpuCol=deusTempHex(cpuT??gpuT);
  gpuCol=deusTempHex(gpuT??cpuT);
  hudCol=deusTempHex(maxT>0?maxT:null);
 }else if(deusLight.effect==='load'){
  const peak=Math.max(cpuLoad,gpuLoad);
  cpuCol=cpuLoad>80?'#ff2a6d':cpuLoad>45?'#b366ff':deusLight.zones.cpu;
  gpuCol=gpuLoad>80?'#ff9e2c':gpuLoad>45?'#00ff9d':deusLight.zones.gpu;
  mult=Math.min(1.4,(deusLight.intensity/100)*(0.7+peak/160));
 }else if(deusLight.effect==='pulse'&&!document.body.classList.contains('bench-mode')){
  const wave=[0.72,0.88,1.08,1.22,1.05,0.84][deusPulseTick];
  mult=Math.min(1.45,(deusLight.intensity/100)*wave);
 }else if(deusLight.effect==='dualtone'){
  cpuCol='#00e5ff';ramCol='#38bdf8';gpuCol='#ff2a6d';hudCol='#b366ff';
 }
 if(deusUiState.theme==='thermalsync'){
  root.style.setProperty('--accent',hudCol);
  root.style.setProperty('--cyan',cpuCol);
 }else{
  root.style.removeProperty('--accent');
  root.style.removeProperty('--cyan');
 }
 root.style.setProperty('--rig-cpu',cpuCol);
 root.style.setProperty('--rig-gpu',gpuCol);
 root.style.setProperty('--rig-ram',ramCol);
 root.style.setProperty('--rig-glow',hudCol);
 root.style.setProperty('--glow-strength',mult.toFixed(2));
 const box=$('lighting-preview-box');
 if(box)box.style.setProperty('--studio-preview-glow',hexAlpha(hudCol,0.25));
 const readout=$('lighting-live-readout');
 if(readout&&selectedPage==='lighting'){
  readout.textContent=`Effect: ${deusLight.effect.toUpperCase()} · Intensity ${deusLight.intensity}% · CPU ${cpuCol.toUpperCase()} · GPU ${gpuCol.toUpperCase()} · DIMM ${ramCol.toUpperCase()}`;
 }
 document.querySelectorAll('[data-zone-swatch]').forEach(sw=>{
  const z=sw.dataset.zoneSwatch;
  const col=z==='all'?hudCol:z==='cpu'?cpuCol:z==='gpu'?gpuCol:z==='ram'?ramCol:hudCol;
  sw.style.background=col;sw.style.color=col;
 });
}

function updateRigInstance(prefix,d,m){
 const cpuLbl=$(prefix+'-cpu-label'),gpuLbl=$(prefix+'-gpu-label'),ramLbl=$(prefix+'-ram-label'),diskLbl=$(prefix+'-disk-label');
 if(!cpuLbl)return;
 const g=d?.hardware?.gpu||{},s=d?.system||{};
 cpuLbl.textContent=`CPU ${Number.isFinite(m.cv)?Math.round(m.cv)+'%':'—'}${Number.isFinite(m.ct)?' · '+Math.round(m.ct)+'°C':''}`;
 gpuLbl.textContent=`${Number.isFinite(m.gv)?Math.round(m.gv)+'%':'GPU —'}${Number.isFinite(m.gt)?' · '+Math.round(m.gt)+'°C':''}${m.gpu&&Number.isFinite(g.power_w)?' · '+Math.round(g.power_w)+'W':''}`;
 ramLbl.textContent=`RAM ${Number.isFinite(m.ram)?Math.round(m.ram)+'%':'—'}`;
 const totalIo=(s.io?.disk_read_bps||0)+(s.io?.disk_write_bps||0);
 diskLbl.textContent=m.sys&&totalIo>102400?`IO ${(totalIo/1048576).toFixed(1)} MiB/s`:'NVMe READY';
 const nvmeLed=$(prefix+'-nvme-led');
 if(nvmeLed)nvmeLed.setAttribute('opacity',totalIo>262144?'1':'0.42');

 // Reflect real SMBIOS memory slot occupancy when available
 const slots=s.hardware_inventory?.providers?.memory?.data?.slots;
 if(Array.isArray(slots)&&slots.length){
  for(let i=0;i<4;i++){
   const poly=$(prefix+'-dimm-'+i)?.querySelector('.dimm-rgb');
   if(!poly)continue;
   const slot=slots[i];
   poly.setAttribute('opacity',!slot||slot.occupancy==='EMPTY'?'0.18':'0.96');
  }
 }
 // Scale GPU 3D fan rotor speed to live fan duty / utilization (freeze at 0% or Bench Mode)
 const fanDuty=m.gpu?(g.fans?.values?.[0]?.duty??g.fan_percent??(m.gv>5?45:0)):0;
 const bench=document.body.classList.contains('bench-mode');
 const stopped=bench||!m.gpu||!(fanDuty>0);
 const period=stopped?'0s':Math.max(0.38,2.6-(Math.min(100,fanDuty)/100)*2.1).toFixed(2)+'s';
 for(let i=0;i<3;i++){
  const rotor=$(prefix+'-rotor-'+i);if(!rotor)continue;
  rotor.classList.toggle('rotor-stopped',stopped);
  if(!stopped)rotor.style.setProperty('--rotor-period',period);
 }
}

function updateBrainSlayerTelemetry(d,m){
 updateArcGauge('gauge-cpu','gauge-cpu-txt',m.cv,Number.isFinite(m.cv)?Math.round(m.cv)+'%':'CPU',(m.ct??0)>=82||(m.cv??0)>=92);
 updateArcGauge('gauge-gpu','gauge-gpu-txt',m.gv,Number.isFinite(m.gv)?Math.round(m.gv)+'%':'GPU',(m.gt??0)>=80);
 updateArcGauge('gauge-ram','gauge-ram-txt',m.ram,Number.isFinite(m.ram)?Math.round(m.ram)+'%':'RAM',(m.ram??0)>=90);
 updateArcGauge('gauge-vram','gauge-vram-txt',m.vram,Number.isFinite(m.vram)?Math.round(m.vram)+'%':'VRAM',(m.vram??0)>=92);
 if(deusUiState.rigOpen)updateRigInstance('perf-rig',d,m);
}

function updateTopbarAndLighting(d){
 const h=d?.hardware||{},g=h.gpu||{},c=h.cpu_sensors||{},s=d?.system||{};
 const allGpus=allDetectedGpus(d);
 const host=perfFresh(h,4000),gpu=g.available===true&&perfFresh(g,20000),cpu=c.available===true&&perfFresh(c,5000),sys=s.status==='READY'&&perfFresh(s,5000);
 const cv=host?h.cpu_active_percent:null,gv=gpu?g.utilization_percent:null,ram=host?perfRatio(h.ram_used_bytes,h.ram_total_bytes):null,vram=gpu?perfRatio(g.vram_used_bytes,g.vram_total_bytes):null;
 const ct=cpu?c.package_temp_c:null,gt=gpu?g.temperature_c:null;
 if($('top-cpu'))$('top-cpu').textContent=Number.isFinite(cv)?cv.toFixed(0)+'%':'—';
 const topGpus=$('top-gpus');
 if(topGpus){
  if(allGpus.length>1||(allGpus.length===1&&allGpus[0].name)){
   const frag=document.createDocumentFragment();
   allGpus.slice(0,6).forEach((dev,i)=>{
    const idx=dev.index??i;
    const isFresh=dev.available===true&&perfFresh(dev,20000);
    const chip=node('button','','vital-chip vital-gpu'+(dev.inventory_only?' vital-gpu-other':(isFresh&&Number.isFinite(dev.temperature_c)&&dev.temperature_c>=82)?' vital-gpu-hot':''));
    chip.type='button';
    chip.dataset.jump='gpu';
    chip.dataset.gpuIndex=String(idx);
    chip.title=dev.inventory_only
     ?`GPU ${idx}: ${dev.name} (${gpuVendorLabel(dev)} · WMI · NVML telemetry unavailable)`
     :`GPU ${idx}: ${dev.name} · Util ${perfPct(dev.utilization_percent)} · Temp ${perfFmt(dev.temperature_c,'°C',0)} · VRAM ${gi(dev.vram_used_bytes)}/${gi(dev.vram_total_bytes)}`;
    chip.onclick=()=>{if(!latest)return;setGraphOnly(false);selectPage('gpu')};
    const keySpan=node('span',`GPU ${idx}`,'vital-k');
    const valStrong=node('strong','');
    if(i===0)valStrong.id='top-gpu';
    const shortNm=shortGpuBadge(dev.name,idx);
    if(dev.inventory_only){
     valStrong.textContent=`${shortNm} · WMI`;
    }else if(isFresh){
     const uTxt=Number.isFinite(dev.utilization_percent)?dev.utilization_percent.toFixed(0)+'%':'—';
     const tTxt=Number.isFinite(dev.temperature_c)?Math.round(dev.temperature_c)+'°C':'—';
     valStrong.textContent=`${shortNm} · ${uTxt} · ${tTxt}`;
    }else{
     valStrong.textContent=`${shortNm} · —`;
    }
    chip.append(keySpan,valStrong);
    frag.append(chip);
   });
   topGpus.replaceChildren(frag);
  }else if($('top-gpu')){
   $('top-gpu').textContent=Number.isFinite(gv)?gv.toFixed(0)+'%':'—';
  }
 }
 if($('top-ram'))$('top-ram').textContent=Number.isFinite(ram)?ram.toFixed(0)+'%':'—';
 if($('top-temp')){
  const liveGpus=allGpus.filter(x=>x&&x.available===true&&perfFresh(x,20000)&&Number.isFinite(x.temperature_c));
  const gpuTemps=liveGpus.length>1?liveGpus.slice(0,3).map(x=>Math.round(x.temperature_c)+'°').join('/')+'C':(Number.isFinite(gt)?Math.round(gt)+'°C':'—');
  $('top-temp').textContent=(Number.isFinite(ct)?Math.round(ct)+'°':'—')+' / '+gpuTemps;
 }
 applyLightingVariables(d);
 if(selectedPage==='lighting')updateRigInstance('studio-rig',d,{cv,gv,ram,vram,ct,gt,host,gpu,cpu,sys});
}

function initThemeAndBench(){
 const sel=$('deus-theme-select'),benchBtn=$('deus-bench-toggle');
 if(sel&&!sel.querySelector('option[value="cybermetal"]')){
  const opt=node('option','Cyber-Metal · Neon Punk');opt.value='cybermetal';
  sel.options[0]?.after(opt);
  if(sel.options[0])sel.options[0].textContent='BrainSlayer · Forerunner';
  const cryo=sel.querySelector('option[value="cryocore"]');if(cryo)cryo.textContent='Cryo-Core · Sub-Zero Venom';
 }
 const applyTheme=(t)=>{
  deusUiState.theme=['brainslayer','cybermetal','cryocore','hellforge','synthwave','thermalsync'].includes(t)?t:'brainslayer';
  document.documentElement.dataset.theme=deusUiState.theme==='thermalsync'?'brainslayer':deusUiState.theme;
  if(sel)sel.value=deusUiState.theme;
  applyLightingVariables(latest||{});
 };
 const applyBench=(on)=>{
  deusUiState.bench=Boolean(on);
  document.body.classList.toggle('bench-mode',deusUiState.bench);
  if(benchBtn){benchBtn.setAttribute('aria-pressed',String(deusUiState.bench));benchBtn.textContent=deusUiState.bench?'0-FX ACTIVE':'0-FX BENCH'}
  if(latest)scheduleRender(latest);
 };
 applyTheme(deusUiState.theme);
 applyBench(deusUiState.bench);
 if(sel)sel.onchange=()=>{applyTheme(sel.value);deusSaveJson(deusUiPrefKey,deusUiState);if(latest)scheduleRender(latest)};
 if(benchBtn)benchBtn.onclick=()=>{applyBench(!deusUiState.bench);deusSaveJson(deusUiPrefKey,deusUiState)};
}

function initLightingStudio(){
 const zonesEl=$('lighting-zones'),fxEl=$('lighting-effects'),swEl=$('lighting-swatches');
 const picker=$('lighting-custom-color'),hexLbl=$('lighting-hex-label'),intRange=$('lighting-intensity'),intLbl=$('lighting-intensity-val'),resetBtn=$('lighting-reset');
 if(!zonesEl||!fxEl)return;
 const zoneDefs=[['all','All Zones (Sync)'],['cpu','CPU Cryo Block'],['gpu','RTX Shroud'],['ram','DDR5 Lightbars'],['hud','HUD & Underglow']];
 const fxDefs=[['static','Static Neon'],['thermal','Thermal Overdrive'],['load','Load Reactive'],['pulse','Thrash Pulse'],['dualtone','Cyber Dual-Tone']];
 const swatches=[['#58d5ff','Forerunner Hardlight Azure'],['#ffaa33','Promethean Solar Gold'],['#8c7bff','Ancilla Cortana Indigo'],['#2ef2c8','Sentinel Crystalline Aqua'],['#00f0ff','Cyber Cyan'],['#00ff88','Venom Emerald'],['#ff2a6d','Thrash Crimson'],['#ff3df0','Synth Magenta']];

 function syncControls(){
  zonesEl.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.zone===deusLight.activeZone)));
  fxEl.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.fx===deusLight.effect)));
  const curCol=deusLight.activeZone==='all'?deusLight.zones.hud:deusLight.zones[deusLight.activeZone]||'#58d5ff';
  picker.value=curCol;hexLbl.textContent=curCol.toUpperCase();
  intRange.value=String(deusLight.intensity);intLbl.textContent=deusLight.intensity+'%';
  swEl.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.hex.toLowerCase()===curCol.toLowerCase())));
  applyLightingVariables(latest||{});
  if(latest)updateTopbarAndLighting(latest);
 }
 function setZoneColor(hex){
  deusLight.customOverride=true;
  if(deusLight.activeZone==='all'){for(const k of ['cpu','gpu','ram','hud'])deusLight.zones[k]=hex}
  else deusLight.zones[deusLight.activeZone]=hex;
  if(deusLight.effect==='thermal'||deusLight.effect==='dualtone')deusLight.effect='static';
  deusSaveJson(deusLightingKey,deusLight);syncControls();
 }
 for(const [id,name] of zoneDefs){
  const b=node('button','','zone-pill');b.type='button';b.dataset.zone=id;
  const sw=node('span','','zone-swatch');sw.dataset.zoneSwatch=id;
  b.append(node('strong',name),sw);
  b.onclick=()=>{deusLight.activeZone=id;deusSaveJson(deusLightingKey,deusLight);syncControls()};
  zonesEl.append(b);
 }
 for(const [id,name] of fxDefs){
  const b=node('button',name,'effect-btn');b.type='button';b.dataset.fx=id;
  b.onclick=()=>{deusLight.effect=id;deusSaveJson(deusLightingKey,deusLight);syncControls()};
  fxEl.append(b);
 }
 for(const [hex,name] of swatches){
  const b=node('button','','color-chip');b.type='button';b.dataset.hex=hex;b.title=name+' ('+hex+')';b.setAttribute('aria-label',name);
  b.style.background=hex;b.style.color=hex;
  b.onclick=()=>setZoneColor(hex);
  swEl.append(b);
 }
 picker.oninput=()=>setZoneColor(picker.value);
 intRange.oninput=()=>{deusLight.intensity=Number(intRange.value);deusSaveJson(deusLightingKey,deusLight);syncControls()};
 resetBtn.onclick=()=>{deusLight=JSON.parse(JSON.stringify(deusDefaultLighting));deusSaveJson(deusLightingKey,deusLight);syncControls()};
 syncControls();
}

initWin11Sidebar();
initCyberRig();
initThemeAndBench();
initLightingStudio();

/* ==========================================================================
   ANCILLA — local Tiny-AI & hands-free voice PC manager wiring.
   CPU-only WH4+Engram router through /api/ancilla/* · zero approval clicks.
   The hard safety floor (protected OS/Deus/science processes, negation
   blocking) is enforced by the local service; this module routes intents and
   renders the HUD. No external assets, no inline handlers, no blur(), 0 MiB VRAM.
   ========================================================================== */
(function(){
const anc={token:null,mode:'direct',voiceOn:false,available:false,seeded:false,
 frozenPids:new Set(),frozenApps:[],lastAppliedSeq:0,deckOpen:false,polling:null,
 alerts:[],alertFired:{},
 // UI-hiding mirror of ancilla_service.PROTECTED_PROCESS_STEMS; the backend
 // remains the only enforcement authority for termination refusal.
 protectedStems:new Set(['system','registry','idle','smss','csrss','wininit','services','lsass','lsm','winlogon','svchost','dwm','fontdrvhost','sihost','taskhostw','spoolsv','audiodg','wudfhost','msmpeng','nissrv','securityhealthservice','memory compression','vmmem','vmmemwsl','searchindexer','ctfmon','runtimebroker','applicationframehost','shellexperiencehost','startmenuexperiencehost','textinputhost','dllhost','conhost','wmiprvse','deustaskmanager','deussensorhelper','deus_ancilla'])};
window.deusAncilla=anc;
anc.direct=(action,pid)=>sendCommand(pid===undefined?{action}:{action,pid});
const el=id=>document.getElementById(id);
const isRemote=()=>Boolean(window.DEUS_READ_ONLY||(typeof latest!=='undefined'&&latest&&latest.phone_view_read_only));
const isBench=()=>document.body.classList.contains('bench-mode');
const THEMES=['brainslayer','cybermetal','cryocore','hellforge','synthwave','thermalsync'];
const THEME_ALIAS={forerunner:'brainslayer','brain slayer':'brainslayer',brainslayer:'brainslayer','cyber metal':'cybermetal',cybermetal:'cybermetal','cryo core':'cryocore',cryocore:'cryocore',cryo:'cryocore',hellforge:'hellforge',thrash:'hellforge',synthwave:'synthwave',overdrive:'synthwave','thermal sync':'thermalsync',thermalsync:'thermalsync'};
const NAV_PAGES={performance:'performance',processes:'processes',specs:'hardware',sensors:'sensors',tuner:'tuning',lighting:'lighting',agents:'science',evidence:'evidence',settings:'settings'};
const LIGHT_FX={'static neon':'static',static:'static',thermal:'thermal','thermal overdrive':'thermal',load:'load','load reactive':'load',pulse:'pulse','thrash pulse':'pulse',dualtone:'dualtone','dual tone':'dualtone'};

function toast(title,message,kind){
 const host=el('ancilla-toasts');if(!host)return;
 const box=document.createElement('div');box.className='ancilla-toast'+(kind?' '+kind:'');
 const head=document.createElement('strong');head.textContent=title;box.append(head);
 if(message){const body=document.createElement('span');body.textContent=message;box.append(body)}
 host.append(box);
 while(host.children.length>4)host.firstChild.remove();
 setTimeout(()=>{box.classList.add('out');setTimeout(()=>box.remove(),500)},4200);
}
function pushLog(evt){
 const log=el('ancilla-log');if(!log)return;
 const row=document.createElement('div');row.className='ancilla-log-row'+(evt.ok===false?' bad':'');
 const when=document.createElement('span');when.className='ancilla-log-time';
 when.textContent=evt.at?new Date(evt.at).toLocaleTimeString():'';
 const what=document.createElement('strong');what.textContent=(evt.source==='voice'?'🎙️ ':'⌨️ ')+(evt.query||evt.intent||'command');
 const msg=document.createElement('span');msg.textContent=evt.message||evt.decision||'';
 row.append(when,what,msg);log.prepend(row);
 while(log.children.length>12)log.lastChild.remove();
}
function applyNav(intent,slots){
 const page=NAV_PAGES[intent.slice(4)];if(!page)return;
 if(intent==='nav_processes'){
  const sort=el('process-sort'),filter=el('process-search');
  if(sort&&slots.sort_by&&[...sort.options].some(o=>o.value===slots.sort_by)){sort.value=slots.sort_by;sort.dispatchEvent(new Event('input'))}
  if(filter&&slots.target_process){filter.value=slots.target_process;filter.dispatchEvent(new Event('input'))}
 }
 setGraphOnly(false);selectPage(page);
}
function applyThemeIntent(raw){
 const key=String(raw||'').toLowerCase().trim();
 const theme=THEMES.includes(key)?key:THEME_ALIAS[key];
 const sel=el('deus-theme-select');
 if(!theme||!sel)return;
 sel.value=theme;sel.dispatchEvent(new Event('change'));
}
function applyLightingIntent(slots){
 const zone=['all','cpu','gpu','ram','hud'].includes(slots.light_zone)?slots.light_zone:'all';
 const hex=/^#[0-9a-fA-F]{6}$/.test(String(slots.light_hex||''))?String(slots.light_hex).toLowerCase():null;
 const fx=LIGHT_FX[String(slots.light_effect||'').toLowerCase().trim()];
 deusLight.activeZone=zone;
 if(hex){deusLight.customOverride=true;if(zone==='all'){for(const z of ['cpu','gpu','ram','hud'])deusLight.zones[z]=hex}else deusLight.zones[zone]=hex}
 if(fx)deusLight.effect=fx;
 deusSaveJson(deusLightingKey,deusLight);
 applyLightingVariables(latest||{});
 if(latest)updateTopbarAndLighting(latest);
 document.querySelectorAll('#lighting-zones button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.zone===deusLight.activeZone)));
 document.querySelectorAll('#lighting-effects button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.fx===deusLight.effect)));
}
function applyCpuGraphIntent(mode){
 const sel=el('perf-cpu-view');if(!sel)return;
 const value=mode==='logical'?'logical':'overall';
 if(sel.value!==value){sel.value=value;sel.dispatchEvent(new Event('change'))}
}
function applyToggleUi(which){
 const mode=String(which||'').toLowerCase();
 if(mode.includes('rig')){const b=el('perf-rig-toggle');if(b)b.click();return}
 if(mode.includes('bench')){
  const b=el('deus-bench-toggle');if(!b)return;
  if(mode==='bench_off'&&!isBench())return;
  b.click();return;
 }
 const nav=el('nav-collapse');if(!nav)return;
 const collapsed=document.body.classList.contains('nav-collapsed');
 if(mode==='sidebar_collapse'&&collapsed)return;
 if(mode==='sidebar_expand'&&!collapsed)return;
 nav.click();
}
function exportSensorsCsv(){
 selectPage('sensors');
 const btn=[...document.querySelectorAll('#sensors-page button')].find(b=>/export csv/i.test(b.textContent||''));
 if(btn)btn.click();
}
function applyAlertIntent(evt){
 const text=String(evt.query||'').toLowerCase();
 if(text.includes('csv')){exportSensorsCsv();return}
 const slots=evt.slots||{};
 const device=String(slots.sensor_device||'CPU');
 const threshold=Number.isFinite(Number(slots.number))?Number(slots.number):85;
 anc.alerts=anc.alerts.filter(a=>a.device!==device);
 anc.alerts.push({device,threshold});
}
function checkAlerts(){
 if(!anc.alerts.length||typeof latest==='undefined'||!latest)return;
 const hw=latest.hardware||{},sensors=hw.cpu_sensors||{},gpu=hw.gpu||{};
 for(const alert of anc.alerts){
  let value=null;
  if(/gpu/i.test(alert.device))value=gpu.available?gpu.temperature_c:null;
  else if(/cpu/i.test(alert.device))value=sensors.available?sensors.package_temp_c:null;
  if(Number.isFinite(value)&&value>=alert.threshold){
   const key=alert.device+':'+alert.threshold,now=Date.now();
   if(!anc.alertFired[key]||now-anc.alertFired[key]>60000){
    anc.alertFired[key]=now;
    toast('🌡️ Thermal alert',alert.device+' at '+Math.round(value)+'°C crossed the '+alert.threshold+'°C threshold.','bad');
   }
  }
 }
}
function consumeEvent(evt){
 if(!evt||typeof evt!=='object')return;
 pushLog(evt);
 const intent=String(evt.intent||''),slots=evt.slots||{};
 if(intent.startsWith('nav_'))applyNav(intent,slots);
 else if(intent==='set_theme')applyThemeIntent(slots.theme);
 else if(intent==='set_lighting')applyLightingIntent(slots);
 else if(intent==='set_cpu_graph')applyCpuGraphIntent(slots.graph_mode);
 else if(intent==='toggle_ui')applyToggleUi(slots.ui_toggle);
 else if(intent==='set_alert')applyAlertIntent(evt);
 if(window.__ancillaV2Event)window.__ancillaV2Event(evt);
 toast((evt.source==='voice'?'🎙️ ':'⚡ ')+(evt.query||intent||'Ancilla'),evt.message||evt.decision||'',evt.ok===false?'bad':'');
}
async function pollStatus(force){
 if(!force&&(isRemote()||isBench()||document.hidden))return;
 try{
  const response=await fetch('/api/ancilla/status',{cache:'no-store',signal:AbortSignal.timeout(4000)});
  if(response.status===404||response.status===503){anc.available=false;return}
  if(!response.ok)throw Error('status '+response.status);
  const data=await response.json();
  anc.available=true;
  if(data.request_token)anc.token=data.request_token;
  if(!anc.seeded){anc.seeded=true;anc.lastAppliedSeq=Number(data.latest_seq||0)}
  anc.frozenApps=Array.isArray(data.frozen_apps)?data.frozen_apps:[];
  anc.frozenPids=new Set(anc.frozenApps.map(a=>a.pid));
  anc.voiceOn=Boolean(data.voice&&data.voice.listening);
  for(const evt of Array.isArray(data.recent_events)?data.recent_events:[]){
   if(Number(evt.seq)>anc.lastAppliedSeq){anc.lastAppliedSeq=Number(evt.seq);consumeEvent(evt)}
  }
  checkAlerts();
  renderAncilla(data);
 }catch(error){/* transient poll failure; keep the last known state */}
}
async function voicePost(body){
 try{
  const response=await fetch('/api/ancilla/voice',{method:'POST',headers:{'Content-Type':'application/json','X-Deus-Ancilla-Token':anc.token||''},body:JSON.stringify(body),signal:AbortSignal.timeout(6000)});
  if(response.status===404||response.status===503){anc.available=false;return null}
  const data=await response.json().catch(()=>({}));
  if(!response.ok){toast('🎙️ Voice',data.error||('voice HTTP '+response.status),'bad');return null}
  return data;
 }catch(error){toast('🎙️ Voice',error.message,'bad');return null}
}
async function sendCommand(payload){
 if(isRemote())return;
 try{
  const response=await fetch('/api/ancilla/command',{method:'POST',headers:{'Content-Type':'application/json','X-Deus-Ancilla-Token':anc.token||''},body:JSON.stringify(payload),signal:AbortSignal.timeout(15000)});
  if(response.status===404||response.status===503){anc.available=false;fallbackCommand(payload);return}
  const data=await response.json().catch(()=>({}));
  if(!response.ok){toast('⚡ Ancilla',data.error||('command HTTP '+response.status),'bad');return}
  if(data&&Number.isFinite(data.seq)){anc.lastAppliedSeq=Math.max(anc.lastAppliedSeq,data.seq);consumeEvent(data)}
  await pollStatus(true);
  return data;
 }catch(error){toast('⚡ Ancilla',error.message,'bad')}
}
function updateVoiceButton(){
 const btn=el('deus-voice-toggle');if(!btn)return;
 btn.classList.toggle('listening',anc.voiceOn);
 btn.setAttribute('aria-pressed',String(anc.voiceOn));
 btn.title=anc.voiceOn?'Voice listening — click to stop':'Ancilla hands-free voice — click to start ('+anc.mode+' mode)';
}
async function toggleVoice(){
 if(isRemote())return;
 if(anc.voiceOn){
  const stopped=await voicePost({enable:false});
  if(stopped)anc.voiceOn=Boolean(stopped.listening);
  updateVoiceButton();return;
 }
 const result=await voicePost({enable:true,mode:anc.mode});
 if(result){
  anc.voiceOn=Boolean(result.listening);
  if(result.error)toast('🎙️ Voice',result.error,'bad');
  updateVoiceButton();return;
 }
 anc.voiceOn=false;
 toast('🎙️ Voice','Local voice is unavailable. Type a command instead.','bad');
 updateVoiceButton();
}
function fallbackCommand(payload){
 const text=String((payload&&payload.text)||'').trim();
 if(!text){toast('⚡ Ancilla','PC actions need the local Ancilla service; this build routes UI commands only.','bad');return}
 const route=fallbackRoute(text);
 if(route){route.run();toast('⚡ Ancilla · local fallback',route.label)}
 else toast('⚡ Ancilla','No local route for "'+text+'". PC actions need the Ancilla service.','bad');
}
function fallbackRoute(text){
 const t=text.toLowerCase();
 const has=(...words)=>words.some(w=>t.includes(w));
 const nav=(page,label)=>({label:label+' (local fallback).',run:()=>{setGraphOnly(false);selectPage(page)}});
 if(/\b(don't|do not|never)\b/.test(t)&&has('kill','close','terminate','restart'))return{label:'Negation detected — command cancelled (safety guard).',run:()=>{}};
 const stemHit=['lsass','svchost','csrss','smss','services','wininit','winlogon','registry','dwm','deustaskmanager','deussensorhelper','deus_ancilla'].find(s=>t.includes(s));
 if(stemHit&&has('kill','terminate','close','end '))return{label:stemHit+' is a protected process — refusal mirrored locally.',run:()=>{}};
 if(has('frozen','not responding','stuck window'))return{label:'Frozen-app control needs the local Ancilla service.',run:()=>{}};
 if(has('trim','clean memory','free up ram','working set'))return{label:'RAM trim needs the local Ancilla service.',run:()=>{}};
 if(has('sitrep','diagnose','bottleneck','system health'))return{label:'PC sitrep needs the local Ancilla service.',run:()=>{}};
 if(has('restart explorer','taskbar'))return{label:'Explorer restart needs the local Ancilla service.',run:()=>{}};
 if(has('core')&&has('all','logical','overall')){
  const mode=has('overall')?'overall':'logical';
  return{label:'CPU graph → '+mode+' (local fallback).',run:()=>applyCpuGraphIntent(mode)};
 }
 const themeHit=Object.keys(THEME_ALIAS).find(k=>t.includes(k));
 if(has('theme')&&themeHit)return{label:'Theme → '+themeHit+' (local fallback).',run:()=>applyThemeIntent(themeHit)};
 const hex=(t.match(/#[0-9a-f]{6}/)||[])[0];
 const fxWord=Object.keys(LIGHT_FX).find(w=>t.includes(w));
 if(hex||fxWord||has('set lighting','change lighting','lighting effect','make the rig','rgb to')){
  const zone=['cpu','gpu','ram','hud'].find(z=>t.includes(z))||'all';
  return{label:'Lighting updated (local fallback).',run:()=>applyLightingIntent({light_zone:zone,light_hex:hex||'',light_effect:fxWord||''})};
 }
 if(has('app history'))return nav('apphistory','App history');
 if(has('startup apps','start-up apps'))return nav('startup','Startup apps');
 if(has('show services','open services','services page'))return nav('services','Services');
 if(has('open users','show users'))return nav('users','Users');
 if(has('process details','open details'))return nav('details','Details');
 if(has('process'))return nav('processes','Processes');
 if(has('spec','pc-z','pc z','cpu-z','cpu z','hardware'))return nav('hardware','PC-Z Specs');
 if(has('sensor','thermal','temperature'))return nav('sensors','Thermals · Sensors');
 if(has('tuner','fan'))return nav('tuning','Tuner & Fans');
 if(has('lighting','rgb'))return nav('lighting','Lighting Studio');
 if(has('agent','science','work'))return nav('science','Work & Agents');
 if(has('evidence'))return nav('evidence','Evidence');
 if(has('settings','option'))return nav('settings','Settings');
 if(has('performance','dashboard'))return nav('performance','Performance');
 if(has('sidebar','rail','collapse','expand'))return{label:'Sidebar toggled (local fallback).',run:()=>applyToggleUi('sidebar_toggle')};
 if(has('rig'))return{label:'3D rig toggled (local fallback).',run:()=>applyToggleUi('rig_toggle')};
 if(has('csv','export'))return{label:'Sensor CSV export (local fallback).',run:exportSensorsCsv};
 return null;
}
function renderAncilla(data){
 const voiceBtn=el('deus-voice-toggle');
 if(voiceBtn){
  voiceBtn.classList.toggle('listening',anc.voiceOn);
  voiceBtn.setAttribute('aria-pressed',String(anc.voiceOn));
  voiceBtn.title=anc.voiceOn?'Voice listening — click to stop':'Ancilla hands-free voice — click to start ('+anc.mode+' mode)';
 }
 const badge=el('deus-ancilla-badge'),frozen=Number(data.frozen_count||0);
 if(badge){badge.hidden=!(frozen>0);badge.textContent=String(frozen)}
 const pill=el('ancilla-engine-pill');
 if(pill)pill.textContent=(data.engine_name||'WH4+Engram')+' · '+(Number(data.vram_mib)||0)+' MiB VRAM · <0.1 ms';
 const voiceState=el('ancilla-voice-state');
 if(voiceState){
  const v=data.voice||{};
  voiceState.textContent=anc.voiceOn?('listening · '+String(v.mode||anc.mode)+' mode'):(v.error?('voice error: '+v.error):'voice idle · '+anc.mode+' mode');
  voiceState.className='ancilla-voice-state'+(anc.voiceOn?' on':'')+(v.error?' bad':'');
 }
 renderFrozenBanner();
 if(window.__ancillaV2Render)window.__ancillaV2Render(data);
}
function renderFrozenBanner(){
 const banner=el('ancilla-frozen-banner');if(!banner)return;
 const count=anc.frozenApps.length;
 if(count>0&&!isRemote()){
  banner.hidden=false;
  const label=banner.querySelector('.ancilla-frozen-label');
  if(label)label.textContent=count+' FROZEN / NOT RESPONDING · '+anc.frozenApps.map(a=>a.name+' (PID '+a.pid+')').join(', ');
 }else banner.hidden=true;
}
function ensureBanner(){
 const page=el('processes-page');if(!page||el('ancilla-frozen-banner'))return;
 const banner=document.createElement('div');
 banner.id='ancilla-frozen-banner';banner.className='ancilla-frozen-banner';banner.setAttribute('role','alert');banner.hidden=true;
 const label=document.createElement('span');label.className='ancilla-frozen-label';
 const button=document.createElement('button');button.type='button';button.className='ancilla-kill-all';button.textContent='Kill All Frozen';
 button.onclick=()=>sendCommand({action:'kill_frozen'});
 banner.append(label,button);
 const summary=page.querySelector('#system-summary');
 if(summary)summary.before(banner);else page.prepend(banner);
}
function openDeck(){
 const deck=el('ancilla-deck');if(!deck)return;
 deck.classList.add('open');deck.setAttribute('aria-hidden','false');anc.deckOpen=true;
 const btn=el('deus-ancilla-toggle');if(btn){btn.setAttribute('aria-expanded','true');btn.setAttribute('aria-pressed','true')}
 const input=el('ancilla-cmd-input');if(input)input.focus();
}
function closeDeck(){
 const deck=el('ancilla-deck');if(!deck)return;
 deck.classList.remove('open');deck.setAttribute('aria-hidden','true');anc.deckOpen=false;
 const btn=el('deus-ancilla-toggle');if(btn){btn.setAttribute('aria-expanded','false');btn.setAttribute('aria-pressed','false')}
}
function toggleDeck(){anc.deckOpen?closeDeck():openDeck()}
function initAncilla(){
 ensureBanner();
 const voiceBtn=el('deus-voice-toggle');if(voiceBtn)voiceBtn.addEventListener('click',toggleVoice);
 const deckBtn=el('deus-ancilla-toggle');if(deckBtn)deckBtn.addEventListener('click',toggleDeck);
 const closeBtn=el('ancilla-deck-close');if(closeBtn)closeBtn.addEventListener('click',closeDeck);
 const input=el('ancilla-cmd-input');
 if(input)input.addEventListener('keydown',event=>{
  if(event.key==='Enter'){
   const text=input.value.trim();if(!text)return;
   input.value='';sendCommand({text});
  }else if(event.key==='Escape'){closeDeck()}
 });
 document.querySelectorAll('[data-ancilla-action]').forEach(button=>{
  button.addEventListener('click',()=>{
   const payload={action:button.dataset.ancillaAction};
   if(button.dataset.stance)payload.stance=button.dataset.stance;
   if(button.dataset.enabled!==undefined)payload.enabled=button.dataset.enabled==='true';
   if(button.dataset.enable!==undefined)payload.enable=button.dataset.enable==='true';
   if(payload.action==='set_stance'){
    const lock=document.getElementById('ancilla-gpu-lock');
    const hyg=document.getElementById('ancilla-hygiene');
    if(window.ancillaLockPending)return;
    if(!window.ancillaLivePolicy)payload.respect_manual_gpu=lock?lock.checked:true;
    payload.include_hygiene=hyg?hyg.checked:false;
   }
   sendCommand(payload);
  });
 });
 const modeDirect=el('ancilla-mode-direct'),modeWake=el('ancilla-mode-wake');
 const setMode=mode=>{
  anc.mode=mode==='wake_only'?'wake_only':'direct';
  if(modeDirect)modeDirect.setAttribute('aria-pressed',String(anc.mode==='direct'));
  if(modeWake)modeWake.setAttribute('aria-pressed',String(anc.mode==='wake_only'));
  if(anc.voiceOn){
   voicePost({enable:true,mode:anc.mode}).then(result=>{if(result){anc.voiceOn=Boolean(result.listening);updateVoiceButton()}});
  }
 };
 if(modeDirect)modeDirect.addEventListener('click',()=>setMode('direct'));
 if(modeWake)modeWake.addEventListener('click',()=>setMode('wake_only'));
 document.addEventListener('keydown',event=>{
  if((event.ctrlKey||event.metaKey)&&String(event.key).toLowerCase()==='k'){
   event.preventDefault();if(!isRemote())toggleDeck();
  }else if(event.key==='Escape'&&anc.deckOpen){closeDeck()}
 });
 const benchBtn=el('deus-bench-toggle');
 if(benchBtn)benchBtn.addEventListener('click',()=>{
  // The built-in handler has already toggled bench-mode: zero overhead means
  // voice pauses and the neural worker unloads immediately.
  if(isBench()){anc.voiceOn=false;updateVoiceButton();sendCommand({action:'unload'})}
 });
 document.body.classList.toggle('ancilla-remote',isRemote());
 if(isRemote())return; // read-only phone view: no polling, controls hidden via CSS
 if(!anc.polling)anc.polling=setInterval(()=>{
  document.body.classList.toggle('ancilla-remote',isRemote());
  if(isRemote()||isBench()||document.hidden)return;
  pollStatus();
 },1250);
 pollStatus(true);
}
 window.__ancillaV1={sendCommand:sendCommand,pollStatus:pollStatus,updateVoiceButton:updateVoiceButton,toast:toast,anc:anc,el:el,isRemote:isRemote,isBench:isBench};
initAncilla();
})();

/* ==========================================================================
   ANCILLA v2 UI — Base-State tuner panel, receipts, anomaly strip, X-Ray drawer.
   Zero inline handlers, zero external assets, zero blur(); textContent-only
   data rendering (process names/cmdlines are untrusted input).
   ========================================================================== */
(function(){
const V1=window.__ancillaV1;
if(!V1)return;
const $v=id=>document.getElementById(id);
const setText=(id,text)=>{const e=$v(id);if(e)e.textContent=text};

/* ---- Process X-Ray drawer ---- */
const drawer=$v('ancilla-xray');
function openDrawer(){if(!drawer)return;drawer.classList.add('open');drawer.setAttribute('aria-hidden','false')}
function closeDrawer(){if(!drawer)return;drawer.classList.remove('open');drawer.setAttribute('aria-hidden','true')}
function dlRow(dl,key,value){
 const dt=document.createElement('dt');dt.textContent=key;
 const dd=document.createElement('dd');dd.textContent=(value==null||value==='')?'—':String(value);
 dl.append(dt,dd);
}
function renderXray(x){
 const body=$v('ancilla-xray-body');if(!body||!x)return;
 setText('ancilla-xray-title',(x.name||'process')+' (PID '+(x.pid!=null?x.pid:'?')+')');
 body.replaceChildren();
 const badgeRow=document.createElement('div');
 const badge=document.createElement('span');
 const risk=x.protected?'unsafe':String(x.kill_risk||'unknown');
 badge.className='ancilla-xray-badge '+risk;
 badge.textContent=x.protected?('PROTECTED · '+(x.protection_reason||'system guard')):('KILL RISK: '+risk.toUpperCase()+(x.kill_safe?' · SAFE':''));
 badgeRow.append(badge);
 const role=document.createElement('div');role.className='ancilla-xray-role';role.textContent=x.role_summary||'';
 const impact=document.createElement('div');impact.className='ancilla-xray-role';impact.textContent=x.kill_impact||'';
 const dl=document.createElement('dl');
 dlRow(dl,'Publisher',x.publisher);
 dlRow(dl,'File description',x.description);
 dlRow(dl,'Executable',x.exe_path);
 dlRow(dl,'Command line',x.cmdline_preview);
 dlRow(dl,'Parent',(x.parent?(x.parent.name+' (PID '+x.parent.pid+')'):'—'));
 dlRow(dl,'Memory',(Number.isFinite(x.memory_mib)?x.memory_mib+' MiB':null));
 dlRow(dl,'CPU',(Number.isFinite(x.cpu_percent)?x.cpu_percent.toFixed(1)+' %':null));
 dlRow(dl,'Threads',x.threads);
 dlRow(dl,'Priority',x.priority);
 dlRow(dl,'EcoQoS',(x.ecoqos==null?null:(x.ecoqos?'ON (throttled)':'off')));
 dlRow(dl,'Affinity mask',x.affinity_hex?'0x'+x.affinity_hex:null);
 dlRow(dl,'Core class',x.core_class);
 dlRow(dl,'Connections',(Number.isFinite(x.open_connections_count)?x.open_connections_count+' established':null));
 dlRow(dl,'Listening ports',(x.listening_ports&&x.listening_ports.length)?x.listening_ports.join(', '):'none');
 body.append(badgeRow,role,impact,dl);
 openDrawer();
}
window.__ancillaXray=async(pid)=>{
 if(V1.isRemote())return;
 try{
  const r=await fetch('/api/ancilla/xray?pid='+encodeURIComponent(pid),{cache:'no-store',headers:{'X-Deus-Ancilla-Token':V1.anc.token||''},signal:AbortSignal.timeout(8000)});
  if(r.status===404||r.status===503){V1.toast('🔬 X-Ray','X-Ray needs the local Ancilla service — portable build routes UI commands only.','bad');return}
  const d=await r.json();
  if(!r.ok){V1.toast('🔬 X-Ray',d.error||('HTTP '+r.status),'bad');return}
  renderXray(d);
 }catch(e){V1.toast('🔬 X-Ray',e.message,'bad')}
};
const xrayClose=$v('ancilla-xray-close');
if(xrayClose)xrayClose.addEventListener('click',closeDrawer);
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&drawer&&drawer.classList.contains('open'))closeDrawer()});

/* ---- Base-state receipt ---- */
function renderReceipt(receipt,hygiene){
 const box=$v('ancilla-receipt');if(!box||!receipt)return;
 const b=receipt.before||{},a=receipt.after||{};
 const rows=[
  ['Power scheme',b.power_scheme,a.power_scheme],
  ['Kernel timer (ms)',b.timer_ms,a.timer_ms],
  ['EcoQoS-steered PIDs',((b.ecoqos_pids||[]).join(', ')),((a.ecoqos_pids||[]).join(', '))],
  ['GPU power (W)',b.gpu_power_w,a.gpu_power_w],
  ['GPU core offset (MHz)',b.gpu_core_offset_mhz,a.gpu_core_offset_mhz],
 ];
 box.replaceChildren();
 const head=document.createElement('strong');
 head.textContent=(receipt.stance?('⚡ '+String(receipt.stance).toUpperCase()+' stance — '):'↺ Baseline restored — ')+'before → after base-state receipt';
 const table=document.createElement('table');
 const thead=document.createElement('thead');
 const htr=document.createElement('tr');
 for(const label of ['Field','Before','After']){const th=document.createElement('th');th.textContent=label;htr.append(th)}
 thead.append(htr);table.append(thead);
 const tbody=document.createElement('tbody');
 for(const [label,before,after] of rows){
  const tr=document.createElement('tr');
  const changed=String(before??'—')!==String(after??'—');
  for(const value of [label,before,after]){
   const td=document.createElement('td');
   td.textContent=(value==null||value==='')?'—':String(value);
   if(changed&&value!==label)td.className='changed';
   tr.append(td);
  }
  tbody.append(tr);
 }
 table.append(tbody);
 box.append(head,table);
 for(const step of (receipt.steps||[])){
  if(step&&step.note){const p=document.createElement('div');p.className='ancilla-xray-role';p.textContent='· '+step.note;box.append(p)}
 }
 if(receipt.gpu_note){const g=document.createElement('div');g.className='ancilla-xray-role';g.textContent='GPU: '+receipt.gpu_note;box.append(g)}
 if(hygiene){
  const h=document.createElement('div');h.className='ancilla-xray-role';
  h.textContent='Hygiene receipt (separate from base-state tuning): trimmed '+hygiene.trimmed+' working set(s) · lowered '+hygiene.priority_lowered+' priority class(es) · reclaimed ~'+hygiene.reclaimed_mib+' MiB.';
  box.append(h);
 }
 const bounds=receipt.non_tuned_boundaries||[];
 if(bounds.length){
  const bl=document.createElement('div');bl.className='ancilla-boundaries';
  bl.textContent='Non-tuned boundaries: '+bounds.join(' · ');
  box.append(bl);
 }
 box.hidden=false;
}

/* ---- Tuner panel injection + wiring ---- */
function injectTunerPanel(){
 const page=$v('tuning-page');
 if(!page||$v('ancilla-tuner-panel'))return;
 const panel=document.createElement('section');
 panel.className='panel ancilla-tuner-panel ancilla-only';
 panel.id='ancilla-tuner-panel';
 // Static literal markup only — no untrusted data is interpolated here; every
 // dynamic value (readouts, receipts, process names/cmdlines) is rendered via
 // textContent / createElement elsewhere, so this innerHTML is XSS-safe by construction.
 panel.innerHTML=
  '<div class="row"><h3>⚡ Ancilla Base-State &amp; AI Auto-Tuner</h3><span class="badge" id="ancilla-stance-badge">BASELINE</span></div>'+
  '<p class="note">A stance sets the Windows power plan, timer and CPU scheduling. GPU presets require an unlocked, active controller.</p>'+
  '<div class="ancilla-readout-strip">'+
   '<div class="ancilla-readout"><span class="ro-k">Active Power Plan</span><span class="ro-v" id="ancilla-ro-power">—</span></div>'+
   '<div class="ancilla-readout"><span class="ro-k">Kernel Timer Tick</span><span class="ro-v" id="ancilla-ro-timer">—</span></div>'+
   '<div class="ancilla-readout"><span class="ro-k">Hybrid Silicon</span><span class="ro-v" id="ancilla-ro-topo">—</span></div>'+
   '<div class="ancilla-readout"><span class="ro-k">GPU Base State</span><span class="ro-v" id="ancilla-ro-gpu">—</span></div>'+
  '</div>'+
  '<div class="ancilla-stance-row">'+
   '<button class="ancilla-stance-btn" type="button" data-stance="apex">Low Latency · CPU</button>'+
   '<button class="ancilla-stance-btn" type="button" data-stance="balanced">Balanced · Speed Shift</button>'+
   '<button class="ancilla-stance-btn" type="button" data-stance="cryo">Cryo · Efficiency</button>'+
   '<button class="ancilla-stance-btn restore" type="button" id="ancilla-restore">Restore Baseline</button>'+
  '</div>'+
  '<div class="ancilla-opt-row">'+
   '<label><input type="checkbox" id="ancilla-gpu-lock" checked disabled aria-describedby="gpu-link-note"> Lock Manual GPU Settings (keep my manual clocks/power)</label>'+
   '<label><input type="checkbox" id="ancilla-hygiene"> Run Workload Hygiene (RAM trim + background priority) with stance</label>'+
   '<span class="ancilla-switch" id="ancilla-autopilot" role="button" tabindex="0" aria-pressed="false" title="AI Workload Autopilot — 4s cadence, 20s hysteresis cooldown, manual GPU lock preserved"><span class="sw-track"><span class="sw-dot"></span></span> AI Autopilot</span>'+
   '<span class="ancilla-regime-pill" id="ancilla-regime">idle</span>'+
   '<span class="small muted" id="ancilla-cooldown"></span>'+
  '</div>'+
  '<div class="tuner-status" id="gpu-link"><span role="status" id="gpu-link-note">Checking GPU controller…</span><button type="button" id="gpu-link-enable" hidden>Enable controller</button></div>'+
  '<div id="ancilla-receipt" class="ancilla-receipt" hidden></div>';
 const grid=page.querySelector('.tuner-grid');
 if(grid)page.insertBefore(panel,grid);else page.prepend(panel);
 const lock=$v('ancilla-gpu-lock'),hyg=$v('ancilla-hygiene'),auto=$v('ancilla-autopilot');
 const links=node('nav','','tuner-links');
 links.setAttribute('aria-label','Tuner sections');
 for(const [title,target] of [['GPU fans',$v('gpu-cooling')],['Ancilla',panel],['Manual GPU',$v('gpu-manual')],['Profiles & Automatic Tuner',$v('gpu-profiles')],['Motherboard fans',grid.querySelector('.fan-control-panel')]]){
  if(!target)continue;
  target.tabIndex=-1;
  const link=node('button',title);
  link.type='button';
  link.onclick=()=>{target.scrollIntoView({block:'start'});target.focus({preventScroll:true})};
  link.dataset.section=title;
  links.append(link);
 }
 $v('gpu-cooling').before(links);
 const normal=$v('mode-normal');
 normal.onclick=async()=>{
  if(stanceBusy||normal.disabled||!confirm('Return to Normal? Windows will manage the CPU. Ancilla will stop Autopilot and restore the saved CPU baseline. GPU settings and fan curves are separate.'))return;
  stanceBusy=true;refreshLink();
  try{
   const reply=await V1.sendCommand({action:'set_normal_mode'});
   if(reply?.ok&&reply.result?.normal_mode){hyg.checked=false;hygDirty=false}
   else V1.toast('Normal',reply?.message||'Baseline restoration not confirmed. Check the receipt.','bad');
  }finally{stanceBusy=false;refreshLink()}
 };
 $v('auto-controls').append(auto,$v('ancilla-regime'),$v('ancilla-cooldown'));
 $v('gpu-link-enable').onclick=()=>$v('gpu-enable').click();
 hyg.onchange=()=>{hygDirty=true;window.updateThreePillars?.()};
 lock.onchange=async()=>{
  const choice=lock.checked;
  lastGpuError='';
  if(!window.ancillaLivePolicy){
   stagedLock=choice;
   refreshLink();
   return;
  }
  window.ancillaLockPending=true;
  refreshLink();
  try{
   const reply=await V1.sendCommand({action:'set_gpu_lock',respect_manual_gpu:choice});
   if(reply?.ok&&reply.respect_manual_gpu===choice)base.respect_manual_gpu=choice;
   else V1.toast('GPU lock','Change not confirmed. Check Ancilla status.','bad');
  }finally{
   window.ancillaLockPending=false;
   refreshLink();
  }
 };
 page.querySelectorAll('[data-stance]').forEach(btn=>btn.addEventListener('click',async()=>{
  if(window.bsTunerQuickBusy||window.ancillaLockPending||stanceBusy||btn.disabled)return;
  const payload={action:'set_stance',stance:btn.dataset.stance,include_hygiene:hyg.checked};
  if(!window.ancillaLivePolicy)payload.respect_manual_gpu=lock.checked;
  lastGpuError='';
  stanceBusy=true;
  refreshLink();
  try{
   const reply=await V1.sendCommand(payload);
   if(reply?.result?.base_state_receipt){stagedLock=null;hygDirty=false}
  }finally{stanceBusy=false;refreshLink()}
 }));
 const restore=$v('ancilla-restore');
 if(restore)restore.addEventListener('click',()=>{if(!window.bsTunerQuickBusy)V1.sendCommand({action:'restore_baseline'})});
 const toggleAuto=()=>{
  const on=auto.getAttribute('aria-pressed')!=='true';
  if(window.bsTunerQuickBusy||window.ancillaLockPending)return;
  V1.sendCommand({action:'toggle_autopilot',enable:on});
 };
 if(auto){
  auto.addEventListener('click',toggleAuto);
  auto.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();toggleAuto()}});
 }
}

/* ---- Status-driven rendering (hooked from v1 renderAncilla) ---- */
window.__ancillaV2Render=(data)=>{
 const bs=data.base_state||{},rb=bs.readback||{},topo=rb.topology||{},ap=bs.autopilot||{};
 const auto=$v('ancilla-autopilot'),hyg=$v('ancilla-hygiene');
 base=bs;
 window.ancillaLivePolicy=typeof bs.gpu_controller_state==='string';
 if(hyg&&!hygDirty&&typeof bs.include_hygiene==='boolean')hyg.checked=bs.include_hygiene;
 refreshLink();
 setText('ancilla-ro-power',rb.power_scheme||'unknown');
 const timer=$v('ancilla-ro-timer');
 if(timer){
  const t=rb.timer_ms;
  timer.textContent=Number.isFinite(t)?(t.toFixed(2)+' ms'):'—';
  timer.className='ro-v'+(Number.isFinite(t)&&t<=1.5?' good':'');
 }
 setText('ancilla-ro-topo',topo.homogeneous?((topo.p_count||'?')+' logical · homogeneous'):((topo.p_count||'?')+' P / '+(topo.e_count||'?')+' E · '+((rb.ecoqos_pids||[]).length)+' EcoQoS steered'));
 const badge=$v('ancilla-stance-badge');
 if(badge){badge.textContent=bs.normal_mode?'NORMAL':bs.stance==='apex'?'LOW LATENCY':bs.stance?String(bs.stance).toUpperCase():'BASELINE';badge.className='badge'+(bs.stance?'':'')}
 document.querySelectorAll('#tuning-page [data-stance]').forEach(btn=>{
  const selected=!bs.normal_mode&&bs.stance===btn.dataset.stance;
  btn.setAttribute('data-stance-active',String(selected));
  btn.setAttribute('aria-pressed',String(selected));
 });
 if(auto){
  auto.setAttribute('aria-pressed',String(Boolean(ap.enabled)));
  setText('ancilla-regime',ap.paused?'paused':String(ap.regime||'idle'));
  setText('ancilla-cooldown',ap.enabled?(ap.paused?'0-FX BENCH pause':('cooldown '+Number(ap.cooldown_remaining_s||0).toFixed(0)+'s')):'off (opt-in)');
 }
  const strip=$v('ancilla-anomaly-strip');
 if(strip){
  const an=data.anomalies||{},leaks=an.leaks||[],spins=an.livelocks||[],hitches=an.recent_hitches||[];
  if(leaks.length||spins.length){
   strip.hidden=false;strip.className='ancilla-anomaly-strip';
   const bits=[];
   if(leaks.length)bits.push(leaks.length+' leak(s): '+leaks.slice(0,2).map(l=>l.name+' +'+l.net_mib+' MiB').join(', '));
   if(spins.length)bits.push(spins.length+' silent livelock(s): '+spins.slice(0,2).map(s=>s.name+' '+s.cpu_pct+'%').join(', '));
   strip.textContent='⚠ '+bits.join(' · ');
  }else if(hitches.length){
   strip.hidden=false;strip.className='ancilla-anomaly-strip ok';
   strip.textContent='ℹ '+hitches.length+' hitch(es) in last 120s · no leaks or livelocks';
  }else{
   strip.hidden=true;
  }
 }
 window.updateThreePillars?.();
 window.syncUnifiedControls?.();
};

/* ---- Event-driven rendering (hooked from v1 consumeEvent) ---- */
window.__ancillaV2Event=(evt)=>{
 const res=(evt&&evt.result)||{};
 if((evt.intent==='set_stance'||evt.intent==='restore_baseline'||evt.intent==='unified_tune'||evt.intent==='restore_all'||evt.intent==='set_normal_mode')&&res.base_state_receipt)
  renderReceipt(res.base_state_receipt,res.hygiene_receipt||null);
 if(evt.intent==='xray_process'&&res.ok)renderXray(res);
 if(['unified_tune','restore_all','cancel_unified_tune','set_normal_mode'].includes(evt.intent)){
  hygDirty=false;
  window.syncUnifiedControls?.(evt);
  window.updateThreePillars?.();
 }
};

/* ---- 0-FX BENCH notification (autopilot pause) ---- */
const benchBtn=$v('deus-bench-toggle');
if(benchBtn)benchBtn.addEventListener('click',()=>{
 setTimeout(()=>{
  const on=document.body.classList.contains('bench-mode');
  V1.sendCommand({action:'bench_mode',enabled:on});
 },0);
});

let base={},stagedLock=null,stanceBusy=false,hygDirty=false;
function refreshLink(){
 const lock=$v('ancilla-gpu-lock');
 if(!lock||V1.isRemote())return;
 const state=gpuState.controller?.state||base.gpu_controller_state||'UNKNOWN';
 const portable=gpuState.controls_available===false||state==='NOT_CONFIGURED'||state==='NO_BROKER';
 const known=typeof base.respect_manual_gpu==='boolean';
 const normal=$v('mode-normal');
 normal.disabled=stanceBusy||!known||typeof base.normal_mode!=='boolean'||state==='TUNING'||gpuPending;
 normal.dataset.stanceActive=String(base.normal_mode===true);
 normal.setAttribute('aria-pressed',String(base.normal_mode===true));
 const owner=!!gpuToken&&!portable&&!V1.isRemote();
 $v('mode-apex').hidden=!owner;
 $v('mode-gaming').hidden=!owner;
 const cpuMode=base.normal_mode?'Normal':base.stance==='apex'?'Low Latency':base.stance||'Baseline';
 setText('mode-state',known?cpuMode+' · '+(base.autopilot?.enabled?'Ancilla Autopilot':'Windows CPU policy'):'Reading CPU state…');
 setText('mode-note',base.restore_pending?'CPU restore incomplete. Review the receipt before retrying Normal.':owner?
  'Selecting a workload changes no settings. Review the limits before starting a test.':
  'Normal restores the saved CPU baseline and lets Windows manage scheduling. Hardware overclocking requires the local controller.');
 const pending=Boolean(window.ancillaLockPending);
 if(!pending)lock.checked=stagedLock??(base.respect_manual_gpu!==false);
 lock.disabled=!known||pending||stanceBusy||portable;
 const conflict=gpuState.competing_controllers?.join(', ');
 const ready=Boolean(gpuToken&&gpuReady.has(state)&&!conflict&&!gpuState.controller?.fan_curve);
 const enable=$v('gpu-link-enable');
 enable.hidden=portable||!gpuCanEnable.has(state)||!!gpuState.competing_controllers?.length;
 enable.disabled=$v('gpu-enable').disabled;
 const label=$v('ancilla-ro-gpu');
 let status,detail;
 if(portable){
  status='Monitor only';
  detail='This copy has no GPU or fan controller. Ancilla profiles and Autopilot tune Windows CPU settings only.';
 }else if(!known){
  status='Checking policy';
  detail='Waiting for local Ancilla status.';
 }else if(pending){
  status='Saving policy';
  detail='Waiting for Ancilla to confirm the lock.';
 }else{
  status=base.respect_manual_gpu?'Manual lock':'Unlocked';
  if(!ready)status+=' · '+(conflict?'conflict':gpuCanEnable.has(state)?'offline':'not ready');
  if(gpuState.controller?.fan_curve)detail='A fan curve is active. Overclocking takes control at 100%; efficiency tests require Firmware Auto.';
  else if(conflict)detail='GPU writes blocked by '+conflict+'. Close the other controller before using GPU presets. CPU profiles remain available.';
  else if(state==='FAILED')detail='Last GPU job failed: '+(gpuState.controller?.error||'See the controller readback.')+' Resolve the cause before restoring stock settings.';
  else if(!gpuToken)detail='GPU controls unavailable.';
  else if(gpuCanEnable.has(state))detail='Controller off. Enable it, approve Windows, then select a stance. Enabling alone leaves GPU settings unchanged.';
  else if(state==='WAITING_FOR_WINDOWS')detail='Waiting for Windows administrator approval. No preset has been applied.';
  else if(state==='RECOVERY_REQUIRED')detail='Recovery required. Only Restore Stock is available.';
  else if(!ready)detail='GPU controller: '+state+'. Automatic GPU changes are unavailable.';
  else if(base.respect_manual_gpu)detail='Controller ready. Manual lock protects your GPU from stance and Autopilot changes.';
  else detail='Controller ready. A stance can now request a GPU preset. Check the job result below for driver verification.';
  if(stagedLock!==null)detail='Pending: select a stance to '+(stagedLock?'lock':'unlock')+' GPU changes on this session. '+detail;
 }
 label.textContent=status;
 label.className='ro-v'+(ready&&!lock.checked&&!pending?' good':!ready?' warn':'');
 setText('gpu-link-note',lastGpuError?lastGpuError+' '+detail:detail);
 const linkEl=$v('gpu-link');
 linkEl.dataset.warn=String(!ready||!!lastGpuError);
 linkEl.hidden=Boolean(!portable&&gpuCanEnable.has(state)&&!lastGpuError&&!base.gpu_job&&!conflict&&!pending&&stagedLock===null&&document.getElementById('unified-tune-status'));
 setText('tuner-scope',portable?'CPU tuning · GPU monitoring only':'Local controls · GPU writes require approval');
 const job=base.gpu_job;
 setText('profile-job',lastGpuError||(job?'Last GPU job · '+job.action+' '+(job.profile||'')+' · '+job.state.replaceAll('_',' '):''));
 const mode=base.normal_mode?'Normal · Windows managed':base.autopilot?.enabled?(base.autopilot.paused?'Autopilot paused':'Autopilot on'):'Manual stance';
 setText('profile-mode',known?mode+' · '+cpuMode+' · '+(ready&&!lock.checked?'Advanced GPU linking is enabled for the manually selected card.':'Windows performance policy.'):'Connecting to Ancilla…');
 if(portable)setText('profile-mode',mode+' · '+cpuMode+'. Select a CPU profile or let Ancilla adapt to your workload.');
 for(const button of document.querySelectorAll('#tuning-page [data-stance]')){
  button.disabled=!known||pending||stanceBusy;
  const subtitle=button.querySelector('small');
  if(subtitle)subtitle.textContent=ready&&!lock.checked?{apex:'Stock',balanced:'Developing',cryo:'Quiet'}[button.dataset.stance]:{apex:'CPU',balanced:'Adaptive',cryo:'Efficiency'}[button.dataset.stance];
 }
 for(const item of document.querySelectorAll('#gpu-manual,#gpu-cooling,#gpu-workloads,.tuner-links [data-section="GPU fans"],.tuner-links [data-section="Manual GPU"]'))item.hidden=portable;
 lock.closest('label').hidden=portable;
 $v('tuning-page').classList.toggle('monitor-only',portable);
 window.syncTunerQuickActions?.();
}
window.refreshGpuLink=refreshLink;
window.__ancillaBaseState=()=>base;
window.__ancillaBusy=()=>stanceBusy;
injectTunerPanel();
})();

/* ==========================================================================
   BRAINSLAYER OS // 4.3-SECOND LAUNCH BOOT SPLASH & COMBAT ROAR AUDIO
   EMP Software (Estrella Metal Productions Software · Est. 2024)
   Strict CSP compliant: plays ONLY the real recorded /brainslayer_roar.wav sample via
   fetch + Web Audio decodeAudioData (zero HTML media tags, zero synthesized audio), with
   a local 127.0.0.1
   POST /api/ancilla/roar winsound bypass when Chromium blocks unmuted autoplay.
   ========================================================================== */
(function(){
const MUTE_KEY='bs-splash-mute';
const ROAR_DELAY_MS=490;
const DISSOLVE_MS=4090;
const HIDE_MS=4750;
// Real recorded roar (embedded fallback): Ogg Opus re-encode of ancilla_bin/brainslayer_roar.wav sha256 a8e3b6f92ca0ccc351802abe308d24f47eee5f470df2a508b7395d2bb3059de7
const EMBEDDED_ROAR_OPUS_B64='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';
const $b=id=>document.getElementById(id);
const isRemoteView=()=>Boolean(window.DEUS_READ_ONLY||(typeof latest!=='undefined'&&latest&&latest.phone_view_read_only));

let memMuted=false;
function isSplashMuted(){
 try{const v=localStorage.getItem(MUTE_KEY);if(v!==null)return v==='1'}catch{}
 return memMuted;
}
function saveSplashMuted(flag){
 memMuted=Boolean(flag);
 try{localStorage.setItem(MUTE_KEY,memMuted?'1':'0')}catch{}
 syncMuteButtons();
}
function syncMuteButtons(){
 const muted=isSplashMuted();
 for(const id of ['bs-splash-mute-btn','bs-settings-mute-btn']){
  const btn=$b(id);if(!btn)continue;
  btn.setAttribute('aria-pressed',String(muted));
  btn.textContent=muted?'Sound off':'Sound on';
  btn.title=muted?'Boot combat roar is muted — click to unmute':'Boot combat roar is enabled — click to mute';
 }
}

let audioCtx=null,cachedWavBytes=null,activeNodes=[],activeMasterGain=null;
let roarPlayedThisBoot=false,currentRunId=0,roarLatchedRunId=-1;
let tRoar=null,tDissolve=null,tHide=null;

function ensureAudioCtx(){
 if(audioCtx&&audioCtx.state!=='closed')return audioCtx;
 const Ctor=window.AudioContext||window.webkitAudioContext;
 if(!Ctor)return null;
 try{audioCtx=new Ctor();return audioCtx}catch{return null}
}

function stopActiveWebAudio(){
 if(activeMasterGain&&audioCtx){
  try{
   const now=audioCtx.currentTime;
   activeMasterGain.gain.cancelScheduledValues(now);
   activeMasterGain.gain.setValueAtTime(Math.max(0.0001,activeMasterGain.gain.value||0.8),now);
   activeMasterGain.gain.exponentialRampToValueAtTime(0.0001,now+0.04);
  }catch{}
 }
 const nodes=activeNodes.splice(0,activeNodes.length);
 setTimeout(()=>{
  for(const n of nodes){try{if(typeof n.stop==='function')n.stop()}catch{}try{n.disconnect()}catch{}}
 },55);
 activeMasterGain=null;
 bsAnalyser=null;bsAudioActive=false;
}

function b64ToBlob(b64,type){
 const bin=atob(b64),u=new Uint8Array(bin.length);
 for(let i=0;i<bin.length;i++)u[i]=bin.charCodeAt(i);
 return new Blob([u],{type});
}
/* ==========================================================================
   BRAINSLAYER OS // ARTICULATED DUAL SPLIT-CHIN JAW SKULL RIG (3-piece atlas)
   Movie-grade 60fps requestAnimationFrame roar choreography synchronized to
   the real brainslayer_roar.wav combat roar (2.107s).
   Anatomy invariant: cranium_upper (cranium dome, brows, eye sockets, BOTH
   cheekbones/sides, nasal bridge, upper fangs) stays 100% SOLID and RIGID.
   ONLY the two lower split-chin mandibles (JL & JR) hinge downward & outward
   around their cheekbone-socket pivots over a deep obsidian throat cavity.
   CSP-proof Blob -> createImageBitmap decode; rAF cancels at 3.65s / skip =>
   exact 0% post-splash CPU/GPU cost.
   ========================================================================== */

// Real-wav RMS envelope: 105 x 20ms samples (0-100) of ancilla_bin/brainslayer_roar.wav
// sha256 a8e3b6f92ca0ccc351802abe308d24f47eee5f470df2a508b7395d2bb3059de7
const BS_ROAR_ENV='1,3,5,5,7,11,10,23,24,49,48,54,22,51,38,66,63,52,58,64,66,60,49,66,62,63,68,79,76,73,84,74,85,80,69,67,78,65,59,73,65,76,57,63,88,79,72,77,77,81,74,70,69,83,70,73,80,70,72,73,73,68,85,91,88,92,91,84,86,88,71,81,86,79,81,88,92,89,92,87,100,95,87,98,89,81,84,77,63,63,60,37,40,25,27,18,20,21,17,14,7,4,1,1,0'.split(',').map(Number);
const BS_ENV_STEP=0.02;
const BS_ROAR_AT=ROAR_DELAY_MS/1000;

// 3-piece rig atlas manifest (480x480 rig space): cranium (solid) + JL + JR.
// os = open-direction sign (+1 rotates left mandible CW downward/outward; -1 mirrors right).
const BS_SKULL_RIG={"w":552,"h":311,"rig":480,"parts":[{"n":0,"name":"cranium","sx":0,"sy":0,"tw":281,"th":311,"dx":98,"dy":30},{"n":1,"name":"JL","sx":285,"sy":0,"tw":133,"th":173,"dx":113,"dy":267,"px":132.86,"py":291.84,"os":1},{"n":2,"name":"JR","sx":422,"sy":0,"tw":130,"th":173,"dx":234,"dy":267,"px":347.14,"py":291.84,"os":-1}],"eyes":[[164.4,244.32],[315.6,244.32]],"eyeR":20,"mouth":[[140.64,291.84],[339.36,291.84],[343.68,352.32],[304.8,421.44],[240.0,430.08],[175.2,421.44],[136.32,352.32]],"mouthCx":240.0,"mouthCy":360.96,"mouthR":106,"sheet":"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"};
const BS_DISSOLVE_AT=DISSOLVE_MS/1000;

const bsClamp=(v,a,b)=>v<a?a:v>b?b:v;
const bsLerp=(a,b,u)=>a+(b-a)*u;
const bsSmooth=u=>{u=bsClamp(u,0,1);return u*u*(3-2*u)};
function bsBackOut(u,s){u=bsClamp(u,0,1);const c1=s||1.45,c3=c1+1;const p=u-1;return 1+c3*p*p*p+c1*p*p}
const bsOutCubic=u=>{u=bsClamp(u,0,1);const p=1-u;return 1-p*p*p};
const bsOutQuart=u=>{u=bsClamp(u,0,1);const p=1-u;return 1-p*p*p*p};
function bsTremor(t,f1,f2,f3,ph){
  return Math.sin(6.2831853*f1*t+ph)*0.5+Math.sin(6.2831853*f2*t+ph*1.7)*0.3+Math.sin(6.2831853*f3*t+ph*2.3)*0.2;
}

function bsEnvAt(t){
  const at=t-BS_ROAR_AT;
  if(at<=0)return 0;
  const i=at/BS_ENV_STEP,i0=Math.floor(i);
  if(i0>=BS_ROAR_ENV.length-1)return 0;
  const f=i-i0;
  return (BS_ROAR_ENV[i0]+(BS_ROAR_ENV[i0+1]-BS_ROAR_ENV[i0])*f)/100;
}

// Live AnalyserNode RMS when Web Audio is playing; deterministic WAV envelope fallback otherwise.
let bsAnalyser=null,bsAnalyserBuf=null,bsAudioActive=false,bsEnvSmooth=0;
function bsLiveEnv(t){
  let target=bsEnvAt(t);
  if(bsAudioActive&&bsAnalyser){
    if(!bsAnalyserBuf||bsAnalyserBuf.length!==bsAnalyser.fftSize)bsAnalyserBuf=new Uint8Array(bsAnalyser.fftSize);
    bsAnalyser.getByteTimeDomainData(bsAnalyserBuf);
    let s=0;
    for(let i=0;i<bsAnalyserBuf.length;i++){const v=(bsAnalyserBuf[i]-128)/128;s+=v*v}
    const rms=Math.sqrt(s/bsAnalyserBuf.length);
    if(rms>0.004)target=Math.max(target,Math.min(1,rms*3.4));
  }
  bsEnvSmooth+=(target-bsEnvSmooth)*0.3;
  return bsEnvSmooth;
}

let bsRigSheet=null,bsStaticBitmap=null,bsRigMode='pending',bsRigLoading=null;
let bsRafId=0,bsRigRunId=-1,bsRigT0=0,bsRigCanvas=null,bsRigCtx=null;

function bsDecodeBitmap(blob){
  if(typeof createImageBitmap!=='function')return Promise.reject(new Error('no createImageBitmap'));
  return createImageBitmap(blob);
}

async function bsLoadRig(){
  if(bsRigLoading)return bsRigLoading;
  bsRigLoading=(async()=>{
    const rig=BS_SKULL_RIG;
    if(rig&&rig.sheet){
      try{
        bsRigSheet=await bsDecodeBitmap(b64ToBlob(rig.sheet,'image/webp'));
        bsRigMode='rig';
        return;
      }catch{}
    }
    const canvas=$b('bs-splash-skull');
    const b64=canvas&&canvas.dataset?canvas.dataset.skullWebp:'';
    if(b64){
      try{bsStaticBitmap=await bsDecodeBitmap(b64ToBlob(b64,'image/webp'));bsRigMode='static';return}catch{}
    }
    bsRigMode='vector';
  })();
  return bsRigLoading;
}

// Eclipse. All artwork is drawn locally from the supplied three-part bone atlas.
// 900 high optical stage. Real pivots stay in the 480-square coordinate system.
const TAU=Math.PI*2;
const gate=(t,a,b)=>bsSmooth((t-a)/(b-a));
const pulse=(t,c,w)=>Math.exp(-Math.pow((t-c)/w,2));
function layer(w,h){
 const cv=document.createElement('canvas');cv.width=w;cv.height=h;
 return cv.getContext('2d',{willReadFrequently:true});
}
function ramp(g,...colors){
 colors.forEach((s,i)=>Array.isArray(s)?g.addColorStop(...s):g.addColorStop(i/(colors.length-1),s));return g;
}
function stroke(c,p,ink,w=1){
 c.strokeStyle=ink;c.lineWidth=w;c.stroke(typeof p==='string'?new Path2D(p):p);
}
function fill(c,p,ink){
 c.fillStyle=ink;c.fill(typeof p==='string'?new Path2D(p):p,'evenodd');
}
function halo(c,x,y,w,h,ink,alpha=1){
 if(alpha<.002)return;
 c.save();c.translate(x,y);c.scale(w,h);c.globalAlpha*=Math.min(1,alpha);
 c.fillStyle=ramp(c.createRadialGradient(0,0,0,0,0,1),ink,[.26,ink+'8c'],[.67,ink+'21'],ink+'00');
 c.fillRect(-1,-1,2,2);c.restore();
}
function rng(seed){return ()=>((seed=Math.imul(1664525,seed)+1013904223>>>0)/4294967296)}
function fogTexture(){
 // Six scales of coherent density. The two banks drift across one another.
 const c=layer(486,276),r=rng(2907);
 for(let n=0;n<6;n++){
   const b=layer(9<<n,5<<n),d=b.createImageData(b.canvas.width,b.canvas.height);
   for(let i=0;i<d.data.length;i+=4){
    const v=r()*255;d.data.set([v,v,v,255],i);
   }
   b.putImageData(d,0,0);c.globalAlpha=n===0?1:.42-n*.053;
   c.drawImage(b.canvas,0,0,486,276);
 }
 const f=c.getImageData(0,0,486,276),d=f.data;
 for(let i=0;i<d.length;i+=4){
   const a=Math.max(0,d[i]-94);d[i]=87;d[i+1]=165;d[i+2]=183;d[i+3]=Math.min(165,a*a*.018);
 }
 c.putImageData(f,0,0);return c.canvas;
}
function gradeBone(){
 // Preserve the owner's fissures. Cool, raking edge light and deep occlusion
 // in the sockets, with the brighter secondary light on the cutting teeth.
 const c=layer(552,311);
 c.drawImage(bsRigSheet,0,0);
 const frame=c.getImageData(0,0,552,311),d=frame.data;
 const lum=new Float32Array(d.length/4);
 for(let i=0;i<lum.length;i++)lum[i]=(.24*d[4*i]+.63*d[4*i+1]+.13*d[4*i+2])/255;
 for(let y=0;y<311;y++)for(let x=0;x<552;x++){
   const i=552*y+x,k=i*4;if(!d[k+3])continue;
   const head=x<282,u=(x-140)/140,v=y/311;
   const edge=Math.max(0,...[-1656,1656,-3,3].map(j=>1-((d[k+4*j+3]||0)/255)));
   const L=lum[i],detail=(L*4-(lum[i-1]||0)-(lum[i+1]||0)-(lum[i-552]||0)-(lum[i+552]||0))*.115;
   const occlusion=head?1-.56*pulse(v,.695,.105)*pulse(Math.abs(u),.52,.28):1;
   const light=head?.78-.23*u+.24*Math.abs(u)-.22*pulse(v,.37,.24):.93;
   const m=Math.max(0,Math.pow(L,1.24)*light*occlusion+detail);
   const rim=(head?1:.65)*edge*(.23+.75*L),fire=(head?gate(y,246,307):.69)*rim;
   d[k]=m*204+rim*19+fire*187;d[k+1]=m*237+rim*103+fire*14;d[k+2]=m*263+rim*145-fire*88;
 }
 c.putImageData(frame,0,0);
 return c.canvas;
}
function eclipseRing(){
 const c=layer(1260,1260);c.translate(630,630);c.scale(2,2);
 const r=rng(115);
 function ring(radius,width,ink,from=0,to=TAU){
  c.beginPath();c.arc(0,0,radius,from,to);c.lineWidth=width;c.strokeStyle=ink;c.stroke();
 }
 const metal=ramp(c.createLinearGradient(-260,-175,260,175),'#59544b','#f3d69b','#554735','#d79e5a','#453328','#dcb988');
 ring(239,33,'#080f14cc');ring(260,.8,metal);ring(257,2,metal);ring(253,.6,'#c09457');
 ring(229,1.5,metal);ring(225,.6,metal);ring(213,1,'#f69957a0');
 for(let i=0;i<360;i++){
  c.save();c.rotate(i*TAU/360);c.fillStyle=i%5===0?'#e3b578':'#b78f6388';
  c.fillRect(-.44,-261,.88,i%15===0?-13:i%5===0?-7:-2.8);
  c.restore();
 }
 // Deliberately drawn branches, split spearheads and nested lozenges.
 const glyph=['M-6 -5L0 0 6 -5M0 -9V9M-4 5L0 1 4 5','M0 -9L5 -2 0 4 -5 -2ZM0 4V9',
 'M-5 7V-7L5 4V-7M-5 0L0 -5','M-6 7L0 -8 6 7M-2 2H4','M-6 -6L0 -1 6 -6M-6 7L0 2 6 7M0 -1V2',
 'M0 9V-8L6 -3 0 1 -6 -3','M-5 -7L5 7V-6M-5 7L0 0','M-6 4L0 -7 6 4 0 0Z M0 0V9'];
 for(let i=0;i<64;i++){
  c.save();c.rotate(i*TAU/64);c.translate(0,-241);
  if(i%4)stroke(c,glyph[(i*5+Math.floor(i/8))%8],metal,1.6);
  else {fill(c,'M0 -10L5 0 0 10 -5 0Z','#d19155');fill(c,'M0 -6L2 0 0 6 -2 0Z','#fff1c9')}
  c.restore();
 }
 for(let i=0;i<16;i++){
  const a=TAU*i/16;
  ring(219,3,metal,a+.023,a+TAU/16-.023);
  ring(271,.8,'#f1c88890',a+.05,a+.328);
  c.save();c.rotate(a);
  stroke(c,'M-36 -252L0 -283 36 -252M-18 -257L0 -274 18 -257',metal,1);
  if(i%2===0){
    fill(c,'M0 -307L10 -264 0 -245 -10 -264Z','#171819');
    stroke(c,'M0 -307L10 -264 0 -245 -10 -264Z',metal,1.4);
    fill(c,'M0 -296L3 -266 0 -256 -3 -266Z','#fbcb85');
  }
  c.restore();
 }
 for(let i=0;i<3500;i++){
  const a=TAU*r(),h=211+55*r();c.fillStyle=r()<.5?'#110801a0':'#ffd79055';
  c.fillRect(h*Math.cos(a),h*Math.sin(a),.4+r()*1.4,.4+r()*1.4);
 }
 return c.canvas;
}

function lettering(){
 // Hand-drawn angular capitals. Each letter has its own counter and bevel.
 const alphabet={
 B:[72,'M-8 -10L57 0 69 10 69 36 59 46 71 54 71 78 58 90 2 106 2 7ZM21 14V39L48 35 50 32V19L45 16ZM21 55V80L48 74 52 70V57L47 52Z'],
 R:[73,'M0 0H57L69 12V42L53 55 75 90H51L30 57H21V90H2V8ZM21 16V41H43L50 35V21L45 16Z'],
 A:[79,'M-2 90L29 0H51L81 90 57 87 52 70H24L19 87ZM29 54H48L39 21Z'],
 I:[29,'M0 0H29L24 9V81L29 90H0L5 81V9Z'],
 N:[72,'M1 90V9L-3 0H19L51 54V8L47 0H71V90H53L20 37V90Z'],
 S:[68,'M67 0L59 16H23L18 21V30L23 34 55 43 67 55V77L54 90H-2L7 73H43L48 68V60L43 56 11 47 0 36V13L13 0Z'],
 L:[61,'M-2 0H25L21 8V73H62L55 90H2V8Z'],
 Y:[77,'M-3 0H21L39 36 56 0H80L48 56V87L38 100 29 87V56Z'],
 E:[64,'M0 0H65L56 16H21V36H56L48 52H21V74H56L65 90H2V7Z'],
 terminal:[74,'M2 0L77 -10 69 6 69 41 53 53 82 110 52 93 31 57H21V90H2ZM21 15V41H42L50 35V18L45 12Z']
 };
 const parts=[],letters='BRAINSLAYER';let x=0;
 for(const [i,l] of Array.from(letters).entries()){let [w,d]=alphabet[i===letters.length-1?'terminal':l];parts.push([x,new Path2D(d)]);x+=w+7}
 const c=layer((x+42)*2,270);c.scale(2,2);c.translate(21,17);
 const g=ramp(c.createLinearGradient(0,-7,0,104),'#738d99',[.13,'#f9fcf6'],[.36,'#becbd0'],[.52,'#728995'],[.54,'#495b69'],[.81,'#becad1'],'#ecf4f2');
 for(const [dx,p] of parts){
  c.save();c.translate(dx,0);c.lineJoin='miter';c.miterLimit=3;
  c.translate(0,4);stroke(c,p,'#080f15',5);fill(c,p,'#273840');
  c.translate(0,-4);stroke(c,p,'#354957',2);fill(c,p,g);stroke(c,p,'#e9ffff',.78);
  c.save();c.clip(p,'evenodd');c.translate(1,1.8);stroke(c,p,'#182834a8',2.2);
  const r=rng(103+dx);for(let i=0;i<215;i++){c.fillStyle=i%3?'#14233042':'#ebfcff50';c.fillRect(80*r(),90*r(),r()*3,.3+r()*.5)}
  c.restore();c.restore();
 }
 return c.canvas;
}
let cache=null;
function forge(){
 const r=rng(858),dust=[];
 for(let i=0;i<210;i++)dust.push([r(),r(),r(),r(),r()]);
 return {ring:eclipseRing(),bone:bsRigSheet?gradeBone():null,cloud:fogTexture(),letters:lettering(),dust};
}
function newPose(t,env){
 const wind=gate(t,0,.48),snap=gate(t,.51,.75),recoil=gate(t,.77,1.08);
 const roar=gate(t,.59,.88)*(1-gate(t,2.13,2.63));
 const lock=gate(t,2.08,2.85),open=gate(t,.51,.81)*(1-gate(t,2.18,2.64));
 // Reduced motion calms the ride (no tremor/shake/flicker) but still tells
 // the whole story: jaw closed -> opens with the roar -> closes back up.
 const calm=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
 const motion=calm?0:env*roar,beat=calm?0:pulse(t,.715,.084)+.48*pulse(t,2.085,.11);
 const q=27*open+3.4*pulse(t,.74,.08)-3.6*recoil*(1-lock)+1.8*lock;
 const jaw=i=>q+motion*bsTremor(t,13.2+i,21.7-i,29,i)*3.1;
 return {jaws:[jaw(0),jaw(2)],eye:gate(t,.09,.46)*(.76+.21*motion+.22*beat),roar,open,beat,lock,
   glow:open*(.48+.52*env),cr:{x:motion*bsTremor(t,9,17,23,1)*2.4,
    y:7*wind-19*snap+10*recoil+motion*2.8*Math.sin(86*t),rot:-.6+snap*1.1-.5*lock+.44*motion*Math.sin(55*t),
    s:1.04-.075*wind+.19*snap-.12*recoil-.03*lock+.026*motion+.028*beat}};
}
function face(c,art,t,pose){
 const rig=BS_SKULL_RIG,parts=rig.parts;
 c.save();c.translate(pose.cr.x,pose.cr.y);c.rotate(pose.cr.rot*Math.PI/180);
 c.scale(pose.cr.s,pose.cr.s);c.translate(-240,-240);
 if(!art.bone){
  if(bsStaticBitmap)c.drawImage(bsStaticBitmap,0,0,480,480);
  else bsRenderVectorSkull(c,pose);
  c.restore();return;
 }
 const g=pose.glow;
 function bone(p){
   c.drawImage(art.bone,p.sx,p.sy,p.tw,p.th,p.dx,p.dy,p.tw,p.th);
 }
 for(let i=1;i<=2;i++){
  const p=parts[i];c.save();c.translate(p.px,p.py);c.rotate(pose.jaws[i-1]*p.os*Math.PI/180);
  c.translate(-p.px,-p.py);bone(p);c.restore();
 }
 bone(parts[0]);
 // Grazing light skims the outer sockets as the jaw opens.
 c.save();c.globalCompositeOperation='lighter';
 const sweep=gate(t,.23,1.55);
 for(const dir of [-1,1]){
  halo(c,240+dir*(87+33*sweep),106+158*sweep,39,95,'#4ac1e8',.08+.18*Math.sin(Math.PI*sweep));
 }
 c.restore();
 // Following the actual slant of the sockets keeps the eye fires recessed.
 for(const side of [1,-1]){
  c.save();if(side<0){c.translate(480,0);c.scale(-1,1)}
  const eye='M134 227Q153 233 190 256Q149 260 134 227Z';
  fill(c,'M127 217Q158 232 201 261Q159 276 136 254Q126 241 127 217Z','#030607c2');
  stroke(c,'M127 217Q166 232 201 260','#080e13',4);
  stroke(c,'M127 213Q157 222 199 256','#adc6d075',1.4);
  c.globalCompositeOperation='lighter';
  const e=pose.eye;
  halo(c,164,245,62,39,'#ff2705',e*.69);
  c.globalAlpha*=Math.min(1,e*1.45);
  fill(c,eye,ramp(c.createLinearGradient(137,228,180,257),'#800600','#ff4400','#ffcd75','#ff5e0c'));
  fill(c,'M143 234L183 254Q155 251 143 234Z','#ffda95');
  halo(c,164,245,11,9,'#fffad4',e);
  halo(c,163,245,95,1.5,'#ff5b25',e*.61);
  c.restore();
 }
 // Split diamond brand etched into the existing brow ridge.
 c.save();c.translate(240,144);c.scale(.78,.78);
 const mark='M0 -56L17 -14 0 19 -17 -14Z M0 -32V36 M-27 -24L0 29 27 -24 M-6 29L0 42 6 29';
 stroke(c,mark,'#00070ca6',4.2);stroke(c,mark,'#b9a984',1.15);
 c.globalCompositeOperation='lighter';
 c.globalAlpha*=.28+g*.55;stroke(c,mark,'#f79c46',1.1);halo(c,0,-9,14,39,'#ff7424',.44);c.restore();
 c.restore();
}

function framing(c,t,w,art,pose){
 const burst=pose.beat,lock=pose.lock,fade=gate(t,.04,.66);
 const z=Math.min(1,w/692),y=450-122*lock;
 const lens=(1+.25*(1-lock)+1.5*(1-gate(t,.34,1.06))+.07*burst)*z;
 c.fillStyle='#020407';c.fillRect(-w*.5,0,w,900);
 c.save();c.translate(0,y);
 halo(c,0,-100,850,590,'#0c3644',.32+.64*fade);
 halo(c,0,0,595*z,380*z,'#1a8191',.16+fade*.65);
 halo(c,0,120*z,720*z,370*z,'#0e3a46',pose.glow*.35);
 c.save();c.globalCompositeOperation='lighter';
 c.globalAlpha=.06+.30*fade;
 c.drawImage(art.cloud,-1100+t*21,-546,2090,1080);
 c.scale(-1,-1);c.globalAlpha=.08+.15*fade;c.drawImage(art.cloud,-1050+t*13,-569,2100,1140);
 c.restore();
 c.save();c.scale(lens,lens);
 c.globalAlpha=.15+.85*fade;
 // A backlit iron eclipse. Teeth catch the light in sequence.
 const visible=gate(t,.36,1.15);
 c.save();c.scale(1.02-.08*lock,1.02-.08*lock);
 c.rotate(-.61*(1-visible)-.22*(1-lock)+.021*Math.sin(t*1.45));
 c.globalAlpha*=.18+.75*visible;
 c.drawImage(art.ring,-315,-315,630,630);
 c.restore();
 const ringR=257*(1.02-.08*lock);
 c.save();c.globalCompositeOperation='lighter';
 for(let j=0;j<3;j++){
  const a=t*(j===0?1.05:-.65)+TAU*j/3;
  const xx=ringR*Math.cos(a),yy=ringR*Math.sin(a);
  halo(c,xx,yy,63,63,'#f08430',visible*.5);halo(c,xx,yy,9,9,'#ffedba',visible);
 }
 c.restore();
 // Mirrored, tapering circuit tracery bridges the eclipse to the frame.
 for(const dir of [1,-1]){
  c.save();c.scale(dir,1);c.globalAlpha*=visible;
  const line=ramp(c.createLinearGradient(236,0,750,0),'#ffd69c','#926441','#1d363e00');
  stroke(c,'M224 -44L262 -44 348 -130H480L494 -144H790 M257 -18H295L339 -62H393L426 -95H763 M245 33L289 33 344 88H770 M259 43H283L320 80H517 M300 106L333 139H478L507 168H770',line,1);
  stroke(c,'M245 0L337 0 353 -16H395L411 0H846 M298 14H458L504 -32H653',line,1.8);
  stroke(c,'M275 -68L374 -167H491M272 65L356 149H457',line,.8);
  for(const [x,y0] of [[353,-16],[395,-16],[289,33],[348,-130],[344,88],[426,-95],[298,14]]){
   c.save();c.translate(x,y0);c.rotate(.785);
   stroke(c,'M-4 -4H4V4H-4Z','#c48b55',1.1);
   c.fillStyle='#ffdb98';c.fillRect(-1.4,-1.4,2.8,2.8);c.restore();
  }
  c.globalCompositeOperation='lighter';
  halo(c,275,0,271,1.6,'#ef8034',.65);halo(c,271,0,32,18,'#ff7725',.6);
  c.restore();
 }
 c.save();c.globalCompositeOperation='lighter';
 for(const start of [.68,2.14]){
  const u=(t-start)/.58;if(u<=0||u>=1)continue;
  const radius=182+u*585;
  c.globalAlpha=(1-u)*(1-u);
  c.beginPath();c.arc(0,0,radius,0,TAU);c.strokeStyle='#f8ae69';c.lineWidth=1.5;c.stroke();
  c.fillStyle=ramp(c.createRadialGradient(0,0,radius*.60,0,0,radius),'#00000000','#ce6c2310','#e9752926','#ffa85e70');
  c.fill();
 }
 c.restore();
 c.restore();
 c.save();c.scale(lens,lens);
 const approach=.84+.16*gate(t,.5,1.28);
 c.scale(approach,approach);
 c.globalAlpha=gate(t,0,.16);
 face(c,art,t,pose);
 if(t<.68){
  const dark=.94*(1-gate(t,.07,.68));
  c.globalAlpha=dark;c.fillStyle='#010509';
  c.fillRect(-1300,-1300,2600,2600);
  c.globalCompositeOperation='lighter';
  for(const x of [-77,77]){
   halo(c,x,8,52,22,'#fe3305',pose.eye*.96);
   halo(c,x,8,141,1.4,'#ff6914',pose.eye*.66);
  }
 }
 c.restore();
 c.save();c.globalCompositeOperation='lighter';
 const hit=pose.beat;
 for(const [x0,y0,q,v,hue] of art.dust){
   const p=(x0*1.5+t*(.035+v*.08))%1;
   const speed=1+q*12;
   const a=(p-.5)*TAU,launch=Math.max(0,t-(v<.48?.68:2.1));
   const eject=q>.66&&launch>0;
   const rad=eject?125+launch*(205+y0*560):0;
   const x=eject?Math.sin(a)*rad:(x0-.5)*1770;
   const y1=eject?Math.cos(a)*rad+125-35*launch:(y0-.5)*1070-t*speed*3;
   if(Math.abs(x)<145*z&&y1<180*z&&y1>-175*z)continue;
   if(y1>240&&lock>.45)continue;
   const alpha=(.58+.42*Math.sin(5*t+24*v))*(eject?Math.max(0,1-launch*.81):.6)*fade;
   if(alpha<=0)continue;
   c.globalAlpha=alpha;c.strokeStyle=hue<.23?'#97efff':'#ff9e42';c.lineWidth=q*1.75+.35;
   c.beginPath();c.moveTo(x,y1);c.lineTo(x+(eject?Math.sin(a)*speed*.83:1),y1+(eject?Math.cos(a)*speed*.83:q*4));c.stroke();
   if(q>.75)halo(c,x,y1,7,7,'#ff5008',.9);
 }
 halo(c,0,0,520,360,'#ff8a42',hit*.11);
 c.restore();c.restore();
 // Optical falloff; text remains clear of the vignette.
 c.save();c.scale(w/900,1);c.fillStyle=ramp(c.createRadialGradient(0,y,100,0,y,657),'#01020500',[.55,'#01020532'],'#010205eb');c.fillRect(-450,0,900,900);c.restore();
 const reveal=gate(t,2.19,2.83);
 if(reveal>0){
  const scale=Math.min(1,w/1000),titleY=640-208*(1-z);
  c.save();c.translate(0,titleY+34*(1-reveal));c.scale(scale,scale);
  c.globalAlpha=reveal;
  halo(c,0,0,685,179,'#020408',.99);
  const sw=art.letters.width*.54;
  c.drawImage(art.letters,-sw*.5,-71,sw,145);
  c.save();c.globalCompositeOperation='lighter';
  const shine=gate(t,2.58,3.56);
  const sx=sw*(shine-.5);
  halo(c,sx,-15,141,55,'#aadeff',Math.sin(shine*Math.PI)*.45);
  halo(c,sx,-43,112,1.4,'#bdefff',Math.sin(shine*Math.PI)*.7);
  c.restore();
  c.textAlign='center';c.textBaseline='middle';
  function type(s,y0,size,space,color,weight=600){
   c.font=weight+' '+size+'px "Bahnschrift","Segoe UI",sans-serif';
   const chars=Array.from(s),widths=chars.map(ch=>c.measureText(ch).width);
   let left=-(widths.reduce((a,b)=>a+b,0)+(chars.length-1)*space)*.5;
   c.fillStyle=color;chars.forEach((ch,i)=>{c.fillText(ch,left+widths[i]*.5,y0);left+=widths[i]+space});
  }
  const gold=ramp(c.createLinearGradient(-390,0,390,0),'#97653500','#dfa257','#ffdf9f','#dfa257','#97653500');
  stroke(c,'M-394 79H-43L-35 71M394 79H43L35 71',gold,1.5);
  type('OS',78,25,7,'#ffdc9b');
  c.globalAlpha=gate(t,2.59,3.04);
  type('DNAi TASK MANAGER SUITE',119,22+8*(1-z),7,'#d8ebef');
  c.restore();
  c.save();c.translate(0,Math.min(857,titleY+135*scale+49+(1-scale)*62));
  const sm=Math.min(1.15,w/530);c.scale(sm,sm);
  c.globalAlpha=gate(t,2.93,3.43);
  type('EMP SOFTWARE',0,15,5,'#d5ad77',700);
  type('ESTRELLA METAL PRODUCTIONS SOFTWARE  ·  EST. 2024',24,11,2.2,'#91aab2',500);c.restore();
 }
}
function bsRenderFrame(t){
 const canvas=bsRigCanvas||(bsRigCanvas=$b('bs-splash-skull'));if(!canvas)return;
 const c=bsRigCtx||(bsRigCtx=canvas.getContext('2d',{alpha:false,willReadFrequently:true}));if(!c)return;
 const W=Math.max(1,canvas.clientWidth),H=Math.max(1,canvas.clientHeight);
 const ratio=Math.min(window.devicePixelRatio||1,1920/W,1120/H,Math.sqrt(1770000/(W*H)));
 const iw=Math.round(W*ratio),ih=Math.round(H*ratio);
 if(canvas.width!==iw||canvas.height!==ih){canvas.width=iw;canvas.height=ih}
 c.setTransform(ih/900,0,0,ih/900,iw*.5,0);
 c.globalAlpha=1;c.globalCompositeOperation='source-over';
 cache=cache||forge();
 const clock=t;
 framing(c,clock,900*iw/ih,cache,newPose(clock,bsLiveEnv(clock)));
}

function bsRenderVectorSkull(ctx,pose){
  const bone=ctx.createLinearGradient(0,60,0,440);
  bone.addColorStop(0,'#dfe7f0');bone.addColorStop(0.45,'#93a2b4');
  bone.addColorStop(0.8,'#525f70');bone.addColorStop(1,'#2a313c');
  const j=pose.jaws;
  const jaw=(hx,hy,ang,flip)=>{
    ctx.save();ctx.translate(hx,hy);ctx.rotate(ang*Math.PI/180);
    ctx.fillStyle=bone;
    ctx.beginPath();
    ctx.moveTo(0,-14);
    ctx.quadraticCurveTo(28*flip,58,86*flip,124);
    ctx.quadraticCurveTo(54*flip,144,12*flip,78);
    ctx.closePath();ctx.fill();
    ctx.restore();
  };
  jaw(133,292,j[0],1);
  jaw(347,292,-j[1],-1);
  ctx.fillStyle=bone;
  ctx.beginPath();
  ctx.moveTo(240,48);
  ctx.bezierCurveTo(356,54,412,140,406,252);
  ctx.bezierCurveTo(400,295,376,320,348,325);
  ctx.lineTo(132,325);
  ctx.bezierCurveTo(104,320,80,295,74,252);
  ctx.bezierCurveTo(68,140,124,54,240,48);
  ctx.closePath();ctx.fill();
  const heat=bsClamp(pose.eye,0,1);
  for(const ex of [164,316]){
    ctx.fillStyle='#0a0d12';
    ctx.beginPath();ctx.ellipse(ex,244,30,18,-0.18*(ex<240?1:-1),0,6.2831853);ctx.fill();
    if(heat>0.02){
      ctx.globalCompositeOperation='lighter';
      const g=ctx.createRadialGradient(ex,244,1,ex,244,24);
      g.addColorStop(0,'rgba(255,90,40,'+(0.8*heat)+')');
      g.addColorStop(0.6,'rgba(255,42,75,'+(0.4*heat)+')');
      g.addColorStop(1,'rgba(88,213,255,0)');
      ctx.fillStyle=g;
      ctx.beginPath();ctx.arc(ex,244,24,0,6.2831853);ctx.fill();
      ctx.globalCompositeOperation='source-over';
    }
  }
}

/* --- rAF loop: runs ONLY while the splash is visible ------------------------ */
function bsRigLoop(ts){
  bsRafId=0;
  const splash=$b('bs-boot-splash');
  if(!splash||splash.hidden){bsRigStop();return}
  const t=(ts-bsRigT0)/1000;
  if(t>=BS_DISSOLVE_AT){
    bsRenderFrame(BS_DISSOLVE_AT-0.001);
    bsRigStop();
    return;
  }
  bsRenderFrame(Math.max(0,t));
  bsRafId=requestAnimationFrame(bsRigLoop);
}
function bsRigStart(runId){
  if(bsRigCanvas&&bsRigCtx)bsRigCtx.clearRect(-4000,-4000,8000,8000);
  bsRigStop();
  bsRigRunId=runId;
  bsRigT0=performance.now();
  bsEnvSmooth=0;
  bsLoadRig().then(()=>{
    const splash=$b('bs-boot-splash');
    if(splash&&!splash.hidden&&bsRigRunId===runId)bsRafId=requestAnimationFrame(bsRigLoop);
  });
}
function bsRigStop(){
  bsRigRunId=-1;
  if(bsRafId){cancelAnimationFrame(bsRafId);bsRafId=0}
}

/* Verification hooks (headless proof strip): deterministic single-frame seek. */
function bsSplashRenderAt(ms){
  const splash=$b('bs-boot-splash');
  if(splash)splash.hidden=false;
  bsRigStop();
  bsLoadRig().then(()=>{if(splash&&!splash.hidden)bsRenderFrame(Math.max(0,ms/1000))});
}

// CSP-proof raster paint: Blob -> createImageBitmap performs no URL fetch, so the
// host's img-src policy (127.0.0.1:8767 omits data:) can never block the skull.
async function paintSkullCanvas(canvas){
 const b64=canvas&&canvas.dataset?canvas.dataset.skullWebp:'';
 if(!b64||canvas.dataset.painted==='1')return false;
 const draw=src=>{
  const c=canvas.getContext('2d');if(!c)return false;
  c.clearRect(0,0,canvas.width,canvas.height);
  c.imageSmoothingEnabled=true;c.imageSmoothingQuality='high';
  c.drawImage(src,0,0,canvas.width,canvas.height);
  canvas.dataset.painted='1';return true;
 };
 try{
  if(typeof createImageBitmap==='function'){
   const bmp=await createImageBitmap(b64ToBlob(b64,'image/webp'));
   const ok=draw(bmp);if(bmp.close)bmp.close();
   if(ok)return true;
  }
 }catch{}
 // No data: URL fallback: hosts lacking createImageBitmap keep the vector/CSS
 // skull fallback instead (strict CSP: zero data: image fetches, ever).
 return Promise.resolve(false);
}
async function paintBrandEmblem(){
 const emblem=$b('bs-brand-emblem');
 if(!emblem||!emblem.dataset.skullWebp||emblem.querySelector('.bs-emblem-canvas'))return;
 const canvas=document.createElement('canvas');
 canvas.width=68;canvas.height=68;canvas.className='bs-emblem-canvas';
 canvas.setAttribute('aria-hidden','true');
 canvas.dataset.skullWebp=emblem.dataset.skullWebp;
 if(await paintSkullCanvas(canvas)){emblem.prepend(canvas);emblem.classList.add('bs-emblem-raster')}
}

async function fetchRoarBytes(){
 if(cachedWavBytes)return cachedWavBytes;
 try{
  const res=await fetch('/brainslayer_roar.wav',{cache:'no-store',signal:AbortSignal.timeout(3000)});
  if(!res.ok)throw Error('wav '+res.status);
  const ab=await res.arrayBuffer();
  if(!ab||ab.byteLength<256)throw Error('empty wav');
  cachedWavBytes=ab;
 }catch{
  // Same real recording, embedded: no URL fetch, so neither CSP nor a missing route can block it.
  const bin=atob(EMBEDDED_ROAR_OPUS_B64),u=new Uint8Array(bin.length);
  for(let i=0;i<bin.length;i++)u[i]=bin.charCodeAt(i);
  cachedWavBytes=u.buffer;
 }
 return cachedWavBytes;
}

// Plays ONLY the real recorded /brainslayer_roar.wav sample. Never synthesizes audio.
// Returns 'played' | 'aborted' (splash gone / muted / superseded) | 'failed'.
async function playRoarViaWebAudio(ctx,runId){
 const live=()=>{const s=$b('bs-boot-splash');return Boolean(s&&!s.hidden&&!isSplashMuted()&&currentRunId===runId)};
 try{
  const bytes=await fetchRoarBytes();
  if(!live())return 'aborted';
  const audioBuf=await ctx.decodeAudioData(bytes.slice(0));
  if(!live())return 'aborted';
  stopActiveWebAudio();
  const gain=ctx.createGain();
  gain.gain.value=0.95;
  const src=ctx.createBufferSource();
  src.buffer=audioBuf;
  src.connect(gain);
  gain.connect(ctx.destination);
  try{const an=ctx.createAnalyser();an.fftSize=256;gain.connect(an);bsAnalyser=an;bsAudioActive=true}catch{}
  activeMasterGain=gain;
  activeNodes.push(src,gain);
  src.start(0);
  return 'played';
 }catch{
  return 'failed';
 }
}

// Local PC only: ancilla_service.py plays the same real WAV through Windows winsound.
async function postWinsoundRoar(runId){
 const live=()=>{const s=$b('bs-boot-splash');return Boolean(s&&!s.hidden&&!isSplashMuted()&&currentRunId===runId)};
 const deadline=performance.now()+600;
 while(performance.now()<deadline){
  if(!live())return;
  if(window.deusAncilla&&window.deusAncilla.token)break;
  await new Promise(r=>setTimeout(r,35));
 }
 const token=window.deusAncilla&&window.deusAncilla.token;
 if(!token||!live())return;
 try{
  await fetch('/api/ancilla/roar',{
   method:'POST',
   headers:{'Content-Type':'application/json','X-Deus-Ancilla-Token':token},
   body:JSON.stringify({play:true}),
   signal:AbortSignal.timeout(3000)
  });
 }catch{}
}

async function triggerSplashRoar(runId,isReplay){
 const live=()=>{const s=$b('bs-boot-splash');return Boolean(s&&!s.hidden&&!isSplashMuted()&&currentRunId===runId)};
 if(!live())return;
 if(!isReplay&&roarPlayedThisBoot)return;
 if(roarLatchedRunId===runId)return;

 const ctx=ensureAudioCtx();
 if(ctx&&ctx.state==='suspended'){
  try{ctx.resume().catch(()=>{})}catch{}
  await new Promise(r=>setTimeout(r,35));
 }
 if(!live())return;
 if(!isReplay&&roarPlayedThisBoot)return;
 if(roarLatchedRunId===runId)return;
 // Per-launch latch set synchronously before any async path: exactly one of
 // Web Audio or winsound can ever play for this run.
 roarPlayedThisBoot=true;
 roarLatchedRunId=runId;

 // 1. Web Audio API playback of the real sample when the AudioContext is running.
 if(ctx&&ctx.state==='running'){
  const result=await playRoarViaWebAudio(ctx,runId);
  if(result!=='failed')return;
 }
 // 2. Autoplay-block bypass on the local PC (127.0.0.1) via Ancilla winsound.
 if(!isRemoteView())await postWinsoundRoar(runId);
}

function clearSplashTimers(){
 if(tRoar){clearTimeout(tRoar);tRoar=null}
 if(tDissolve){clearTimeout(tDissolve);tDissolve=null}
 if(tHide){clearTimeout(tHide);tHide=null}
}

function releaseArt(){
 cache=null;
 if(bsRigCanvas){bsRigCanvas.width=1;bsRigCanvas.height=1}
}
function dismissSplash(immediate){
 bsRigStop();
 const splash=$b('bs-boot-splash');
 clearSplashTimers();
 if(!splash)return;
 if(immediate){
  stopActiveWebAudio();
  splash.classList.remove('bs-splash-out');
  splash.hidden=true;
  releaseArt();
  return;
 }
 splash.classList.add('bs-splash-out');
 tHide=setTimeout(()=>{
  stopActiveWebAudio();
  splash.hidden=true;
  releaseArt();
  splash.classList.remove('bs-splash-out');
 },HIDE_MS-DISSOLVE_MS);
}

let introRoarAt=0,introDissolveAt=0,introPausedAt=0,introRoarLeft=0,introDissolveLeft=0,introRunId=0;
function playBootSplash(isReplay){
 const splash=$b('bs-boot-splash');
 if(!splash)return;
 clearSplashTimers();
 stopActiveWebAudio();
 const runId=++currentRunId;

 if(isReplay){
  const ctx=ensureAudioCtx();
  if(ctx&&ctx.state==='suspended'){try{ctx.resume().catch(()=>{})}catch{}}
 }

 splash.classList.remove('bs-splash-out');
 splash.classList.add('bs-anim-reset');
 splash.hidden=false;
 void splash.offsetWidth;
 splash.classList.remove('bs-anim-reset');
 syncMuteButtons();
 bsRigStart(runId);

 tRoar=setTimeout(()=>triggerSplashRoar(runId,Boolean(isReplay)),ROAR_DELAY_MS);
 tDissolve=setTimeout(()=>{if(currentRunId===runId)dismissSplash(false)},DISSOLVE_MS);
 introRoarAt=performance.now()+ROAR_DELAY_MS;
 introDissolveAt=performance.now()+DISSOLVE_MS;
}

function injectSettingsBrandPanel(){
 const page=$b('settings-page');
 if(!page||$b('bs-settings-brand-panel'))return;
 const card=document.createElement('section');
 card.id='bs-settings-brand-panel';
 card.className='panel bs-settings-brand-panel';
 const head=document.createElement('div');head.className='row';
 const h3=document.createElement('h3');h3.textContent='BrainSlayer OS · Boot Intro & Studio Identity';
 const pill=document.createElement('span');pill.className='badge';pill.textContent='EMP SOFTWARE · EST. 2024';
 head.append(h3,pill);
 const desc=document.createElement('p');desc.className='note';
 desc.textContent='BS Task Manager (BrainSlayer Task Manager) · BrainSlayer OS — DNAi Task Manager Suite · Estrella Metal Productions Software (Est. 2024). Post-splash idle CPU/GPU cost is exact 0%.';
 const actions=document.createElement('div');actions.className='bs-settings-brand-actions';
 const replayBtn=document.createElement('button');
 replayBtn.id='bs-replay-splash-btn';replayBtn.type='button';replayBtn.className='primary';
 replayBtn.textContent='Replay Boot Intro';
 replayBtn.addEventListener('click',()=>playBootSplash(true));
 const muteBtn=document.createElement('button');
 muteBtn.id='bs-settings-mute-btn';muteBtn.type='button';
 muteBtn.addEventListener('click',()=>saveSplashMuted(!isSplashMuted()));
 actions.append(replayBtn,muteBtn);
 card.append(head,desc,actions);
 const policy=page.querySelector('.r9-policy-details');
 if(policy)page.insertBefore(card,policy);else page.append(card);
}

function initBootSplash(){
 injectSettingsBrandPanel();
 syncMuteButtons();
 paintBrandEmblem();
 window.bsSplashRenderAt=bsSplashRenderAt;
 const freezeParams=new URLSearchParams(location.search).get('bsSplashFreeze');

 const skipBtn=$b('bs-splash-skip-btn');
 if(skipBtn)skipBtn.addEventListener('click',()=>dismissSplash(true));

 const muteBtn=$b('bs-splash-mute-btn');
 if(muteBtn)muteBtn.addEventListener('click',()=>{
  const nextMuted=!isSplashMuted();
  saveSplashMuted(nextMuted);
  if(nextMuted){
   stopActiveWebAudio();
  }else{
   const ctx=ensureAudioCtx();
   if(ctx&&ctx.state==='suspended'){try{ctx.resume().catch(()=>{})}catch{}}
   const splash=$b('bs-boot-splash');
   if(splash&&!splash.hidden&&roarLatchedRunId!==currentRunId){
    triggerSplashRoar(currentRunId,true);
   }
  }
 });

 const emblem=$b('bs-brand-emblem');
 if(emblem){
  emblem.addEventListener('click',()=>playBootSplash(true));
  emblem.addEventListener('keydown',e=>{
   if(e.key==='Enter'||e.key===' '){e.preventDefault();playBootSplash(true)}
  });
 }

 window.addEventListener('keydown',e=>{
  const splash=$b('bs-boot-splash');
  if(e.key==='Escape'&&splash&&!splash.hidden){
   e.preventDefault();
   e.stopPropagation();
   dismissSplash(true);
  }
 },true);

 window.bsPlayBootSplash=()=>playBootSplash(true);

 const params=new URLSearchParams(location.search);
 const skipAuto=params.get('nosplash')==='1'||Boolean(typeof deusUiState!=='undefined'&&deusUiState.bench)||document.body.classList.contains('bench-mode');
 if(freezeParams!==null){
  // Deterministic proof-frame mode: one rendered frame, no timers, no audio.
  const fs=$b('bs-boot-splash');
  if(fs){fs.hidden=false;bsSplashRenderAt(Number(freezeParams)||0)}
 }else if(skipAuto){
  dismissSplash(true);
 }else if(document.hidden){
  // The launcher can open the app window unwatched (background/occluded):
  // rAF is throttled there while dissolve timers would still expire the
  // intro unseen. Hold the splash and start the full run once watched.
  const onWatched=()=>{
   if(document.hidden)return;
   document.removeEventListener('visibilitychange',onWatched);
   const sp=$b('bs-boot-splash');
   if(sp&&!sp.hidden&&!sp.classList.contains('bs-splash-out'))playBootSplash(false);
  };
  document.addEventListener('visibilitychange',onWatched);
 }else{
  playBootSplash(false);
 }

 // Mid-run occlusion guard: freeze and hold while unwatched; when watched
 // again CONTINUE the same run from the paused timeline (never a replay),
 // and never re-fire once the intro has completed. A backgrounded window
 // can neither burn the intro unseen nor freeze on a static frame.
 let introPaused=false;
 document.addEventListener('visibilitychange',()=>{
  const sp=$b('bs-boot-splash');
  if(document.hidden){
   if(sp&&!sp.hidden&&!sp.classList.contains('bs-splash-out')&&currentRunId>0){
    introPaused=true;introPausedAt=performance.now();introRunId=currentRunId;
    introRoarLeft=Math.max(0,introRoarAt-introPausedAt);
    introDissolveLeft=Math.max(0,introDissolveAt-introPausedAt);
    clearSplashTimers();bsRigStop();
   }
  }else if(introPaused&&currentRunId===introRunId&&sp&&!sp.hidden&&!sp.classList.contains('bs-splash-out')){
   introPaused=false;
   bsRigT0+=performance.now()-introPausedAt;
   bsRigRunId=currentRunId;
   bsRafId=requestAnimationFrame(bsRigLoop);
   if(introRoarLeft>0&&roarLatchedRunId!==currentRunId)tRoar=setTimeout(()=>triggerSplashRoar(currentRunId,false),introRoarLeft);
   tDissolve=setTimeout(()=>{if(currentRunId===introRunId)dismissSplash(false)},introDissolveLeft);
  }
 });
 window.bsSplashDiag=()=>({mode:typeof bsRigMode==='undefined'?null:bsRigMode,
  reduce:window.matchMedia('(prefers-reduced-motion: reduce)').matches,
  hidden:document.hidden,runId:currentRunId,paused:introPaused});
}

initBootSplash();
})();


/* Install after arrangeTuner has created the four quick-action elements.
 * Call syncTunerQuickActions LAST in every legacy control render. Existing
 * mutation handlers must also refuse while bsTunerQuickBusy is true.
 * This only orchestrates existing authenticated endpoints; it changes no guards.
 */
// The main tuner commands the complete detected GPU set. Manual targeting is
// confined to Advanced and never decides the scope of these actions.
function installTunerQuickActions(){
 const el=id=>document.getElementById(id);
 const ai=el('quick-ai-start'),fans=el('quick-fans-start'),cancel=el('quick-action-cancel'),status=el('quick-action-status');
 if(!ai||!fans||!cancel||!status||ai.dataset.quickInstalled)return;
 ai.dataset.quickInstalled='true';
 const results=el('quick-gpu-results'),progress=el('quick-tune-progress');
 let snapshot=null,token=null,connected=false,posting=false,polling=false,lastMessage='',lastError=false,connectionError=false,outcomeUnknown=false;
 const disabledBefore=new Map();
 const remote=()=>Boolean(window.DEUS_READ_ONLY||latest?.phone_view_read_only);
 const active=()=>Boolean(snapshot?.operation?.active);
 const labels={READY:'Ready',CHECKING:'Checking',PENDING:'Waiting',QUEUED:'Queued',ENABLING:'Enabling controls',WAITING_FOR_WINDOWS:'Windows approval needed',COOLING:'Setting fans to 100%',FANS_VERIFIED:'Fans at 100%',COOLING_VERIFIED:'Fans at 100%',TUNING:'Testing',GPU_TUNING:'Testing',GPU_SWEEP:'Testing',APPLYING:'Applying result',APPLIED:'Overclock applied',APPLIED_READBACK_VERIFIED:'Overclock verified',NO_GAIN:'No measured gain',NO_CONSISTENT_GAIN:'No measured gain',SKIPPED:'Skipped',UNSUPPORTED:'Unsupported',BLOCKED:'Blocked',FAILED:'Failed',CANCELLED:'Cancelled',CANCELED:'Cancelled',COMPLETED:'Complete',RECOVERY_REQUIRED:'Recovery needed'};
 Object.assign(labels,{COOLING_READY:'Fans ready',VERIFIED_100:'100%',AUTO:'Automatic',MANUAL:'Manual',CHANGED:'Settings changed',UNAVAILABLE:'Readback unavailable',UNCERTAIN:'Outcome unconfirmed',UNCONFIRMED:'Unconfirmed',RESET:'Stock restored',CANCELLING:'Stopping safely'});
 const textState=value=>labels[value]||String(value||'Checking').replaceAll('_',' ').toLowerCase();
 function renderDevices(){
  if(!results)return;
  const devices=Array.isArray(snapshot?.devices)?snapshot.devices:[];
  const nodes=devices.map((d,index)=>{
   const card=node('div','','tuner-device-result');card.dataset.gpuResult=d.uuid||d.id||d.name;
   const changed=!active()&&['CHANGED','UNAVAILABLE'].includes(d.current_state);
   const state=changed?d.current_state:!active()&&d.state==='COOLING_READY'&&d.current_fan_status?d.current_fan_status:d.state||(d.eligible?'READY':'SKIPPED');card.dataset.state=state;
   const head=node('div','','tuner-device-result-head');
   const name=(d.name||'GPU')+(devices.filter(other=>other.name===d.name).length>1?' · GPU '+(index+1):'');
   head.append(node('strong',name),node('span',textState(state),'tuner-device-state'));
   const result=d.result||{};
   const detail=(changed&&d.current_summary)||result.error||result.summary||d.reason||d.summary||d.plan||'';
   const historical=!active()&&!changed&&!result.error&&Boolean(result.summary);
   card.append(head,node('div',typeof detail==='string'?(historical?'Last result: ':'')+detail:'Checking supported limits','note'));
   if(d.current_fan_status&&d.current_state!=='NOT_CONTROLLED')card.append(node('small','Fans: '+textState(d.current_fan_status),'note'));
   return card;
  });
  results.replaceChildren(...nodes);
  results.hidden=!devices.length;
 }
 function restoreControls(){
  for(const [control,disabled] of disabledBefore)control.disabled=disabled;
  disabledBefore.clear();
 }
 function sync(){
  const working=posting||active()||(!remote()&&(!connected||outcomeUnknown));
  window.bsTunerQuickBusy=working;
  const legacyBusy=Boolean(window.__tunerLegacyBusy?.()||window.__ancillaBusy?.()||gpuPending||fanBusy||fanPending);
  const unavailable=remote()||!connected||!token;
  const devices=Array.isArray(snapshot?.devices)?snapshot.devices:[];
  ai.disabled=working||legacyBusy||unavailable||!devices.some(d=>d.eligible===true);
  fans.disabled=working||legacyBusy||unavailable||!devices.some(d=>d.fan_supported===true);
  ai.textContent=active()&&snapshot.operation.action==='start'?'AI tuning in progress…':'Start AI overclocking · All GPUs';
  fans.textContent=active()&&snapshot.operation.action==='fans'?'Taking control of the fans…':'Reset fan control · 100%';
  cancel.hidden=!active();cancel.disabled=posting||unavailable;
  cancel.textContent=snapshot?.operation?.action==='fans'?'Cancel fan setup':'Stop tuning';
  if(working){
   for(const control of document.querySelectorAll('#tuning-page button, #tuning-page input, #tuning-page select')){
    if(control===cancel)continue;
    if(!disabledBefore.has(control))disabledBefore.set(control,control.disabled);
    control.disabled=true;
   }
  }
  const operation=snapshot?.operation||{};
  const receipt=el('quick-operation-note'),receiptDrawer=el('quick-operation-details');
  if(receiptDrawer)receiptDrawer.hidden=!operation.id;
  if(receipt){const board=operation.board_fans;receipt.textContent=board?'Motherboard fans: '+(board.error||board.summary||textState(board.state)):'GPU fan and tuning results are shown for each card above.'}
  const summary=operation.summary||operation.error||'';
  let message;
  if(remote())message='Read-only viewer. Open this app locally to use automatic tuning.';
  else if(!connected)message=lastMessage||'Checking all detected GPUs…';
  else if(active())message=summary||'Brain Slayer is handling cooling and tuning for all supported GPUs.';
  else if(lastError)message=lastMessage;
  else if(summary)message=summary;
  else if(devices.length)message=devices.length+' GPU'+(devices.length===1?'':'s')+' detected. Brain Slayer checks every card automatically.'+(lastMessage?' '+lastMessage:'');
  else message='No supported NVIDIA GPUs detected. Other display adapters remain unchanged.';
  status.textContent=message;
  status.dataset.warn=String(lastError||Boolean(operation.error)||(!connected&&Boolean(lastMessage)));
  if(progress){
   progress.hidden=!active();
   if(active())progress.textContent=textState(operation.phase||'CHECKING')+' · '+devices.filter(d=>['APPLIED','APPLIED_READBACK_VERIFIED','NO_GAIN','NO_CONSISTENT_GAIN','COMPLETED'].includes(d.state)).length+' of '+devices.filter(d=>d.eligible).length+' GPUs finished';
  }
 }
 window.bsTunerQuickBusy=!remote();
 window.syncTunerQuickActions=sync;
 window.clearTunerQuickOutcome=()=>{lastMessage='';lastError=false;sync()};
 async function refreshAutomation(wait=false){
  if(remote())return false;
  if(polling){
   if(!wait)return false;
   while(polling)await new Promise(resolve=>setTimeout(resolve,50));
   return connected;
  }
  polling=true;
  const wasBusy=active();
  try{
   const response=await fetch('/api/tuner',{cache:'no-store',signal:AbortSignal.timeout(10000)});
   const data=await response.json();
   if(!response.ok)throw Error(data.error||'Automatic GPU control unavailable');
   snapshot=data;token=data.request_token;connected=true;outcomeUnknown=false;
   if(connectionError){connectionError=false;lastError=false;lastMessage=''}
   renderDevices();
   if((wasBusy||disabledBefore.size)&&!active()&&!posting){
    window.bsTunerQuickBusy=posting||active();restoreControls();controls();window.refreshGpuLink?.();
   }
   return true;
  }catch(error){
   connected=false;connectionError=true;lastMessage='Automatic GPU control unavailable: '+error.message;lastError=true;return false;
  }finally{polling=false;sync()}
 }
 async function submit(action){
  if(posting||remote())return;
  if(action!=='cancel'&&(active()||window.__tunerLegacyBusy?.()))return;
  posting=true;lastMessage='';lastError=false;sync();
  try{
   if(!await refreshAutomation(true))return;
   if(action==='start'){
    const devices=(snapshot.devices||[]).filter(d=>d.eligible);
    if(!devices.length)throw Error('No GPU is ready for automatic overclocking. Check the reasons shown for each card.');
    const plan=devices.map((d,i)=>'GPU '+(i+1)+' · '+(d.name||'GPU')+': '+(typeof d.plan==='string'?d.plan:d.profile||'measured tuning')).join('\n');
    if(!confirm('Start automatic GPU overclocking?\n\n'+plan+'\n\nBrain Slayer will verify 100% fans, set supported ASUS fans to Full Speed, tune every supported GPU one at a time, and apply only a measured passing result. Windows performance settings are applied once.\n\nClock and power changes can cause heat, instability or data loss. Save your work first. These short GPU tests do not guarantee long-term stability or AI workload speed. Continue?'))return;
   }
   if(action==='reset'&&!confirm('Restore all GPUs and Windows performance settings? GPU clocks and power return to stock and fans return to automatic control.'))return;
   const body={action};
   if(action!=='cancel'){body.acknowledge_risk=true;body.plan_id=snapshot.plan_id}
   if(action==='start'){body.acknowledge_upper_power=true;body.include_hygiene=Boolean(el('ancilla-hygiene')?.checked)}
   outcomeUnknown=true;
   const response=await fetch('/api/tuner/command',{method:'POST',headers:{'Content-Type':'application/json','X-Deus-Tuner-Token':token},body:JSON.stringify(body),signal:AbortSignal.timeout(15000)});
   const reply=await response.json();
   outcomeUnknown=false;
   if(!response.ok||reply.ok===false)throw Error(reply.error||reply.message||'Request was rejected');
   if(reply.operation)snapshot={...snapshot,operation:reply.operation};
   lastMessage=action==='cancel'?'Stop requested. Waiting for each GPU to finish safely.':action==='reset'?'Restoring all devices…':'Request accepted. Checking every supported GPU…';
   await refreshAutomation(true);
  }catch(error){
   lastMessage='Request not completed: '+error.message+'. Check the device results before retrying.';lastError=true;
  }finally{
   posting=false;
   window.bsTunerQuickBusy=active()||outcomeUnknown||!connected;
   if(!active()&&!outcomeUnknown&&connected){restoreControls();controls();window.refreshGpuLink?.()}
   sync();
  }
 }
 ai.onclick=()=>{if(!ai.disabled)return submit('start')};
 fans.onclick=()=>{if(!fans.disabled)return submit('fans')};
 cancel.onclick=()=>{if(!cancel.disabled)return submit('cancel')};
 const reset=el('restore-all-stock');
 if(reset)reset.onclick=()=>{if(!reset.disabled)return submit('reset')};
 window.refreshAutomaticTuner=refreshAutomation;
 sync();
 refreshAutomation();
 setInterval(()=>{if(!document.hidden||active())refreshAutomation()},1500);
}


// Keep everyday actions and profiles visible. Advanced controls retain their
// original elements, authenticated handlers and diagnostic receipts.
function simplifyTunerLayout(){
 const by=id=>document.getElementById(id),page=by('tuning-page');
 if(!page||by('tuner-quick-actions'))return;
 const mode=by('mode-board'),cool=by('gpu-cooling'),anc=by('ancilla-tuner-panel');
 const quick=node('section','','panel tuner-quick-actions');quick.id='tuner-quick-actions';
 quick.setAttribute('aria-label','Quick tuning actions');
 const cards=node('div','','tuner-action-grid');
 for(const [id,kicker,title,copy,label,kind] of [
  ['quick-ai-start','PERFORMANCE','AI overclocking','Detect every GPU. Set fans to 100%, test each supported card and apply measured results.','Start AI overclocking · All GPUs','oc'],
  ['quick-fans-start','COOLING','Take control of the fans','Take control of every supported GPU fan at 100%. Set supported ASUS fans to Full Speed.','Reset fan control · 100%','fans']
 ]){
  const card=node('div','','tuner-action-card tuner-action-'+kind);
  const button=node('button',label,'primary');button.type='button';button.id=id;button.disabled=true;
  card.append(node('span',kicker,'tuner-action-kicker'),node('h3',title),node('p',copy,'note'),button);cards.append(card);
 }
 const statusRow=node('div','','tuner-quick-status-row');
 const status=node('div','Checking controller and cooling…','tuner-quick-status');status.id='quick-action-status';status.role='status';status.setAttribute('aria-live','polite');
 const cancel=node('button','Cancel','');cancel.id='quick-action-cancel';cancel.type='button';cancel.hidden=true;
 statusRow.append(status,cancel);
 const running=node('div','','tuner-running-status');running.id='quick-tune-progress';running.role='status';running.hidden=true;
 const receipts=node('details','','bs-drawer tuner-operation-details');receipts.id='quick-operation-details';
 const operationNote=node('p','','note');operationNote.id='quick-operation-note';
 receipts.append(node('summary','Cooling details'),operationNote);receipts.hidden=true;
 const gpuResults=node('div','','tuner-device-results');gpuResults.id='quick-gpu-results';gpuResults.setAttribute('aria-label','Automatic GPU results');
 quick.append(cards,statusRow,running,gpuResults,receipts);
 cool.before(quick);quick.after(mode);

 by('mode-title').textContent='AI performance profiles';
 anc.querySelector('h3').remove();
 anc.querySelector('.row').classList.add('tuner-autopilot-row');
 const profiles=by('ancilla-profiles'),row=profiles.querySelector('.ancilla-profile-row');
 const normal=by('mode-normal');normal.replaceChildren(node('strong','Normal'),node('span','Windows defaults','tuner-profile-description'));row.prepend(normal);
 const copy={apex:['Low Latency','Responsive apps & games'],balanced:['Balanced','Everyday speed & efficiency'],cryo:['Cryo','Lower CPU power use']};
 for(const button of row.querySelectorAll('[data-stance]')){
  const [name,description]=copy[button.dataset.stance];
  button.replaceChildren(node('strong',name),node('span',description,'tuner-profile-description'),node('small','Windows policy'));
  button.setAttribute('aria-pressed','false');
 }
 profiles.prepend(node('p','Choose a Windows performance profile. AI overclocking is controlled above.','tuner-profile-intro note'));
 anc.prepend(profiles);
 mode.append(anc);
 const advanced=node('details','','panel tuner-advanced');advanced.id='tuner-advanced';
 const summary=node('summary','Advanced controls');
 summary.append(node('span','Fan curves, manual GPU settings, permissions & diagnostics','note'));
 advanced.append(summary);
 const legacyReceipt=node('details','','bs-drawer');legacyReceipt.append(node('summary','Advanced GPU test receipts'),by('unified-tune-status'));
 mode.after(advanced);
 const tabs=mode.querySelector('.bs-tabs'),body=mode.querySelector('.bs-body');
 const readback=node('details','','bs-drawer tuner-current-readback');readback.id='tuner-current-readback';
 readback.append(node('summary','Current CPU, RAM & GPU settings'),by('bs-three-pillars'));mode.append(readback);
 by('tune-test').textContent='Measured GPU tests';by('tune-hand').textContent='Manual GPU';
 advanced.append(by('tuner-gpu-selector-bar'),cool,by('bs-permissions-bar'),tabs,body,by('mode-hardware'));
 const recovery=node('div','','tuner-recovery-actions');
 recovery.append(by('restore-all-stock'));
 by('unified-tune-cancel').textContent='Stop tuning';
 statusRow.append(by('unified-tune-cancel'));
 advanced.append(recovery,by('profile-job'),legacyReceipt);
 by('bs-unified-actions').remove();
 by('gpu-cooling-title').textContent='Fan modes & curves';
 by('tuner-gpu-selector-bar')?.classList.add('tuner-target-compact');
 by('tuner-gpu-selector-bar')?.querySelector('h3')?.replaceChildren(document.createTextNode('Target GPU'));
 page.classList.add('tuner-simple');
 const revealTest=window.revealTest;
 window.revealTest=()=>{revealTest?.();advanced.open=true};
 const originalSync=window.syncUnifiedControls;
 window.syncUnifiedControls=(evt)=>{
  originalSync?.(evt);
  const ut=window.__ancillaBaseState?.()?.unified_tune,c=gpuState.controller||{};
  const active=Boolean(ut?.active||c.state==='TUNING');
  running.hidden=!active;
  const phase={CPU_APEX:'Preparing Windows performance',GPU_SWEEP:'Testing GPU overclock',GPU_TUNING:'Testing GPU overclock',GPU_APPLY:'Applying measured result'}[ut?.phase]||'Preparing tuning';
  if(active)running.textContent=ut?.active?phase+(c.state==='TUNING'?' · test '+((c.completed_trials||0)+1)+' of '+(c.total_trials||12):''):'GPU test in progress · '+((c.completed_trials||0)+1)+' of '+(c.total_trials||12);
  const failed=Boolean(ut?.error);receipts.classList.toggle('tuner-has-error',failed);
  if(failed)receipts.open=true;
  window.syncTunerQuickActions?.();
 };
}

// One cooling strip and one tuning workspace. Reuse the original authenticated
// actions and status elements, including the individual device receipts.
function arrangeTuner(){
 const by=id=>document.getElementById(id),page=by('tuning-page');
 if(!page||window.DEUS_READ_ONLY||!by('ancilla-tuner-panel')||by('cool-scope'))return;
 const board=page.querySelector('.fan-control-panel'),cool=by('gpu-cooling');
 const mode=by('mode-board'),anc=by('ancilla-tuner-panel'),profiles=by('gpu-profiles'),manual=by('gpu-manual');
 const nav=page.querySelector('.tuner-links'),grid=page.querySelector('.tuner-grid');
 const btn=(label,id)=>{let b=node('button',label);b.type='button';b.id=id;return b};
 const drawer=(label,id)=>{let d=node('details','','bs-drawer');d.id=id;d.append(node('summary',label));return d};
 const tabs=node('div','','bs-tabs'),pick=mode.querySelector('.mode-picker');
 const auto=btn('Ancilla AI','tune-ancilla'),test=btn('Auto-tune','tune-test'),hand=btn('Manual GPU','tune-hand'),ram=btn('CPU & RAM','tune-ram');
 const platform=by('platform-review'),hardware=by('mode-hardware');
 nav.remove();grid.before(mode);mode.classList.add('bs-console');
 const pillars=node('div','','bs-three-pillars');pillars.id='bs-three-pillars';
 const mkPillar=(id,title,badgeId,line1Id,line2Id)=>{
  const card=node('section','','bs-pillar');card.dataset.pillar=id;
  const hd=node('div','','bs-pillar-head'),bd=node('span','—','badge');bd.id=badgeId;
  hd.append(node('strong',title),bd);
  const l1=node('div','—','bs-pillar-main');l1.id=line1Id;
  const l2=node('div','—','note bs-pillar-sub');l2.id=line2Id;
  card.append(hd,l1,l2);return card;
 };
 pillars.append(
  mkPillar('cpu','CPU','pillar-cpu-stance','pillar-cpu-plan','pillar-cpu-topo'),
  mkPillar('ram','RAM','pillar-ram-hygiene','pillar-ram-usage','pillar-ram-xmp'),
  mkPillar('gpu','GPU','pillar-gpu-state','pillar-gpu-clocks','pillar-gpu-therm')
 );
 const permBar=node('section','','bs-permissions-bar');permBar.id='bs-permissions-bar';
 permBar.setAttribute('aria-label','Permissions and tuning options');
 const permHead=node('div','','bs-perm-head');
 permHead.append(node('strong','Permissions & Options'));
 const permGrid=node('div','','bs-perm-grid');
 permBar.append(permHead,permGrid);
 const unifiedBar=node('div','','bs-unified-actions');unifiedBar.id='bs-unified-actions';
 const unifiedRow=node('div','','bs-unified-row');
 const unifiedBtn=btn('Full Auto-Tune · Apex (CPU + RAM + GPU)','unified-tune-apex');
 unifiedBtn.className='primary bs-unified-btn';
 const unifiedCancelBtn=btn('Cancel Unified Tune','unified-tune-cancel');
 unifiedCancelBtn.hidden=true;
 const restoreAllBtn=btn('Restore All to Stock','restore-all-stock');
 restoreAllBtn.className='danger bs-restore-btn';
 unifiedRow.append(unifiedBtn,unifiedCancelBtn,restoreAllBtn);
 const unifiedStatus=node('div','Ready · Coordinates CPU Apex, RAM hygiene & GPU Apex OC without conflicts.','tuner-status bs-unified-status');
 unifiedStatus.id='unified-tune-status';unifiedStatus.setAttribute('role','status');
 unifiedBar.append(unifiedRow,unifiedStatus);
 const body=node('div','','bs-body');
 mode.append(pillars,permBar,tabs,unifiedBar,body,hardware);
 by('mode-title').textContent='Tuning & overclocking';
 by('mode-normal').textContent='Normal';by('mode-gaming').textContent='Gaming';by('mode-apex').textContent='AI Work · Apex';
 tabs.append(by('mode-normal'),auto,test,hand);if(platform)tabs.append(ram);
 const details=drawer('Profile details & readback','ai-readings');
 const testing=node('div','','test-setup'),risk=by('gpu-risk').closest('label'),work=by('gpu-workloads');
 const apexRiskLabel=by('apex-risk').closest('label');
 const lockLabel=by('ancilla-gpu-lock').closest('label'),hygieneLabel=by('ancilla-hygiene').closest('label');
 risk.replaceChildren(by('gpu-risk'),document.createTextNode(' Allow GPU clock, power & fan controls'));
 const apexSpan=node('span',' Allow >450 W Apex GPU power sweep up to 480 W');apexSpan.id='apex-risk-text';
 apexRiskLabel.replaceChildren(by('apex-risk'),apexSpan);
 permGrid.append(risk,apexRiskLabel,lockLabel,hygieneLabel);
 profiles.querySelector('h3').remove();profiles.classList.remove('panel');
 const sets=drawer('GPU presets','manual-presets');
 const preset=by('gpu-presets');
 sets.append(work.querySelector('#preset-access'),preset,by('preset-description'));
 work.querySelectorAll('h4').forEach(e=>e.remove());
 testing.append(pick,by('mode-note'),work);
 const ai=by('ancilla-profiles');
 anc.querySelector('.ancilla-opt-row')?.remove();
 const status=by('gpu-link'),job=by('profile-job');
 details.append(anc.querySelector('.ancilla-readout-strip'));
 const restore=by('ancilla-restore');anc.querySelector('.ancilla-stance-row').remove();
 anc.querySelector('h3').textContent='Ancilla';
 anc.querySelector('p').remove();
 const aiHead=anc.querySelector('.row');aiHead.append(by('auto-controls'));
 details.append(by('ancilla-receipt'));anc.append(ai,details);details.append(restore);
 manual.querySelector('h3').remove();manual.prepend(sets);
 const reset=by('gpu-reset'),controller=by('gpu-enable');
 controller.textContent='Enable GPU Controller';
 permHead.append(controller);
 const common=node('div','','bs-shared');common.append(reset);
 status.append(common);body.append(status,job,anc,testing,manual);
 if(platform)body.append(platform);
 profiles.remove();grid.remove();body.append(by('gpu-controller-state'));
 const buttonPairs=[[test,testing],[hand,manual]];if(platform)buttonPairs.push([ram,platform]);
 let selected=null;
 function choose(b){
  selected=selected===b?null:b;
  for(const [target,p] of buttonPairs){
   if(!p.parentNode.classList.contains('bs-slot')){
    const wrap=node('div','','bs-slot');wrap.id=target.id+'-slot';p.before(wrap);wrap.append(p);
    target.setAttribute('aria-controls',wrap.id);
   }
   target.setAttribute('aria-expanded',String(target===selected));p.parentNode.hidden=target!==selected;
  }
  if(selected===ram)by('baseline-compare').click();
 }
 for(const [b] of buttonPairs)b.onclick=()=>{choose(b);if(selected&&mode.getBoundingClientRect().bottom>page.getBoundingClientRect().bottom)mode.scrollIntoView({block:'start'})};
 choose(null);auto.remove();
 window.revealTest=()=>{if(selected!==test)choose(test)};
 by('gpu-link-enable').style.display='none';by('gpu-control-device').before(by('gpu-device').closest('label')||by('gpu-device'));
 let unifiedBusy=false,lastUnifiedMsg='';
 window.updateThreePillars=()=>{
  const bs=window.__ancillaBaseState?.()||{},rb=bs.readback||{},topo=rb.topology||{};
  const h=latest?.hardware||{},s=latest?.system||{},inv=s.hardware_inventory?.providers||{};
  const memInv=invProvider(inv.memory),p=gpuState.sample||{},c=gpuState.controller||{};
  const cpuBadge=by('pillar-cpu-stance');
  if(cpuBadge)cpuBadge.textContent=bs.normal_mode?'NORMAL':bs.stance==='apex'?'APEX':bs.stance?String(bs.stance).toUpperCase():'BASELINE';
  const planEl=by('pillar-cpu-plan');
  if(planEl)planEl.textContent=(rb.power_scheme||'Power plan pending')+' · Timer '+(Number.isFinite(rb.timer_ms)?rb.timer_ms.toFixed(2)+' ms':'—');
  const topoEl=by('pillar-cpu-topo');
  if(topoEl){
   const coreTxt=topo.homogeneous?((topo.p_count||'?')+' logical'):((topo.p_count||'?')+' P / '+(topo.e_count||'?')+' E');
   const cpuT=h.cpu_sensors?.available&&Number.isFinite(h.cpu_sensors.package_temp_c)?' · '+h.cpu_sensors.package_temp_c.toFixed(0)+' °C':'';
   topoEl.textContent=coreTxt+' · '+((rb.ecoqos_pids||[]).length)+' EcoQoS steered'+cpuT;
  }
  const ramBadge=by('pillar-ram-hygiene'),hygOn=Boolean(bs.include_hygiene||by('ancilla-hygiene')?.checked);
  if(ramBadge)ramBadge.textContent=hygOn?'HYGIENE ON':'HYGIENE OFF';
  const ra=bs.ram_audit||null;
  const raDimms=Array.isArray(ra?.dimms)?ra.dimms.filter(m=>m.occupancy!=='EMPTY'):[];
  const slots=raDimms.length?raDimms:(memInv?.slots||[]).filter(m=>m.occupancy!=='EMPTY'&&Number.isFinite(m.capacity_bytes)&&m.capacity_bytes>0);
  const speeds=[...new Set(slots.map(m=>m.configured_speed_raw?String(m.configured_speed_raw)+' '+(m.speed_unit||'MT/s'):null).filter(Boolean))];
  const ramUseEl=by('pillar-ram-usage');
  if(ramUseEl){
   const uBytes=Number.isFinite(h.ram_used_bytes)?h.ram_used_bytes:ra?.used_bytes;
   const tBytes=Number.isFinite(h.ram_total_bytes)?h.ram_total_bytes:ra?.total_bytes;
   const cap=Number.isFinite(uBytes)&&Number.isFinite(tBytes)?(gi(uBytes)+' / '+gi(tBytes)):(Number.isFinite(ra?.used_gib)&&Number.isFinite(ra?.total_gib)?ra.used_gib.toFixed(1)+' / '+ra.total_gib.toFixed(1)+' GiB':'RAM usage pending');
   ramUseEl.textContent=cap+(speeds.length?' · '+speeds.join('/'):'');
  }
  const ramXmpEl=by('pillar-ram-xmp');
  if(ramXmpEl){
   let xmp='Speed inventory pending';
   if(ra?.xmp_note&&ra.xmp_note!=='Unavailable')xmp=ra.xmp_note;
   else if(ra?.summary)xmp=ra.summary;
   else if(slots.length){
    const under=slots.find(m=>Number.isFinite(m.configured_speed_raw)&&Number.isFinite(m.rated_speed_raw)&&m.configured_speed_raw<m.rated_speed_raw);
    xmp=under?`Configured ${under.configured_speed_raw} < rated ${under.rated_speed_raw} ${under.speed_unit||'MT/s'} (BIOS XMP/EXPO)`:`${slots.length} DIMM(s) at rated speed`;
   }
   ramXmpEl.textContent=xmp.includes('BIOS')?xmp:(xmp+' · Windows trim/timer only; timings in BIOS/UEFI');
  }
  const gpuBadge=by('pillar-gpu-state');
  const gpuClocks=by('pillar-gpu-clocks'),gpuTherm=by('pillar-gpu-therm');
  if(selectedReadOnlyGpu){
   if(gpuBadge)gpuBadge.textContent='READ-ONLY';
   if(gpuClocks)gpuClocks.textContent=`${selectedReadOnlyGpu.name} · ${gpuVendorLabel(selectedReadOnlyGpu)}`;
   if(gpuTherm)gpuTherm.textContent=`Driver ${selectedReadOnlyGpu.driver||'Unavailable'} · NVML tuning unavailable`;
  }else if(p?.available){
   if(gpuBadge)gpuBadge.textContent=c.state||bs.gpu_controller_state||'UNKNOWN';
   const sgn=n=>Number.isFinite(n)?((n>=0?'+':'')+n):'—';
   const namePrefix=p.name?shortGpuBadge(p.name,0)+' · ':'';
   if(gpuClocks)gpuClocks.textContent=`${namePrefix}${p.power?.current_w??'—'}/${p.power?.default_w??'—'} W · Core ${sgn(p.core_offset?.current)} · Mem ${sgn(p.memory_offset?.current)} MHz · ${p.pstate||'—'}`;
   const fansTxt=goActive(p)?'GO 100%':((p.fans?.values||[]).length?p.fans.values.map(f=>f.duty+'% '+(f.policy===1?'manual':'auto')).join('/'):'unavailable');
   if(gpuTherm)gpuTherm.textContent=(Number.isFinite(p.temperature_c)?p.temperature_c+' °C':'— °C')+' · Fans: '+fansTxt;
  }else{
   if(gpuBadge)gpuBadge.textContent=c.state||bs.gpu_controller_state||'UNKNOWN';
   if(gpuClocks)gpuClocks.textContent='GPU telemetry unavailable';
   if(gpuTherm)gpuTherm.textContent='Enable controller or wait for NVML sample';
  }
 };
 window.syncUnifiedControls=(evt)=>{
  const bs=window.__ancillaBaseState?.()||{},ut=bs.unified_tune||null;
  const c=gpuState.controller||{},state=c.state||bs.gpu_controller_state||'UNKNOWN';
  const remote=Boolean(window.DEUS_READ_ONLY||latest?.phone_view_read_only);
  const portable=gpuState.controls_available===false||state==='NOT_CONFIGURED'||state==='NO_BROKER';
  const known=typeof bs.respect_manual_gpu==='boolean';
  const riskChecked=Boolean(by('gpu-risk')?.checked),apexRisk=Boolean(by('apex-risk')?.checked),plan=apexPlan();
  const blockers=gpuState.sample?.available?tuneBlockers(gpuState.sample,true):['Waiting for GPU readback'];
  const utActive=Boolean(ut?.active);
  const canUnified=Boolean(!remote&&!selectedReadOnlyGpu&&!portable&&gpuToken&&!gpuPending&&!unifiedBusy&&!utActive&&gpuReady.has(state)&&!gpuState.competing_controllers?.length&&riskChecked&&apexRisk&&plan&&blockers.length===0&&state!=='TUNING');
  unifiedBtn.hidden=portable;
  unifiedBtn.disabled=!canUnified;
  unifiedCancelBtn.hidden=portable||!utActive;
  unifiedCancelBtn.disabled=unifiedBusy||!utActive;
  restoreAllBtn.disabled=Boolean(remote||unifiedBusy||window.__ancillaBusy?.()||!known||gpuPending);
  for(const el of [risk,apexRiskLabel])el.hidden=portable;
  if(evt?.result?.summary||evt?.message)lastUnifiedMsg=evt.result?.summary||evt.message;
  const phase=String(ut?.phase||'').toUpperCase();
  if(utActive){
   const step=state==='TUNING'?' · Trial '+((c.completed_trials||0)+1)+'/'+(c.total_trials||12):'';
   unifiedStatus.dataset.warn='false';
   unifiedStatus.textContent=`Unified Tune (${ut.profile||'Apex'}): ${ut.phase||'running'}${step}${ut.gpu_summary?' · '+ut.gpu_summary:''}${ut.job_id?' · job '+ut.job_id:''}`;
  }else if(ut&&ut.error){
   unifiedStatus.dataset.warn='true';
   unifiedStatus.textContent=`Unified Tune (${ut.phase||'error'}): ${ut.error}`;
  }else if(ut&&ut.applied){
   unifiedStatus.dataset.warn='false';
   const cand=ut.candidate||{},cs=(typeof ut.applied==='object'&&ut.applied)||cand.settings||{};
   const pw=cs.power_limit_w??cand.selected_power_w??'—',co=cs.core_offset_mhz??cand.selected_core_offset_mhz??0;
   unifiedStatus.textContent=(ut.gpu_summary||`Unified Tune complete · Applied ${pw} W · +${co} MHz`)+(ut.cpu_summary?' · '+ut.cpu_summary:'');
  }else if(ut&&phase&&phase!=='IDLE'){
   unifiedStatus.dataset.warn='false';
   unifiedStatus.textContent=`Unified Tune (${ut.phase})`+(ut.gpu_summary?' · '+ut.gpu_summary:ut.cpu_summary?' · '+ut.cpu_summary:'');
  }else if(lastUnifiedMsg){
   unifiedStatus.dataset.warn='false';
   unifiedStatus.textContent=lastUnifiedMsg;
  }else if(portable){
   unifiedStatus.dataset.warn='false';
   unifiedStatus.textContent='Portable mode: Restore All resets Windows CPU & RAM hygiene.';
  }else if(gpuCanEnable.has(state)){
   unifiedStatus.dataset.warn='true';
   unifiedStatus.textContent='Start AI overclocking will enable the controller automatically.';
  }else if(!riskChecked||!apexRisk){
   unifiedStatus.dataset.warn='false';
   unifiedStatus.textContent='Start AI overclocking handles controller setup and approvals in one action.';
  }else if(!plan){
   unifiedStatus.dataset.warn='true';
   unifiedStatus.textContent='Apex >450 W power sweep unavailable on this GPU.';
  }else if(blockers.length){
   unifiedStatus.dataset.warn='true';
   unifiedStatus.textContent=blockers.join(' · ');
  }else{
   unifiedStatus.dataset.warn='false';
   unifiedStatus.textContent='Ready · Coordinates CPU Apex (1.0 ms timer + P/E steering), RAM hygiene & GPU Apex OC.';
  }
 };
 unifiedBtn.onclick=async()=>{
  if(unifiedBusy||unifiedBtn.disabled)return;
  if(!by('gpu-risk')?.checked||!by('apex-risk')?.checked)return;
  unifiedBusy=true;lastUnifiedMsg='';window.syncUnifiedControls();
  unifiedStatus.dataset.warn='false';
  unifiedStatus.textContent='Starting Unified Apex Auto-Tune (CPU + RAM + GPU)…';
  try{
   const reply=await window.__ancillaV1.sendCommand({
    action:'unified_tune',profile:'Apex',acknowledge_risk:true,acknowledge_upper_power:true,
    include_hygiene:Boolean(by('ancilla-hygiene')?.checked),auto_apply:true
   });
   if(reply?.result?.summary||reply?.message)lastUnifiedMsg=reply.result?.summary||reply.message;
  }finally{unifiedBusy=false;window.syncUnifiedControls()}
 };
 unifiedCancelBtn.onclick=async()=>{
  if(unifiedBusy)return;
  window.clearTunerQuickOutcome?.();
  unifiedBusy=true;window.syncUnifiedControls();
  unifiedStatus.textContent='Cancelling Unified Auto-Tune…';
  try{
   const reply=await window.__ancillaV1.sendCommand({action:'cancel_unified_tune'});
   if(reply?.result?.summary||reply?.message)lastUnifiedMsg=reply.result?.summary||reply.message;
  }finally{unifiedBusy=false;window.syncUnifiedControls()}
 };
 restoreAllBtn.onclick=async()=>{
  if(unifiedBusy||restoreAllBtn.disabled)return;
  unifiedBusy=true;window.syncUnifiedControls();
  unifiedStatus.dataset.warn='false';
  unifiedStatus.textContent='Restoring CPU, RAM hygiene, GPU & fans to Stock…';
  try{
   const reply=await window.__ancillaV1.sendCommand({
    action:'restore_all',include_board_fans:Boolean(window.bsBoard&&by('cool-scope')?.value!=='gpu')
   });
   if(reply?.ok&&by('ancilla-hygiene'))by('ancilla-hygiene').checked=false;
   if(reply?.result?.summary||reply?.message)lastUnifiedMsg=reply.result?.summary||reply.message;
  }finally{unifiedBusy=false;window.syncUnifiedControls();window.updateThreePillars?.()}
 };
 // Board-only controls now feed the same four buttons. No unverified Quiet command.
 by('gpu-cooling-title').textContent='Cooling';
 const scope=node('select','');scope.id='cool-scope';scope.setAttribute('aria-label','Fan targets');
 for(const [value,label] of [['both','GPU + motherboard'],['gpu','GPU only'],['board','Motherboard only']])
  scope.add(new Option(label,value));
 by('gpu-cooling-mode').after(scope);
 const quiet=btn('Quiet','fan-quiet'),turbo=btn('Turbo','fan-turbo'),full=by('fan-go'),firm=by('fan-auto');
 full.textContent='Full Blast';firm.textContent='Firmware Auto';
 const four=node('div','','bs-fours');four.append(firm,quiet,turbo,full);
 const help=node('div','','note'),result=node('div','','cool-result');result.id='cool-result';result.role='status';
 const display=drawer('Fan status & ASUS readback','cool-info');
 board.querySelector('.fan-guide').remove();board.querySelectorAll('h3,p').forEach(e=>e.remove());
 display.append(board);
 const graph=drawer('GPU fan curve','cool-curve');
 const matrix=node('div','','cool-matrix'),canvas=node('canvas','');
 canvas.id='fan-chart';canvas.role='img';canvas.setAttribute('aria-label','GPU temperature and target fan duty');
 const editor=node('div','','cool-editor'),apply=btn('Apply GPU curve · 15 min','curve-apply');
 const note=node('div','','note');note.id='curve-note';
 matrix.append(canvas,editor);graph.append(matrix,note,apply);
 cool.querySelector(':scope > .note:last-child')?.remove();
 cool.querySelector('.row').after(four);cool.append(help,result,graph,display);
 const defaults=[[40,50],[60,62],[74,80],[79,100]],loud=[[40,70],[60,82],[74,96],[79,100]];
 const rows=defaults.map(([t,d],i)=>{
  const inputs=[];
  const box=node('div','','cool-point');
  for(const [idx,value,a,z,unit] of [[0,t,20,79,'°C'],[1,d,50,100,'%']]){
   const label=node('label',''),bar=node('input',''),v=node('output','');
   bar.type='range';bar.min=a;bar.max=z;bar.step=1;bar.value=value;
   bar.setAttribute('aria-label','Point '+(i+1)+(idx?' fan duty':' temperature'));
   if(i===3&&idx===1)bar.disabled=true;
   const update=()=>{v.textContent=bar.value+unit;bar.setAttribute('aria-valuetext',v.textContent)};
   bar.oninput=()=>{update();drawCurve();sync()};update();label.append(bar,v);box.append(label);inputs.push(bar);
  }
  editor.append(box);return inputs;
 });
 editor.prepend(node('div','Temperature °C   →   Fan duty %','note'));
 const points=()=>rows.map(pair=>pair.map(x=>Number(x.value)));
 function valid(){
  const p=points(),min=Math.max(50,gpuState.sample?.fans?.limits_percent?.[0]||0);
  if(p[0][0]>50||p.some(([x,y],i)=>y<min||x>=75&&y<90||i&&(p[i-1][0]>=x||p[i-1][1]>y)))return false;
  const k=p.findIndex(([x])=>x>=74);
  if(k<0)return true;
  const [x,y]=p[k],[a,b]=p[k-1];return Math.ceil(b+(y-b)*(74-a)/(x-a))>=80;
 }
 function drawCurve(){
  if(!graph.open)return;
  const w=canvas.clientWidth,h=canvas.clientHeight,r=devicePixelRatio||1;
  if(!w||!h)return;
  canvas.width=Math.round(w*r);canvas.height=Math.round(h*r);
  const x=canvas.getContext('2d');x.setTransform(r,0,0,r,0,0);
  const X=v=>34+(w-52)*(v-20)/60,Y=v=>12+(h-38)*(100-v)/50;
  x.font='11px Segoe UI';x.lineWidth=1;x.fillStyle='#97aec6';x.strokeStyle='#294057';
  for(const n of [50,60,70,80,90,100]){x.fillText(n+'%',1,Y(n)+3);x.beginPath();x.moveTo(34,Y(n));x.lineTo(w-16,Y(n));x.stroke()}
  for(const t of [20,40,60,80])x.fillText(t+'°',X(t)-9,h-6);
  const draft=points(),ink=valid()?'#40e5cf':'#ff9762';
  x.lineWidth=2;x.strokeStyle=ink;x.beginPath();x.moveTo(X(20),Y(draft[0][1]));
  for(const [t,d] of draft)x.lineTo(X(t),Y(d));x.lineTo(X(80),Y(100));x.stroke();
  for(const [t,d] of draft){x.beginPath();x.fillStyle=ink;x.arc(X(t),Y(d),4,0,2*Math.PI);x.fill()}
  canvas.setAttribute('aria-label',draft.map(([t,d])=>t+'°C → '+d+'%').join(', '));
 }
 graph.ontoggle=drawCurve;new ResizeObserver(drawCurve).observe(canvas);
 let dispatch=false,first=true;
 window.__tunerLegacyBusy=()=>dispatch||unifiedBusy;
 function sync(){
  const c=gpuState.controller||{},s=gpuState.sample||{},fans=s.fans?.values||[],limits=s.fans?.limits_percent;
  if(first&&typeof window.bsBoard==='boolean'){if(!window.bsBoard)scope.value='gpu';first=false}
  const boardWanted=scope.value!=='gpu',gpuWanted=scope.value!=='board';
  reset.hidden=!gpuToken||gpuCanEnable.has(c.state);
  const pending=fanBusy||fanPending||dispatch||gpuPending||window.bsTunerQuickBusy;
  const gpuOK=!!(!selectedReadOnlyGpu&&gpuToken&&s.available&&fans.length&&gpuReady.has(c.state)&&!gpuState.competing_controllers?.length&&!pending&&!window.DEUS_READ_ONLY&&!latest?.phone_view_read_only);
  const usable=gpuOK&&s.temperature_c>0&&s.temperature_c<80&&limits?.[1]>=100;
  const boardOK=!!(fanToken&&window.bsBoard&&!pending&&!window.DEUS_READ_ONLY&&!latest?.phone_view_read_only);
  const all=(!boardWanted||boardOK)&&(!gpuWanted||gpuOK);
  scope.disabled=dispatch;
  firm.disabled=!all;
  full.disabled=!all||gpuWanted&&!usable;
  turbo.disabled=full.disabled||gpuWanted&&(!!c.go_cooling||limits?.[0]>70);
  quiet.disabled=scope.value!=='gpu'||!usable||!!c.go_cooling||limits?.[0]>50;
  firm.textContent=scope.value==='board'?'Standard':'Firmware Auto';
  firm.setAttribute('aria-pressed',String(!boardWanted&&fans.length>0&&fans.every(f=>f.policy===0)));
  full.setAttribute('aria-pressed',String(!boardWanted&&!!c.go_cooling));
  quiet.title=boardWanted?'Quiet is available for GPU only. ASUS Silent has no verified command.':'GPU curve · 15 minutes';
  help.textContent=scope.value==='both'?'Auto pairs GPU firmware with ASUS Standard. Quiet is GPU-only. Turbo uses a 15-minute GPU curve. ASUS presets persist.':
   boardWanted?'ASUS Standard, Turbo and Full Speed. Silent and custom board curves are unavailable.':'Quiet and Turbo run a 15-minute GPU curve. Full Blast holds 100% until Auto, exit or a safety stop.';
  if(boardWanted&&!boardOK&&!pending)help.textContent+=' ASUS control unavailable.';
  if(c.fan_curve)by('gpu-cooling-mode').textContent='GPU curve · '+(c.curve_target??'—')+'% target · '+Math.max(0,Math.ceil((c.manual_lease_expires-Date.now()/1000)/60))+' min left';
  apply.disabled=!valid()||!usable||!!c.go_cooling;
  note.textContent=valid()?'GPU only · preview until Apply. Linear interpolation. Auto returns after 15 minutes, on exit or at the thermal stop.':'Use rising temperatures and nondecreasing duty. Start by 50 °C. Reach 80% by 74 °C and 100% by 79 °C.';
  if(c.fan_curve){
   by('gpu-apply').disabled=true;
   for(const b of page.querySelectorAll('[data-gpu-preset]'))b.disabled=true;
  }
  window.syncUnifiedControls?.();
  window.updateThreePillars?.();
  window.syncTunerQuickActions?.();
 }
 async function send(kind,button){
  sync();if(button.disabled||dispatch)return;
  const target=kind==='custom'?'gpu':scope.value,hasGpu=target!=='board',hasBoard=target!=='gpu';
  const preset={auto:'Regular',turbo:'Turbo',full:'Full Blast'}[kind];
  if(hasBoard&&!preset)return;
  const job=kind==='auto'?{action:'fan_auto'}:kind==='full'?{action:'fan_max'}:
   {action:'fan_curve',settings:kind==='custom'?points():kind==='quiet'?defaults:loud};
  const note=[hasGpu?(job.action==='fan_curve'?'GPU for 15 minutes · '+job.settings.map(([x,y])=>x+'°C → '+y+'%').join(', '):kind==='full'?'GPU · 100% until Auto or exit':'GPU · firmware auto'):'',
   hasBoard?'ASUS · '+(kind==='auto'?'Standard':preset)+' (persists independently)':'',
   target==='both'?'GPU readback comes first. If ASUS fails, the GPU setting can remain active.':'',
   'Apply these fan settings? Check temperatures during use.'].filter(Boolean).join('\n');
  if(!confirm(note))return;
  dispatch=true;sync();result.textContent='Checking cooling request…';
  try{
   if(hasGpu){
    const r=await gpuCommand({...job,acknowledge_risk:true});
    if(!r?.id||r.state!=='QUEUED')throw Error(lastGpuError||'GPU request not confirmed');
    let verified=false;
    for(let n=0;n<12;n++){
     await new Promise(ok=>setTimeout(ok,550));
     const response=await fetch('/api/gpu',{cache:'no-store',signal:AbortSignal.timeout(2500)});
     if(!response.ok)break;
     const c=(await response.json()).controller||{};
     if(c.id!==r.id||c.state==='PREPARED')continue;
     if(c.state!=='APPLIED_READBACK_VERIFIED')throw Error(c.error||'Check GPU readback');
     verified=true;break;
    }
    if(!verified)throw Error('GPU readback unconfirmed. Check current settings before retrying.');
    result.textContent='GPU target verified.';gpuRefresh();
   }
   if(hasBoard){
    display.open=true;
    if(!window.bsBoard||!fanToken||fanBusy||fanPending){result.textContent=(hasGpu?'GPU verified. ':'')+'ASUS request unavailable. Check each device.';return}
    result.textContent=(hasGpu?'GPU verified. ':'')+'See separate ASUS result below.';
    const problem=await applyFan(preset,true);
    if(problem)result.textContent=(hasGpu?'GPU verified. ':'')+'ASUS request failed. '+problem+' Check readback before retrying.';
   }
  }catch(e){result.textContent=e.message+(hasBoard?' ASUS command withheld.':'')}
  finally{dispatch=false;sync()}
 }
 for(const [b,k] of [[full,'full'],[firm,'auto'],[turbo,'turbo'],[quiet,'quiet'],[apply,'custom']])b.onclick=()=>send(k,b);
 scope.onchange=sync;window.syncCoolingPanel=sync;
 simplifyTunerLayout();
 installTunerQuickActions();
 sync();
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',arrangeTuner);
else setTimeout(arrangeTuner,0);

/* ==========================================================================
   v0.14.2 AI WORKSTATION PAGE — Multi-GPU UUID + Other Adapters, 12-Step Profiles,
   VM-R1/R2/R4 Hardening, Live Verdant Vision (:8772) & Verdant Mind v1.5
   ========================================================================== */
function initWorkstation(){
 const page=$('workstation-page');if(!page)return;
 let wsToken=null,wsLatest=null,wsBusy=false,wsPollBusy=false,wsHourEst=null;
 const ackBox=$('ws-ack-switch'),dryBox=$('ws-dry-run'),intensitySel=$('ws-learning-intensity');
 const applyIntBtn=$('ws-apply-intensity'),rollbackBtn=$('ws-rollback-btn'),statusLine=$('ws-status-line');
 const fmtNum=(v,d=1)=>typeof v==='number'&&Number.isFinite(v)?v.toLocaleString(undefined,{maximumFractionDigits:d}):'Unavailable';
 const fmtInt=v=>typeof v==='number'&&Number.isFinite(v)?Math.round(v).toLocaleString():'Unavailable';
 const fmtGib=b=>typeof b==='number'&&Number.isFinite(b)?(b/1073741824).toFixed(2)+' GiB':'Unavailable';
 const shortUuid=u=>typeof u==='string'&&u.length>18?u.slice(0,14)+'…'+u.slice(-4):(u||'Unbound');
 const mkKpi=(label,val,sub='')=>{
  const box=node('div','','ws-kpi');
  box.append(node('span',label,'ws-kpi-k'),node('strong',val,'ws-kpi-v'));
  if(sub)box.append(node('span',sub,'ws-kpi-s'));
  return box;
 };

 $('ws-open-work-agents')?.addEventListener('click',()=>{setGraphOnly(false);selectPage('science')});
 $('ws-refresh-btn')?.addEventListener('click',()=>wsRefresh(true));

 function syncButtons(){
  const allow=Boolean(ackBox?.checked)&&!wsBusy&&!window.DEUS_READ_ONLY&&Boolean(wsToken);
  if(rollbackBtn)rollbackBtn.disabled=!allow||!wsLatest?.previous_profile;
  if(applyIntBtn)applyIntBtn.disabled=wsBusy||window.DEUS_READ_ONLY||!wsToken;
  for(const btn of page.querySelectorAll('[data-ws-switch]')){
   const isCurrent=btn.dataset.wsSwitch===wsLatest?.active_profile;
   btn.disabled=!allow||isCurrent;
  }
 }
 ackBox?.addEventListener('change',syncButtons);

 async function wsPost(path,body){
  if(!wsToken)throw Error('Workstation token unavailable');
  const res=await fetch(path,{
   method:'POST',
   headers:{'Content-Type':'application/json','X-Deus-Workstation-Token':wsToken},
   body:JSON.stringify(body),
   signal:AbortSignal.timeout(30000)
  });
  const data=await res.json().catch(()=>({error:'Invalid JSON response'}));
  if(!res.ok&&!data.steps)throw Error(data.error||('HTTP '+res.status));
  return data;
 }

 async function triggerSwitch(profileId){
  if(wsBusy||!ackBox?.checked)return;
  wsBusy=true;syncButtons();
  statusLine.textContent='Executing 12-step transactional switch to '+profileId+'…';
  try{
   const tx=await wsPost('/api/workstation/switch',{
    profile:profileId,acknowledge_switch:true,dry_run:Boolean(dryBox?.checked)
   });
   if(tx.status==='COMMITTED'||tx.status==='DRY_RUN_COMMITTED'){
    statusLine.textContent=`Transaction ${tx.tx_id} ${tx.status}: ${tx.from_profile} → ${tx.to_profile}`;
   }else{
    statusLine.textContent=`Transaction ${tx.tx_id} ${tx.status}: ${tx.error||'validation failed'} (rolled back safely)`;
   }
  }catch(err){
   statusLine.textContent='Switch failed: '+err.message;
  }finally{
   wsBusy=false;await wsRefresh(true);
  }
 }

 rollbackBtn?.addEventListener('click',async()=>{
  if(wsBusy||!ackBox?.checked||!wsLatest?.previous_profile)return;
  wsBusy=true;syncButtons();
  statusLine.textContent='Executing rollback to '+wsLatest.previous_profile+'…';
  try{
   const tx=await wsPost('/api/workstation/rollback',{
    acknowledge_switch:true,dry_run:Boolean(dryBox?.checked)
   });
   statusLine.textContent=`Rollback ${tx.tx_id}: ${tx.status} → ${tx.to_profile}`;
  }catch(err){
   statusLine.textContent='Rollback failed: '+err.message;
  }finally{
   wsBusy=false;await wsRefresh(true);
  }
 });

 applyIntBtn?.addEventListener('click',async()=>{
  if(wsBusy||!intensitySel)return;
  wsBusy=true;syncButtons();
  try{
   const res=await wsPost('/api/workstation/learning-intensity',{intensity:intensitySel.value});
   statusLine.textContent='Learning intensity updated to '+res.learning_intensity;
  }catch(err){
   statusLine.textContent='Learning intensity update failed: '+err.message;
  }finally{
   wsBusy=false;await wsRefresh(true);
  }
 });

 function renderProfiles(d){
  const host=$('ws-profiles');if(!host)return;
  host.replaceChildren();
  const activeSpec=(d.profiles||[]).find(p=>p.id===d.active_profile);
  $('ws-active-badge').textContent='Active: '+(activeSpec?.name||d.active_profile||'Unknown');
  const rBadge=$('ws-readiness-badge');
  if(rBadge){
   const rState=d.readiness?.state||(d.intake_paused?'INTAKE_PAUSED':'READY');
   rBadge.textContent='Readiness: '+rState;
   rBadge.title=d.readiness?.detail||'';
   rBadge.className='badge '+(rState==='READY'?'ws-tag-active':rState==='FAILED'?'bad':(rState==='DEGRADED'||rState==='STARTING'||rState==='INTAKE_PAUSED')?'ws-tag-warn':'ws-badge-muted');
  }
  $('ws-intensity-badge').textContent='Learning: '+(d.learning_intensity||'—');
  if(intensitySel&&!wsBusy&&document.activeElement!==intensitySel&&d.learning_intensity){
   intensitySel.value=d.learning_intensity;
  }
  for(const p of d.profiles||[]){
   const card=node('article','','panel ws-profile-card'+(p.active?' ws-profile-active':''));
   card.dataset.profileId=p.id;
   const head=node('div','','ws-profile-head');
   head.append(node('strong',p.name));
   const tags=node('div','','ws-profile-tags');
   if(p.active)tags.append(node('span','ACTIVE','badge ws-tag-active'));
   if(p.default)tags.append(node('span','DEFAULT','badge ws-badge-muted'));
   tags.append(node('span',p.learning_intensity,'badge ws-tag-learn'));
   head.append(tags);
   const desc=node('p',p.description,'note ws-profile-desc');
   const binds=node('div','','ws-profile-binds');
   for(const [role,info] of Object.entries(p.gpu_bindings||{})){
    const chip=node('span',`${role}: ${shortUuid(info.gpu_uuid)} · ${info.workload||''}`,'ws-bind-chip');
    chip.title=info.gpu_uuid||'Auto-detected by UUID';
    binds.append(chip);
   }
   const foot=node('div','','ws-profile-foot');
   const btn=node('button',p.active?'Current Profile':'Switch to '+p.short_label);
   btn.type='button';btn.dataset.wsSwitch=p.id;
   btn.onclick=()=>triggerSwitch(p.id);
   foot.append(node('span',`${p.engine_count||0} engine slot(s)`,'small muted'),btn);
   card.append(head,desc,binds,foot);
   host.append(card);
  }
 }

 function renderTransaction(tx){
  const strip=$('ws-tx-strip');if(!strip)return;
  strip.replaceChildren();
  const head=node('div','','ws-deck-head');
  const title=node('h3','12-Step Transactional Profile Switcher');
  const replayTag=tx?.replay_mode?` · ${tx.replay_mode}`:'';
  const badge=node('span',tx?`${tx.status} · ${tx.from_profile} → ${tx.to_profile}${replayTag}`:'IDLE · No switch recorded yet','badge '+(tx?.status==='ROLLED_BACK'||tx?.status==='ROLLBACK_DEGRADED'||tx?.status==='COMMITTED_DEGRADED'?'ws-tag-warn':'ws-badge-muted'));
  head.append(title,badge);
  strip.append(head);
  const stepsWrap=node('div','','ws-steps-grid');
  const steps=tx?.steps||Array.from({length:12},(_,i)=>({step:i+1,name:'step_'+(i+1),label:[
   'Stop intake','Drain inference','Save objectives','Checkpoint + KV','Unload models','Confirm VRAM',
   'Assign GPU UUIDs','Load target config','Health & smoke','Restore agents','Resume & intensity','Commit / Rollback'
  ][i],status:'idle'}));
  for(const st of steps){
   const pill=node('div','','ws-step ws-step-'+(st.status||'idle'));
   pill.title=typeof st.detail==='string'?st.detail:st.detail?JSON.stringify(st.detail):st.label;
   pill.append(node('b',String(st.step)),node('span',st.label||st.name));
   if(typeof st.duration_ms==='number')pill.append(node('small',st.duration_ms.toFixed(0)+'ms'));
   stepsWrap.append(pill);
  }
  strip.append(stepsWrap);
  if(tx?.error)strip.append(node('p','Last failure / rollback trigger: '+tx.error,'note bad'));
 }

 function renderGpus(gpuDeck){
  const host=$('ws-gpu-deck'),otherHost=$('ws-other-gpu-deck'),sum=$('ws-gpu-summary');if(!host)return;
  const devices=gpuDeck?.devices||[];
  const otherDevices=gpuDeck?.other_devices||[];
  sum.textContent=devices.length
   ?`${devices.length} NVIDIA GPU(s) polled simultaneously by hardware UUID${otherDevices.length?` · +${otherDevices.length} other display adapter(s) detected`:''}`
   :(otherDevices.length?`No NVIDIA GPUs · ${otherDevices.length} other display adapter(s) detected`:'No GPUs detected');
  host.replaceChildren();
  if(!devices.length){
   host.append(node('section','NVIDIA GPU telemetry unavailable on this host.','panel note'));
  }
  for(const g of devices){
   const card=node('article','','panel ws-gpu-card');
   card.dataset.gpuUuid=g.uuid||'';
   const head=node('div','','ws-gpu-head');
   const titleBox=node('div','');
   titleBox.append(node('h4',g.name||('GPU '+g.index)),node('div',g.uuid||'UUID unavailable','ws-uuid-mono'));
   const badges=node('div','','ws-profile-tags');
   badges.append(node('span','#'+(g.index??'?'),'badge ws-badge-muted'));
   if(g.pstate)badges.append(node('span',g.pstate,'badge'));
   head.append(titleBox,badges);

   const vramUsed=g.vram_used_bytes,vramFree=g.vram_free_bytes,vramTot=g.vram_total_bytes;
   const vramPct=typeof vramUsed==='number'&&typeof vramTot==='number'&&vramTot>0?Math.min(100,100*vramUsed/vramTot):null;
   const vramRow=node('div','','ws-vram-block');
   vramRow.append(node('div',`VRAM: ${fmtGib(vramUsed)} used · ${fmtGib(vramFree)} free / ${fmtGib(vramTot)}`,'small'));
   const bar=document.createElement('progress');bar.max=100;bar.value=vramPct??0;
   bar.setAttribute('aria-label',(g.name||'GPU')+' VRAM usage');
   vramRow.append(bar);

   const grid=node('div','','ws-gpu-metrics');
   const pcieLink=g.pcie_current_gen&&g.pcie_current_width?`Gen${g.pcie_current_gen} x${g.pcie_current_width} (max Gen${g.pcie_max_gen||'?'} x${g.pcie_max_width||'?'})`:'Unavailable';
   const pcieTraffic=g.pcie_throughput_status==='available'?`RX ${fmtInt(g.pcie_rx_kbs)} / TX ${fmtInt(g.pcie_tx_kbs)} kB/s`:'Unavailable';
   const pcieReplays=g.pcie_replays_status==='available'?String(g.pcie_replays):'Unavailable';
   for(const [k,v] of [
    ['Temp',g.temperature_c!=null?`${fmtNum(g.temperature_c,1)} °C`:'Unavailable'],
    ['Power',g.power_w!=null?`${fmtNum(g.power_w,1)} / ${fmtNum(g.power_limit_w,0)} W`:'Unavailable'],
    ['Util / Fan',`${g.utilization_percent!=null?fmtNum(g.utilization_percent,0)+'%':'—'} · Fan ${g.fan_percent!=null?fmtNum(g.fan_percent,0)+'%':'—'}`],
    ['PCIe Link',pcieLink],
    ['PCIe Traffic',pcieTraffic],
    ['PCIe Replays',pcieReplays],
   ]){
    const cell=node('div','','ws-kv');cell.append(node('span',k,'ws-kv-k'),node('strong',v,'ws-kv-v'));grid.append(cell);
   }

   const resList=g.model_residency||[];
   const resText=resList.length?resList.map(r=>`${r.model||r.service}${r.quantization?' ['+r.quantization+']':''} (${r.active_lanes}/${r.slots_total} lanes)`).join(' · '):'No active inference models resident';
   const exp=g.expert_distribution||{};
   const expText=exp.status==='available'?`Slots: ${exp.expert_slots??'—'} · Cache: ${exp.expert_cache_mib!=null?exp.expert_cache_mib+' MiB':'—'} · VRAM hit: ${exp.vram_hit_pct!=null?exp.vram_hit_pct+'%':'—'} · CPU hit: ${exp.cpu_hit_pct!=null?exp.cpu_hit_pct+'%':'—'}`:'Unavailable (no active Basalt expert telemetry)';
   const kv=g.kv_allocation||{};
   const kvText=kv.status==='available'?`Type: ${kv.kv_type||'—'} · Resident: ${fmtInt(kv.kv_resident)} · Populated: ${fmtInt(kv.populated_ctx)} / ${fmtInt(kv.configured_ctx)}`:'Unavailable (no active Basalt KV telemetry)';

   const details=node('div','','ws-gpu-details');
   for(const [k,v] of [['Model Residency',resText],['Expert Distribution',expText],['KV Allocation',kvText]]){
    const line=node('div','','ws-detail-line');line.append(node('span',k,'ws-detail-k'),node('span',v,'ws-detail-v'));details.append(line);
   }
   card.append(head,vramRow,grid,details);
   host.append(card);
  }
  if(otherHost){
   otherHost.hidden=!otherDevices.length;
   otherHost.replaceChildren();
   for(const [i,o] of otherDevices.entries()){
    const oCard=node('article','','panel ws-other-gpu-card');
    const oHead=node('div','','ws-gpu-head');
    const oTitle=node('div','');
    oTitle.append(node('h4',`Other Adapter · ${o.name||('Adapter '+i)}`),node('div',o.pnp_device_id||o.id||'Windows WMI Display Adapter','ws-uuid-mono'));
    const oTags=node('div','','ws-profile-tags');
    oTags.append(node('span',gpuVendorLabel(o),'badge ws-badge-muted'),node('span',(o.adapter_type||'other').toUpperCase(),'badge ws-badge-muted'));
    oHead.append(oTitle,oTags);
    const oLine=node('div',`Driver: ${o.driver||'Unavailable'} · Status: ${o.windows_status||'OK'} · Adapter RAM: ${o.adapter_ram_bytes?fmtGib(o.adapter_ram_bytes):'Unavailable'} · NVML compute telemetry unavailable`,'note');
    oCard.append(oHead,oLine);
    otherHost.append(oCard);
   }
  }
 }

 function renderInference(inf){
  const kpis=$('ws-inference-kpis'),host=$('ws-inference-deck'),sum=$('ws-inference-summary');
  if(!kpis||!host)return;
  const eps=inf?.endpoints||[];
  sum.textContent=`${inf?.reachable_count||0} / ${inf?.endpoint_count||0} endpoints reachable · ${inf?.loaded_count||0} loaded`;
  kpis.replaceChildren(
   mkKpi('Aggregate Decode',inf?.aggregate_decode_tok_s!=null?fmtNum(inf.aggregate_decode_tok_s)+' tok/s':'Idle / Offline'),
   mkKpi('Aggregate Prefill',inf?.aggregate_prefill_tok_s!=null?fmtNum(inf.aggregate_prefill_tok_s)+' tok/s':'Unavailable'),
   mkKpi('Active Lanes',`${inf?.active_lanes_total||0} / ${inf?.slots_total||0}`,`${inf?.slots_queued_total||0} queued`),
   mkKpi('Preemptions',inf?.preemptions_total!=null?fmtInt(inf.preemptions_total):'Unavailable'),
   mkKpi('1h History Est.',wsHourEst!=null?`≈ ${fmtInt(wsHourEst)} tok`:'Work & Agents')
  );
  const t=node('table','','ai-table ws-table');
  const h=t.createTHead().insertRow();
  for(const col of ['Endpoint','State','Model / Quant','Prefill','Decode','TTFT','Lanes','Context (Pop / Max)','Draft %','Preempt']){
   h.append(node('th',col));
  }
  const tb=t.createTBody();
  for(const ep of eps){
   const r=tb.insertRow();
   r.insertCell().textContent=ep.label||ep.id;
   const stCell=r.insertCell();
   stCell.append(node('span',ep.reachable?(ep.loaded?'LOADED':'IDLE'):'OFFLINE','badge '+(ep.reachable?'':'ws-badge-muted')));
   r.insertCell().textContent=ep.model?`${ep.model}${ep.quantization?' · '+ep.quantization:''}`:'—';
   r.insertCell().textContent=ep.prefill_tok_s!=null?fmtNum(ep.prefill_tok_s)+' t/s':'—';
   r.insertCell().textContent=ep.decode_tok_s!=null?fmtNum(ep.decode_tok_s)+' t/s':'—';
   r.insertCell().textContent=ep.ttft_s!=null?fmtNum(ep.ttft_s,2)+' s':'—';
   r.insertCell().textContent=`${ep.active_lanes||0} / ${ep.slots_total||0}`;
   r.insertCell().textContent=ep.configured_ctx?`${fmtInt(ep.populated_ctx)} / ${fmtInt(ep.configured_ctx)}`:'—';
   r.insertCell().textContent=ep.draft_accept_pct!=null?fmtNum(ep.draft_accept_pct)+'%':'—';
   r.insertCell().textContent=ep.preemptions_status==='available'?String(ep.preemptions):'Unavailable';
  }
  host.replaceChildren(t);
 }

 function renderAgents(ag){
  const kpis=$('ws-agents-kpis'),verify=$('ws-agents-verify'),host=$('ws-agents-tasks');
  if(!kpis||!host)return;
  const c=ag?.counts||{},v=ag?.verification||{},res=ag?.resources||{},a2a=ag?.a2a||{};
  kpis.replaceChildren(
   mkKpi('Active',fmtInt(c.active||0)),
   mkKpi('Waiting',fmtInt(c.waiting||0),`R:${c.ready||0} T:${c.todo||0} B:${c.blocked||0}`),
   mkKpi('Completed',fmtInt(c.completed||0)),
   mkKpi('Failed',fmtInt(c.failed||0)),
   mkKpi('A2A Threads',a2a.available?fmtInt(a2a.conversation_count):'Unavailable',a2a.available?`${a2a.recent_24h} in 24h`:''),
   mkKpi('Agent Procs',fmtInt(res.process_count||0),`${fmtNum(res.cpu_percent||0)}% · ${fmtGib(res.ram_bytes||0)}`)
  );
  verify.textContent=ag?.kanban_available
   ?`Verification runs · Done: ${v.verified_done||0} · Review: ${v.in_review||0} · Failed/Timeout/Crash: ${v.failed_runs||0} · Blocked: ${v.blocked_runs||0}`
   :'Kanban SQLite not configured or unavailable (strictly read-only ?mode=ro).';
  const tasks=ag?.active_tasks||[];
  if(!tasks.length){
   host.replaceChildren(node('p','No active or queued Kanban tasks reported.','note'));
   return;
  }
  const t=node('table','','ai-table ws-table');
  const h=t.createTHead().insertRow();
  for(const col of ['Task','Status','Assignee','Pri','Fails'])h.append(node('th',col));
  const tb=t.createTBody();
  for(const item of tasks.slice(0,8)){
   const r=tb.insertRow();
   r.insertCell().textContent=(item.title||item.id||'—');
   r.insertCell().textContent=item.status||'—';
   r.insertCell().textContent=item.assignee||'—';
   r.insertCell().textContent=item.priority!=null?String(item.priority):'—';
   r.insertCell().textContent=String(item.consecutive_failures||0);
  }
  host.replaceChildren(t);
 }

 function renderVision(vv){
  const grid=$('ws-vision-deck'),st=$('ws-vision-state'),redBadge=$('ws-vision-redaction-badge'),sumEl=$('ws-vision-summary');
  if(!grid)return;
  const vStatus=String(vv?.status||'offline').toLowerCase();
  if(st){
   st.textContent=vStatus.toUpperCase();
   st.className='badge '+(vStatus==='online'?'ws-tag-active':vStatus==='paused'?'ws-tag-warn':'ws-badge-muted');
  }
  if(redBadge){
   if(!vv?.available){
    redBadge.textContent='Redaction: Offline';
    redBadge.className='badge ws-badge-muted';
   }else if(vv.currently_redacted){
    redBadge.textContent='SENSITIVE WINDOW REDACTED';
    redBadge.className='badge ws-tag-warn';
   }else if(vv.redaction_guard_active){
    redBadge.textContent='Sensitive-Window Redaction Active';
    redBadge.className='badge ws-tag-active';
   }else{
    redBadge.textContent='Redaction: Inactive';
    redBadge.className='badge ws-badge-muted';
   }
  }
  const dbRows=vv?.db_rows??vv?.total_events;
  const dbCap=vv?.db_row_cap??5000;
  const rowsVal=dbRows!=null?`${fmtInt(dbRows)} / ${fmtInt(dbCap)}`:'Unavailable';
  const rowsSub=vv?.available?`Session: ${fmtInt(vv.session_events??0)} · Coalesced: ${fmtInt(vv.coalesced_events??0)}`:'SQLite ring cap';
  const fpsVal=vv?.fps!=null?`${fmtNum(vv.fps,1)} fps`:'Unavailable';
  const fpsSub=vv?.target_fps!=null?`Target ${fmtNum(vv.target_fps,0)} fps`:'';
  const memVal=vv?.process_ram_mb!=null?`${fmtNum(vv.process_ram_mb,0)} MB`:'Unavailable';
  const memSub=vv?.vram_current_mb!=null?`VRAM ${fmtNum(vv.vram_current_mb,1)} MB`:'Zero disk shots';
  grid.replaceChildren(
   mkKpi('Backend',vv?.backend?String(vv.backend).toUpperCase():'Unavailable',vv?.zero_disk_screenshots?'0 disk shots':''),
   mkKpi('Capture FPS',fpsVal,fpsSub),
   mkKpi('Monitors',vv?.monitors_count!=null?fmtInt(vv.monitors_count):'Unavailable',vv?.read_only?'Read-only':''),
   mkKpi('Events / DB Cap',rowsVal,rowsSub),
   mkKpi('Idle LLM Calls',vv?.idle_llm_calls!=null?fmtInt(vv.idle_llm_calls):'Unavailable',vv?.qwen_calls_total!=null?`Total VLM: ${fmtInt(vv.qwen_calls_total)}`:''),
   mkKpi('Vision Memory',memVal,memSub)
  );
  if(sumEl){
   const comp=vv?.last_comprehension||{};
   if(vv?.available){
    const compText=comp.summary||(comp.app?`${comp.app} · ${comp.state||'active'}`:'Monitoring desktop');
    sumEl.textContent=`Last Visual Comprehension: ${compText} · Redactions: ${fmtInt(vv.redaction_count??0)} · Latency: ${vv.probe_latency_ms!=null?vv.probe_latency_ms+' ms':'—'}`;
   }else{
    sumEl.textContent=`Verdant Vision (:8772) offline (${vv?.error||'not reachable on 127.0.0.1:8772'}).`;
   }
  }
 }

 function renderVerdant(vm){
  const grid=$('ws-verdant-deck'),st=$('ws-verdant-state'),safetyEl=$('ws-verdant-safety'),noteEl=$('ws-verdant-note');
  if(!grid)return;
  const statusTxt=(vm?.status||'unavailable').toUpperCase();
  st.textContent=statusTxt;
  st.className='badge '+(vm?.available?'ws-tag-active':'ws-badge-muted');
  if(safetyEl){
   const wChg=vm?.model_weight_changes_active;
   const autoP=vm?.auto_weight_promotion_allowed;
   const wTxt=wChg!=null?String(wChg):'—';
   const pTxt=autoP===false?'OFF':autoP===true?'ON':'—';
   safetyEl.textContent=`Weights: ${wTxt} · Auto-Promo: ${pTxt}`;
   safetyEl.className='badge '+(wChg===0&&autoP===false?'ws-tag-active':autoP===true?'ws-tag-warn':'ws-badge-muted');
  }
  const fields=[
   ['Experiences',vm?.experiences_collected],
   ['Lessons Validated',vm?.lessons_validated],
   ['Skills Improved',vm?.skills_improved],
   ['Hypotheses',vm?.hypotheses_generated],
   ['Experiments',vm?.experiments_completed],
   ['Repeated Mistakes',vm?.repeated_mistakes],
   ['Rollbacks',vm?.rollbacks_count],
   ['Training Candidates',vm?.training_candidates],
   ['Unresolved Qs',vm?.unresolved_questions],
   ['Weight Changes',vm?.model_weight_changes_active],
  ];
  grid.replaceChildren(...fields.map(([label,val])=>mkKpi(label,val!=null?fmtInt(val):'Unavailable')));
  const cycle=vm?.last_cycle_utc||vm?.updated_at;
  noteEl.textContent=vm?.available
   ?`${vm.schema_version||'verdant_mind'} · Intensity: ${vm.learning_intensity} · Profile: ${vm.active_profile}${cycle?' · Last cycle '+cycle:''}`
   :`Verdant Mind metrics fallback (${vm?.reason||'verdant_metrics.json not present yet'}) · Intensity: ${vm?.learning_intensity||'—'}`;
 }

 function renderHardwareHealth(hwHealth){
  const bar=$('ws-hw-health-bar');if(!bar)return;
  if(!hwHealth){
   bar.replaceChildren(node('span','Hardware health gate: waiting for sample…','note'));
   return;
  }
  const st=String(hwHealth.status||'unavailable').toUpperCase();
  const ev=hwHealth.event_log||{};
  const providers=Array.isArray(hwHealth.providers_checked)?hwHealth.providers_checked.join(', '):'—';
  const winTxt=hwHealth.window_start_utc?new Date(hwHealth.window_start_utc).toLocaleString():'—';
  const countsTxt=`WHEA: ${ev.whea??'N/A'} · nvlddmkm: ${ev.nvlddmkm??'N/A'} · Display 4101: ${ev.display_4101??'N/A'} · Kernel-Power 41: ${ev.kernel_power_41??'N/A'}`;
  const splitTxt=(typeof hwHealth.boot_window_faults==='number'&&typeof hwHealth.post_boot_runtime_faults==='number')
   ?` · Boot-recovery: ${hwHealth.boot_window_faults} · Post-boot runtime: ${hwHealth.post_boot_runtime_faults}`:'';
  const pill=node('span',`Hardware Gate: ${st}`,'badge '+(st==='HEALTHY'?'ws-tag-active':st==='DEGRADED'?'bad':'ws-tag-warn'));
  const detail=node('span',`${countsTxt}${splitTxt} · GPUs: ${hwHealth.gpu_count??0} (${hwHealth.gpu_inventory_status||'unavailable'}) · Window: ${winTxt}`,'small');
  const meta=node('span',ev.error?`Fail-closed reason: ${ev.error}`:`Providers checked: ${providers}`,'small muted');
  bar.replaceChildren(pill,detail,meta);
 }

 function renderAnomalies(an,hwHealth){
  const badge=$('ws-anomaly-badge'),hooksEl=$('ws-hooks-row'),listEl=$('ws-anomalies-list');
  if(!badge||!hooksEl||!listEl)return;
  renderHardwareHealth(hwHealth||an?.hardware_health);
  const st=(an?.status||'healthy').toUpperCase();
  badge.textContent=`${st} · ${an?.alert_count||0} alert(s)`;
  badge.className='badge '+(st==='DEGRADED'?'bad':(st==='WARNING'||st==='UNAVAILABLE')?'ws-tag-warn':'ws-tag-active');
  hooksEl.replaceChildren();
  for(const [k,h] of Object.entries(an?.hooks||{})){
   const label={gaming_frametime:'Gaming Frametime Hook',audio_dropouts:'Audio Dropouts Hook',render_interruptions:'Render Interruptions Hook'}[k]||k;
   const chip=node('div','','ws-hook-chip');
   chip.append(node('strong',label),node('span',h.status||'hook_ready_no_producer','small muted'));
   hooksEl.append(chip);
  }
  const alerts=an?.alerts||[];
  listEl.replaceChildren();
  if(!alerts.length){
   listEl.append(node('p','No workstation anomalies detected. Non-intrusive monitoring active; unrelated user apps are never auto-killed.','note'));
   return;
  }
  for(const a of alerts){
   const row=node('div','','ws-alert-row ws-sev-'+(a.severity||'info'));
   row.append(node('span',(a.severity||'info').toUpperCase(),'badge'),node('strong',a.category||'anomaly'),node('span',a.message||''));
   listEl.append(row);
  }
 }

 async function wsRefresh(force=false){
  if(wsPollBusy||(!force&&(document.hidden||selectedPage!=='workstation')))return;
  wsPollBusy=true;
  try{
   const res=await fetch('/api/workstation/status',{cache:'no-store',signal:AbortSignal.timeout(5000)});
   if(!res.ok){
    if(selectedPage==='workstation')statusLine.textContent='Workstation API unavailable (HTTP '+res.status+').';
    return;
   }
   const data=await res.json();
   wsLatest=data;
   if(typeof data.request_token==='string'&&data.request_token)wsToken=data.request_token;
   renderProfiles(data);
   renderTransaction(data.transaction);
   renderGpus(data.gpus);
   renderInference(data.inference);
   renderVision(data.verdant_vision);
   renderVerdant(data.verdant_mind);
   renderAgents(data.agents);
   renderAnomalies(data.anomalies,data.hardware_health);
   statusLine.textContent=`Active: ${data.active_profile} · Config: ${data.config_source||'defaults'} · Sampled ${new Date(data.sampled_at||Date.now()).toLocaleTimeString()}`;
   syncButtons();
   // Sync 1h token history total cleanly with Work & Agents SQLite history
   fetch('/api/ai/history/1h',{cache:'no-store',signal:AbortSignal.timeout(3000)})
    .then(r=>r.ok?r.json():null)
    .then(h=>{
     if(h&&Array.isArray(h.bars)){
      const vals=h.bars.filter(b=>typeof b.estimated==='number'&&b.samples>0);
      wsHourEst=vals.length?vals.reduce((acc,b)=>acc+b.estimated,0):null;
     }
    }).catch(()=>{});
  }catch{
   if(selectedPage==='workstation')statusLine.textContent='Workstation telemetry disconnected.';
  }finally{
   wsPollBusy=false;
  }
 }

 $('tab-workstation')?.addEventListener('click',()=>wsRefresh(true));
 window.wsRefresh=wsRefresh;
 if(selectedPage==='workstation')wsRefresh(true);
 setInterval(()=>{if(!document.hidden&&selectedPage==='workstation')wsRefresh(false)},2500);
}
