// Local snapshots only. Every action uses the same office busy and exit guards.
window.qaOfficeBrief=ui=>{
'use strict';
const {U,e,row,btn,field,note,confirm,openReport,select,mark}=ui;
const labels={table:'Excel 報表',meeting:'會議紀錄',spec:'規格比對',open:'尚未完成',done:'期間完成'};
const node=e('section','brief-workspace'),filter=e('section','office-box brief-controls');
const output=e('section'),library=e('details','office-box brief-library'),scope=e('div','brief-scope');
const libraryTitle=e('summary'),savedList=e('div','office-list'),message=e('div','office-note brief-message');
node.id='office-brief';library.id='office-brief-library';library.append(libraryTitle,savedList);
const call=(name,p)=>U.call('office_brief_'+name,p);
const today=()=>new Date(Date.now()+28800000).toISOString().slice(0,10);
let current,loaded=false,source,selected=[],shown,edited=false,filterDirty=false,selectionDirty=false;
const excluded=new Set();
let outputState=()=>{};
const guard=fn=>edited?confirm('取代彙整改稿？','未保存的標題與主管稿將由這次選取的資料取代。已保存的版本仍在本機。','取代改稿',fn,'brief-discard'):fn();

function dates(preset){
 const end=today(),day=new Date(end+'T00:00:00Z');
 const at=delta=>new Date(day.getTime()+delta*86400000).toISOString().slice(0,10);
 const mon=-(day.getUTCDay()+6)%7;
 if(preset==='day')return {start:end,end};
 if(preset==='month')return {start:end.slice(0,8)+'01',end};
 if(preset==='last')return {start:at(mon-7),end:at(mon-1)};
 return {start:at(mon),end};
}
const ranges=row(e('h3','','工作彙整'));
const presets={};
for(const [key,label] of Object.entries({day:'今天',week:'本週',last:'上週',month:'本月'})){
 const button=btn(label,()=>guard(()=>prepare({...read(),...dates(key)})),'brief-'+key,'button quiet');
 presets[key]=button;ranges.append(button);
}
const bounds=e('div','brief-bounds');
const start=field(bounds,'brief-start','起日','','date'),end=field(bounds,'brief-end','迄日','','date');
const search=field(bounds,'brief-query','篩選來源','','search','流程名稱、待辦或負責人');
search.maxLength=100;
const groups=e('div','brief-groups'),picks={};
for(const [key,label] of Object.entries(labels)){
 const item=e('label'),control=e('input');
 control.type='checkbox';control.checked=true;control.id='office-brief-'+key;
 item.append(control,document.createTextNode(label));groups.append(item);picks[key]=control;
}
const refresh=btn('重新彙整',()=>guard(()=>prepare(read())),'brief-refresh','button primary');
const help=note('台北時間。列出期間內保存的報告與完成的待辦，另含截至迄日建立、目前仍未完成的辦公待辦。');
filter.append(ranges,bounds,row(groups,refresh),help,message);
node.append(filter,scope,output,library);
function read(){
 return {start:start.value,end:end.value,query:search.value.trim(),groups:Object.keys(picks).filter(k=>picks[k].checked)};
}
function write(f){
 start.max=end.max=today();start.value=f.start;end.value=f.end;search.value=f.query;
 for(const [k,c] of Object.entries(picks))c.checked=f.groups.includes(k);
}
function sync(){
 const f=read();
 for(const [k,b] of Object.entries(presets)){
  const d=dates(k);b.setAttribute('aria-pressed',String(f.start===d.start&&f.end===d.end));
 }
 filterDirty=!!shown&&JSON.stringify(f)!==JSON.stringify(shown);
 refresh.disabled=!f.groups.length||!f.start||!f.end;
 message.textContent=filterDirty?'條件已變更，請按「重新彙整」。下方仍保留原稿。':
  !f.groups.length?'請至少勾選一種來源。':'';
 scope.inert=filterDirty;outputState();
}
filter.addEventListener('input',sync);
search.onkeydown=ev=>{if(ev.key==='Enter'&&!ev.isComposing){ev.preventDefault();refresh.click();}};
function clean(){
 edited=false;selectionDirty=false;mark(false);
}
async function prepare(f,reset=false){
 const data=await call('prepare',{filters:f});
 if(reset)excluded.clear();
 const ids=data.sources.filter(s=>!excluded.has(s.id)).map(s=>s.id);
 if(ids.length!==data.sources.length){
  data.preview=null;
  data.message='請勾選要彙整的來源。';
  if(ids.length){
   try{
    data.preview=await call('select',{filters:data.filters,version:data.version,ids});data.message='';
   }catch(err){data.message=err.message;}
  }
 }
 filter.hidden=false;source=data;current=data.preview;shown=data.filters;write(shown);clean();
 output.replaceChildren();outputState=()=>{};sourceChoices(data);
 if(data.preview)render(data.preview);
 else if(data.message)output.append(e('p','notice',data.message));
 else{
  const empty=e('section','office-box brief-empty');
  empty.append(e('h3','','這個範圍還沒有資料'),note('先在辦公流程核對後按「保存本期」，或加入辦公待辦。已有紀錄可改選日期或清空篩選。'),
   btn('回到 Excel 報表',()=>select('table'),'brief-empty-table'));
  output.append(empty);
 }
 sync();loaded=true;
}
function sourceChoices(data){
 const table=e('details','brief-choices office-box'),head=e('summary'),list=e('div','office-list');
 table.id='office-brief-choices';
 const apply=btn('以勾選項目重做',()=>guard(async()=>{
  const preview=await call('select',{filters:shown,version:source.version,ids:selected});
  clean();render(preview);table.open=false;update();
 }),'brief-apply','button primary');
 const controls=data.sources.map(s=>{
  const wrap=e('label','brief-source'),box=e('input');box.type='checkbox';box.checked=!excluded.has(s.id);
  const info=s.created_at?U.time(s.created_at):[s.flow,s.owner,s.completed_at?'完成 '+U.time(s.completed_at):s.due_date?'期限 '+s.due_date:'期限待訂'].filter(Boolean).join(' · ');
  wrap.append(box,e('span','brief-type',labels[s.kind]),e('strong','',s.title),note(info));list.append(wrap);
  box.addEventListener('change',()=>{if(box.checked)excluded.delete(s.id);else excluded.add(s.id);update();});
  return {box,id:s.id,report:!!s.created_at};
 });
 function checkAll(state){
  for(const c of controls){
   c.box.checked=state;
   if(state)excluded.delete(c.id);else excluded.add(c.id);
  }
  update();
 }
 function update(){
  const checks=controls.filter(c=>c.box.checked);
  selected=checks.map(c=>c.id);
  const reports=checks.filter(c=>c.report).length,tasks=selected.length-reports;
  selectionDirty=JSON.stringify(selected)!==JSON.stringify((current?.links||[]).map(c=>c.id));
  apply.disabled=!selected.length||reports>60||tasks>200||!selectionDirty;
  head.textContent='選擇來源　'+reports+' 份報告 · '+tasks+' 筆待辦'+(selected.length!==controls.length?'　已選 '+selected.length+' / '+controls.length:'')+(selectionDirty?'　待重新彙整':'');
  outputState();
 }
 const footer=row(note('重新整理會保留本次排除的項目。每次最多 60 份報告、200 筆待辦。'),
  btn('全選',()=>checkAll(true),'brief-all','button quiet'),btn('全不選',()=>checkAll(false),'brief-none','button quiet'),apply);
 table.append(head,list,footer);table.open=!!data.message;
 scope.replaceChildren();if(controls.length)scope.append(table);
 update();
}

function evidence(p){
 const box=e('details','office-box brief-evidence'),wrap=e('div','office-table'),table=e('table');
 table.id='office-brief-details';wrap.tabIndex=0;
 const tr=table.createTHead().insertRow();
 for(const h of p.result.headers)tr.append(e('th','',h));
 const body=table.createTBody();
 p.result.rows.forEach((values,i)=>{
  const line=body.insertRow(),link=p.links[i];
  for(const text of values)line.append(e('td','',text));
  if(link&&['table','meeting','spec'].includes(link.kind)){
   line.cells[0].append(btn('原報告',()=>openReport(link.id),'','button quiet brief-original'));
  }
 });
 wrap.append(table);
 box.append(e('summary','','核對明細 · '+p.result.rows.length+' 筆'),note('日期與提醒保留彙整時的內容。來源報告已刪除時，仍可查看這裡的紀錄。'),wrap);
 box.id='office-brief-evidence';return box;
}
function render(p){
 current=p;
 const box=e('section','office-box brief-paper'),head=e('h3'),status=note(''),tag=e('span','brief-tag');
 const title=field(box,'brief-title','稿件名稱',p.title);title.maxLength=100;
 const area=field(box,'brief-text','主管稿',p.result.summary,'textarea');area.rows=13;area.spellcheck=false;
 const values=()=>({token:p.token,title:title.value.trim(),summary:area.value});
 const save=btn('保存彙整稿',async()=>{
  const saved=await call('save',values());
  p.title=title.value=title.value.trim();p.result.summary=area.value;
  Object.assign(p,saved);clean();outputState();await history();U.notify('已保存獨立彙整稿。');
 },'brief-save','button primary');
 const copy=btn('複製主管稿',async()=>{
  await call('check',{token:p.token});
  try{await navigator.clipboard.writeText(area.value);U.notify('已複製主管稿。');}
  catch{area.select();throw Error('請選取稿件後按 Ctrl+C。');}
 },'brief-copy');
 const deep=btn('用主管稿預填深度工作',async()=>{
  if(area.value.length>5000)throw Error('請將主管稿調整至 5,000 字以內再帶入。');
  await call('check',{token:p.token});
  await window.qaAgentUI.openDeep(false,area.value);
 },'brief-deep');
 const files=['docx','xlsx','md'].map((format,i)=>btn(['Word','Excel','Markdown'][i],async()=>{
  const out=await call('export',{...values(),format});
  if(out.saved)U.notify('已匯出彙整稿與核對明細。');
 },'brief-'+format));
 const info=e('div','brief-metadata');
 info.append(note(p.filters.start+' 至 '+p.filters.end),note('待辦狀態截至 '+p.as_of),tag);
 const top=row(head,copy,save);
 if(p.timed)top.append(btn('回到手動彙整',()=>guard(()=>prepare({...dates('week'),query:'',groups:Object.keys(labels)},true)),'brief-manual'));
 box.prepend(top,info);
 const caution=note('匯出包含主管稿、核對提醒和已選明細。分享前請確認人名與內部資料。預填只帶主管稿，仍需另行送出。');
 box.append(row(note('匯出新檔'),...files,deep),status,caution);
 if(p.result.warnings.length){
  const warnings=e('details','brief-notes');
  warnings.append(e('summary','','核對提醒 · '+p.result.warnings.length+' 份報告'));
  for(const line of p.result.warnings)warnings.append(e('p','',line));
  box.append(warnings);
 }
 outputState=()=>{
  const invalid=filterDirty||selectionDirty,empty=!title.value.trim()||!area.value.trim();
  save.disabled=invalid||empty||!!(p.id&&!edited);
  save.textContent=p.id?(edited?'另存新版':'已保存'):'保存彙整稿';
  for(const b of [copy,deep,...files])b.disabled=invalid||empty;
  head.textContent=p.timed?'定時備稿 · 請核對':p.id?'保存的彙整稿':'本機預覽';
  tag.textContent=edited?'有未保存改稿':p.id?U.time(p.created_at)+' 保存':'未保存';
  tag.classList.toggle('is-edited',edited);
  status.textContent=invalid?'這是變更前的稿件，請更新彙整後再操作。':
    p.id?'這份彙整稿已獨立保存，不隨來源變動。':'未保存的內容只保留至程式結束。';
 };
 const edit=()=>{edited=area.value!==p.result.summary||title.value.trim()!==p.title;mark(edited);outputState();};
 title.oninput=area.oninput=edit;
 output.replaceChildren(box,evidence(p));outputState();
}
function openSaved(id){
 return guard(async()=>{
  const p=await call('get',{id});
  clean();source=null;scope.replaceChildren();
  if(p.timed)shown=read();
  else{excluded.clear();shown=p.filters;write(shown);}
  filter.hidden=!!p.timed;loaded=true;
  render(p);sync();library.open=false;output.scrollIntoView({block:'start'});
 });
}
async function history(){
 const rows=await call('list'),fragment=document.createDocumentFragment();
 libraryTitle.textContent='已保存的彙整稿 · '+rows.length;
 for(const item of rows){
  const text=e('div','office-history-info');text.append(e('strong','',item.title),note(item.start_on+' 至 '+item.end_on+' · '+U.time(item.created_at)));
  const open=btn('開啟',()=>openSaved(item.id),'','button brief-load');
  const reuse=btn('沿用到本週',()=>guard(async()=>{
   const p=await call('get',{id:item.id});
   if(p.timed)throw Error('定時備稿請依原設定重新核對。');
   await prepare({...p.filters,...dates('week')},true);library.open=false;node.scrollIntoView({block:'start'});
  }),'','button brief-reuse');
  const remove=btn('刪除',async()=>{
   if(current?.id===item.id&&edited)throw Error('請先另存或放棄這份改稿。');
   const p=await call('delete_preview',{id:item.id});
   confirm('刪除這份彙整稿？',p.title+' · '+U.time(p.created_at)+'\n只刪除此份本機稿件及其明細。來源、待辦、其他版本與匯出檔保留。','確認刪除',async()=>{
    await call('delete_confirm',{token:p.token});
    if(current?.id===item.id){
     filter.hidden=false;current=null;clean();loaded=false;shown=null;source=null;scope.replaceChildren();output.replaceChildren();outputState=()=>{};
     message.textContent='稿件已刪除。可按「重新彙整」建立新稿。';
    }
    await history();await ui.load();U.notify('已刪除彙整稿。');
   },'brief-delete-confirm');
  },'','button danger brief-remove');
  fragment.append(row(text,open,item.timed?note('定時備稿'):reuse,remove));
 }
 savedList.replaceChildren(fragment);library.hidden=!rows.length;
 if(!rows.length)library.open=false;
}
libraryTitle.after(note('沿用到本週會套用類別和關鍵字，重新選入所有符合項目。請重新確認逐筆勾選，不會複製舊稿。'));
write({...dates('week'),query:'',groups:Object.keys(labels)});sync();
async function enter(){
 await history();
 if(!loaded)await prepare(read());
 else if(!edited&&!filterDirty&&!selectionDirty&&!current?.id&&source&&source.sources.length===selected.length)await prepare(read());
}
return {node,enter,openSaved,history,dirty:()=>edited};
};
