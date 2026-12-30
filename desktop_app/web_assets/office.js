(() => {
'use strict';
const U=window.qaSkillUI, e=U.el, $=id=>document.getElementById(id);
const kinds={
 table:['Excel 報表','對照數值、找出異常','本期表格','上期表格','貼上含欄名的 Excel 範圍，或匯入 CSV、TSV、XLSX。','料號\t數量\t狀態\nA01\t125\t待驗'],
 meeting:['會議紀錄','整理決議、追蹤待辦','本次紀錄','上次紀錄','一行一項，以「決議」「待辦」「風險」開頭。可附負責人及期限。','決議：試產改到週五\n待辦：補驗證｜王怡君｜2027-01-10'],
 spec:['規格比對','找出條款與版本差異','本版規格','前版規格','每行貼一個「項目：內容」，兩版使用相同項目名稱。','送樣數量：80 件\n允收率：98%']
};
const panel=e('section','office'), picker=e('div','office-picker'), editor=e('div'), archive=e('details','office-box');
panel.id='office-panel';
const drafts=new Map(), tabs=new Map();
let kind='table', catalog, busy=false, refreshing=null;
function row(...children){const line=e('div','office-line');line.append(...children);return line;}
function note(text){return e('span','office-note',text);}
function btn(label,run,id='',cls='button'){
 const b=e('button',cls,label);b.type='button';if(id)b.id='office-'+id;
 b.onclick=async()=>{
  if(busy||b.matches(':disabled')||!b.isConnected||document.body.inert)return;
  busy=true;panel.inert=true;b.setAttribute('aria-busy','true');
  try{if(refreshing)await refreshing;if(b.isConnected)await run();}catch(err){
   if($('modal').open&&$('modal').contains(b)){
    const body=$('modal-body');body.querySelector('.office-failure')?.remove();
    const error=e('p','error office-failure',err.message);error.setAttribute('role','alert');body.append(error);error.scrollIntoView({block:'nearest'});
   }else U.notify(err.message,true);
  }
  finally{busy=false;panel.inert=false;b.removeAttribute('aria-busy');}
 };
 return b;
}
function field(parent,key,label,value='',type='text',placeholder=''){
 const n=U.field(parent,label,value,type);n.id='office-'+key;n.previousElementSibling.htmlFor=n.id;
 n.placeholder=placeholder;n.autocomplete='off';return n;
}
function confirm(title,text,action,run,id='discard'){
 const body=U.modal(title);body.append(e('p','plain-text',text));
 const cancel=btn('取消',U.closeModal);
 U.modalButtons(cancel,btn(action,()=>{U.closeModal();return run();},id,'button danger'));
 cancel.focus();
}
function guard(d,run){
 if(!d?.dirty())return run();
 confirm('取代未保存的內容？','「'+kinds[d.kind][0]+'」有未保存的輸入、改稿或待辦選擇。繼續後會取代這份草稿，其他流程保留。','放棄草稿並繼續',run);
}
function select(key,draft){
 kind=key;
 for(const [name,b] of tabs)b.setAttribute('aria-pressed',String(name===kind));
 panel.classList.toggle('is-brief',key==='brief');
 if(key==='brief'){editor.replaceChildren(brief.node);return;}
 if(draft||!drafts.has(key))drafts.set(key,draft||build({kind:key}));
 editor.replaceChildren(drafts.get(key).node);
}
function reveal(node){if(node.isConnected&&document.body.dataset.page==='work')node.scrollIntoView({block:'start'});}
function start(form,record){
 const d=build(form,record);select(form.kind,d);archive.open=false;
 reveal(record?d.output:d.node);return d;
}
function build(form,record){
 const key=form.kind, cfg=kinds[key], node=e('div'), input=e('section','office-box'), output=e('div');
 const d={kind:key,node,output,fields:{},warnings:{prior:form.source_warnings||[]},
  dirty:()=>!!(d.sourceDirty||d.edited||d.todoDirty),sourceDirty:!record&&!!form.previous};
 d.mark=()=>{
  window.qaOrderExitConfirmed=false;
  tabs.get(key).classList.toggle('is-dirty',d.dirty());
 };
 const example=btn('試做範例',()=>guard(d,async()=>{
  await load();
  const sample=catalog.examples[key];
  const preview=await U.call('office_analyze',{form:sample});
  const fresh=start(sample);fresh.sourceDirty=true;show(fresh,preview);
 }),'example');
 input.append(row(e('h3','','來源資料'),btn('清空重填',()=>guard(d,()=>start({kind:key})),'clear','button quiet'),example));
 input.append(note(cfg[4]+' 每份最多 10 萬字，單檔上限 3 MiB。'));
 const settings=e('div','office-settings'+(key==='table'?' table-settings':''));
 d.fields.title=field(settings,'title','流程名稱',form.title,'text',cfg[0]);
 if(key==='table'){
  for(const [name,label,hint] of [['key','比對主鍵','預設首個共同欄'],['metric','數值欄','自動辨識'],['threshold','變動門檻（含）','絕對差額']]){
   d.fields[name]=field(settings,name,label,form[name],'text',hint);
  }
 }
 input.append(settings);
 const sources=e('div','office-pair'), warnings=e('div','office-note');
 const renderWarnings=()=>{warnings.textContent=[...new Set(Object.values(d.warnings).flat())].join(' · ');};
 renderWarnings();
 function invalidate(){
  d.sourceDirty=true;d.mark();
  if(d.preview){
   d.preview.disabled=true;
   status.textContent='來源已變更，請重新核對。下方保留舊稿供查看。';
  }
 }
 for(const [name,label] of [['current',cfg[2]],['previous',cfg[3]+'（選填）']]){
  const n=field(sources,name,label,form[name],'textarea',name==='current'?cfg[5]:'留空可單獨整理本期內容');
  d.fields[name]=n;n.rows=5;n.spellcheck=false;
  const importBtn=btn('匯入檔案',async()=>{
   const data=await U.call('office_import');
   if(data.cancelled)return;
   const apply=()=>{n.value=data.text;d.warnings[name]=data.warnings;renderWarnings();invalidate();};
   if(n.value)confirm('取代'+label+'？','此欄已有內容。匯入後會以選取檔案的文字取代原內容。','取代此欄',apply,'replace');
   else apply();
  },'import-'+name,'button quiet');
  importBtn.title='CSV、TSV、XLSX、TXT、MD、DOCX';
  n.before(row(n.previousElementSibling,importBtn));
 }
 input.addEventListener('input',invalidate);
 const status=note('僅在本機整理，不上傳或寄信。');
 const analyze=async()=>{
  const data={kind:key,key:'',metric:'',threshold:'',source_warnings:[...new Set(Object.values(d.warnings).flat())]};
  for(const [name,n] of Object.entries(d.fields))data[name]=n.value;
  const response=await U.call('office_analyze',{form:data});
  d.sourceDirty=true;status.textContent='核對完成，請確認下方明細。';show(d,response);
 };
 const review=btn('本機核對',()=>d.edited||d.todoDirty?
  confirm('重新核對？','將依目前來源重做預覽，取代編輯過的稿件與未加入的待辦選擇。','重新核對',analyze):analyze(),'analyze','button primary');
 input.append(sources,warnings,row(status,review));node.append(input,output);d.mark();
 if(record)show(d,record,false);
 return d;
}

function searchControl(id,hint,run){
 const input=e('input','office-search');
 input.id='office-'+id;input.type='search';input.placeholder=hint;input.setAttribute('aria-label',hint);
 input.oninput=()=>run(input.value.trim().toLowerCase());
 return input;
}
function details(result,kind){
 const box=e('section','office-box'), wrap=e('div','office-table'), table=e('table');
 table.id='office-details';
 const header=table.createTHead().insertRow(),body=table.createTBody();
 for(const name of result.headers)header.append(e('th','',name));
 const count=note(''),size=50;
 let page=0, rows=result.rows, query='', focus=false;
 const back=btn('上一頁',()=>paint(page-1)),next=btn('下一頁',()=>paint(page+1));
 function paint(p){
  page=p;const start=p*size, end=Math.min(rows.length,start+size);
  body.replaceChildren();
  for(const cells of rows.slice(start,end)){
   const tr=body.insertRow();
   for(const text of cells)tr.append(e('td','',String(text)));
  }
  back.disabled=!page;next.disabled=end>=rows.length;
  count.textContent=(end?(start+1)+'–'+end+' / ':'')+rows.length+' 筆'+(query||focus?'（只篩選畫面，匯出含全部明細）':'');
  if(!end){const cell=body.insertRow().insertCell();cell.colSpan=result.headers.length;cell.textContent='沒有符合的明細。';}
  wrap.scrollTop=0;
 }
 const filters={
  table:['達門檻或待確認',r=>!!r[5]],meeting:['待辦與風險',r=>['待辦','前次待辦','風險'].includes(r[0])],
  spec:['數字或期限',r=>!!r[1]]
 };
 const [label,match]=filters[kind];
 const only=btn(label,()=>{focus=!focus;filter();},'filter','button');
 const search=searchControl('find','搜尋明細或來源',value=>{query=value;filter();});
 function filter(){
  rows=result.rows.filter(r=>(!focus||match(r))&&(!query||r.some(cell=>cell.toLowerCase().includes(query))));
  only.setAttribute('aria-pressed',String(focus));
  paint(0);
 }
 only.setAttribute('aria-pressed','false');
 const head=row(e('h3','','核對明細'),search,only,count);
 if(result.rows.length>size)head.append(back,next);
 paint(0);wrap.tabIndex=0;wrap.append(table);box.append(head,wrap);return box;
}
function todoEditor(d,token,items){
 const box=e('section','office-box'),list=e('div','office-list'),controls=[];
 const add=btn('加入勾選待辦',async()=>{
  const selected=controls.filter(c=>c.check.checked);
  const items=selected.map(({index,title,owner,due})=>{
   if(due.validity.badInput)throw Error('請填入完整期限或清空日期。');
   return {index,title:title.value,owner:owner.value,due_date:due.value};
  });
  const result=await U.call('office_todos',{token,items});
  for(const c of selected){c.changed=false;c.check.checked=false;c.row.disabled=true;c.mark.textContent='已加入或已存在';}
  sync();U.notify('已新增 '+result.created+' 項，已有 '+result.existing+' 項。');
  await load();
 },'todos','button primary');
 function sync(){
  const count=controls.filter(c=>c.check.checked).length;
  add.disabled=!count;add.textContent='加入勾選待辦（'+count+'）';
  d.todoDirty=controls.some(c=>c.changed||c.check.checked);d.mark();
 }
 items.forEach((item,index)=>{
  const line=e('fieldset','office-todo'),check=e('input'),mark=e('label','office-note',item.source);
  check.type='checkbox';check.id='office-todo-check-'+index;mark.htmlFor=check.id;
  check.setAttribute('aria-label','勾選第 '+(index+1)+' 項待辦');
  const title=field(line,'todo-title-'+index,'事項',item.title);
  const owner=field(line,'todo-owner-'+index,'負責人',item.owner);
  const due=field(line,'todo-due_date-'+index,'期限',item.due_date,'date');
  line.prepend(row(check,mark));
  const c={row:line,index,check,mark,title,owner,due};controls.push(c);
  line.oninput=event=>{if(event.target!==check)c.changed=true;sync();};
  list.append(line);
 });
 box.append(row(e('h3','','待辦建議 · '+items.length),add),note('核對後勾選並加入「待辦」。只建立本機紀錄，同一批資料重按不會重複新增。'),list);
 sync();return box;
}
function copyButton(label,area,id){
 return btn(label,async()=>{try{await navigator.clipboard.writeText(area.value);U.notify('已複製');}
 catch{area.select();throw Error('剪貼簿無法使用，請選取文字後按 Ctrl+C。');}},id,'button quiet');
}
function show(d,response,scroll=true){
 const {token,result}=response, preview=e('fieldset','office-preview'), box=e('section','office-box');
 d.preview=preview;d.id=response.id;d.edited=false;d.todoDirty=false;d.mark();
 const drafts=e('div','office-pair');
 const summary=field(drafts,'summary','主管摘要',result.summary,'textarea');
 const reply=field(drafts,'reply','信件草稿',result.reply,'textarea');
 for(const [area,name] of [[summary,'summary'],[reply,'reply']]){
  area.rows=8;area.before(row(area.previousElementSibling,copyButton('複製',area,'copy-'+name)));
  area.oninput=()=>{d.edited=true;d.mark();savedState();};
 }
 const values=()=>({token,summary:summary.value,reply:reply.value});
 const save=btn('保存本期',async()=>{
  const saved=await U.call('office_save',values());
  d.id=saved.id;d.sourceDirty=false;d.edited=false;d.mark();savedState();
  U.notify('本期已保存於本機。');await load();
 },'save','button primary');
 const next=btn('開始下期',()=>guard(d,()=>{
  const fresh=start({kind:d.kind,title:d.fields.title.value,current:'',previous:d.fields.current.value,
    key:d.fields.key?.value,metric:d.fields.metric?.value,threshold:d.fields.threshold?.value,
    source_warnings:[...(d.warnings.prior||[]),...(d.warnings.current||[])]});
  fresh.mark();U.notify('已將本期內容帶入上期，請貼上新資料。');
 }),'next','button primary');
 const setup=btn('設定例行核對',()=>setupRoutine(d),'routine-setup');
 const status=note('');
 function savedState(){
  next.hidden=!d.id;save.disabled=!!d.id;save.textContent=d.id?'已保存':'保存本期';
  setup.hidden=!d.id;setup.disabled=!!(d.sourceDirty||d.edited||!catalog?.routines_available);
  setup.title=!catalog?.routines_available?'試用與隔離展示工作區不啟用例行核對。':d.edited?'稿件已修改，請開啟保存版或重新核對保存。':'指定本機單一檔案，按時核對';
  status.textContent=d.id?'已保存的版本固定。後續改稿可複製或匯出，不會覆寫紀錄。':'保存會在本機留下兩期原文、設定、明細與稿件。待辦編輯須另外加入。';
  if(d.id&&d.edited)status.textContent+=' 如要設定例行核對，請先開啟保存版或重新核對保存。';
 }
 savedState();
 const actions=row(note('匯出'),...['xlsx','docx','md'].map((format,i)=>btn(['Excel','Word','Markdown'][i],async()=>{
  const out=await U.call('office_export',{...values(),format});
  if(out.saved)U.notify('已匯出檔案。');
 },'export-'+format)),btn('用摘要預填深度工作',async()=>{
  if(!summary.value.trim()||summary.value.length>5000)throw Error('請將主管摘要調整為 1 至 5,000 字，再帶入深度工作。');
  await window.qaAgentUI.openDeep(false,summary.value);
 },'deep'));
 box.append(row(e('h3','','成果預覽'),save,setup,next),status);
 if(result.warnings.length){
  const warnings=e('div','notice office-warnings');
  for(const w of result.warnings)warnings.append(e('div','',w));box.append(warnings);
 }
 box.append(drafts,actions,note('可編輯兩份稿件。只會把主管摘要填入深度工作，需另行送出。'));
 preview.append(box,details(result,d.kind));
 if(result.items.length)preview.append(todoEditor(d,token,result.items));
 d.output.replaceChildren(preview);if(scroll)reveal(d.output);
}

// Explicit local scheduling starts only from a saved, unchanged report.
const routines=e('details','office-box'),todayLine=e('section','office-line');
routines.id='office-routines';todayLine.id='office-today';
routines.hidden=todayLine.hidden=true;
const days=Array.from('一二三四五六日');
const frequencies={daily:'每天',weekdays:'週一至五',weekly:'每週'};
const statuses={error:'失敗，已停用',stale:'到期未更新',unchanged:'內容相同',saved:'已保存',attention:'報告需核對'};
function scheduleText(o){
 return frequencies[o.frequency]+(o.frequency==='weekly'?days[o.weekday]:'')+' '+o.time_hhmm+'（台北）';
}
function choice(parent,key,label,values){
 const control=U.field(parent,label,values[0].value,'text',values);
 control.id='office-routine-'+key;control.previousElementSibling.htmlFor=control.id;
 return control;
}
function check(parent,key,label){
 const line=e('label','check-field office-consent'),n=e('input');n.type='checkbox';n.id='office-routine-'+key;
 line.append(n,document.createTextNode(label));parent.append(line);return n;
}
function cancelModal(){return btn('取消',U.closeModal);}
function setupRoutine(d){
 const id=d.id;
 if(!id||d.edited||d.sourceDirty)throw Error('請開啟保存版，或重新核對後保存本期。');
 const body=U.modal('設定例行核對'),form=e('section','office-trial');
 form.append(e('strong','',catalog.history.find(h=>h.id===id)?.title||kinds[d.kind][0]),
  e('p','muted','先選擇時間，再指定一份本機檔案試讀。試讀不會啟用排程或保存新一期。'));
 const options=e('div','office-time-options');
 const frequency=choice(options,'frequency','執行頻率',Object.entries(frequencies).map(([value,label])=>({value,label})));
 const weekday=choice(options,'weekday','星期',days.map((name,i)=>({value:String(i),label:'星期'+name})));
 const time=field(options,'routine-time','時間（台北）','09:00','time');
 frequency.onchange=()=>{weekday.parentElement.hidden=frequency.value!=='weekly';};frequency.onchange();
 form.append(options);body.append(form);
 const requireChange=check(form,'require','到期時如果來源內容相同，也提醒我檢查是否漏更新');
 U.modalButtons(cancelModal(),btn('選擇檔案並試讀',async()=>{
  const args={id,frequency:frequency.value,weekday:Number(weekday.value),time_hhmm:time.value,require_change:requireChange.checked};
  if(!time.value)throw Error('請先指定台北時間。');
  form.inert=true;
  try{
   const result=await U.call('office_routine_preview',args);
   if(!result.cancelled&&form.isConnected&&$('modal').open)trial(result);
  }finally{form.inert=false;}
 },'routine-preview','button primary'));
}
function trial(p,resume=false){
 const body=U.modal(resume?'確認重新啟用':'核對試讀結果'),form=e('section','office-trial');
 const summary=e('div','plain-text',p.summary);summary.id='office-routine-summary';
 form.append(e('h3','',p.title),e('strong','','來源檔案 · '+p.label),e('p','muted','檔案修改於 '+U.time(p.modified)),
  e('div','',scheduleText(p)+' · 下次預計 '+U.time(p.next_fire)),
  e('p','muted',p.require_change?'到期未更新也會提醒。':'內容相同不重複保存。'),
  e('strong','',p.unchanged?'與基準相同，未新增報告':p.attention||'試讀摘要'),summary);
 const extras=p.warnings.filter(w=>!p.summary.split('\n').includes(w));
 if(extras.length)form.append(e('div','notice office-warnings',extras.join(' · ')));
 form.append(e('p','','請保持應用程式開啟。錯過多期只核對最近一期。以最近成功保存的資料為基準，有變更就把兩期原文與新報告保存在本機。只在有待追蹤的變動、讀取失敗或漏期時提醒。'),
  e('p','muted','授權只涵蓋這一個檔案位置。同一位置換成其他檔案也會讀取。可隨時暫停或移除設定，不會呼叫模型、寄信或建立待辦。'));
 const reviewed=check(form,'reviewed','我已核對來源、時間和試讀結果。');
 const consent=check(form,'consent','我同意持續讀取該位置的單一檔案，按上述設定核對並保存結果。');
 const approve=btn(resume?'確認重新啟用':'確認啟用',async()=>{
  const result=await U.call('office_routine_confirm',{token:p.token,reviewed:reviewed.checked,consent:consent.checked});
  if(form.isConnected&&$('modal').open)U.closeModal();
  await load();routines.open=true;reveal(routines);U.notify('已啟用，下次核對 '+U.time(result.next_fire));
 },'routine-confirm','button primary');
 reviewed.onchange=consent.onchange=()=>{approve.disabled=!(reviewed.checked&&consent.checked);};
 reviewed.onchange();body.append(form);U.modalButtons(cancelModal(),approve);body.scrollTop=0;
}
function openReport(id){
 const item=catalog.history.find(h=>h.id===id);
 if(!item)throw Error('找不到這份報告，請重新整理紀錄。');
 return guard(drafts.get(item.kind),async()=>{
  const record=await U.call('office_get',{id});
  start(record.form,record);
 });
}
function routineRow(r){
 const ref={id:r.id,revision:r.revision},active=r.state==='active',error=r.state==='error';
 const info=e('div','office-event');
 info.append(e('strong','',r.title+' · '+({active:'啟用中',paused:'已暫停',error:'需修正'}[r.state])),
  note(r.label+' · '+scheduleText(r)+(r.require_change?' · 未更新也提醒':'')),
  note((r.last_at?'上次 '+U.time(r.last_at)+' · ':'')+r.last_note),...(r.next_fire?[note('下次 '+U.time(r.next_fire))]:[]));
 const line=row(info);
 line.dataset.state=r.state;
 const change=action=>U.call('office_routine_change',{...ref,action});
 if(active)line.append(btn('立即核對',async()=>{
  const result=await U.call('office_routine_run',ref);
  U.notify(result.note,result.status==='error');await load();
 },'','button office-routine-run'),btn('暫停',async()=>{
  await change('pause');await load();U.notify('已暫停讀取。');
 },'','button office-routine-pause'));
 else line.append(btn(error?'修正後重試':'重新啟用',async()=>{
  const p=await change('resume_preview');
  if(panel.isConnected&&!$('modal').open&&document.body.dataset.page==='work')trial(p,true);
 },'','button office-routine-resume'));
 line.append(btn('查看基準',()=>openReport(r.baseline_id),'','button quiet office-routine-base'),
  btn('移除',async()=>{
   const p=await change('remove_preview');
   if(!panel.isConnected||$('modal').open||document.body.dataset.page!=='work')return;
   confirm('移除例行核對？',p.title+' · '+p.label+'\n停止讀取並刪除這項設定、提醒與檢查歷史。已保存報告、待辦與來源檔案保留。','確認移除',async()=>{
    await U.call('office_routine_remove',{token:p.token});await load();U.notify('已移除例行核對。');
   },'routine-remove-confirm');
  },'','button danger office-routine-remove'));
 return line;
}
function eventRow(event,alert){
 const info=e('div','office-event');
 info.append(e('strong','',event.title+' · '+statuses[event.status]),note(U.time(event.occurred_at)),e('span','',event.note));
 const line=row(info);line.dataset.state=event.status;
 if(event.report_id)line.append(btn('開啟報告',()=>openReport(event.report_id),'','button '+(alert?'office-alert-open':'office-check-open')));
 if(alert)line.append(btn('標為已處理',async()=>{
  await U.call('office_routine_ack',{id:event.id});await load();U.notify('已處理這則提醒，待辦保持原狀。');
 },'','button office-alert-ack'));
 return line;
}
function routinePanel(data){
 const {alerts,recent_checks,routines:items}=data;
 routines.hidden=!items.length;
 const head=e('summary','','例行核對 · '+items.filter(r=>r.state==='active').length+' 項啟用'+(alerts.length?'　待處理 '+alerts.length:''));
 const pending=e('div','office-list'),list=e('div','office-list'),recent=e('details'),checks=e('div','office-list');
 pending.id='office-alerts';recent.id='office-checks';recent.open=!!routines.querySelector('#office-checks')?.open;
 for(const r of alerts)pending.append(eventRow(r,true));
 for(const r of items)list.append(routineRow(r));
 for(const r of recent_checks)checks.append(eventRow(r,false));
 recent.append(e('summary','','最近核對紀錄 · '+recent_checks.length),checks);
 routines.replaceChildren(head);
 if(alerts.length)routines.append(row(e('h3','','待處理提醒'),note('逐筆確認，不影響待辦。')),pending);
 routines.append(row(e('h3','','例行設定'),btn('重新整理',load)),list,recent);
}
function overview(data){
 const today=new Date(Date.now()+28800000).toISOString().slice(0,10);
 const {followups,alerts,edition_alerts:edits}=data;
 todayLine.replaceChildren(e('strong','','今天要處理'));
 function append(label,count,target){
  if(count)todayLine.append(btn(label+' '+count,()=>{
   if(target==='editions'){select('brief');editions.node.open=true;reveal(editions.node);return brief.history();}
   const detail=target==='todos'?archive:routines;
   detail.open=true;reveal(target==='todos'?archive.querySelector('section'):routines);
  },'','button quiet'));
 }
 append('有稿待核對',edits.filter(a=>a.status==='ready'&&a.brief_id).length,'editions');
 append('備稿待處理',edits.filter(a=>a.status!=='ready'||!a.brief_id).length,'editions');
 append('已逾期',followups.filter(r=>r.overdue).length,'todos');
 append('今日到期',followups.filter(r=>r.due_date===today).length,'todos');
 append('待核對報告',alerts.filter(r=>r.report_id).length);
 append('核對失敗',alerts.filter(r=>r.status==='error').length);
 append('到期未更新',alerts.filter(r=>r.status==='stale').length);
 append('其他漏期',alerts.filter(r=>!r.report_id&&!['error','stale'].includes(r.status)).length);
 todayLine.hidden=todayLine.children.length===1;
}
let lastSignal='';
function badge(node,info){
 if(!node)return;
 if(info?.pending)node.dataset.pending=String(info.pending);else delete node.dataset.pending;
 node.setAttribute('aria-label','辦公流程'+(info?.pending?' · '+info.pending+' 則待處理提醒':''));
}
function signal(info,day){
 badge(entry,info);badge(document.querySelector('[data-work-tab=office]'),info);
 const version=day+'-'+(info?.version||'');
 if(lastSignal===version||busy||refreshing||$('modal').open||!panel.isConnected||document.body.dataset.page!=='work')return;
 // Keep the current report and history search mounted while refreshing the lists.
 if(routines.contains(document.activeElement)&&document.activeElement.matches('input,select,textarea'))return;
 lastSignal=version;
 load().catch(()=>{lastSignal='';});
}

const reminders=new Map();
let selectedOwner='';
function followups(rows){
 const box=e('section'),list=e('div','office-list');
 box.append(row(e('h3','','未完成待辦 · '+rows.length),btn('查看待辦',()=>document.querySelector('[data-work-tab="todo"]').click())));
 for(const item of rows){
  list.append(row(e('strong','',item.title),note(item.owner||'未指定'),e('span',item.overdue?'error':'office-note',(item.due_date||'無期限')+(item.overdue?' · 逾期':''))));
 }
 box.append(list);
 const owners=[...new Set(rows.map(r=>r.owner).filter(Boolean))];
 for(const name of reminders.keys())if(!owners.includes(name))owners.push(name);
 if(owners.length){
  const owner=U.field(box,'依負責人整理催辦',selectedOwner,'text',[{value:'',label:'選擇負責人'},...owners]);
  owner.id='office-followup-owner';owner.previousElementSibling.htmlFor=owner.id;
  const area=e('div');box.append(area);
  owner.onchange=()=>{
   area.replaceChildren();selectedOwner=owner.value;
   const name=selectedOwner;if(!name)return;
   const lines=rows.filter(r=>r.owner===name).map(r=>'・'+r.title+'（'+(r.due_date||'無期限')+(r.overdue?'，已逾期':'')+'）');
   if(!lines.length&&!reminders.has(name)){selectedOwner='';owner.value='';return;}
   const text=name+' 您好，請協助回覆下列事項的進度與預計完成時間。\n\n'+lines.join('\n')+'\n\n謝謝。';
   const draft=field(area,'reminder','提醒草稿',reminders.get(name)??text,'textarea');
   draft.oninput=()=>{reminders.set(name,draft.value);window.qaOrderExitConfirmed=false;};
   area.append(row(note('手動改稿只保留至退出。送出前請自行核對最新待辦，不會自動寄信。'),copyButton('複製提醒',draft,'copy-reminder'),
    btn('重整草稿',()=>confirm('重整提醒？','放棄這位負責人的改稿並重新整理目前清單。','重整',()=>{reminders.delete(name);owner.onchange();}))));
  };
  owner.onchange();
 }
 return box;
}
const savedList=e('div','office-list'),savedHeading=e('summary');
const savedSearch=searchControl('history-find','搜尋名稱、日期或摘要',query=>{
 for(const line of savedList.querySelectorAll('.office-line'))line.hidden=!line.firstElementChild.textContent.toLowerCase().includes(query);
});
function history(data){
 const list=document.createDocumentFragment();
 for(const item of data.history){
  const info=e('div','office-history-info');
  info.append(e('strong','',item.title),note(kinds[item.kind][0]+' · '+U.time(item.created_at)),note(item.summary));
  const open=btn('開啟',()=>openReport(item.id),'','button office-history-open');
  const del=btn('刪除',async()=>{
   const p=await U.call('office_delete_preview',{id:item.id});
   if(!panel.isConnected||$('modal').open)return;
   confirm('刪除本期紀錄？',p.title+' · '+U.time(item.created_at)+'\n將刪除本機保存的兩期輸入、明細和稿件，無法復原。其他期別引用的內容、已建立的待辦和匯出檔保留。','確認刪除',async()=>{
    await U.call('office_delete_confirm',{token:p.token});
    const d=drafts.get(item.kind);
    if(d?.id===item.id){
     if(d.dirty()){d.id=null;d.sourceDirty=true;d.preview.disabled=true;d.mark();d.output.prepend(note('保存紀錄已刪除，編輯仍保留。請重新核對。'));}
     else if(kind===item.kind)select(kind,build({kind}));else drafts.delete(item.kind);
    }
    U.notify('本期紀錄已刪除。');await load();
   },'delete-confirm');
  },'','button danger office-history-delete');
  list.append(row(info,open,del));
 }
 if(!data.history.length)list.append(note('按「保存本期」後，可在這裡重開資料並接續下期。'));
 savedHeading.textContent='本機紀錄 '+data.history.length+'　·　未完成待辦 '+data.followups.length;
 const scroll=savedList.scrollTop;
 savedList.replaceChildren(list);savedSearch.oninput();savedList.scrollTop=scroll;
 if(!catalog||JSON.stringify(catalog.followups)!==JSON.stringify(data.followups)){
  const prior=archive.querySelector('section');
  if(prior)prior.replaceWith(followups(data.followups));else archive.append(followups(data.followups));
 }
}
function load(){
 if(!refreshing)refreshing=U.call('office_list').then(async data=>{
  if(!catalog||JSON.stringify([catalog.history,catalog.followups])!==JSON.stringify([data.history,data.followups]))history(data);
  if(!catalog||JSON.stringify([catalog.routines,catalog.alerts,catalog.recent_checks])!==JSON.stringify([data.routines,data.alerts,data.recent_checks]))routinePanel(data);
  if(!catalog||JSON.stringify([catalog.routines,catalog.editions,catalog.edition_alerts])!==JSON.stringify([data.routines,data.editions,data.edition_alerts])){
   editions.paint(data);
   if(kind==='brief'&&panel.isConnected)await brief.history();
  }
  const pending=data.alerts.length+data.edition_alerts.length;
  overview(data);badge(entry,{pending});badge(document.querySelector('[data-work-tab=office]'),{pending});
  catalog=data;
 }).finally(()=>{refreshing=null;});
 return refreshing;
}
function mount(root){
 root.append(panel);if(!busy)load().catch(err=>U.notify(err.message,true));
}
for(const [key,[label,desc]] of Object.entries(kinds)){
 const b=btn('',()=>select(key),'kind-'+key,'office-choice');
 b.append(e('strong','',label),note(desc));tabs.set(key,b);picker.append(b);
}
const briefTab=btn('',()=>{select('brief');return brief.enter();},'kind-brief','office-choice');
briefTab.append(e('strong','','工作彙整'),note('週報、進度與後續行動'));
tabs.set('brief',briefTab);picker.append(briefTab);
const brief=window.qaOfficeBrief({U,e,row,btn,field,note,confirm,openReport,select,load,
 mark:dirty=>{briefTab.classList.toggle('is-dirty',dirty);if(dirty)window.qaOrderExitConfirmed=false;}});
const editions=window.qaOfficeEditions({U,e,row,btn,field,note,confirm,load,brief,briefTab,days,scheduleText,cancelModal});
brief.node.prepend(editions.node);
archive.id='office-archive';savedHeading.textContent='本機紀錄與未完成待辦';
archive.append(savedHeading,row(e('h3','','保存紀錄'),savedSearch,btn('重新整理',load)),savedList);
panel.append(picker,todayLine,routines,archive,editor);select(kind);
const open=U.openOffice;
const prior=window.qaOrderHasUnsaved;
const hasUnsaved=()=>brief.dirty()||[...drafts.values()].some(d=>d.dirty())||reminders.size>0;
window.qaOrderHasUnsaved=()=>hasUnsaved()||!!prior?.();
function resume(){
 const dirty=[...drafts.values()].find(d=>d.dirty());
 if(brief.dirty())select('brief');else if(dirty)select(dirty.kind);else if(reminders.size){archive.open=true;selectedOwner=reminders.keys().next().value;}
 open();
}
window.qaOffice={open,mount,hasUnsaved,resume,badge,signal};
const entry=btn('辦公流程',async()=>{open();await load();},'open','button quiet');
entry.title='本機核對 Excel、會議紀錄與規格，彙整工作週報';
$('workspace-more').before(entry);
})();
