window.qaOfficeEditions=ui=>{
'use strict';
const {U,e,row,btn,field,note,confirm,load,brief,briefTab,days,scheduleText,cancelModal}=ui;
const node=e('details','office-box edition-panel');node.id='office-editions';
const call=(name,p)=>U.call('office_edition_'+name,p);
function check(parent,key,text,cls='office-consent'){
 const label=e('label',cls),input=e('input');input.type='checkbox';
 if(key)input.id='office-edition-'+key;
 label.append(input,document.createTextNode(text));parent.append(label);return input;
}
function dropdown(parent,key,title,options,value){
 const control=U.field(parent,title,value,'text',options);
 control.id='office-edition-'+key;control.previousElementSibling.htmlFor=control.id;
 return control;
}
function setup(rows){
 const body=U.modal('新增定時備稿'),form=e('div','office-trial edition-trial');
 const title=field(form,'edition-title','稿件名稱','每週工作彙整');title.maxLength=72;
 const when=e('div','office-time-options');
 const freq=dropdown(when,'frequency','頻率',[{value:'weekly',label:'每週'},{value:'weekdays',label:'週一至五'},{value:'daily',label:'每天'}],'weekly');
 const day=dropdown(when,'day','星期',days.map((v,i)=>({value:String(i),label:'週'+v})),'4');
 const time=field(when,'edition-time','台北時間','16:30','time');
 const period=e('p','muted');
 form.append(when,period,e('h3','','每期需要哪些例行核對？'));
 const list=e('div','edition-sources'),checks=rows.map(r=>{
  const box=check(list,'',r.title+'　·　'+r.label+'　·　'+scheduleText(r),'office-consent edition-source');
  box.value=r.id;return box;
 });
 form.append(list);
 const all=check(form,'todos','另納入辦公待辦，包括本期完成和目前仍未完成的項目。');
 const query=field(form,'edition-query','只篩選待辦（選填）','','text','流程名稱、待辦或負責人');
 query.maxLength=100;
 const scope=e('p','muted');form.append(scope);
 const next=btn('試排主管稿',async()=>{
  const options={title:title.value,frequency:freq.value,weekday:Number(day.value),time_hhmm:time.value,
   routine_ids:checks.filter(c=>c.checked).map(c=>c.value),include_todos:all.checked,query:all.checked?query.value:''};
  const p=await call('preview',{options});
  if(form.isConnected&&document.getElementById('modal').open)trial(p);
 },'edition-preview','button primary');
 function sync(){
  day.parentElement.hidden=freq.value!=='weekly';
  period.textContent=(freq.value==='weekly'?'只收本週一到備稿當下的新報告。':'只收備稿當天的新報告。')+' 建議排在來源更新之後。每項都需要新報告，缺件會等到當日結束。';
  query.parentElement.hidden=!all.checked;
  scope.textContent=all.checked?(query.value.trim()?'待辦會另外比對上方關鍵字。':'未填關鍵字會含所有流程的辦公待辦，包含未勾選的流程。'):'只彙整選定例行核對產生的新報告。';
  const count=checks.filter(c=>c.checked).length;
  next.disabled=!title.value.trim()||!time.value||!count||count>8;
  next.textContent=count>8?'最多 8 項':'試排主管稿'+(count?' · '+count+' 項':'');
 }
 form.oninput=sync;form.onchange=sync;sync();body.append(form);
 U.modalButtons(cancelModal(),next);body.scrollTop=0;
}
function trial(p,resume=false){
 const body=U.modal(resume?'重新啟用定時備稿':'核對試排內容');
 const opt=p.options,form=e('div','office-trial edition-trial');
 form.append(e('h3','',opt.title),e('p','',scheduleText(opt)+' · 下次 '+U.time(p.next_fire)),
  e('p','notice','試排用的是目前基準報告。正式備稿只收'+(opt.frequency==='weekly'?'本週一至備稿當下':'當天截至備稿時')+'各項例行核對產生的新報告。若缺件，當天會持續重查已保存資料。'));
 const description=opt.include_todos?(opt.query?'待辦另篩選「'+opt.query+'」，含其他符合的流程。':'包含所有流程的辦公待辦。'):'不納入辦公待辦。';
 form.append(e('p','',description+(opt.include_todos?' 已完成只算期間內，未完成看當下狀態。':'')));
 const source=e('details','edition-review'),list=e('div','office-list');
 source.append(e('summary','','試排來源 · '+p.sources.length+' 筆'),list);
 for(const s of p.sources)list.append(e('p','',s.title+' · '+(s.created_at?U.time(s.created_at):[s.owner,s.due_date].filter(Boolean).join(' ')||'待辦')));
 const sample=e('div','edition-sample',p.result.summary);sample.id='office-edition-sample';
 form.append(source,sample,e('p','muted','App 開啟且登入有效時，在本機保存稿件和明細。定時備稿不另讀檔、不呼叫模型、不寄信。可隨時暫停或移除。'));
 const reviewed=check(form,'reviewed','我已核對試排、來源與時間。');
 const consent=check(form,'consent','我同意按上述範圍持續在本機備稿及保存。');
 const approve=btn(resume?'確認重新啟用':'確認啟用',async()=>{
  const saved=await call('confirm',{token:p.token,reviewed:reviewed.checked,consent:consent.checked});
  if(form.isConnected)U.closeModal();
  await load();node.open=true;node.scrollIntoView({block:'start'});U.notify('下次將於 '+U.time(saved.next_fire)+' 備稿。');
 },'edition-confirm','button primary');
 reviewed.onchange=consent.onchange=()=>{approve.disabled=!(reviewed.checked&&consent.checked);};
 reviewed.onchange();body.append(form);U.modalButtons(cancelModal(),approve);body.scrollTop=0;
}

function alertRow(a){
 const state=a.status==='ready'?(a.brief_id?'稿件待核對':'原稿已刪除'):a.status==='missed'?'錯過時間':'資料未齊';
 const info=e('div','office-event');
 info.append(e('strong','',a.title+' · '+state),note('原訂 '+U.time(a.slot)+' · 檢查 '+U.time(a.checked_at)));
 if(a.brief_id||a.status!=='ready')info.append(e('span','edition-reason',a.note));
 const line=row(info);line.dataset.state=a.status;
 if(a.brief_id)line.append(btn('開啟稿件',()=>brief.openSaved(a.brief_id),'','button primary edition-open'));
 line.append(btn('標為已處理',async()=>{await call('ack',{id:a.id});await load();},'','button edition-ack'));
 return line;
}
function settings(r,data){
 const info=e('div','office-event'),active=r.state==='active';
 const names=r.routine_ids.map(id=>data.routines.find(t=>t.id===id)?.title||'來源已移除');
 const tasks=r.include_todos?(r.query?'待辦含「'+r.query+'」':'所有辦公待辦'):'未納入待辦';
 info.append(e('strong','',r.title+' · '+(active?'啟用中':'已暫停')),
  note(scheduleText(r)+' · '+names.join('、')+' · '+tasks));
 if(active)info.append(note((r.retry_at?'下次重查 '+U.time(r.retry_at):'下次備稿 '+U.time(r.next_fire))));
 if(active&&r.latest?.status==='missing')info.append(e('span','edition-reason',r.last_note));
 const change=action=>call('change',{id:r.id,revision:r.revision,action});
 const line=row(info);
 if(active){
  const date=t=>new Date(new Date(t).getTime()+28800000).toISOString().slice(0,10);
  const today=date(Date.now());
  if(r.retry_at||new Date(r.next_fire)<=new Date()||r.latest?.status==='ready'&&date(r.latest.slot)===today){
   const check=btn('重查本期',async()=>{
    const out=await change('recheck');await load();U.notify(out.note);
   },'','button edition-check');
   check.title='更新已保存的資料後再重查。內容不同會另存新稿。';
   line.append(check);
  }
  line.append(btn('暫停',async()=>{await change('pause');await load();},'','button edition-pause'));
 }else line.append(btn('重新啟用',async()=>trial(await change('resume_preview'),true),'','button edition-resume'));
 if(r.latest?.brief_id)line.append(btn('最近一稿',()=>brief.openSaved(r.latest.brief_id),'','button quiet edition-last'));
 line.append(btn('移除',async()=>{
  const p=await change('remove_preview');
  confirm('移除定時備稿？',p.title+'\n停止後續備稿並刪除該設定與提醒。既有稿件、例行核對、報告及待辦會保留。',
   '確認移除',async()=>{await call('remove',{token:p.token});await load();U.notify('已移除定時備稿。');},'edition-remove-confirm');
 },'','button danger edition-remove'));
 return line;
}
function paint(data){
 const plans=data.editions,alerts=data.edition_alerts,enabled=plans.filter(r=>r.state==='active').length;
 const available=data.routines.filter(r=>r.state==='active');
 const head=e('summary','','定時備稿 · '+(plans.length?enabled+' 項啟用':'讓交班稿在指定時間備妥')+
  (alerts.length?'　待處理 '+alerts.length:''));head.id='office-edition-toggle';
 const tabTitle=briefTab.querySelector('strong');
 if(alerts.length){
  briefTab.dataset.pending=tabTitle.dataset.pending=String(alerts.length);
 }else{
  delete briefTab.dataset.pending;delete tabTitle.dataset.pending;
 }
 node.hidden=!data.routines_available;
 const start=btn('新增定時備稿',()=>setup(available),'edition-new','button primary');
 start.disabled=!available.length;
 const intro=available.length?'缺少本期新報告時先提醒，當天到齊後再備稿。不會寄送或呼叫模型。':
  '請先保存一份報告並設定「例行核對」，再回來選擇備稿來源。';
 node.replaceChildren(head,row(note(intro),start));
 if(alerts.length){
  const list=e('div','office-list');list.id='office-edition-alerts';
  for(const a of alerts)list.append(alertRow(a));
  node.append(e('h3','','待處理提醒'),list);
 }
 if(plans.length){
  const list=e('div','office-list');list.id='office-edition-settings';
  for(const r of plans)list.append(settings(r,data));
  node.append(row(e('h3','','備稿設定'),btn('重新整理',()=>load(),'edition-reload','button quiet')),list,
   note('請保持程式開啟與登入有效。當天有新資料時可按「重查本期」另存更新稿，標為已處理只會清除提醒。'));
 }
}
return {node,paint};
};
