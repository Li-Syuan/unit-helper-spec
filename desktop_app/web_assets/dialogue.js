(() => {
'use strict';
const $=id=>document.getElementById(id);
const D={ready:false,catalog:null,thread:null,mode:'chat',assistant:'',busy:false,generation:0,composing:false};
const make=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=String(text??'');return e;};
const requestId=()=>globalThis.crypto?.randomUUID?.()||'dialogue-'+Date.now()+'-'+Math.random().toString(36).slice(2);
function error(message){const out=$('dialogue-status');out.textContent=message;out.classList.remove('duplicate-mode');out.classList.add('error');}
function status(message){const out=$('dialogue-status');out.textContent=message;out.classList.toggle('duplicate-mode',message===$('dialogue-mode-label').textContent);out.classList.remove('error');}
async function api(name,payload={}){if(!D.ready)throw Error('離線服務尚未連線，請從桌面入口啟動。');if(document.body.inert)throw Error('正在關閉，請稍候。');const r=await window.pywebview.api.call(name,payload);if(!r?.ok)throw Error((r?.error||'操作未完成，內容已保留。')+(r?.incident?.id?'（錯誤編號 '+r.incident.id+'）':''));return r.data;}
function btn(text,fn,cls='button'){const b=make('button',cls,text);b.type='button';b.addEventListener('click',async()=>{if(b.disabled)return;b.disabled=true;try{await fn();}catch(e){error(e.message);if($('modal').open){$('modal-body').querySelector('.dialogue-modal-error')?.remove();$('modal-body').append(make('p','error dialogue-modal-error',e.message));}}finally{if(!document.body.inert)b.disabled=false;}});return b;}
function modal(title){$('modal-title').textContent=title;$('modal-body').replaceChildren();$('modal-actions').replaceChildren();if(!$('modal').open)$('modal').showModal();return $('modal-body');}
function dismiss(){$('modal').close();}
function actions(...buttons){$('modal-actions').replaceChildren(...buttons);}
function field(parent,label,value='',type='text',options){const row=make('div','field'),l=make('label','',label),input=make(options?'select':type==='textarea'?'textarea':'input');input.id=requestId();l.htmlFor=input.id;if(options){options.forEach(o=>{const option=make('option','',o.label??o);option.value=o.value??o;input.append(option);});}else if(type!=='textarea')input.type=type;input.value=value??'';row.append(l,input);parent.append(row);return input;}
function resize(){
 const input=$('dialogue-input');
 input.style.height='0px';
 input.style.height=(input.scrollHeight+1)+'px';
 $('draft-length').hidden=!input.value;
 $('draft-length').textContent=input.value.length+' / '+input.maxLength;
}
const examples={
 yield:'請只用以下試產筆記，不搜尋。請分三段完成週報。先整理批次表，再核對各批與整體加權良率，最後說明是否達到 98% 目標並列出待查事項。\nA01 投入 500 件、合格 493 件。A02 投入 300 件、合格 288 件。',
 handover:'請把以下筆記整理成一份交班清單，分成已完成、待追蹤、需要協助三欄。不搜尋，沒有提到的負責人請標待確認。\n早班已完成首件檢查。第二台設備下午需要複測，備品還在等倉庫回覆。',
 minutes:'請整理這份會議紀錄。不搜尋，先列出決議，再用清單列出每項工作的負責人和期限。缺漏資訊請標待確認。\n會中決定先試行新表單。小林週五前完成初稿，品保協助驗證，驗證期限下次會議再訂。'
};
$('dialogue-examples').addEventListener('click',event=>{
 const example=event.target.closest('button[data-example]');
 const box=$('dialogue-input');
 if(!example||!D.thread||D.mode!=='auto'||D.busy||D.composing||document.body.inert||box.readOnly||box.disabled)return;
 const text=examples[example.dataset.example];
 if(!text)return;
 if(box.value.endsWith(text)){box.focus();return;}
 const next=box.value+(box.value?'\n':'')+text;
 if(next.length>box.maxLength){error('草稿空間不足，已保留原文。');return;}
 box.value=next;
 box.dispatchEvent(new Event('input',{bubbles:true}));
 box.focus();
 box.setSelectionRange(next.length,next.length);
 status('範例已放入草稿，尚未送出');
});
function paint(thread,fresh=false){D.thread=thread;if(fresh)selectedText='';D.mode=thread.mode;D.assistant=thread.assistant_id;$('dialogue-assistant').value=D.assistant;$('dialogue-chat-mode').classList.toggle('active',D.mode==='chat');$('dialogue-task-mode').classList.toggle('active',D.mode==='task');const messages=$('dialogue-messages'),scroll=$('dialogue-scroll');const bottom=scroll.scrollHeight-scroll.scrollTop-scroll.clientHeight<90;if(fresh)messages.replaceChildren();(thread.messages||[]).forEach((m,i)=>{let node=messages.children[i];if(!node){node=make('article','message '+(m.role==='user'?'user':'assistant'));node.append(make('div','message-header'),make('div','message-body'));messages.append(node);}const head=m.role==='user'?'你':(thread.company?'QA agent · AI 助理':'QA agent · 離線示範');if(node.children[0].textContent!==head)node.children[0].textContent=head;if(node.children[1].textContent!==m.text)node.children[1].textContent=m.text;});while(messages.children.length>(thread.messages||[]).length)messages.lastElementChild.remove();$('dialogue-welcome').hidden=!!thread.messages?.length||!!thread.work;$('dialogue-examples').hidden=D.mode!=='auto';const steps=$('dialogue-steps');steps.hidden=D.mode!=='task';steps.replaceChildren();if(D.mode==='task'){const values=thread.answers||{};[['target','目標'],['source','資料來源'],['task_type','任務類型'],['schedule','執行時間']].forEach(([k,label],i)=>{const step=make('span','dialogue-stage'+(values[k]?' complete':k===['target','source','task_type','schedule'].find(key=>!values[key])?' current':''),(values[k]?'✓':String(i+1))+' '+label);steps.append(step);});}const result=$('dialogue-result');result.replaceChildren();if(thread.complete&&D.mode==='task'){const card=make('div','workflow-card');card.dataset.tone='attention';card.append(make('h3','','需求已整理完成'),make('p','muted','預覽並核對內容，確認後只保存任務草稿，不啟用或執行。'));const tools=make('div','card-actions');tools.append(btn('預覽任務',()=>preview(thread),'button primary'),btn('修改內容',()=>edit(thread)));card.append(tools);result.append(card);}if(thread.saved?.length){for(const saved of thread.saved){const card=make('div','notice');card.append(make('strong','','任務已儲存 · 未啟用'),make('p','','編號：'+saved.id));result.append(card);}}paintRecovery(thread);if(fresh){$('dialogue-input').value=thread.draft_text||thread.request?.pending_text||'';resize();scroll.scrollTop=Number.isFinite(thread.scroll)?thread.scroll:scroll.scrollHeight;}else if(bottom)scroll.scrollTop=scroll.scrollHeight;paintMemory(thread);refreshRecent().catch(()=>{});const label=thread.company?(thread.tools_allowed?'AI 助理 · 已核准搜尋':'AI 助理 · 工具停用'):'示範模式 · 離線';$('dialogue-mode-label').textContent=label;document.body.dataset.dialogueMode=label;
 const notice=$('dialogue-notice');
 if(!thread.company)notice.textContent='示範內容為合成資料，不會呼叫真實助理或啟用排程。';
 else if(D.mode==='chat'){
  const search=thread.tools_allowed?'可使用已核准的搜尋，請核對來源。':'工具已停用。';
  notice.textContent='一般聊天 · 內容會傳至所選助理。'+search+' 這個對話不會自動建立工作計畫。';
 }else notice.textContent='內容將傳至設定的 AI 助理。先討論需求，工作須確認後執行。';
 status(D.mode==='task'?'建立任務 · 尚未執行':label);window.qaWorkspacePaint?.(thread);}
async function start(mode=D.mode,assistant=D.assistant){
 if(!D.ready)return;if(mode!=='task')mode=D.catalog?.assistants.find(a=>a.id===assistant)?.automatic?'auto':'chat';if(D.busy){error('請先取消或等待目前請求結束。');$('dialogue-assistant').value=D.assistant;return;}
 if(window.qaAgentBeforeChat&&!await window.qaAgentBeforeChat()){$('dialogue-assistant').value=D.assistant;return;}
 try{await flushView();const preview=await api('chat_start_preview',{mode,assistant_id:assistant});
  let memoryChoice;
  async function create(useMemory){const thread=await api('chat_start_confirm',{token:preview.token,use_memory:useMemory});++D.generation;paint(thread,true);document.dispatchEvent(new Event('qa-dialogue-selected'));if(memoryChoice?.isConnected)dismiss();}
  if(!preview.memories?.length&&!preview.memory_error){await create(false);return;}
  const body=modal('新對話將使用這些記憶');body.append(make('p','notice','下次送出時，這些筆記會傳給所選助理。此次對話固定使用這份快照，之後修改記憶不會改動它。'));
  for(const m of preview.memories){const card=make('article','card');card.append(make('h3','',m.title),make('p','plain-text',m.text));body.append(card);}
  if(preview.memory_error)body.append(make('p','error',preview.memory_error+'；本次可不使用記憶開始。'));const line=make('label','check-field'),use=make('input');use.type='checkbox';use.checked=!preview.memory_error;use.disabled=!!preview.memory_error;use.id='chat-use-memory';memoryChoice=use;line.append(use,document.createTextNode('在此對話使用以上記憶'));body.append(line);
  const cancel=btn('取消',()=>{dismiss();$('dialogue-assistant').value=D.assistant;});actions(cancel,btn('開始新對話',()=>create(use.checked),'button primary'));cancel.focus();
 }catch(e){error(e.message);$('dialogue-assistant').value=D.assistant;}
}
async function send(){if(D.busy||D.composing||document.body.inert)return;const text=$('dialogue-input').value;if(!text.trim()&&!window.qaWorkspaceHasAnswers?.())return;if(text.length>4000){error('請將需求縮短至 4,000 字以內。');return;}if(!D.thread){error('請等待離線對話準備完成。');return;}const id=D.thread.id,generation=D.generation;D.busy=true;try{await flushView(true);}catch(e){D.busy=false;error(e.message);return;}$('dialogue-stop').hidden=false;$('dialogue-send').disabled=true;try{const rid=requestId();const state=await (window.qaWorkspaceSend?window.qaWorkspaceSend(id,text,rid):api('dialogue_send',{id,text,request_id:rid}));if(generation!==D.generation||D.thread?.id!==id)return;if($('dialogue-input').value===text){$('dialogue-input').value='';resize();}paint(state);await flushView(true);}catch(e){if(generation===D.generation){try{paint(await api('dialogue_state',{id}));}catch{}error(e.message);}}finally{if(generation===D.generation){D.busy=false;$('dialogue-stop').hidden=true;if(!document.body.inert)$('dialogue-send').disabled=!!D.thread?.read_only||!!(D.thread?.request&&D.thread.request.state!=='completed');}}}

function paintRecovery(thread){
 if(!D.busy)$('dialogue-send').disabled=!!thread.read_only||!!(thread.request&&thread.request.state!=='completed');if(thread.read_only){const note=make('div','notice');note.append(make('p','','原連線版本已變更，這份對話保留閱讀。請選取內容後整理接續，或另開對話；不會自動改送新助理。'),btn('建立接續對話',()=>continueConversation(thread)));$('dialogue-result').append(note);}
 const r=thread.request;if(!r||r.state==='completed')return;
 const card=make('div','workflow-card');card.dataset.tone='attention';
 card.append(make('h3','',thread.busy?'原請求仍在處理':'上一筆對話尚未完成'),make('p','',r.retry_unsent?'此筆請求尚未送出。修正設定後，可明確重新送出原內容。':'已完成的對話仍保留。先檢查原請求；可取回時沿用原識別，不重新送出。'));
 if(r.error_stage){const stages={preflight:'本機設定',thread_create:'建立遠端對話',message_create:'送出訊息',run_create:'啟動助理',run_poll:'等待助理',messages_read:'讀取回覆',tool_call:'搜尋工具',tool_submit:'提交搜尋結果'};card.append(make('p','muted','失敗階段：'+(stages[r.error_stage]||'服務請求')+(r.error_http_status?' · HTTP '+r.error_http_status:'')+(r.error_provider_code?' · '+r.error_provider_code:'')));}
 if(r.pending_text){const d=make('details');d.append(make('summary','','查看尚未完成的內容'),make('p','plain-text',r.pending_text));card.append(d);}
 const labels={completed:'結果已可取回',polling:'遠端仍在處理',failed:'遠端執行失敗',cancelled:'已取消',unsupported:'無法恢復此服務',unknown:'狀態不明',tools_blocked:'此聊天需要尚未開放的工具',run_outcome_unknown:'送出狀態不明，不可重送',message_outcome_unknown:'訊息寫入狀態不明，不可重送',thread_outcome_unknown:'建立對話狀態不明，不可重送'};
 if(r.remote_state&&!r.retry_unsent)card.append(make('p','muted',labels[r.remote_state]||'目前無法確認結果；可另開對話。'));
 const row=make('div','card-actions');
 row.append(btn('檢查原請求',()=>recoverAction(thread.id,false)),btn('另開對話保留內容',()=>forkPreview(thread)));
 if(r.recoverable)row.prepend(btn('取回原回覆',()=>recoverAction(thread.id,true),'button primary'));
 if(r.retry_unsent)row.prepend(btn('重試未送出',()=>recoverAction(thread.id,'retry',r.id),'button primary'));
 if(thread.busy)row.querySelectorAll('button').forEach(b=>b.disabled=true);
 if(thread.company){const diagnostic=btn('查看診斷',()=>window.qaDiagnosticsUI.open({thread_id:thread.id}));diagnostic.dataset.diagnosticAction='open-dialogue';row.append(diagnostic);}
 card.append(row);$('dialogue-result').prepend(card);
}
async function recoverAction(id,recover,requestId){
 if(D.busy)return;D.busy=true;$('dialogue-send').disabled=true;$('dialogue-stop').hidden=false;status(recover==='retry'?'正在重新送出原內容…':recover?'正在取回原回覆…':'正在檢查原請求…');
 const before=$('dialogue-input').value;
 try{const state=await api(recover==='retry'?'dialogue_retry_unsent':recover?'dialogue_recover':'dialogue_inspect',{id,...(recover==='retry'?{request_id:requestId}:{})});if(D.thread?.id===id){if(recover&&state.request?.state==='completed'&&before===D.thread.request?.pending_text&&$('dialogue-input').value===before){$('dialogue-input').value='';resize();}paint(state);}}
 catch(e){try{if(D.thread?.id===id)paint(await api('dialogue_state',{id}));}catch{}error(e.message);}
 finally{D.busy=false;$('dialogue-send').disabled=!!D.thread?.read_only||!!(D.thread?.request&&D.thread.request.state!=='completed');$('dialogue-stop').hidden=true;}
}
async function forkPreview(thread){
 const catalog=await api('dialogue_catalog');if(D.thread?.id!==thread.id)return;
 D.catalog=catalog;const select=$('dialogue-assistant');select.replaceChildren();catalog.assistants.forEach(a=>{const option=make('option','',a.name);option.value=a.id;select.append(option);});select.value=thread.assistant_id;
 const prefix=thread.assistant_id.startsWith('company:')?thread.assistant_id.split(':').slice(0,2).join(':')+':':null;
 const target=catalog.assistants.find(a=>a.id===thread.assistant_id)||catalog.assistants.find(a=>prefix&&a.id.startsWith(prefix));
 const body=modal('另開對話 · 原對話保留');body.append(make('p','notice','這只準備新對話與尚未完成的草稿，不會自動送出。原請求可能仍在服務端執行。'));
 const destination=field(body,'新對話目的助理（請核對連線版本）',target?.id||'','text',[{value:'',label:'請選擇助理'},...catalog.assistants.map(a=>({value:a.id,label:a.name+' · '+a.id}))]);
 if(target?.id!==thread.assistant_id)body.append(make('p','notice','原連線已失效。確認後僅建立選定助理的新對話，不恢復舊請求；再次送出才會使用新連線。'));
 const row=make('label','check-field'),include=make('input');include.type='checkbox';row.append(include,document.createTextNode('一併帶入已完成的對話（下次送出時傳給選定助理）'));body.append(row);
 const detail=make('details');detail.append(make('summary','','檢視將帶入的歷史'),make('div','plain-text',(thread.messages||[]).map(m=>(m.role==='user'?'你':'助理')+'：'+m.text).join('\n\n')));body.append(detail);
 const cancel=btn('取消',dismiss);actions(cancel,btn('建立新對話',async()=>{if(!destination.value)throw Error('請選擇新對話的目的助理。');const t=await api('dialogue_fork',{id:thread.id,assistant_id:destination.value,include_history:include.checked});++D.generation;dismiss();paint(t,true);$('dialogue-input').value=t.draft_text||'';resize();status('已準備草稿，尚未送出。');},'button primary'));cancel.focus();
}
async function deleteDialogue(kind,ids){
 const p=await api('dialogue_delete_preview',{kind,ids}),body=modal('永久刪除 · 請確認');
 body.append(make('p','notice','將移除選定本機內容，應用無法復原。服務端歷史、獨立工作、排程及備份保留。'),make('p','plain-text',p.items.map(x=>x.title).join('\n')));
 const names={threads:'對話',messages:'訊息',turns:'往返',task_drafts:'任務草稿',requests:'請求紀錄',remote_cache:'本機連線快取'};
 body.append(make('p','muted',Object.entries(p.counts).map(([k,v])=>(names[k]||k)+' '+v).join(' · ')));
 const cancel=btn('取消',dismiss);actions(cancel,btn('永久刪除',async()=>{await api('dialogue_delete_confirm',{token:p.token});dismiss();if(kind==='threads'&&ids.includes(D.thread?.id)){D.thread=null;const kept=await api('dialogue_history');if(kept.length)await openThread(kept[0].id);else await start();}else if(D.thread)paint(await api('dialogue_state',{id:D.thread.id}));await refreshRecent();status('選定資料已刪除。');},'button danger'));cancel.focus();
}
document.addEventListener('qa-dialogue-open',event=>openThread(event.detail.id).catch(e=>error(e.message)));
async function history(){
 if(D.busy){error('請先等待目前請求結束。');return;}
 const rows=await api('dialogue_history'),body=modal('對話紀錄');
 const search=field(body,'搜尋對話',''),list=make('div','stack'),selected=new Set();body.append(list);
 function draw(){list.replaceChildren();const shown=rows.filter(r=>(r.title||r.id).toLowerCase().includes(search.value.toLowerCase()));for(const row of shown){const card=make('div','card card-actions'),check=make('input');check.type='checkbox';check.checked=selected.has(row.id);check.setAttribute('aria-label','選取 '+(row.title||'對話'));check.onchange=()=>check.checked?selected.add(row.id):selected.delete(row.id);card.append(check,btn((row.mode==='task'?'草稿 · ':'聊天 · ')+(row.title||row.id),async()=>{await openThread(row.id);dismiss();}),btn('刪除',()=>deleteDialogue('threads',[row.id])));list.append(card);}if(!shown.length)list.append(make('p','muted','沒有符合的對話。'));}
 search.addEventListener('input',()=>{selected.clear();draw();});draw();actions(btn('關閉',dismiss),btn('全選搜尋結果',()=>{rows.filter(r=>(r.title||r.id).toLowerCase().includes(search.value.toLowerCase())).forEach(r=>selected.add(r.id));draw();}),btn('刪除選取',()=>{if(!selected.size)throw Error('請先選取對話。');return deleteDialogue('threads',[...selected]);},'button danger'));
}

function draftLines(d){const s=d.schedule||{},frequency={daily:'每日',weekly:'每週',once:'單次'}[s.frequency]||s.frequency;const day=s.frequency==='weekly'?' 星期'+['一','二','三','四','五','六','日'][s.weekday]:s.frequency==='once'?' '+s.date:'';return [['目標',d.target],['資料來源',d.source],['任務類型',d.task_type],['執行時間',frequency+day+' '+(s.time_hhmm||'')+'（台北時間）']];}
async function preview(thread){const id=thread.id,p=await api('dialogue_preview',{id,revision:thread.revision});if(D.thread?.id!==id)return;const body=modal('核對任務 · 儲存前預覽');const note=make('p','notice','確認後只儲存任務草稿，維持未啟用；不會執行查詢或呼叫AI 助理。');note.dataset.tone='attention';body.append(note);const list=make('div','dialogue-preview');draftLines(p.draft).forEach(([label,value])=>{const row=make('div','field');row.append(make('label','',label),make('div','plain-text',value));list.append(row);});body.append(list,make('p','muted','助理：'+p.assistant_id));const cancel=btn('取消',async()=>{await api('dialogue_cancel',{id});dismiss();});actions(cancel,btn('修改內容',()=>edit(thread)),btn('確認儲存（不啟用）',async()=>{await api('dialogue_confirm',{id,token:p.token});const current=await api('dialogue_state',{id});dismiss();if(D.thread?.id===id)paint(current);},'button primary'));cancel.focus();}
function edit(thread){const body=modal('修改任務內容');body.append(make('p','notice','修改後需重新預覽；原確認不會沿用。'));const d=thread.answers||{},s=d.schedule||{};const target=field(body,'目標',d.target),source=field(body,'資料來源',d.source),type=field(body,'任務類型',d.task_type,'text',D.catalog.task_types),frequency=field(body,'頻率',s.frequency||'daily','text',[{value:'daily',label:'每日'},{value:'weekly',label:'每週'},{value:'once',label:'單次'}]),time=field(body,'台北時間',s.time_hhmm||'08:00','time'),weekday=field(body,'星期',String(s.weekday??0),'text',['一','二','三','四','五','六','日'].map((v,i)=>({value:String(i),label:'星期'+v}))),date=field(body,'日期',s.date||'','date');function visibility(){weekday.parentElement.hidden=frequency.value!=='weekly';date.parentElement.hidden=frequency.value!=='once';}frequency.addEventListener('change',visibility);visibility();actions(btn('取消',dismiss),btn('保存修改並預覽',async()=>{const draft={target:target.value,source:source.value,task_type:type.value,schedule:{frequency:frequency.value,time_hhmm:time.value,weekday:frequency.value==='weekly'?Number(weekday.value):null,date:frequency.value==='once'?date.value:null}};const updated=await api('dialogue_edit',{id:thread.id,revision:thread.revision,draft});if(D.thread?.id===thread.id)paint(updated);await preview(updated);},'button primary'));}
async function saved(){const rows=await api('dialogue_saved');const body=modal('任務草稿 · 未啟用');body.append(make('p','notice','所有任務均未啟用；這份清單不會派發工作。'));if(!rows.length)body.append(make('p','muted','尚未保存任務。'));for(const row of rows){const card=make('div','card');card.append(make('h3','',row.body?.target||row.id),make('span','pill','未啟用'),make('p','muted','編號：'+row.id));draftLines(row.body||{}).forEach(([k,v])=>card.append(make('p','plain-text',k+'：'+v)));card.append(btn('刪除草稿',()=>deleteDialogue('task_drafts',[row.id])));body.append(card);}actions(btn('關閉',dismiss));}
async function refreshCatalog(){D.catalog=await api('dialogue_catalog');const select=$('dialogue-assistant'),old=D.assistant;select.replaceChildren();for(const a of D.catalog.assistants){const option=make('option','',a.name);option.value=a.id;select.append(option);}if(D.catalog.assistants.some(a=>a.id===old))select.value=old;else if(D.thread){const archived=make('option','','原助理版本 · 唯讀');archived.value=old;select.append(archived);select.value=old;}return select.value;}
async function init(){D.ready=true;try{D.assistant=await refreshCatalog();const rows=await api('dialogue_history');if(rows.length)await openThread(rows[0].id);else await start(D.mode,D.assistant);await refreshRecent();}catch(e){error(e.message);}finally{document.dispatchEvent(new Event('qa-dialogue-ready'));}}
$('dialogue-stop').addEventListener('click',async()=>{if(!D.thread)return;try{await api('dialogue_stop',{id:D.thread.id});status('已請求取消；遠端是否停止需另行確認。');}catch(e){error(e.message);}});$('dialogue-send').addEventListener('click',send);$('dialogue-input').addEventListener('input',()=>{resize();queueSave();});$('dialogue-scroll').addEventListener('scroll',queueSave);$('dialogue-input').addEventListener('compositionstart',()=>D.composing=true);$('dialogue-input').addEventListener('compositionend',()=>setTimeout(()=>D.composing=false,0));$('dialogue-input').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&!D.composing&&e.keyCode!==229){e.preventDefault();if(!e.repeat)send();}});
// Returning from manual work must preserve the current auto thread and its draft.
window.qaReturnToDialogue=async()=>{
 if(!$('dialogue-page').classList.contains('agent-mode'))return true;
 if(!await window.qaAgentBeforeChat())return false;
 if(D.thread)await window.qaWorkspacePaint?.({id:D.thread.id});
 resize();
 return true;
};
$('dialogue-chat-mode').addEventListener('click',async()=>{if(D.mode==='task')await start('chat');else await window.qaReturnToDialogue();});$('dialogue-task-mode').addEventListener('click',async()=>{if(D.mode!=='task')start('task');else await window.qaAgentBeforeChat?.();});$('dialogue-assistant').addEventListener('change',()=>start(D.mode,$('dialogue-assistant').value));$('dialogue-saved').addEventListener('click',()=>saved().catch(e=>error(e.message)));document.addEventListener('qa-dialogue-new',()=>start());
$('dialogue-company').addEventListener('click',()=>document.dispatchEvent(new Event('qa-activation-open')));
$('dialogue-plan').addEventListener('click',()=>document.dispatchEvent(new CustomEvent('qa-plan-entry')));
document.addEventListener('qa-dialogue-enter',()=>{if(D.ready)refreshCatalog().then(refreshRecent).catch(e=>error(e.message));});
$('dialogue-history').addEventListener('click',()=>history().catch(e=>error(e.message)));
document.addEventListener('qa-dialogue-test',async e=>{
 if(D.busy){error('請先等待目前請求結束，再試另一位助理。');return;}
 try{D.catalog=await api('dialogue_catalog');const select=$('dialogue-assistant');select.replaceChildren();D.catalog.assistants.forEach(a=>{const o=make('option','',a.name);o.value=a.id;select.append(o);});const id=e.detail.assistant;if(!D.catalog.assistants.some(a=>a.id===id))throw Error('此助理尚未啟用或連線版本已變更，請檢查設定。');await start('chat',id);if(D.assistant!==id)return;$('dialogue-input').value='這是合成連線測試，請記住測試代號 ALPHA，只回答已收到。不要使用工具。';resize();status('已準備測試草稿，按送出才會呼叫所選助理。接著追問「測試代號是什麼？」再問「請再確認一次」。');}
 catch(e){error(e.message);}
});
let viewTimer=null,viewChain=Promise.resolve(),recentRows=[],recentFolders=[],recentCollapsed=false,recentPreferenceLoaded=false,selectedText='';
function viewSnapshot(){clearTimeout(viewTimer);if(!D.thread)return null;return {id:D.thread.id,text:$('dialogue-input').value,scroll:Math.max(0,$('dialogue-scroll').scrollTop),revision:D.thread.view_revision||0};}
function queueSave(){clearTimeout(viewTimer);viewTimer=setTimeout(()=>flushView().catch(e=>error('草稿保存失敗：'+e.message)),1000);}
async function flushView(force=false){
 clearTimeout(viewTimer);if(!D.thread||(!force&&D.busy))return;
 const id=D.thread.id,text=$('dialogue-input').value,scroll=Math.max(0,$('dialogue-scroll').scrollTop);
 viewChain=viewChain.catch(()=>{}).then(async()=>{if(D.thread?.id!==id)return;const r=await api('dialogue_view_save',{id,text,scroll,revision:D.thread.view_revision||0});if(D.thread?.id===id){D.thread.view_revision=r.revision;D.thread.draft_text=text;D.thread.scroll=scroll;}});return viewChain;
}
async function openThread(id){
 if(window.qaAgentBeforeChat&&!await window.qaAgentBeforeChat())return;
 if(D.busy)throw Error('請先等待目前請求結束，再切換對話。');await flushView();const t=await api('dialogue_state',{id});++D.generation;await refreshCatalog();paint(t,true);
 document.dispatchEvent(new Event('qa-dialogue-selected'));
 document.dispatchEvent(new CustomEvent('qa-navigate',{detail:'dialogue'}));
}
async function refreshRecent(){if(!D.ready)return;const [rows,folders]=await Promise.all([api('dialogue_history'),api('dialogue_folders')]);recentRows=rows;recentFolders=folders;if(!recentPreferenceLoaded){const preference=await api('dialogue_recent_preference');recentCollapsed=preference.collapsed;recentPreferenceLoaded=true;}drawRecent();}
function drawRecent(){
 const advanced=document.body.dataset.page==='chat';$('new-dialogue-folder').hidden=advanced;$('recent-toggle').hidden=advanced;
 const root=$('recent-chats');root.hidden=!advanced&&recentCollapsed;$('recent-search').hidden=advanced||recentCollapsed;if(advanced)return;
 $('recent-toggle').textContent=(recentCollapsed?'▸ ':'▾ ')+'最近對話';$('recent-toggle').setAttribute('aria-expanded',String(!recentCollapsed));
 const scroll=root.scrollTop;root.replaceChildren();const term=$('recent-search').value.trim().toLocaleLowerCase(),shown=recentRows.filter(r=>(r.title||r.id).toLocaleLowerCase().includes(term));
 function addRow(parent,row){const wrap=make('div','recent-row');wrap.dataset.dialogueId=row.id;const title=btn((row.pinned?'◆ ':'')+(row.title||'新對話'),()=>openThread(row.id),'recent-item'+(D.thread?.id===row.id?' active':''));title.title=(row.title||'新對話')+(row.title_source==='auto'?' · 依第一則訊息自動命名':'');const menu=btn('⋯',()=>threadMenu(row),'icon-button');menu.setAttribute('aria-label','管理對話 '+(row.title||'新對話'));wrap.append(title,menu);parent.append(wrap);}
 for(const folder of recentFolders){const rows=shown.filter(r=>r.folder_id===folder.id);if(term&&!rows.length)continue;const group=make('section','dialogue-folder');group.dataset.folderId=folder.id;const head=make('div','folder-heading'),open=!!term||!folder.collapsed,toggle=btn((open?'▾ ':'▸ ')+folder.name+' · '+rows.length,async()=>{await api('dialogue_folder_update',{folder_id:folder.id,revision:folder.revision,collapsed:!folder.collapsed});await refreshRecent();},'folder-toggle');toggle.title=folder.name;toggle.setAttribute('aria-expanded',String(open));if(term)toggle.disabled=true;const menu=btn('⋯',()=>folderMenu(folder),'icon-button');menu.setAttribute('aria-label','管理資料夾 '+folder.name);head.append(toggle,menu);group.append(head);const content=make('div','folder-content');content.hidden=!open;for(const row of rows)addRow(content,row);if(!rows.length)content.append(make('p','muted recent-empty','尚無對話'));group.append(content);root.append(group);}
 const unfiled=shown.filter(r=>!r.folder_id||!recentFolders.some(f=>f.id===r.folder_id));if(unfiled.length){if(recentFolders.length)root.append(make('div','folder-unfiled','未分類'));for(const row of unfiled)addRow(root,row);}
 if(!shown.length&&term)root.append(make('p','muted recent-empty','沒有符合的對話'));else if(!recentRows.length&&!recentFolders.length)root.append(make('p','muted recent-empty','開始一段新對話。'));root.scrollTop=scroll;
}
function threadMenu(row){const body=modal('管理這段對話'),name=field(body,'對話名稱',row.title||'');name.maxLength=120;body.append(make('p','muted',(row.title_source==='auto'?'目前依第一則訊息在本機自動命名。':'目前使用自訂名稱。')+'改名、置頂或移動不呼叫模型，也不更換助理。'));const folder=field(body,'資料夾',row.folder_id||'','text',[{value:'',label:'未分類'},...recentFolders.map(f=>({value:f.id,label:f.name}))]);body.append(btn('移至選定資料夾',async()=>{await api('dialogue_folder_move',{thread_id:row.id,folder_id:folder.value||null});await refreshRecent();dismiss();}));actions(btn('關閉',dismiss),btn('恢復自動命名',async()=>{await api('dialogue_rename',{id:row.id,title:''});await refreshRecent();dismiss();}),btn(row.pinned?'取消置頂':'置頂',async()=>{await api('dialogue_pin',{id:row.id,pinned:!row.pinned});await refreshRecent();dismiss();}),btn('刪除',()=>deleteDialogue('threads',[row.id]),'button danger'),btn('保存名稱',async()=>{await api('dialogue_rename',{id:row.id,title:name.value});await refreshRecent();dismiss();},'button primary'));}
function folderMenu(folder=null){const body=modal(folder?'管理資料夾':'新增資料夾'),name=field(body,'資料夾名稱',folder?.name||'');name.maxLength=60;body.append(make('p','muted','資料夾只整理本機對話，不改變助理、遠端上下文或記憶。'));const controls=[btn('取消',dismiss)];if(folder)controls.push(btn('刪除資料夾',()=>{const confirm=modal('刪除資料夾 · 對話保留');confirm.append(make('p','notice','只刪除「'+folder.name+'」資料夾，裡面的對話會移到未分類，訊息與草稿完整保留。'));const cancel=btn('取消',dismiss);actions(cancel,btn('確認刪除資料夾',async()=>{await api('dialogue_folder_delete',{folder_id:folder.id,revision:folder.revision});await refreshRecent();dismiss();},'button danger'));cancel.focus();},'button danger'));controls.push(btn(folder?'保存資料夾名稱':'建立資料夾',async()=>{if(!name.value.trim())throw Error('請填寫資料夾名稱。');await api(folder?'dialogue_folder_update':'dialogue_folder_create',folder?{folder_id:folder.id,revision:folder.revision,name:name.value}:{name:name.value});await refreshRecent();dismiss();},'button primary'));actions(...controls);name.focus();}
function paintMemory(thread){const node=$('dialogue-memory-status');node.replaceChildren();const memories=thread.memory_snapshot||[];if(memories.length){const detail=make('details');detail.append(make('summary','',`此對話使用 ${memories.length} 份記憶 · 固定快照`));for(const m of memories)detail.append(make('h4','',m.title),make('p','plain-text',m.text));detail.append(make('p','muted','內容會隨此對話傳給助理。後續修改或刪除記憶不會撤回此快照。'));node.append(detail);}else node.append(make('small','muted','此對話未使用長期記憶'));if(thread.source_thread_id)node.append(thread.source_deleted?make('span','muted',' · 來源對話已刪除'):btn('查看原對話',()=>openThread(thread.source_thread_id),'button quiet'));}
function selected(){const sel=window.getSelection();return sel?.rangeCount&&$('dialogue-messages').contains(sel.anchorNode)&&$('dialogue-messages').contains(sel.focusNode)?sel.toString():'';}
document.addEventListener('selectionchange',()=>{const text=selected();if(text)selectedText=text;$('dialogue-selection-tools').hidden=!text;});
$('dialogue-remember').onmousedown=event=>event.preventDefault();$('dialogue-continue').onmousedown=event=>event.preventDefault();
$('dialogue-remember').onclick=()=>{if(!selectedText||!D.thread)return;document.dispatchEvent(new CustomEvent('qa-memory-create',{detail:{text:selectedText,assistant_id:D.thread.assistant_id,source_thread_id:D.thread.id}}));};
$('dialogue-continue').onclick=()=>continueConversation(D.thread,selectedText).catch(e=>error(e.message));
async function continueConversation(thread,selection=''){
 await flushView();await refreshCatalog();const body=modal('整理後接續 · 原對話完整保留');
 body.append(make('p','notice','選取需要的原文，再明確要求助理整理。摘要可修改；確認後只建立新草稿，不自動送出。'));
 const target=field(body,'接續目的助理',D.catalog.assistants.some(a=>a.id===thread.assistant_id)?thread.assistant_id:D.catalog.assistants[0]?.id||'','text',D.catalog.assistants.map(a=>({value:a.id,label:a.name})));
 const input=field(body,'需要接續的原對話內容',selection,'textarea');input.rows=8;input.maxLength=12000;
 if(!selection)body.append(make('p','muted','請在下方複製需要的原文到上方欄位，或關閉後直接在對話中選取。'));
 const source=make('details');source.append(make('summary','','查看原對話'),make('div','plain-text',(thread.messages||[]).map(m=>m.text).join('\n\n')));body.append(source);
 const result=field(body,'可編輯的接續摘要','','textarea');result.rows=7;result.maxLength=4000;const note=make('p','muted');body.append(note);
 const generate=btn('請助理整理選取內容（一次請求）',async()=>{if(!input.value.trim())throw Error('請先選取需要接續的原文。');const r=await api('continuation_summary',{id:thread.id,text:input.value,assistant_id:target.value,consent:true});result.value=r.text;note.textContent=r.notice||'請核對摘要，保留必要限制與來源。';});
 actions(btn('取消',dismiss),generate,btn('預覽接續草稿',async()=>{const p=await api('continuation_preview',{id:thread.id,assistant_id:target.value,text:result.value});const view=modal('確認建立接續對話');view.append(make('p','plain-text',p.text),make('p','notice','新對話不沿用原遠端 thread，不自動加入記憶，也不立即送出。'));const cancel=btn('取消',dismiss);actions(cancel,btn('建立接續對話',async()=>{const t=await api('continuation_confirm',{token:p.token});++D.generation;paint(t,true);dismiss();status('接續草稿已準備，按送出才會呼叫助理。');},'button primary'));cancel.focus();},'button primary'));
}
$('recent-search').addEventListener('input',drawRecent);
$('new-dialogue-folder').addEventListener('click',()=>folderMenu());
$('recent-toggle').addEventListener('click',async()=>{const toggle=$('recent-toggle');if(toggle.disabled)return;toggle.disabled=true;recentCollapsed=!recentCollapsed;drawRecent();try{const result=await api('dialogue_recent_preference',{collapsed:recentCollapsed});if(result.saved===false)error('本次收合已套用，但偏好未保存；下次開啟可能恢復原設定。');}catch(e){error('本次收合已套用，但偏好未保存：'+e.message);}finally{toggle.disabled=false;}});
document.addEventListener('qa-sidebar-mode',()=>{drawRecent();if(D.ready&&!D.busy)flushView().catch(e=>error(e.message));});
document.addEventListener('qa-dialogue-catalog-refresh',()=>refreshCatalog().catch(e=>error(e.message)));
document.addEventListener('qa-dialogue-activate',async event=>{try{await refreshCatalog();await start('chat',event.detail.assistant_id);}catch(e){error(e.message);}});
window.qaDialogueFlush=()=>flushView(true);
window.qaDialogueViewSnapshot=viewSnapshot;
window.qaDialogueViewSaved=value=>{if(D.thread?.id===value.id)D.thread.view_revision=Math.max(D.thread.view_revision||0,value.revision);};
// Work cards use a separate explicit service; never turn their output into chat history.
window.qaDialogueContext=()=>({id:D.thread?.id,assistant_id:D.assistant,busy:D.busy,blocked:!!D.thread?.read_only||!!(D.thread?.request&&D.thread.request.state!=='completed'),mode:D.mode});
window.qaDialogueOpen=openThread;window.qaDialoguePaint=paint;window.qaDialogueNew=()=>start();

window.addEventListener('pywebviewready',init);
})();
