const $=s=>document.querySelector(s);
const $$=s=>[...document.querySelectorAll(s)];
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const iconPaths={
  spark:'<path d="m12 3 2.4 6.6L21 12l-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4Z"/>',
  scan:'<path d="M8 3H5a2 2 0 0 0-2 2v3m13-5h3a2 2 0 0 1 2 2v3M3 16v3a2 2 0 0 0 2 2h3m13-5v3a2 2 0 0 1-2 2h-3"/><circle cx="12" cy="12" r="4"/>',
  folder:'<path d="M3 7V5a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
  plus:'<path d="M12 5v14M5 12h14"/>',
  minus:'<path d="M5 12h14"/>',
  sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42m0-14.14-1.42 1.42m-11.3 11.3-1.42 1.42"/>',
  moon:'<path d="M20.9 13A9 9 0 0 1 11 3.1 9 9 0 1 0 20.9 13Z"/>',
  monitor:'<rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8m-4-4v4"/>',
  check:'<path d="m5 12 4 4L19 6"/>',
  save:'<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h12l4 4v12a2 2 0 0 1-2 2Z"/><path d="M7 3v6h10V3M7 21v-8h10v8"/>',
  chevron:'<path d="m6 9 6 6 6-6"/>',
  download:'<path d="M12 3v12m-5-5 5 5 5-5M5 16v4h14v-4"/>',
  play:'<path d="m8 5 11 7-11 7Z" fill="currentColor" stroke="none"/>',
  film:'<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M7 3v18M17 3v18M3 8h4M3 16h4m10-8h4m-4 8h4"/>'
};
const icon=name=>`<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${iconPaths[name]||iconPaths.film}</svg>`;
const bytes=n=>{if(!n)return '0 B';const i=Math.min(3,Math.floor(Math.log(n)/Math.log(1024)));return `${(n/1024**i).toFixed(i?1:0)} ${['B','KiB','MiB','GiB'][i]}`};
const duration=n=>{n=Math.round(n||0);return n>=3600?`${Math.floor(n/3600)} 小时 ${Math.floor(n%3600/60)} 分钟`:n>=60?`${Math.floor(n/60)} 分 ${n%60} 秒`:`${n} 秒`};
function totalDuration(seconds,known,pending,label){const n=Math.round(seconds||0),total=n>=3600?`${Math.floor(n/3600)} 小时 ${Math.floor(n%3600/60)} 分 ${n%60} 秒`:duration(n);return pending?known?`已知时长 ${total} · ${pending} 个待统计`:`时长待统计 · ${pending} 个`:`${label} ${total}`}
function sourceDuration(stats){return totalDuration(stats.pending_seconds,stats.pending_duration_known,stats.pending_duration_pending,'总时长')}
function historyDuration(stats){return totalDuration(stats.analyzed_seconds,stats.processed_duration_known,stats.processed_duration_pending,'累计时长')}
const clock=s=>(s||'').replace('T',' ').slice(0,19);
const stamp=s=>s?new Date(s*1000).toLocaleString('zh-CN',{hour12:false}):'—';
const labels={queued:'排队中',running:'处理中',completed:'已完成',retrying:'等待重试',failed:'处理失败',cancelled:'已取消'};
const stage={waiting:'等待处理',loading:'加载模型',analyzing:'检测画面',audio_analyzing:'检测哭声',exporting:'导出片段',done:'已完成',error:'处理失败',cancelled:'已取消'};
let state={page:'workbench',status:null,files:null,tasks:null,clips:null,events:[],fileOffset:0,taskOffset:0,clipOffset:0,fileQuery:'',clipQuery:'',clipOrder:'desc',target:'',clipDraft:null,player:null,taskDetail:null,camera:'',day:'',taskStatus:'',queueMode:'',selected:new Map(),online:true,auth:false,polling:false,refreshAgain:false,settingsDraft:null};
let toastTimer;
let sourceRemoval=null;
let manualCleanup=null;
let recheck=null;
let cleanupConfirmation=false,cleanupConfirmed=false;
function toast(message){$('#toast').textContent=message;$('#toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').hidden=true,4500)}
async function api(path,method='GET',body){const r=await fetch('/api'+path,{method,headers:body!==undefined?{'Content-Type':'application/json'}:{},body:body===undefined?undefined:JSON.stringify(body)});if(r.status===401&&path!='/login'){showLogin();throw Error('请登录后继续')}let data=await r.json();if(!r.ok){let message=Array.isArray(data.detail)?data.detail.map(x=>`${x.loc.slice(1).join('.')}：${x.msg}`).join('；'):data.detail||'请求失败';throw Error(message)}return data}
async function action(fn){try{await fn()}catch(e){toast(e.message)}}
function showLogin(){closeManualCleanup(false,true);closeRecheck(true);cleanupConfirmed=false;closeCleanupConfirmation();closePlayer();$$('dialog[open]').forEach(d=>d.close());$('#login').hidden=false;$('#app-shell').hidden=true;state.auth=false;$('#login [name=password]').focus()}
async function start(){setPage(currentPage(),true);const auth=await api('/auth');$('#logout').hidden=!auth.required;if(!auth.authenticated){showLogin();return}state.auth=true;$('#login').hidden=true;$('#app-shell').hidden=false;await refresh(true)}
$('#login-form').addEventListener('submit',e=>{e.preventDefault();action(async()=>{try{await api('/login','POST',{password:new FormData(e.target).get('password')});e.target.reset();$('#login-error').textContent='';await start()}catch(err){$('#login-error').textContent=err.message}})});
$('#logout').addEventListener('click',()=>action(async()=>{await api('/logout','POST');showLogin()}));
const descriptions={workbench:['工作台','让目标片段自动归档，让长录像更好查找。'],clips:['目标片段','按摄像头和日期，找到值得保留的时刻。'],settings:['录像设置','一次设置，持续整理新录像。']};
const pagePaths={workbench:'/',clips:'/clips',settings:'/settings'};
function currentPage(){return Object.keys(pagePaths).find(page=>pagePaths[page]===location.pathname)||'workbench'}
function setPage(page,replace=false){if(!Object.hasOwn(descriptions,page))page='workbench';if(page!=='settings')closeCleanupConfirmation();state.page=page;const path=pagePaths[page];if(location.pathname!==path||location.hash)history[replace?'replaceState':'pushState'](null,'',path+location.search);$$('.page').forEach(x=>x.hidden=x.id!==page);$$('[data-page]').forEach(x=>{x.classList.toggle('active',x.dataset.page===page);if(x.dataset.page===page)x.setAttribute('aria-current','page');else x.removeAttribute('aria-current')});[$('#page-title').textContent,$('#page-description').textContent]=descriptions[page];if(state.status)render();}
$$('[data-page]').forEach(b=>b.addEventListener('click',()=>{setPage(b.dataset.page);action(()=>refresh(true))}));
function syncPage(){setPage(currentPage(),true);action(()=>refresh(true))}
window.addEventListener('popstate',syncPage);
window.addEventListener('hashchange',syncPage);
const media=matchMedia('(prefers-color-scheme: dark)');
const themeOptions=[{value:'light',label:'明亮模式',icon:'sun'},{value:'dark',label:'暗黑模式',icon:'moon'},{value:'system',label:'跟随系统',icon:'monitor'}];
const themePicker=$('.theme-picker'),themeTrigger=$('#theme'),themeMenu=$('#theme-menu');
let themePinned=false,themeCloseTimer;
themeMenu.innerHTML=themeOptions.map(option=>`<button type="button" role="menuitemradio" aria-checked="false" tabindex="-1" data-theme="${option.value}">${icon(option.icon)}<span>${option.label}</span><span class="theme-check">${icon('check')}</span></button>`).join('');
const themeItems=$$('#theme-menu [data-theme]');
function themeChoice(){const choice=localStorage.getItem('personcut-theme');return themeOptions.some(option=>option.value===choice)?choice:'system'}
function theme(){
  const choice=themeChoice(),selected=themeOptions.find(option=>option.value===choice),dark=choice==='dark'||choice==='system'&&media.matches;
  document.documentElement.classList.toggle('dark',dark);
  const description=`外观：${selected.label}${choice==='system'?`（当前${dark?'暗黑':'明亮'}）`:''}`;
  themeTrigger.innerHTML=icon(selected.icon);themeTrigger.setAttribute('aria-label',description);themeTrigger.title=description;
  themeItems.forEach(item=>item.setAttribute('aria-checked',String(item.dataset.theme===choice)));
}
function focusThemeItem(index){themeItems.forEach((item,i)=>item.tabIndex=i===index?0:-1);themeItems[index].focus()}
function openThemeMenu(pinned=false,index){
  clearTimeout(themeCloseTimer);themePinned=pinned;themeMenu.hidden=false;themeTrigger.setAttribute('aria-expanded','true');
  if(pinned)focusThemeItem(index??themeItems.findIndex(item=>item.dataset.theme===themeChoice()));
}
function closeThemeMenu(returnFocus=false){
  clearTimeout(themeCloseTimer);themePinned=false;themeMenu.hidden=true;themeTrigger.setAttribute('aria-expanded','false');
  themeItems.forEach(item=>item.tabIndex=-1);if(returnFocus)themeTrigger.focus();
}
theme();media.addEventListener('change',theme);
window.addEventListener('storage',event=>{if(event.key==='personcut-theme'||event.key===null)theme()});
// Re-entering the trigger from a hidden menu does not re-enter its parent in WebKit.
function hoverThemeMenu(){clearTimeout(themeCloseTimer);if(matchMedia('(hover: hover)').matches&&themeMenu.hidden)openThemeMenu()}
themePicker.addEventListener('mouseenter',hoverThemeMenu);themeTrigger.addEventListener('mouseenter',hoverThemeMenu);
themePicker.addEventListener('mouseleave',()=>{if(!themePinned)themeCloseTimer=setTimeout(()=>closeThemeMenu(),160)});
// Prevent Safari's default pointer blur from dismissing the menu before the click.
themeTrigger.addEventListener('pointerdown',event=>{if(event.button===0){event.preventDefault();themeTrigger.focus()}});
themeTrigger.addEventListener('click',()=>{if(themePinned&&!themeMenu.hidden)closeThemeMenu(true);else openThemeMenu(true)});
themeItems.forEach(item=>item.addEventListener('click',()=>{localStorage.setItem('personcut-theme',item.dataset.theme);theme();closeThemeMenu(true)}));
document.addEventListener('pointerdown',event=>{if(!themePicker.contains(event.target))closeThemeMenu()});
themePicker.addEventListener('focusout',event=>{
  if(event.relatedTarget){if(!themePicker.contains(event.relatedTarget))closeThemeMenu()}
  else setTimeout(()=>{if(!themePicker.contains(document.activeElement))closeThemeMenu()},0);
});
themePicker.addEventListener('keydown',event=>{
  if(event.key==='Escape'&&!themeMenu.hidden){event.preventDefault();event.stopPropagation();closeThemeMenu(true);return}
  if(event.key==='Tab'){setTimeout(()=>closeThemeMenu(),0);return}
  if(event.target===themeTrigger){
    if(event.key==='ArrowDown'||event.key==='ArrowUp'){event.preventDefault();openThemeMenu(true,event.key==='ArrowDown'?0:themeItems.length-1)}
    return;
  }
  const index=themeItems.indexOf(event.target);if(index<0)return;
  const next={ArrowDown:(index+1)%themeItems.length,ArrowUp:(index+themeItems.length-1)%themeItems.length,Home:0,End:themeItems.length-1}[event.key];
  if(next!==undefined){event.preventDefault();focusThemeItem(next)}
});
function pill(status,value=0){return `<span class="status-pill ${esc(status)}">${esc(labels[status]||'稳定等待')}${status==='running'?` ${Math.min(100,Math.max(0,(value||0)*100)).toFixed(0)}%`:''}</span>`}
function processingDuration(seconds){const n=Math.max(0,Math.round(seconds||0));return n>=3600?`${Math.floor(n/3600)} 小时 ${Math.floor(n%3600/60)} 分 ${n%60} 秒`:duration(n)}
function taskTiming(task){
  if(!task?.started_at)return '';
  const label=task.status==='running'?'已用时':['queued','retrying'].includes(task.status)?'累计已用时':'处理耗时';
  return `<small class="task-timing" data-task-timing>${label} ${processingDuration(task.processing_seconds)}</small>`;
}
function progress(value){return `<div class="progress"><span style="width:${Math.min(100,Math.max(0,(value||0)*100)).toFixed(1)}%"></span></div>`}
function empty(title,message,button=''){return `<div class="empty"><span class="empty-symbol">${icon("folder")}</span><strong>${title}</strong><p>${message}</p>${button}</div>`}
function pagination(data,offset,limit,kind){return `<div class="pagination"><span>共 ${data?.total||0} 项${data?.total?` · ${offset+1}–${Math.min(offset+limit,data.total)}`:''}</span><div class="actions"><button data-pager="${kind}" data-delta="-1" ${offset===0?'disabled':''}>上一页</button><button data-pager="${kind}" data-delta="1" ${offset+limit>=(data?.total||0)?'disabled':''}>下一页</button></div></div>`}
async function refresh(force=false){
  if(!state.auth)return;
  if(state.polling){if(force)state.refreshAgain=true;return}
  state.polling=true;
  const page=state.page;
  try{
    state.status=await api('/status');
    await pollManualCleanup();
    state.events=await api('/events?limit=12');
    if(state.camera&&!state.status.cameras.includes(state.camera)){state.camera='';state.clipOffset=0}
    if(page==='workbench'){
      [state.files,state.tasks]=await Promise.all([
        api(`/files?limit=20&offset=${state.fileOffset}&q=${encodeURIComponent(state.fileQuery)}`),
        api(`/tasks?limit=15&offset=${state.taskOffset}&status=${state.taskStatus}`)
      ]);
    }else if(page==='clips'){
      state.clips=await api(`/clips?limit=24&offset=${state.clipOffset}&${clipParams(clipFilters())}`);
    }
    const detailId=state.taskDetail;
    if(detailId&&$('#player-dialog').open){
      const task=state.tasks?.items.find(task=>task.id===detailId)||await api(`/tasks/${detailId}`);
      if(state.taskDetail===detailId&&$('#player-dialog').open)renderTaskDetail(task);
    }
    state.online=true;
    $('#connection-text').textContent='服务已连接';$('#connection-dot').className='dot green';
    if(state.page===page)render(force);else state.refreshAgain=true;
  }catch(e){
    state.online=false;$('#connection-text').textContent='连接已中断';$('#connection-dot').className='dot red';if(force)toast(e.message);
  }finally{
    state.polling=false;
    if(state.refreshAgain){state.refreshAgain=false;void refresh(true)}
  }
}
async function openManualCleanup(batchId){
  if(manualCleanup)return;
  const context={batch:null,selected:new Set(),source:'',busy:true,error:'',paused:state.status?.paused};
  manualCleanup=context;renderManualCleanup();$('#manual-cleanup-dialog').showModal();
  try{const batch=await api(batchId?`/original-cleanup/${batchId}`:'/original-cleanup/preview',batchId?'GET':'POST',batchId?undefined:{});if(manualCleanup===context)context.batch=batch}
  catch(e){if(manualCleanup===context)context.error=e.message}
  finally{if(manualCleanup===context){context.busy=false;renderManualCleanup();$('#manual-cleanup-close').focus()}}
}
function closeManualCleanup(cancelPreview=true,force=false){
  const context=manualCleanup;if(!context||context.busy&&!force)return;
  manualCleanup=null;$('#manual-cleanup-dialog').close();
  if(cancelPreview&&context.batch?.state==='preview')void action(()=>api(`/original-cleanup/${context.batch.id}/cancel`,'POST',{}));
  if(state.auth)$('#manual-cleanup-open')?.focus();
}
async function pollManualCleanup(){
  const context=manualCleanup;if(!context?.batch||context.batch.state==='preview'||context.busy)return;
  const batch=await api(`/original-cleanup/${context.batch.id}`);
  if(manualCleanup!==context)return;
  if(JSON.stringify(batch)!==JSON.stringify(context.batch)||context.paused!==state.status.paused){context.batch=batch;context.paused=state.status.paused;renderManualCleanup()}
}
function manualVisibleItems(){const c=manualCleanup;return c.batch.items.filter(item=>!c.source||item.source_id===c.source)}
function updateManualSelection(resetAck=false){
  const c=manualCleanup;if(!c?.batch||c.batch.state!=='preview')return;
  const selected=c.batch.items.filter(item=>c.selected.has(item.file_id)),visible=manualVisibleItems();
  if(resetAck)$('#manual-cleanup-ack').checked=false;
  $$('[data-manual-item]').forEach(row=>row.hidden=!!c.source&&row.dataset.manualSource!==c.source);
  const all=$('#manual-cleanup-all');all.checked=visible.length>0&&visible.every(item=>c.selected.has(item.file_id));all.indeterminate=visible.some(item=>c.selected.has(item.file_id))&&!all.checked;all.disabled=c.busy||!visible.length;
  $('[data-manual-total]').textContent=`已选择 ${selected.length} 个 · 合计 ${bytes(selected.reduce((n,item)=>n+item.size,0))}${selected.some(item=>item.no_targets)?` · ${selected.filter(item=>item.no_targets).length} 个无目标原片将整段删除`:''}`;
  const expired=Date.now()>=c.batch.expires_at*1000;
  $('#manual-cleanup-accept').textContent=c.busy?'正在提交…':`确认清理所选原片 (${selected.length})`;
  $('#manual-cleanup-accept').disabled=c.busy||expired||!selected.length||!$('#manual-cleanup-ack').checked;
  $('#manual-cleanup-ack').disabled=c.busy;$('#manual-cleanup-source').disabled=c.busy;
  $$('[data-manual-select]').forEach(input=>input.disabled=c.busy);
  if(expired){$('#manual-cleanup-error').hidden=false;$('#manual-cleanup-error').textContent='本次预览已过期，请关闭后重新预览。'}
}
function renderManualCleanup(){
  const c=manualCleanup;if(!c)return;
  const dialog=$('#manual-cleanup-dialog'),content=$('#manual-cleanup-content'),batch=c.batch;
  dialog.setAttribute('aria-busy',String(c.busy));$('#manual-cleanup-close').disabled=c.busy;
  if(!batch){content.innerHTML=`<p class="manual-cleanup-summary">${c.busy?'正在读取已处理录像…':esc(c.error)}</p><div class="confirm-actions"><button id="manual-cleanup-dismiss" ${c.busy?'disabled':''}>关闭</button></div>`;$('#manual-cleanup-dismiss').onclick=()=>closeManualCleanup();return}
  const preview=batch.state==='preview',statusLabels={ready:'可清理',pending:'等待校验',removing:'正在校验并清理',deleted:'已清理',blocked:'清理受阻，原片保留',changed:'原片变化，已保留',kept:'已保留',superseded:'重新筛查，已取消清理'};
  const sources=[...new Map(batch.items.map(item=>[item.source_id,item.source_name])).entries()];
  const position=content.querySelector('.manual-cleanup-list')?.scrollTop||0;
  content.innerHTML=`${preview?`<p class="manual-cleanup-summary">本次可清理 ${batch.total} 个 · 合计 ${bytes(batch.total_bytes)}<br>本次预览有效至 ${stamp(batch.expires_at)}。手动清理独立于自动清理开关。</p><div class="manual-cleanup-toolbar"><select id="manual-cleanup-source" aria-label="筛选清理来源"><option value="">全部来源</option>${sources.map(([id,name])=>`<option value="${esc(id)}" ${c.source===id?'selected':''}>${esc(name)}</option>`).join('')}</select><label><input id="manual-cleanup-all" type="checkbox">选择当前来源全部原片</label></div>`:`<p class="manual-cleanup-summary" data-manual-state>${batch.state==='cancelled'?'本批已停止':batch.state==='completed'?'本批清理结束':'本批正在清理'} · 共 ${batch.total} 个<br>已清理 ${batch.deleted} 个 · 等待 ${batch.pending} 个 · 受阻 ${batch.blocked} 个</p><p class="settings-note">${batch.state==='cancelled'?'尚未删除的原片保留，已删除的原片无法恢复。':state.status?.paused?'处理已暂停，本批清理也暂停。继续处理后恢复校验。':'关闭此窗口后，已确认的批次继续在后台执行。'}</p>`}
  ${batch.items.length?`<div class="manual-cleanup-list">${batch.items.map(item=>`<div class="manual-cleanup-item" data-manual-item="${esc(item.file_id)}" data-manual-source="${esc(item.source_id)}">${preview?`<input type="checkbox" data-manual-select="${esc(item.file_id)}" aria-label="清理 ${esc(item.name)}" ${c.selected.has(item.file_id)?'checked':''}>`:''}<div class="manual-cleanup-copy"><strong>${esc(item.name)}</strong><small>${esc(item.source_name)} · ${esc(item.camera)} · ${bytes(item.size)} · ${item.clip_count} 个目标片段</small>${item.no_targets?'<small class="error-text">无目标片段，原片将整段删除</small>':''}${!preview?`<small>${statusLabels[item.status]||'已保留'}</small>`:''}${item.error?`<small class="error-text">${esc(item.error)}</small>`:''}</div></div>`).join('')}</div>`:'<p class="manual-cleanup-summary">没有满足清理条件的原片。</p>'}
  ${preview?`<p class="manual-cleanup-summary" data-manual-total></p>${batch.truncated?'<p class="settings-note">一批最多检查 2000 个录像。清理后可再次预览其余已处理原片。</p>':''}${batch.skipped.length?`<details class="manual-cleanup-skipped"><summary>${batch.skipped.length} 个录像未加入 · 查看原因</summary><ul>${batch.skipped.map(item=>`<li>${esc(item.name)}：${esc(item.reason)}</li>`).join('')}</ul></details>`:''}<div class="cleanup-warning"><strong>永久删除原片，无法撤销</strong><p>未检测到所选目标的录像会整段删除，检测可能漏检。请确认所选录像与已有片段符合你的保留需求，并先做好需要的备份。</p><p>确认后固定本批文件；删除前重新校验原片和导出片段，校验失败时保留原片。</p></div><label class="cleanup-ack"><input id="manual-cleanup-ack" type="checkbox"><span>我已了解所选原片会被永久删除，无目标原片会整段删除，且删除后无法在应用内恢复。</span></label>`:''}
  <p id="manual-cleanup-error" class="confirm-error" role="alert" ${c.error?'':'hidden'}>${esc(c.error)}</p><div class="confirm-actions"><button id="manual-cleanup-dismiss" ${c.busy?'disabled':''}>${preview?'取消':'关闭'}</button>${preview?'<button id="manual-cleanup-accept" class="cleanup-enable" disabled>确认清理所选原片</button>':batch.pending&&batch.state==='confirmed'?`<button id="manual-cleanup-stop" ${c.busy?'disabled':''}>停止本批清理</button>`:''}</div>`;
  if(content.querySelector('.manual-cleanup-list'))content.querySelector('.manual-cleanup-list').scrollTop=position;
  $('#manual-cleanup-dismiss').onclick=()=>closeManualCleanup();
  if(preview){
    $('#manual-cleanup-source').onchange=e=>{c.source=e.target.value;updateManualSelection()};
    $$('[data-manual-select]').forEach(input=>input.onchange=()=>{if(input.checked)c.selected.add(input.dataset.manualSelect);else c.selected.delete(input.dataset.manualSelect);updateManualSelection(true)});
    $('#manual-cleanup-all').onchange=e=>{const checked=e.target.checked;manualVisibleItems().forEach(item=>{if(checked)c.selected.add(item.file_id);else c.selected.delete(item.file_id)});$$('[data-manual-select]').forEach(input=>input.checked=c.selected.has(input.dataset.manualSelect));updateManualSelection(true)};
    $('#manual-cleanup-ack').onchange=()=>updateManualSelection();$('#manual-cleanup-accept').onclick=()=>submitManualCleanup();updateManualSelection();
  }else if($('#manual-cleanup-stop'))$('#manual-cleanup-stop').onclick=()=>submitManualCleanup(true);
}
async function submitManualCleanup(stop=false){
  const c=manualCleanup;if(!c?.batch||c.busy)return;
  if(!stop&&(!c.selected.size||!$('#manual-cleanup-ack')?.checked))return;
  c.busy=true;c.error='';
  $('#manual-cleanup-close').disabled=true;$('#manual-cleanup-dismiss').disabled=true;
  if(stop)$('#manual-cleanup-stop').disabled=true;else updateManualSelection();
  try{const batch=await api(`/original-cleanup/${c.batch.id}/${stop?'cancel':'confirm'}`,'POST',stop?{}:{file_ids:[...c.selected],confirm_delete_originals:true});if(manualCleanup===c){c.batch=batch;c.selected.clear();c.source=''}}
  catch(e){if(manualCleanup===c)c.error=e.message}
  finally{if(manualCleanup===c){c.busy=false;renderManualCleanup();void refresh(true)}}
}
$('#manual-cleanup-close').addEventListener('click',()=>closeManualCleanup());
$('#manual-cleanup-dialog').addEventListener('cancel',event=>{event.preventDefault();closeManualCleanup()});
setInterval(()=>refresh(),2500);
function render(force=false){const s=state.status,stats=s.stats;$('#clip-count').textContent=stats.clips||'';$('#version').textContent=`版本 ${s.version}`;$('#watch-state').innerHTML=`<i class="dot ${s.settings.auto_scan?'green':''}"></i>${s.paused?'处理已暂停':s.settings.auto_scan?'自动扫描已开启':'手动扫描模式'}`;const issues=[];if(Object.values(s.models).some(v=>!v))issues.push('检测模型尚未准备好，请检查模型文件。');if(s.worker_error)issues.push(`后台异常：${esc(s.worker_error)}`);if(s.cleanup_error)issues.push(`原片清理调度异常：${esc(s.cleanup_error)}`);if(s.sources.some(x=>x.error))issues.push('部分录像来源离线或不可读，请在“录像设置”中查看。');if(stats.cleanup?.errors)issues.push('部分原片清理未完成，请在工作台查看原因。');$('main footer').textContent=`PersonCut NAS · ${s.settings.delete_originals?'成功处理后自动清理原片':'原片保留'}，后台处理独立于浏览器`;if(s.disk.free<1024**3)issues.push(`导出目录剩余 ${bytes(s.disk.free)}，请及时腾出存储空间。`);$('#global-banner').hidden=!issues.length;$('#global-banner').className='banner';$('#global-banner').innerHTML=issues.join('<br>');
// Keep active edits intact while progress and buttons continue updating.
const editing=document.activeElement?.matches('input:not([type=checkbox]):not([type=radio]),select,textarea');
if(editing&&document.activeElement.closest('.page')&&!force)return;
if(state.page==='workbench')renderWorkbench();else if(state.page==='clips')renderClips();else if(force||!$('#settings-form'))renderSettings();else return;
bindPage();if(state.page==='workbench')updateSelection();}
function cleanupStatus(file){
  const status=file.cleanup_status;if(!status)return '';
  const note=value=>`<small class="cleanup-status">${value}</small>`;
  if(status==='pending'){
    if(file.cleanup_kind==='manual')return note('本批已确认，等待校验清理')+(file.cleanup_error?note(esc(file.cleanup_error)):'');
    const due=file.cleanup_at*1000<=Date.now();
    if(file.cleanup_error)return note(due?'清理未完成，等待重试':`等待重试 · 下次检查：${stamp(file.cleanup_at)}`)+note(`<span class="error-text">${esc(file.cleanup_error)}</span>`);
    return note(due?'已到期，等待清理校验':`最早清理：${stamp(file.cleanup_at)}`)+(due?note(`最早清理：${stamp(file.cleanup_at)}`):'');
  }
  if(status==='removing')return note('正在校验并清理原片');
  if(status==='deleted')return note(`原片已清理${file.cleanup_deleted_at?' · '+stamp(file.cleanup_deleted_at):''}`);
  const labels={kept:'原片已保留',changed:'原片已变化，停止清理',blocked:'清理受阻，原片保留',superseded:'重新筛查已取消旧清理计划'};
  return note(labels[status]||'原片保留')+(file.cleanup_error?note(esc(file.cleanup_error)):'');
}
function renderWorkbench(){for(const file of state.files?.items||[])if(state.selected.has(file.id))state.selected.set(file.id,file);const s=state.status,activeTasks=s.active_tasks?.length?s.active_tasks:s.active?[s.active]:[],stats=s.stats;const cleanup=stats.cleanup||{net_bytes:0,deleted:0,pending:0};$('#workbench').innerHTML=`
<div class="overview"><div class="stat" data-pending-stat><div class="stat-label">待处理原片</div><div class="stat-value">${stats.pending_files}<span>个</span></div><small>原片合计 ${bytes(stats.pending_bytes)}</small><small class="source-duration" data-source-duration>${sourceDuration(stats)}</small></div><div class="stat" data-history-stat><div class="stat-label">累计处理</div><div class="stat-value">${stats.processed_files}<span>个</span></div><small>原片累计 ${bytes(stats.processed_bytes)}</small><small class="source-duration" data-history-duration>${historyDuration(stats)}</small><small class="stat-note">删除原片不影响累计 · 重筛不重复计数</small></div><div class="stat"><div class="stat-label">目标片段</div><div class="stat-value">${stats.clips}<span>个</span></div><small>保留时长 ${duration(stats.keep_seconds)}</small></div><div class="stat"><div class="stat-label">${cleanup.net_bytes<0?'净增加占用':'净节省空间'}</div><div class="stat-value">${bytes(Math.abs(cleanup.net_bytes))}</div><small>已清理 ${cleanup.deleted} 个原片 · ${cleanup.pending} 个等待清理</small></div></div>
<p class="muted" data-concurrency-status>正在处理 ${activeTasks.length} 个 · 同时处理上限 ${s.settings.task_concurrency||1}</p>
${(activeTasks.length?activeTasks:[null]).map(t=>`<div class="card current-task" ${t?`data-current-task="${esc(t.id)}"`:''}><div class="current-task-copy"><div class="stat-label">当前任务</div><div class="task-title" title="${esc(t?.snapshot.relative_path)}">${t?`${s.paused?'正在暂停':stage[t.stage]||'处理中'} · ${esc(t.snapshot.relative_path)}`:s.paused?'处理已暂停':'等待新录像'}</div></div><div class="current-task-progress">${progress(t?.progress)}<small>${t?`${(t.progress*100).toFixed(0)}% · ${t.frames} 个采样帧`:`${stats.tasks.queued||0} 个任务等待处理`}</small>${taskTiming(t)}</div></div>`).join('')}
<div class="card"><div class="card-heading"><div><h2>录像队列</h2><p>${s.settings.delete_originals?'处理成功后开始计时，到期后独立校验并清理原片。':'自动处理写入完成的录像，默认保留原片。历史原片可按批次手动清理。'}</p></div><div class="actions"><button id="manual-cleanup-open">清理已处理原片</button>${s.manual_cleanup?`<button id="manual-cleanup-last">最近清理 (${s.manual_cleanup.deleted}/${s.manual_cleanup.total})</button>`:''}<button id="scan-now">${s.scanning?'正在扫描…':'立即扫描'}</button><button id="toggle-pause">${s.paused?'继续处理':'暂停处理'}</button></div></div><div class="toolbar"><input id="file-query" placeholder="搜索录像文件" aria-label="搜索录像" value="${esc(state.fileQuery)}"><button id="search-files">搜索</button><span class="spacer"></span><select id="queue-mode" aria-label="入队档位"><option value="" ${state.queueMode===''?'selected':''}>跟随来源规则</option><option value="smart" ${state.queueMode==='smart'?'selected':''}>智能筛查</option><option value="fine" ${state.queueMode==='fine'?'selected':''}>精细筛查</option></select><button id="queue-selected" class="primary" ${state.selected.size?'':'disabled'}>处理所选${state.selected.size?` (${state.selected.size})`:''}</button></div>${state.files?.items.length?`<div class="table-wrap"><table><thead><tr><th><input id="select-all" type="checkbox" aria-label="选择本页录像"></th><th>录像文件</th><th>摄像头</th><th>大小 / 时长</th><th>状态</th><th>操作</th></tr></thead><tbody>${state.files.items.map(f=>`<tr><td><input type="checkbox" data-select="${f.id}" aria-label="选择 ${esc(f.relative_path)}" ${state.selected.has(f.id)?'checked':''} ${f.missing?'disabled':''}></td><td class="file-cell"><div class="file-name" title="${esc(f.relative_path)}">${esc(f.relative_path)}</div><small>${esc(f.source_name)} · ${f.cleanup_status==='deleted'?'原片已清理 · 记录保留':f.missing?'原片离线':stamp(f.mtime_ns/1e9)}</small>${f.error?`<small class="error-text" title="${esc(f.error)}">${esc(f.error.slice(0,110))}</small>`:''}</td><td>${esc(f.camera)}</td><td>${bytes(f.size)}<small style="display:block">${f.duration?duration(f.duration):'等待分析'}</small></td><td>${pill(f.status,f.progress)}${taskTiming(f)}${cleanupStatus(f)}${f.status==='running'?`<div class="tiny-progress">${progress(f.progress)}</div>`:''}</td><td><button class="table-button" data-queue="${f.id}" ${f.missing||['running','queued','retrying'].includes(f.status)?'disabled':''}>${f.status==='completed'?'重新筛查':'开始处理'}</button></td></tr>`).join('')}</tbody></table></div>`:empty('还没有录像文件',s.sources.length?'等待文件写入稳定，或点击“立即扫描”查看新录像。':'添加摄像头录像目录，之后的新录像会自动进入队列。','<button class="primary" data-goto="settings">添加录像来源</button>')}${pagination(state.files,state.fileOffset,20,'file')}</div>
<div class="card"><div class="card-heading"><div><h2>处理任务</h2><p>关闭浏览器后继续处理，服务重启后恢复队列。</p></div><select id="task-filter" aria-label="任务状态筛选"><option value="">全部状态</option>${Object.entries(labels).map(([k,v])=>`<option value="${k}" ${state.taskStatus===k?'selected':''}>${v}</option>`).join('')}</select></div>${state.tasks?.items.length?`<div class="table-wrap"><table><thead><tr><th>录像 / 档位</th><th>处理状态</th><th>采样 / M 分析</th><th>创建时间</th><th>操作</th></tr></thead><tbody>${state.tasks.items.map(t=>`<tr><td class="file-cell"><div class="file-name">${esc(t.relative_path)}</div><small>${t.rules.mode==='smart'?'智能筛查':'精细筛查'} · 第 ${t.attempts} 次尝试</small><div class="target-tags">${targetTags(t.snapshot.targets)}</div></td><td>${pill(t.status,t.progress)} <small>${stage[t.stage]||''}</small>${taskTiming(t)}${t.error?`<small class="error-text" style="display:block" title="${esc(t.error)}">${esc(t.error.slice(0,100))}</small>`:''}</td><td>${t.frames} / ${t.reviewed_frames}</td><td>${stamp(t.created_at)}</td><td><div class="actions">${['queued','running','retrying'].includes(t.status)?`<button class="table-button" data-cancel="${t.id}">取消</button>`:''}${['failed','cancelled'].includes(t.status)?`<button class="table-button" data-retry="${t.id}">重试</button>`:''}<button class="table-button" data-task="${t.id}">详情</button></div></td></tr>`).join('')}</tbody></table></div>`:empty('暂无处理任务','录像稳定后自动入队，也可以手动选择处理档位。')}${pagination(state.tasks,state.taskOffset,15,'task')}</div>
<div class="split-grid"><div class="card"><div class="card-heading"><h2>最近活动</h2></div><div class="card-body">${state.events.length?state.events.map(e=>`<div class="event ${e.level}"><time>${new Date(e.at*1000).toLocaleTimeString('zh-CN',{hour12:false})}</time><p>${esc(e.message)}</p></div>`).join(''):'<p class="muted">尚无活动记录</p>'}</div></div><div class="card"><div class="card-heading"><h2>运行概况</h2></div><div class="card-body"><div class="help-item"><span>当前全局档位</span><span>${s.settings.mode==='smart'?'智能筛查':'精细筛查'}</span></div><div class="help-item"><span>采样与置信度</span><span>${s.settings.sample_fps} fps · ${s.settings.confidence}</span></div><div class="help-item"><span>来源 / 自动扫描</span><span>${s.sources.filter(x=>x.enabled).length} 个启用 · ${s.settings.scan_seconds} 秒</span></div><div class="help-item"><span>导出目录剩余</span><span>${bytes(s.disk.free)}</span></div><div class="help-item"><span>运行方式</span><span>单容器 · 最多同时处理 ${s.settings.task_concurrency||1} 个视频</span></div><p class="settings-note">智能筛查由 Tiny 初检和 M 补充检测共同决定。短暂、遮挡或远处的目标仍可能漏检。</p></div></div></div>`;}
const targetLabels={person:'人物',vehicle:'交通工具',animal:'动物',baby_cry:'婴儿哭声'};
function targetTags(targets){return targets.map(target=>`<span class="target-tag" data-target="${esc(target)}">${esc(targetLabels[target])}</span>`).join('')}
function clipFilters(){return {target:state.target,camera:state.camera,day:state.day,query:state.clipQuery,order:state.clipOrder}}
function clipParams(filters){const params=new URLSearchParams({camera:filters.camera,q:filters.query,order:filters.order});if(filters.target)params.set('target',filters.target);if(filters.day)params.set('day',filters.day);return params}
function readClipFilters(){state.target=$('#clip-target').value;state.camera=$('#clip-camera').value;state.day=$('#clip-day').value;state.clipQuery=$('#clip-query').value;state.clipOffset=0;state.clipDraft=null}
function renderClips(){const data=state.clips||{items:[],total:0};const cameras=state.status.cameras;const filters=state.clipDraft||clipFilters();$('#clips').innerHTML=`<div class="card"><div class="card-heading"><div><h2>目标片段库</h2><p>跨天片段保存一份，在涉及日期均可找到。</p></div><span class="muted">${data.total} 个片段</span></div><div class="toolbar"><select id="clip-camera" aria-label="筛选摄像头"><option value="">所有摄像头</option>${cameras.map(c=>`<option value="${esc(c)}" ${c===filters.camera?'selected':''}>${esc(c)}</option>`).join('')}</select><select id="clip-target" aria-label="筛选识别目标"><option value="">所有识别目标</option>${Object.entries(targetLabels).map(([key,label])=>`<option value="${key}" ${key===filters.target?'selected':''}>${label}</option>`).join('')}</select><input id="clip-day" type="date" aria-label="筛选日期" value="${filters.day}"><input id="clip-query" placeholder="搜索片段或原片" aria-label="搜索片段" value="${esc(filters.query)}"><button id="search-clips" class="primary">查询</button><button id="clear-clips">重置</button><span class="spacer"></span><button id="toggle-clip-order" aria-label="排序：${state.clipOrder==='asc'?'最旧在前':'最新在前'}" title="切换为${state.clipOrder==='asc'?'最新在前':'最旧在前'}">⇅ ${state.clipOrder==='asc'?'最旧在前':'最新在前'}</button></div>${data.items.length?`<div class="clips-grid">${data.items.map(c=>`<article class="clip-card"><button class="clip-preview" data-play="${c.id}" aria-label="播放 ${esc(c.name)}"><img src="/api/clips/${c.id}/thumbnail" alt="${esc(c.camera)} 目标片段预览" loading="lazy"><span class="play-mark">${icon("play")}</span><span class="clip-duration">${duration(c.duration)}</span></button><div class="clip-info"><div class="file-name" title="${esc(c.name)}">${esc(c.name)}</div><div class="target-tags" aria-label="实际识别目标">${targetTags(c.targets)}</div><div class="clip-meta"><span>${esc(c.camera)} · ${clock(c.start_at).slice(5)}</span><span>${bytes(c.size)}</span></div><div class="actions"><span class="tag">${c.rules.mode==='smart'?'智能筛查':'精细筛查'}${c.audio?' · 含音轨':''}</span><a href="/api/clips/${c.id}/download">${icon("download")}下载片段</a></div></div></article>`).join('')}</div>`:empty('暂无目标片段',filters.day||filters.camera||filters.query||filters.target?'当前筛选条件没有匹配片段，可以更换日期或摄像头。':'完成录像检测后，导出片段会自动出现在这里。')}${pagination(data,state.clipOffset,24,'clip')}</div>`;}
function numberField(key,title,min,max,step,unit,hint,value,prefix="rule"){return `<div class="number-field"><label for="${prefix}-${key}">${title}</label><div class="number-control"><button type="button" class="number-step" data-number-step="-1" aria-label="减少${title}" aria-controls="${prefix}-${key}">${icon('minus')}</button><span class="number-entry"><input id="${prefix}-${key}" type="number" name="${key}" aria-label="${title}" aria-describedby="hint-${prefix}-${key}" value="${value}" min="${min}" max="${max}" step="${step}" required><span class="number-unit" aria-hidden="true">${unit}</span></span><button type="button" class="number-step" data-number-step="1" aria-label="增加${title}" aria-controls="${prefix}-${key}">${icon('plus')}</button></div><small id="hint-${prefix}-${key}">${hint}</small></div>`;}
function renderSettings(){
  const s={...state.status.settings,...state.settingsDraft};
  const field=(key,title,min,max,step,unit,hint)=>numberField(key,title,min,max,step,unit,hint,s[key]);
  const section=(title,content)=>`<fieldset class="rule-section"><legend>${title}</legend>${content}</fieldset>`;
  const runtimeLabels={python:'Python',fastapi:'FastAPI',uvicorn:'Uvicorn',starlette:'Starlette',pydantic:'Pydantic',sqlite:'SQLite',ffmpeg:'FFmpeg',ffprobe:'FFprobe',onnxruntime:'ONNX Runtime',litert:'LiteRT',numpy:'NumPy'};
  $('#settings').innerHTML=`
    <div class="card"><div class="card-heading"><div><h2>录像来源</h2><p>添加摄像头的录像目录，持续整理新录像。</p><p class="mount-summary">挂载根目录：<code>${esc(state.status.storage.host_path)}</code> · 页面中的 / 表示此目录</p></div><button class="primary" id="add-source">${icon('plus')}添加来源</button></div>
    ${state.status.sources.length?state.status.sources.map(x=>`<div class="source-item"><div class="source-item-head"><div><strong>${esc(x.name)}</strong><span class="tag">${esc(x.camera)}</span><span class="status-pill ${x.enabled?'completed':''}">${x.enabled?'已启用':'已停用'}</span></div><div class="actions"><button class="table-button" data-edit-source="${x.id}">编辑</button><button class="table-button danger" data-remove-source="${x.id}">移除</button></div></div><div class="target-tags source-targets" aria-label="识别范围">${targetTags(x.targets)}</div><p class="source-path">${icon('folder')}<span>原片：${esc(x.path)}</span></p><p class="source-path">${icon('download')}<span>生成：${esc(x.output_path)}</span></p><small>${x.recursive?'包含子目录':'仅当前目录'} · ${x.rules?.mode?x.rules.mode==='smart'?'智能筛查':'精细筛查':'跟随全局规则'} · 最近扫描 ${stamp(x.last_scan)}</small>${x.error?`<p class="source-error">${esc(x.error)}</p>`:''}</div>`).join(''):empty('添加第一个录像来源','目标片段保存到独立目录，成功后可自动清理原片。')}</div>
    <div class="settings-grid"><div class="card"><div class="card-heading"><div><h2>处理规则</h2><p>检测规则用于新任务；同时处理上限保存后立即生效。</p></div></div><form id="settings-form" class="rules-form">
    ${section('筛查档位',`<div class="mode-options"><label class="mode-option"><input type="radio" name="mode" value="smart" ${s.mode==='smart'?'checked':''}><span class="mode-heading">${icon('spark')}<strong>智能筛查</strong></span><small>快速初检，补充目标前后画面，并定期独立抽查。</small><span class="mode-recommend">日常推荐</span></label><label class="mode-option"><input type="radio" name="mode" value="fine" ${s.mode==='fine'?'checked':''}><span class="mode-heading">${icon('scan')}<strong>精细筛查</strong></span><small>逐个分析采样画面，适合需要更细致检查的录像。</small><span class="mode-recommend">覆盖优先</span></label></div>`)}
    ${section('任务调度',`<div class="number-field"><label for="rule-task_concurrency">同时处理视频数</label><select id="rule-task_concurrency" name="task_concurrency" aria-describedby="hint-task-concurrency">${[1,2,3,4].map(value=>`<option value="${value}" ${Number(s.task_concurrency||1)===value?'selected':''}>${value} 个${value===1?'（默认）':''}</option>`).join('')}</select><small id="hint-task-concurrency">所有来源共用此上限，其余视频排队。多个视频共用 CPU 和内存，增加并发不保证更快。调低上限时，已开始的视频继续完成。</small></div>`)}
    ${section('目标检测',`<div class="number-grid">${field('sample_fps','采样帧率',.2,2,.2,'fps','每秒分析的画面数，越高耗时越长。')}${field('confidence','目标置信度',.05,.95,.05,'0–1','调低可保留更多可能有目标出现的画面。')}${field('review_seconds','补充检查窗口',0,15,1,'秒','目标出现前后，额外检查的范围。')}${field('probe_seconds','独立抽查间隔',0,120,1,'秒','默认 10 秒；设为 0 关闭独立抽查。')}</div>`)}
    ${section('片段保留',`<div class="number-grid">${field('before_seconds','目标出现前保留',0,30,.5,'秒','保留目标进入画面前的上下文。')}${field('after_seconds','目标离开后保留',.1,30,.1,'秒','保留最后一次检测到目标后的画面。')}${field('merge_seconds','片段合并间隔',0,60,.5,'秒','保留区间的间隔不超过此值时合并。')}</div>`)}
    ${section('新录像自动处理',`<label class="toggle-field"><span><strong>自动扫描新录像</strong><small>发现写入完成的新文件后，自动加入处理队列。</small></span><input type="checkbox" name="auto_scan" aria-label="自动扫描新录像" ${s.auto_scan?'checked':''}></label><div class="number-grid">${field('scan_seconds','自动扫描间隔',5,3600,1,'秒','检查来源目录的频率，默认 30 秒。')}${field('stable_seconds','文件稳定等待',5,3600,1,'秒','等待写入稳定后再处理，默认 60 秒。')}</div>`)}
    ${section('原片清理',`<label class="toggle-field"><span><strong>成功处理后清理原片</strong><small>默认关闭，保留原片。开启前须确认删除风险，确认并保存后，新任务完整分析和片段校验成功后删除原片，未检测到所选目标的录像也会清理；历史任务不追溯清理，失败或文件变化时保留。目标检测可能漏检，删除后无法在应用中恢复原片。</small></span><input type="checkbox" name="delete_originals" aria-label="成功处理后清理原片" ${s.delete_originals?'checked':''}></label><div class="number-grid">${field('cleanup_delay_minutes','原片清理等待',1,10080,1,'分钟','从本次处理完成起计算，默认 60 分钟。到期后独立校验，确认原片未变化且片段完整后清理。')}</div>`)}
    <details class="advanced-rule"><summary>高级检测设置${icon('chevron')}</summary><div class="number-grid">${field('nms_iou','检测框合并阈值',.1,.9,.05,'0–1','用于合并重叠的目标检测框，通常保持默认值。')}</div></details>
    <div class="form-actions"><small id="settings-save-state" class="${state.settingsDraft?'dirty':''}">${state.settingsDraft?'有未保存的更改':'规则已保存'}</small><button type="button" id="reset-rules">恢复默认</button><button type="submit" class="primary">${icon('save')}保存规则</button></div>
    </form></div><aside class="settings-aside">
    <div class="card"><div class="card-heading"><h2>设置说明</h2></div><div class="card-body"><p class="settings-note"><strong class="note-heading">两种筛查方式</strong>智能筛查使用 Tiny 初检、M 补查；精细筛查使用 M 分析全部采样画面，通常耗时更长。</p><p class="settings-note"><strong class="note-heading">采样与覆盖</strong>两个档位均按设定帧率采样。短于采样或抽查间隔的目标出现可能被跳过。</p><p class="settings-note"><strong class="note-heading">片段与归档</strong>保留原有音轨，导出为可播放的 MP4。按实际起止时间命名，按开始日期归档；跨天只保存一份。</p><p class="settings-note"><strong class="note-heading">录像时间</strong>非标准文件名会根据修改时间估算开始时间，片段详情会显示标记。</p></div></div>
    <div class="card"><div class="card-heading"><h2>本地运行环境</h2></div><div class="card-body">${Object.entries(state.status.runtime).map(([k,v])=>`<div class="help-item"><span>${esc(runtimeLabels[k.toLowerCase()]||k)}</span><span>${esc(v)}</span></div>`).join('')}<p class="settings-note" style="margin-top:16px">数据与配置保存在本地，服务重启后恢复任务和等待中的原片清理。空间统计按原片减目标片段体积计算；NAS 快照、回收站与硬链接可能影响实际释放量。</p></div></div>
    </aside></div>`;
}
function bindPage(){const root=document.getElementById(state.page),$=s=>root.querySelector(s),$$=s=>[...root.querySelectorAll(s)];const on=(s,event,fn)=>$(s)?.addEventListener(event,fn);bindNumberControls(root);on('#manual-cleanup-open','click',()=>openManualCleanup());on('#manual-cleanup-last','click',()=>openManualCleanup(state.status.manual_cleanup.id));on('#scan-now','click',()=>action(async()=>{const r=await api('/scan','POST');toast(r.busy?'扫描正在进行':`扫描 ${r.seen} 个录像，新增 ${r.queued} 个任务`);await refresh(true)}));on('#toggle-pause','click',()=>action(async()=>{await api('/control','POST',{paused:!state.status.paused});await refresh(true)}));on('#search-files','click',()=>{state.fileQuery=$('#file-query').value;state.fileOffset=0;action(()=>refresh(true))});on('#file-query','keydown',e=>{if(e.key==='Enter')$('#search-files').click()});$$('[data-select]').forEach(x=>x.addEventListener('change',()=>{if(x.checked)state.selected.set(x.dataset.select,state.files.items.find(file=>file.id===x.dataset.select));else state.selected.delete(x.dataset.select);updateSelection()}));on('#select-all','change',e=>{$$('[data-select]:not(:disabled)').forEach(x=>{x.checked=e.target.checked;if(x.checked)state.selected.set(x.dataset.select,state.files.items.find(file=>file.id===x.dataset.select));else state.selected.delete(x.dataset.select)});updateSelection()});on('#queue-mode','change',e=>{state.queueMode=e.target.value});on('#queue-selected','click',()=>action(()=>requestQueue([...state.selected.keys()],$('#queue-mode').value,true,$('#queue-selected'))));$$('[data-queue]').forEach(x=>x.addEventListener('click',()=>action(()=>requestQueue([x.dataset.queue],'',true,x))));$$('[data-cancel]').forEach(x=>x.addEventListener('click',()=>action(async()=>{await api(`/tasks/${x.dataset.cancel}/cancel`,'POST');toast('已请求取消任务');await refresh(true)})));$$('[data-retry]').forEach(x=>x.addEventListener('click',()=>action(async()=>{await api(`/tasks/${x.dataset.retry}/retry`,'POST');toast('任务已重新入队');await refresh(true)})));$$('[data-task]').forEach(x=>x.addEventListener('click',()=>action(()=>showTask(x.dataset.task))));on('#task-filter','change',e=>{state.taskStatus=e.target.value;state.taskOffset=0;action(()=>refresh(true))});$$('[data-pager]').forEach(x=>x.addEventListener('click',()=>{const key=x.dataset.pager+'Offset';state[key]=Math.max(0,state[key]+Number(x.dataset.delta)*({file:20,task:15,clip:24}[x.dataset.pager]));action(()=>refresh(true))}));$$('[data-goto]').forEach(x=>x.addEventListener('click',()=>{setPage(x.dataset.goto);action(()=>refresh(true))}));['#clip-camera','#clip-target','#clip-day','#clip-query'].forEach(selector=>on(selector,'input',()=>{state.clipDraft={camera:$('#clip-camera').value,target:$('#clip-target').value,day:$('#clip-day').value,query:$('#clip-query').value}}));on('#search-clips','click',()=>{readClipFilters();action(()=>refresh(true))});on('#toggle-clip-order','click',()=>{state.clipOrder=state.clipOrder==='desc'?'asc':'desc';readClipFilters();action(()=>refresh(true))});on('#clip-query','keydown',e=>{if(e.key==='Enter')$('#search-clips').click()});on('#clear-clips','click',()=>{state.camera='';state.day='';state.clipQuery='';state.target='';state.clipDraft=null;state.clipOrder='desc';state.clipOffset=0;action(()=>refresh(true))});$$('[data-play]').forEach(x=>x.addEventListener('click',()=>action(()=>showPlayer(x.dataset.play))));on('#add-source','click',()=>openSource());$$('[data-edit-source]').forEach(x=>x.addEventListener('click',()=>openSource(state.status.sources.find(s=>s.id===x.dataset.editSource))));$$('[data-remove-source]').forEach(x=>x.addEventListener('click',()=>openSourceRemoval(x.dataset.removeSource,x)));on('#settings-form','input',e=>{if(e.target.name==='delete_originals'){cleanupConfirmed=false;if(e.target.checked){e.target.checked=false;openCleanupConfirmation();return}}captureSettingsDraft(e.currentTarget)});on('#settings-form','submit',e=>{e.preventDefault();if(cleanupConfirmation)return;if(e.target.elements.delete_originals.checked&&!state.status.settings.delete_originals&&!cleanupConfirmed){openCleanupConfirmation();return}action(async()=>{const submittedDraft=state.settingsDraft;const form=new FormData(e.target),body={};for(const [k,v] of form){if(!['auto_scan','delete_originals'].includes(k))body[k]=k==='mode'?v:Number(v)}body.auto_scan=form.has('auto_scan');body.delete_originals=form.has('delete_originals');body.confirm_delete_originals=cleanupConfirmed;await api('/settings','PUT',body);if(state.settingsDraft===submittedDraft)state.settingsDraft=null;toast('处理规则已保存');await refresh(true)})});on('#reset-rules','click',()=>{cleanupConfirmed=false;const defaults=state.status.defaults;for(const [k,v] of Object.entries(defaults)){const nodes=$$(`[name="${k}"]`);for(const n of nodes){if(n.type==='radio')n.checked=n.value===v;else if(n.type==='checkbox')n.checked=v;else n.value=v}}updateNumberSteps($('#settings-form'));state.settingsDraft={...Object.fromEntries(new FormData($('#settings-form'))),auto_scan:$('#settings-form').elements.auto_scan.checked,delete_originals:$('#settings-form').elements.delete_originals.checked};$('#settings-save-state').textContent='默认值已填入，保存后生效';$('#settings-save-state').classList.add('dirty')});}
function captureSettingsDraft(form){
  state.settingsDraft={...Object.fromEntries(new FormData(form)),auto_scan:form.elements.auto_scan.checked,delete_originals:form.elements.delete_originals.checked};
  $('#settings-save-state').textContent='有未保存的更改';$('#settings-save-state').classList.add('dirty');
}
function closeCleanupConfirmation(){
  if(!cleanupConfirmation)return;cleanupConfirmation=false;$('#cleanup-confirm-dialog').close();
  if(state.auth&&state.page==='settings')$('#settings-form [name=delete_originals]')?.focus({preventScroll:true});
}
function openCleanupConfirmation(){
  if(cleanupConfirmation||!state.auth)return;const input=$('#settings-form [name=delete_originals]');if(!input)return;
  input.checked=false;cleanupConfirmed=false;cleanupConfirmation=true;closeThemeMenu();
  if(state.settingsDraft?.delete_originals)captureSettingsDraft(input.form);
  $('#cleanup-confirm-ack').checked=false;$('#cleanup-confirm-accept').disabled=true;
  $('#cleanup-confirm-dialog').showModal();$('#cleanup-confirm-cancel').focus();
}
$('#cleanup-confirm-ack').addEventListener('change',()=>{$('#cleanup-confirm-accept').disabled=!$('#cleanup-confirm-ack').checked});
$('#cleanup-confirm-accept').addEventListener('click',()=>{
  const form=$('#settings-form');if(!cleanupConfirmation||!$('#cleanup-confirm-ack').checked||!state.auth||state.page!=='settings'||!form)return;
  form.elements.delete_originals.checked=true;cleanupConfirmed=true;captureSettingsDraft(form);closeCleanupConfirmation();
});
$('#cleanup-confirm-cancel').addEventListener('click',closeCleanupConfirmation);$('#cleanup-confirm-close').addEventListener('click',closeCleanupConfirmation);
$('#cleanup-confirm-dialog').addEventListener('cancel',event=>{event.preventDefault();closeCleanupConfirmation()});
$('#cleanup-confirm-dialog').addEventListener('close',()=>{if(!$('#cleanup-confirm-dialog').open)closeCleanupConfirmation()});
$('#cleanup-confirm-dialog').addEventListener('keydown',event=>{
  if(event.key!=='Tab')return;event.preventDefault();const controls=$$('#cleanup-confirm-dialog button:not(:disabled),#cleanup-confirm-dialog input:not(:disabled)');
  const index=controls.indexOf(document.activeElement),next=index<0?(event.shiftKey?controls.length-1:0):(index+(event.shiftKey?-1:1)+controls.length)%controls.length;controls[next]?.focus();
});
function updateNumberSteps(form){
  form?.querySelectorAll('[data-number-step]').forEach(button=>{
    const input=document.getElementById(button.getAttribute('aria-controls')),value=input.valueAsNumber;
    button.disabled=input.disabled||input.readOnly||Number.isFinite(value)&&(Number(button.dataset.numberStep)<0?value<=Number(input.min):value>=Number(input.max));
  });
}
function bindNumberControls(root){
  const form=root.matches?.('form')?root:root.querySelector('#settings-form');if(!form||form.dataset.numberBound)return;
  form.dataset.numberBound='true';
  form.addEventListener('click',event=>{
    const button=event.target.closest('[data-number-step]');if(!button||!form.contains(button)||button.disabled)return;
    const input=document.getElementById(button.getAttribute('aria-controls'));input.stepUp(Number(button.dataset.numberStep));
    input.dispatchEvent(new Event('input',{bubbles:true}));
  });
  form.addEventListener('input',()=>updateNumberSteps(form));updateNumberSteps(form);
}

