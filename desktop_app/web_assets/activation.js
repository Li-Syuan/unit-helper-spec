(() => {
'use strict';
const U=window.qaSkillUI,e=U.el;
function button(label,fn,cls='button'){const b=e('button',cls,label);b.type='button';b.onclick=async()=>{if(b.disabled)return;b.disabled=true;try{await fn();}catch(error){U.notify(error.message,true);}finally{if(b.isConnected)b.disabled=false;}};return b;}
function check(root,label,id){const row=e('label','check-field'),input=e('input');input.type='checkbox';if(id)input.id=id;row.append(input,document.createTextNode(label));root.append(row);return input;}
async function profilePanel(root,pid,startFor=null){
 const info=await U.call('activation_status'),p=info.chat_profiles.find(p=>p.id===pid);if(!p)return;
 root.replaceChildren(e('h3','',p.name));root.dataset.profileId=pid;
 const automatic=q=>q.chat_status==='passed'&&q.routing_status==='passed'&&['planner','compose','assess','autonomous'].every(r=>q.skill_roles?.includes(r));
 const summary=e('p','capability-summary');const showCapabilities=q=>{const rs=q.skill_roles||[],ok=automatic(q);summary.textContent='聊天：'+(q.chat_status==='passed'?'可用':'待檢查')+' · 自動交辦：'+(ok?'可用':'待檢查')+' · 搜尋：'+(q.search_approved?(rs.includes('rag')?'已核准且測試通過':'已核准，待測試'):'尚未核准');};showCapabilities(p);root.append(summary);
 const search=e('details','activation-search');search.append(e('summary','','① 搜尋設定（選用，請先完成再測試）'),e('p','muted','需要助理上網時，先讀取工具宣告並人工核准。這只讀設定，不呼叫模型。變更工具會撤銷原版本能力，需要重新測試。'));root.append(search);
 const tools=e('div');search.append(button('讀取這位助理的工具宣告',async()=>{
  const result=await U.call('company_probe',{profile_id:pid});tools.replaceChildren();const rows=[];
  for(const t of result.search_candidates||[]){const c=check(tools,t.name+' · '+(t.description||'未提供說明'));rows.push([t.name,c]);const detail=e('details');detail.append(e('summary','','查看參數限制'),e('pre','plain-text',JSON.stringify(t.parameters||{},null,2)));tools.append(detail);}
  if(!rows.length){tools.append(e('p','notice','沒有可核准的搜尋工具；仍可先測試聊天及文字工作。'));return;}
  const consent=check(tools,'我已核對選取項目，只允許唯讀搜尋，不包含寫入或其他副作用。');
  tools.append(button('保存選取的搜尋核准',async()=>{if(!consent.checked)throw Error('請先核對工具並明確同意。');await U.call('search_policy_save',{token:result.policy_token,names:rows.filter(([,c])=>c.checked).map(([n])=>n),consent:true,chat_enabled:false});await profilePanel(root,pid);document.dispatchEvent(new Event('qa-dialogue-catalog-refresh'));},'button primary'));
 }),tools);
 const test=e('section','activation-tests'),recheck=e('div','activation-manual');test.append(recheck);recheck.append(e('h4','','② 一次完成基本檢查'),e('p','muted','最多八次非敏感合成模型請求：兩輪聊天與辨識、三次工作格式、三次自主決策。停用所有工具；可能產生 API 費用，失敗不自動重試。'));
 const consent=check(recheck,'我同意發送上述合成測試。','activation-consent-'+pid),progress=e('div','activation-progress');progress.setAttribute('role','status');let timer=null;
 function stages(r){progress.replaceChildren();for(const s of r.stages||[]){progress.append(e('p',s.passed?'activation-pass':'error',({chat:'聊天與上下文',work:'工作格式',autonomous:'自主決策'})[s.stage]+' · '+(s.passed?'通過':'未通過')));if(!s.passed&&s.message)progress.append(e('p','error',s.message));if(s.stage==='chat')progress.append(e('p',s.routing_passed?'activation-pass':'muted',s.routing_passed?'自動辨識格式 · 通過':'自動辨識格式未通過，聊天通過後仍可使用一般對話。'));for(const c of s.checks||[])if(c.status==='failed')progress.append(e('p','error',c.message||c.code||'請檢查設定或服務回覆。'));}if(r.running)progress.append(e('p','muted','檢查中…請等待目前請求結束。'));if(r.cancelled)progress.append(e('p','notice','已要求停止後續檢查；遠端請求可能仍在結束中。'));}
 const stop=button('停止後續檢查',()=>U.call('activation_cancel',{profile_id:pid}));stop.hidden=true;
 async function runChecks(){
  const controls=[...root.querySelectorAll('button,input')].filter(n=>!n.disabled);controls.forEach(n=>n.disabled=true);stop.disabled=false;stop.hidden=false;
  recheck.hidden=true;consent.checked=false;
  progress.replaceChildren(e('p','muted','正在檢查聊天、工作格式與自主決策，未使用搜尋或排程。'));
  timer=setInterval(()=>U.call('activation_progress',{profile_id:pid}).then(r=>{if(timer&&r.running)stages(r);}).catch(()=>{}),900);
  try{
   const r=await U.call('activation_run',{profile_id:pid,revision:p.revision,consent:true});
   document.dispatchEvent(new Event('qa-dialogue-catalog-refresh'));
   if(!root.isConnected)return;
   stages(r);
   const current=r.capabilities?.chat_profiles.find(q=>q.id===pid&&q.revision===p.revision);
   if(!current)throw Error('設定已變更，請重新開啟設定助理。');
   showCapabilities(current);
   if(current.chat_status==='passed'){
    if(!automatic(current))progress.append(e('p','notice','可以先用一般聊天。自動交辦需要需求辨識、工作格式與自主決策都通過。請在下方連線診斷查看未通過的項目。'));
    progress.append(button('開始使用',()=>window.qaDiagnosticsUI.startChat(pid,p.revision,root),'button primary'));
   }
   if(current.search_approved)progress.append(button('接著測試核准搜尋',()=>searchTest(pid,progress),'button'));
  }catch(error){
   progress.replaceChildren(e('p','error',error.message||'未完成檢查，請重新核對設定。'));
  }finally{clearInterval(timer);timer=null;stop.hidden=true;recheck.hidden=!!progress.querySelector('.primary');controls.forEach(n=>{if(n.isConnected)n.disabled=false;});document.dispatchEvent(new CustomEvent('qa-diagnostics-refresh',{detail:{profile_id:pid}}));}
 }
 recheck.append(button('測試並開始使用',async()=>{
  if(!consent.checked)throw Error('請先同意合成測試。');
  await runChecks();
 },'button primary'));test.append(stop,progress);root.append(test);
 const diagnostics=e('section');root.append(diagnostics);window.qaDiagnosticsUI.mount(diagnostics,{profile_id:pid},{onStatus:data=>{const passed=check=>data.rows?.some(r=>r.check===check&&r.status==='passed');summary.textContent='聊天：'+(passed('chat')?'可用':'待檢查')+' · 自動交辦：'+(['chat','routing','work','autonomous'].every(passed)?'可用':'待檢查')+' · 搜尋：'+(data.search_approved?(passed('search')?'已核准且測試通過':'已核准，待測試'):'尚未核准');}});
 const searchButton=button('③ 另行測試核准搜尋',()=>searchTest(pid,progress));searchButton.disabled=!p.search_approved;root.append(searchButton,e('p','muted','搜尋測試含工具結果續答，用量會在同意前顯示；來源品質仍須核對，工作仍須由你確認才執行。'));
 if(p.chat_status==='passed')root.append(button('使用這位助理',()=>window.qaDiagnosticsUI.startChat(pid,p.revision,root),'button primary'));
 if(startFor){
  if(startFor!==p.assistant_id)throw Error('已保存的設定已變更，請重新開啟設定助理。');
  progress.scrollIntoView({block:'center'});
  await runChecks();
  progress.scrollIntoView({block:'nearest'});
 }
}
async function searchTest(pid,result){const panel=await window.qaDiagnosticsUI.open({profile_id:pid});await panel.ready;panel.retest('search');}
async function form(root,info,checkFor=null){
 root.replaceChildren();
 if(info.chat_profiles.length)root.append(e('h2','','我的助理'));
 if(!info.available){root.append(e('p','notice',info.message));return;}
 const details=e('details','activation-setup');details.open=!info.chat_profiles.length;
 const title=e('summary','',info.chat_profiles.length?'新增助理或更新金鑰':'連接助理');
 title.hidden=!info.chat_profiles.length;details.append(title);root.append(details);
 if(!info.chat_profiles.length){
  details.classList.add('first-setup');
  const head=e('div','setup-intro'),mark=e('span','setup-icon'),copy=e('div');
  mark.append(U.icon('workflow'));
  copy.append(e('h3','','連接公司助理'),e('p','muted','請填入公司提供的三項資料。金鑰會存入 Windows 認證管理員。'));
  head.append(mark,copy);details.append(head);
 }
 const endpoint=U.field(details,'Endpoint',info.endpoint||'','url');
 endpoint.placeholder='https://公司主機/api/assts/v1';
 const hint=e('small','muted','達哥通常使用 /api/assts/v1。公司另有完整 API 路徑時請照原樣填入。');
 hint.id='activation-endpoint-help';endpoint.after(hint);endpoint.setAttribute('aria-describedby',hint.id);
 const pair=e('div','activation-fields');details.append(pair);
 const id=U.field(pair,'Assistant ID','','text'),key=U.field(pair,'API key','','password');
 id.placeholder='公司助理識別碼';key.placeholder='只存於 Windows 認證管理員';
 for(const [input,name] of [[endpoint,'endpoint'],[id,'assistant-id'],[key,'api-key']]){
  input.id='activation-'+name;input.previousElementSibling.htmlFor=input.id;
  input.autocomplete=input===key?'new-password':'off';input.spellcheck=false;
 }
 const show=check(details,'顯示金鑰');show.parentElement.classList.add('key-reveal');
 show.onchange=()=>key.type=show.checked?'text':'password';
 const destination=check(details,'確認更換端點或協定，撤銷舊憑證與能力並保留舊對話。');
 const target=e('div','activation-target error');target.setAttribute('role','alert');details.append(target);
 const note=e('p','setup-usage','基本檢查最多會送出 8 次合成模型請求，可能計費。檢查期間不使用工具或搜尋。');
 note.prepend(U.icon('info'));
 const actions=e('div','card-actions');
 details.append(note,actions);
 function refresh(){
  target.textContent='';destination.checked=false;
  destination.parentElement.hidden=(!info.endpoint||endpoint.value.trim()===info.endpoint)&&['unconfigured','assistants'].includes(info.wire_mode);
 }
 const usePath=button('補上達哥 API 路徑',async()=>{
  const origin=endpoint.value;
  const full=await U.call('activation_davinci_endpoint',{endpoint:origin});
  if(!details.isConnected||endpoint.value!==origin)return;
  endpoint.value=full;updatePath();
 },'button quiet');
 usePath.id='activation-davinci-path';
 hint.after(usePath);
 function updatePath(){
  refresh();
  usePath.hidden=!/^https:\/\/[^\s/?#@]+\/?$/i.test(endpoint.value.trim());
 }
 id.oninput=refresh;endpoint.oninput=updatePath;updatePath();
 let saving=false;
 async function save(test){
  if(saving)return;
  const address=endpoint.value.trim(),assistant=id.value.trim();
  if(!address||!assistant||!key.value.trim()){
   target.textContent='請填入 Endpoint、Assistant ID 和 API key。';
   (!address?endpoint:!assistant?id:key).focus();return;
  }
  saving=true;
  const controls=[id,key,endpoint,destination,show,usePath,...actions.querySelectorAll('button')];
  controls.forEach(n=>n.disabled=true);
  try{
   const expected=await U.call('activation_resolve',{assistant_id:assistant,endpoint:address});
   if(expected.changed&&!destination.checked){
    destination.parentElement.hidden=false;target.textContent='更換連線前，請先確認。';return;
   }
   if(!details.isConnected)return;
   const result=await U.call('activation_save',{endpoint:expected.endpoint,assistant_id:expected.assistant_id,api_key:key.value.trim(),confirm_endpoint_change:expected.changed&&destination.checked});
   key.value='';
   document.dispatchEvent(new Event('qa-dialogue-catalog-refresh'));
   const latest=await U.call('activation_status');
   if(!details.isConnected)return;
   if(test&&!latest.chat_profiles.some(profile=>profile.assistant_id===result.assistant_id)){
    await form(root,latest);
    root.prepend(e('p','error','助理設定已變更，未開始測試。請核對後再檢查。'));
    return;
   }
   await form(root,latest,test?result.assistant_id:null);
  }catch(err){
   if(target.isConnected)target.textContent=err.message;
   else U.notify(err.message,true);
  }finally{saving=false;controls.forEach(n=>n.disabled=false);}
 }
 actions.append(button('保存並同意基本檢查',()=>save(true),'button primary'),button('只保存，稍後檢查',()=>save(false)));
 for(const p of info.chat_profiles){const box=e('section','card activation-profile');root.append(box);await profilePanel(box,p.id,p.assistant_id===checkFor?checkFor:null);}
}
async function open(info=undefined){info=info||await U.call('activation_status');const body=U.modal('設定助理');await form(body,info);U.modalButtons(button('返回工作區',U.closeModal));}
document.addEventListener('qa-activation-open',()=>open().catch(error=>U.notify(error.message,true)));
document.addEventListener('qa-activation-settings',event=>U.call('activation_status').then(info=>form(event.detail,info)).catch(error=>event.detail.append(e('p','error',error.message))));
// The initial thread may take longer to load on a first install. Never
// replace a settings form that the user has already opened themselves.
document.addEventListener('qa-dialogue-ready',async()=>{
 try{
  const info=await U.call('activation_status');
  if(info.needed&&!document.body.inert&&!document.getElementById('modal').open)await open(info);
 }catch(error){U.notify(error.message,true);}
},{once:true});
})();