function updateSelection(){const boxes=$$('#workbench [data-select]:not(:disabled)'),all=$('#select-all');if(all){all.checked=boxes.length>0&&boxes.every(x=>state.selected.has(x.dataset.select));all.indeterminate=boxes.some(x=>state.selected.has(x.dataset.select))&&!all.checked}const b=$('#queue-selected');b.disabled=!state.selected.size;b.textContent=`处理所选${state.selected.size?` (${state.selected.size})`:''}`}
async function queue(ids,mode,force){const r=await api('/queue','POST',{file_ids:ids,mode:mode||null,force});const count=r.items.filter(x=>x.task_id).length;const errors=r.items.filter(x=>x.error).map(x=>x.error);toast(errors.length?`${count} 个任务已入队；${errors[0]}`:`${count} 个任务已入队${count===0?'，其余录像已有活动任务':''}`);r.items.filter(x=>x.task_id).forEach(x=>state.selected.delete(x.file_id));await refresh(true);return {count,errors}}
function renderPlayer(clip,resume=false){
  const video=$('#player');video.pause();video.hidden=false;video.src=`/api/clips/${clip.id}/video`;video.load();
  $('#player-title').textContent=clip.name;
  $('#player-detail').innerHTML=`<div class="target-tags" aria-label="实际识别目标">${targetTags(clip.targets)}</div><div>${esc(clip.camera)} · ${clock(clip.start_at)} → ${clock(clip.end_at)}</div><div class="muted">原片：${esc(clip.source_file)} · ${clip.clock_kind==='estimated_mtime'?'时间来自修改时间估算':'时间来自摄像头文件名'} · ${clip.audio?'保留音轨':'原片无音轨'}</div><a href="/api/clips/${clip.id}/download">下载片段</a>`;
  if(!$('#player-dialog').open)$('#player-dialog').showModal();
  if(resume)void video.play().catch(()=>{});
}
function updatePlayerNavigation(){
  const context=state.player,nav=context?.navigation;
  $('#player-navigation').hidden=!context;
  $('#previous-clip').disabled=!nav?.previous||context.loading;
  $('#next-clip').disabled=!nav?.next||context.loading;
  $('#player-position').textContent=context?.loading?'正在加载…':nav?`第 ${nav.index+1} / ${nav.total} 个`:'无法加载列表';
  $('#player-navigation').setAttribute('aria-busy',String(!!context?.loading));
}
async function loadPlayerNavigation(context,id){
  const nav=await api(`/clips/${encodeURIComponent(id)}/navigation?${clipParams(context.filters)}`);
  return state.player===context&&$('#player-dialog').open?nav:null;
}
async function showPlayer(id){
  state.taskDetail=null;
  const clip=state.clips.items.find(item=>item.id===id);if(!clip)return;
  const context={filters:clipFilters(),navigation:null,loading:true};state.player=context;
  renderPlayer(clip);updatePlayerNavigation();
  try{const nav=await loadPlayerNavigation(context,id);if(nav)context.navigation=nav}
  catch(error){if(state.player===context)throw error}
  finally{if(state.player===context){context.loading=false;updatePlayerNavigation()}}
}
async function navigatePlayer(direction){
  const context=state.player;if(!context||context.loading)return;
  const target=context.navigation?.[direction];if(!target)return;
  context.loading=true;updatePlayerNavigation();
  try{
    const nav=await loadPlayerNavigation(context,target.id);if(!nav)return;
    const video=$('#player'),resume=!video.paused&&!video.ended;
    context.navigation=nav;renderPlayer(nav.current,resume);
  }catch(error){if(state.player===context)throw error}
  finally{if(state.player===context){context.loading=false;updatePlayerNavigation()}}
}
function clearPlayer(){state.player=null;state.taskDetail=null;const video=$('#player');video.pause();video.removeAttribute('src');video.load();updatePlayerNavigation()}
function renderTaskDetail(t){
  const phases=[['画面检测',t.analysis?.visual_seconds],['哭声检测',t.analysis?.audio?.seconds],['片段导出',t.analysis?.export_seconds]].filter(([,seconds])=>Number.isFinite(seconds));
  $('#player-detail').innerHTML=`<p>${esc(t.snapshot.relative_path)} · ${esc(labels[t.status])}</p><div class="task-timing-detail">${taskTiming(t)||'<small>尚未开始处理</small>'}<small class="muted">累计实际处理时间，包含失败重试；不含排队、暂停、重试等待和原片清理。</small></div><p>创建：${stamp(t.created_at)}<br>首次开始：${stamp(t.started_at)}<br>结束：${stamp(t.finished_at)}</p>${t.status==='completed'&&phases.length?`<h3>最近一次处理的阶段耗时</h3><p>${phases.map(([label,seconds])=>`${label}：${processingDuration(seconds)}`).join('<br>')}</p><p class="muted">阶段记录不包含全部准备与校验步骤，也不累计之前的尝试。</p>`:''}${t.error?`<p class="error-text">${esc(t.error)}</p>`:''}<h3>本次识别范围</h3><div class="target-tags">${targetTags(t.snapshot.targets)}</div><h3>本次处理规则</h3><pre class="details-pre">${esc(JSON.stringify(t.rules,null,2))}</pre><h3>检测结果</h3>${t.analysis?.audio?`<p>哭声分析：${t.analysis.audio.status==='skipped_no_audio'?'原片无音轨，已跳过并保留原片':`${t.analysis.audio.windows} 个音频窗口 · ${t.analysis.audio.events.length} 段持续哭声 · ${t.analysis.audio.seconds} 秒`}</p>`:''}<pre class="details-pre">${esc(JSON.stringify(t.analysis?{...t.analysis,target_times:Object.fromEntries(Object.entries(t.analysis.target_times||{}).map(([target,times])=>[targetLabels[target],`${times.length} 个命中采样时间点`]))}:null,null,2))}</pre>`;
}
async function showTask(id){
  clearPlayer();state.taskDetail=id;
  const t=await api(`/tasks/${id}`);if(state.taskDetail!==id)return;
  $('#player-title').textContent='任务详情';$('#player').hidden=true;$('#player').removeAttribute('src');
  renderTaskDetail(t);$('#player-dialog').showModal();
}
function closePlayer(){clearPlayer();$('#player-dialog').close()}
async function requestQueue(ids,mode,force,trigger){
  const files=ids.map(id=>state.files?.items.find(file=>file.id===id)||state.selected.get(id)).filter(Boolean);
  if(!force||!files.some(file=>file.status==='completed'))return queue(ids,mode,force);
  if(recheck)return;
  closeThemeMenu();recheck={ids:[...ids],mode,force,trigger,busy:false};recheckBusy(false);
  $('#recheck-title').textContent=ids.length===1?'重新筛查这段录像？':`重新处理所选的 ${ids.length} 段录像？`;
  $('#recheck-files').innerHTML=files.map(file=>`<li>${esc(file.relative_path)}</li>`).join('');
  const deletes=files.some(file=>{const source=state.status.sources.find(item=>item.id===file.source_id);return (source?.rules?.delete_originals??state.status.settings.delete_originals)});
  $('#recheck-cleanup').hidden=!deletes;$('#recheck-error').hidden=true;
  $('#recheck-dialog').showModal();$('#recheck-cancel').focus();
}
function recheckBusy(busy){
  $('#recheck-dialog').setAttribute('aria-busy',String(busy));
  ['#recheck-close','#recheck-cancel','#recheck-accept'].forEach(selector=>$(selector).disabled=busy);
  $('#recheck-accept').textContent=busy?'正在入队…':'确认重新处理';
  if(busy)$('#recheck-dialog').focus();
}
function restoreRecheckFocus(context){
  if(!state.auth)return;
  const target=context.trigger.isConnected?context.trigger:context.ids.length===1?$$('[data-queue]').find(button=>button.dataset.queue===context.ids[0]):$('#queue-selected');
  if(target&&!target.disabled&&!target.closest('[hidden]'))target.focus({preventScroll:true});
}
function closeRecheck(force=false){
  const context=recheck;if(!context||context.busy&&!force)return;
  recheck=null;$('#recheck-dialog').close();restoreRecheckFocus(context);
}
async function confirmRecheck(){
  const context=recheck;if(!context||context.busy)return;
  context.busy=true;recheckBusy(true);$('#recheck-error').hidden=true;
  try{
    const result=await queue(context.ids,context.mode,context.force);
    if(recheck!==context)return;
    if(!result.count)throw new Error(result.errors[0]||'录像已有活动任务，请稍后再试。');
    closeRecheck(true);
  }catch(error){if(recheck===context){$('#recheck-error').textContent=error.message;$('#recheck-error').hidden=false}}
  finally{if(recheck===context){context.busy=false;recheckBusy(false)}}
}
$('#recheck-cancel').addEventListener('click',()=>closeRecheck());$('#recheck-close').addEventListener('click',()=>closeRecheck());
$('#recheck-accept').addEventListener('click',()=>void confirmRecheck());
$('#recheck-dialog').addEventListener('cancel',event=>{event.preventDefault();closeRecheck()});
$('#recheck-dialog').addEventListener('close',()=>{if(!$('#recheck-dialog').open&&recheck){const context=recheck;recheck=null;restoreRecheckFocus(context)}});
$('#recheck-dialog').addEventListener('keydown',event=>{
  if(event.key!=='Tab')return;event.preventDefault();const buttons=$$('#recheck-dialog button:not(:disabled)');
  const index=buttons.indexOf(document.activeElement),next=index<0?(event.shiftKey?buttons.length-1:0):(index+(event.shiftKey?-1:1)+buttons.length)%buttons.length;buttons[next]?.focus();
});
function removalBusy(busy){
  $('#confirm-dialog').setAttribute('aria-busy',String(busy));
  ['#confirm-close','#confirm-cancel','#confirm-accept'].forEach(selector=>$(selector).disabled=busy);
  $('#confirm-accept').textContent=busy?'正在移除…':'移除来源';
  if(busy)$('#confirm-dialog').focus();
}
function restoreRemovalFocus(context){
  if(!state.auth)return;
  const target=context.trigger.isConnected?context.trigger:$$('[data-remove-source]').find(button=>button.dataset.removeSource===context.id)||$('#add-source');
  if(target&&!target.closest('[hidden]'))target.focus({preventScroll:true});
}
function closeSourceRemoval(force=false){
  const context=sourceRemoval;if(!context||context.busy&&!force)return;
  sourceRemoval=null;$('#confirm-dialog').close();restoreRemovalFocus(context);
}
function openSourceRemoval(id,trigger){
  const source=state.status.sources.find(item=>item.id===id);if(!source||sourceRemoval)return;
  closeThemeMenu();sourceRemoval={id,trigger,busy:false};removalBusy(false);$('#confirm-error').hidden=true;
  $('#confirm-source-name').textContent=source.name;$('#confirm-source-path').textContent=source.path;
  $('#confirm-dialog').showModal();$('#confirm-cancel').focus();
}
async function confirmSourceRemoval(){
  const context=sourceRemoval;if(!context||context.busy)return;
  context.busy=true;removalBusy(true);$('#confirm-error').hidden=true;
  try{
    await api(`/sources/${context.id}`,'DELETE');
    if(sourceRemoval!==context)return;
    await refresh(true);if(sourceRemoval!==context)return;
    closeSourceRemoval(true);toast('来源已移除');
  }catch(error){
    if(sourceRemoval!==context)return;
    $('#confirm-error').textContent=error.message;$('#confirm-error').hidden=false;
  }finally{if(sourceRemoval===context){context.busy=false;removalBusy(false)}}
}
$('#confirm-cancel').addEventListener('click',()=>closeSourceRemoval());$('#confirm-close').addEventListener('click',()=>closeSourceRemoval());
$('#confirm-accept').addEventListener('click',()=>void confirmSourceRemoval());
$('#confirm-dialog').addEventListener('cancel',event=>{event.preventDefault();closeSourceRemoval()});
$('#confirm-dialog').addEventListener('keydown',event=>{
  if(event.key!=='Tab')return;
  // Safari's default Tab order can skip buttons; keep the entire cycle explicit.
  event.preventDefault();const buttons=$$('#confirm-dialog button:not(:disabled)');if(!buttons.length)return;
  const index=buttons.indexOf(document.activeElement),next=index<0?(event.shiftKey?buttons.length-1:0):(index+(event.shiftKey?-1:1)+buttons.length)%buttons.length;
  buttons[next].focus();
});
$('#confirm-dialog').addEventListener('close',()=>{
  if(!$('#confirm-dialog').open&&sourceRemoval){const context=sourceRemoval;sourceRemoval=null;restoreRemovalFocus(context)}
});
// Backdrop clicks leave every dialog open, including unsaved forms and confirmations.
$('#close-player').addEventListener('click',closePlayer);
$('#player-dialog').addEventListener('close',()=>{if(!$('#player-dialog').open)clearPlayer()});
$('#previous-clip').addEventListener('click',()=>action(()=>navigatePlayer('previous')));
$('#next-clip').addEventListener('click',()=>action(()=>navigatePlayer('next')));
$$('[data-close]').forEach(b=>b.addEventListener('click',()=>$('#'+b.dataset.close).close()));
let browseTarget='path';
function openSource(source){
  const f=$('#source-form');f.reset();
  for(const key of ['id','name','camera','path'])f.elements[key].value=source?.[key]||'';
  f.elements.output_path.value=source?.output_path||'/clips';
  $$('#source-form [name=targets]').forEach(input=>input.checked=(source?.targets||['person']).includes(input.value));
  $('#target-error').hidden=true;
  const cryConfidence=source?.rules?.cry_confidence??state.status.settings.cry_confidence;
  const cryMinimum=source?.rules?.cry_min_seconds??state.status.settings.cry_min_seconds;
  $('#cry-settings').innerHTML=numberField('cry_confidence','哭声置信度',.05,.95,.05,'0–1','调低可保留更多疑似哭声，也可能增加误报。',cryConfidence,'source')+numberField('cry_min_seconds','最短持续时间',.5,10,.5,'秒','命中窗口的覆盖时长达到此值才保留；允许短暂停顿，重叠时间不重复计算。',cryMinimum,'source');
  bindNumberControls(f);syncCrySettings();
  $('#source-mount-note').textContent=`挂载根目录：${state.status.storage.host_path}。以下路径均相对于此目录。`;
  f.elements.enabled.checked=source?.enabled??true;f.elements.recursive.checked=source?.recursive??true;
  f.elements.source_mode.value=source?.rules?.mode||'';$('#source-title').textContent=source?'编辑录像来源':'添加录像来源';$('#source-dialog').showModal();
}
function syncCrySettings(){
  const form=$('#source-form'),enabled=!!form.querySelector('[name=targets][value=baby_cry]:checked');
  $('#cry-settings').hidden=!enabled;$('#cry-settings').querySelectorAll('input').forEach(input=>input.disabled=!enabled);updateNumberSteps(form);
}
$('#source-form').addEventListener('change',e=>{if(e.target.name==='targets'){$('#target-error').hidden=!!$('#source-form [name=targets]:checked');syncCrySettings()}});
$('#source-form').addEventListener('submit',e=>{e.preventDefault();const targets=$$('#source-form [name=targets]:checked').map(input=>input.value);if(!targets.length){$('#target-error').hidden=false;$('#source-form [name=targets]').focus();return}action(async()=>{
  const f=e.target.elements,old=state.status.sources.find(s=>s.id===f.id.value);
  const sourceRules={...(old?.rules||{})};delete sourceRules.mode;delete sourceRules.cry_confidence;delete sourceRules.cry_min_seconds;
  if(f.source_mode.value)sourceRules.mode=f.source_mode.value;
  if(targets.includes('baby_cry')){sourceRules.cry_confidence=Number(f.cry_confidence.value);sourceRules.cry_min_seconds=Number(f.cry_min_seconds.value)}
  const rules=Object.keys(sourceRules).length?sourceRules:null;
  const body={name:f.name.value,camera:f.camera.value,path:f.path.value,output_path:f.output_path.value,enabled:f.enabled.checked,recursive:f.recursive.checked,rules,targets};
  await api('/sources'+(f.id.value?'/'+f.id.value:''),f.id.value?'PUT':'POST',body);
  $('#source-dialog').close();toast('录像来源已保存');await refresh(true);
})});
for(const [id,target] of [['browse-source','path'],['browse-output','output_path']]){
  $('#'+id).addEventListener('click',()=>action(async()=>{
    browseTarget=target;$('#browse-dialog').showModal();
    await browse('/');
  }));
}
async function browse(path='/'){
  const data=await api('/browse?path='+encodeURIComponent(path));
  $('#browse-content').innerHTML=`<p class="browse-path">${esc(data.path)}</p><div class="actions" style="margin-bottom:15px"><button id="browse-up">${data.parent?'上级目录':'挂载根目录'}</button><button id="choose-directory" class="primary">选择这个目录</button></div>${data.items.filter(i=>i.directory).map(i=>`<div class="browse-row"><span>▸ ${esc(i.name)}</span><button data-browse="${esc(i.path)}">打开</button></div>`).join('')||'<p class="muted">没有子目录，可以直接使用当前目录。</p>'}${data.truncated?'<p class="muted">目录较大，仅显示前 500 项。</p>':''}`;
  $$('[data-browse]').forEach(b=>b.addEventListener('click',()=>action(()=>browse(b.dataset.browse))));
  $('#browse-up')?.addEventListener('click',()=>action(()=>browse(data.parent||'/')));
  $('#choose-directory')?.addEventListener('click',()=>{$('#source-form').elements[browseTarget].value=data.path;$('#browse-dialog').close()});
}
action(start);
