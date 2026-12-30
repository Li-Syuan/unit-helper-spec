(() => {
'use strict';
const U=window.qaSkillUI,e=U.el;

function addEntry(parent,fromChat=false){
 const entry=e('button','button deep-entry',fromChat?'深度工作':'新增深度工作');
 entry.type='button';
 entry.id=fromChat?'deepFromChat':'deepFromJobs';
 entry.title=fromChat?'帶入輸入框的草稿和目前助理，先設定工作':'設定平行核對、自審與修訂，最長 48 小時';
 entry.prepend(U.icon(fromChat?'workflow':'plus'));
 entry.onclick=async()=>{
  if(entry.disabled)return;
  entry.disabled=true;
  try{await window.qaAgentUI.openDeep(fromChat);}
  catch(error){U.notify(error.message,true);}
  finally{entry.disabled=false;}
 };
 if(fromChat)parent.querySelector('#workspace-more').before(entry);
 else parent.append(entry);
}

function lessonText(lessons){
 return lessons.map(item=>item.advice+'（同版助理最近最多 100 件工作中有 '+item.count+' 件）').join('\n');
}
function summaryText(tool){return [tool.source,tool.summary].filter(Boolean).join('\n');}

// Raw parameters stay in the editor. The proposal only receives a temporary
// reference to the separately previewed summary, scoped to this assistant.
function settings(form,assistant,{field,check,button}){
 const panel=e('section','deep-settings');
 panel.hidden=true;
 form.append(panel);
 const choices=e('div','deep-choices');
 panel.append(choices);
 function pick(label,id,values,unit,initial){
  return field(choices,label,String(initial),'text',values.map(n=>({value:String(n),label:n+unit})),id);
 }
 const hours=pick('最長時間','deepHours',[6,24,48],' 小時',24);
 const parallel=pick('平行核對','deepParallel',[2,3,4],' 路',3);
 const rounds=pick('最多執行','deepRounds',[2,3,4,5],' 輪',3);
 panel.append(e('p','muted','最多 120 個動作、160 次模型請求，可提前完成。跨日工作請保持程式開啟與電腦喚醒，登入到期會影響執行。'));
 const learn=check(panel,'套用這位助理在本機累積的失敗經驗','deepLearn');
 learn.checked=true;
 const advice=e('p','muted plain-text'),tools=e('div','deep-tools');
 panel.append(advice,tools);
 let profileId=null,generation=0,readPreview=null;

 function toolPicker(items){
  tools.replaceChildren();
  const picker=field(tools,'加入資料摘要（選用）','','text',[{value:'',label:'不使用資料工具'},
   ...items.map(t=>({value:t.id,label:t.name+(t.enabled?'':' · 未啟用')}))],'deepTool');
  items.forEach((item,i)=>{picker.options[i+1].disabled=!item.enabled;});
  for(const item of items.filter(item=>!item.enabled))tools.append(e('p','muted',item.description));
  const editor=e('div');
  tools.append(editor);
  let preview=null;
  function edit(){
   preview=null;
   editor.replaceChildren();
   const tool=items.find(t=>t.enabled&&t.id===picker.value);
   if(!tool)return;
   editor.append(e('p','muted',tool.description));
   const result=e('div');
   result.id='deepToolResult';
   result.setAttribute('role','status');
   const fields=Object.entries(tool.parameters).map(([key,param])=>{
    const bool=param.type==='boolean';
    const options=bool||param.type==='single_choice'?['',...(bool?['是','否']:param.options)]:null;
    const initial=bool&&typeof param.default==='boolean'?(param.default?'是':'否'):param.default??'';
    const type=['date','textarea'].includes(param.type)?param.type:'text';
    const input=field(editor,param.label+(param.required===false?'（選填）':''),initial,type,options,'deepParam-'+key);
    if(type==='textarea'){input.rows=4;input.placeholder='10   25\n12   23';}
    const invalidate=()=>{if(preview){preview=null;result.replaceChildren(e('p','muted','內容已修改，請重新預覽。'));}};
    input.addEventListener('input',invalidate);
    input.addEventListener('change',invalidate);
    return [key,input];
   });
   const run=button(tool.id==='numbers'?'計算並預覽摘要':'同意執行一次查詢並預覽摘要',async()=>{
    preview=null;
    result.replaceChildren(e('p','muted','正在取得摘要…'));
    const parameters=Object.fromEntries(fields.map(([key,input])=>[key,input.value]));
    try{
     const response=await U.call('agent_deep_tool',{profile_id:profileId,tool_id:tool.id,parameters,consent:true});
     if(!result.isConnected)return;
     preview={token:response.token,parameters};
     result.replaceChildren(e('strong','','將加入這份工作的摘要'),e('div','plain-text',summaryText(response.summary)),
      e('p','muted','請在 10 分鐘內建立計畫。若要移除，請改選「不使用資料工具」。'));
    }catch(error){result.replaceChildren(e('p','error',error.message));}
   },'button','deepPreviewTool');
   editor.append(e('p','muted','此操作不呼叫模型。工作確認執行後，助理只會收到資料摘要。'),run,result);
   readPreview=()=>{
    if(!picker.value)return '';
    if(picker.value!==tool.id||!preview||fields.some(([key,input])=>preview.parameters[key]!==input.value)){
     result.replaceChildren(e('p','error','請先預覽目前選擇的資料，或改選「不使用資料工具」。'));
     result.scrollIntoView({block:'center'});
     run.focus({preventScroll:true});
     return null;
    }
    return preview.token;
   };
  }
  picker.onchange=edit;
  readPreview=()=>{if(picker.value)throw Error('請先預覽資料摘要。');return '';};
 }

 async function refresh(active){
  panel.hidden=!active;
  if(!active||profileId===assistant.value)return;
  const current=++generation;
  profileId=assistant.value;
  readPreview=null;
  tools.replaceChildren();
  advice.textContent=profileId?'正在讀取本機經驗和工具…':'請先選擇執行助理。';
  if(!profileId)return;
  try{
   const data=await U.call('agent_deep_catalog',{profile_id:profileId});
   if(current!==generation||!panel.isConnected)return;
   advice.textContent=lessonText(data.lessons)||'尚無可套用的經驗。只會使用錯誤類別和改善建議，不會帶入舊對話或成果。';
   toolPicker(data.tools);
  }catch(error){
   if(current!==generation||!panel.isConnected)return;
   advice.textContent='無法讀取本機經驗和工具。'+error.message;
   tools.append(button('重新讀取',()=>{profileId=null;return refresh(true);},'button quiet'));
  }
 }
 function read(){
  if(profileId!==assistant.value||!readPreview)throw Error('請等待助理的資料工具和本機經驗載入。');
  const token=readPreview();
  if(token===null)return null;
  return {hours:Number(hours.value),parallel:Number(parallel.value),rounds:Number(rounds.value),learn:learn.checked,tool_token:token};
 }
 return {refresh,read};
}

function limits(deep){
 return '深度工作 · 最長 '+deep.hours+' 小時 · '+deep.parallel+' 路平行核對 · 最多 '+deep.rounds+' 輪';
}

function scope(parent,deep){
 const rows=e('dl','approval-fields deep-scope');
 rows.append(e('dt','','資料摘要'),e('dd','plain-text',deep.tools.map(summaryText).join('\n')||'未加入'),
  e('dt','','失敗經驗'),e('dd','plain-text',lessonText(deep.lessons)||'本次未加入'));
 parent.append(rows,e('p','muted','各步驟可收到需求、條件、選入的記憶、Skill、資料摘要及改善建議。其他助理依步驟取得指定的前置成果。主助理會在不同對話平行核對，整合當輪成果後自審，必要時依前輪草稿與建議修訂。'),
  e('p','','上限只計本機派發。達哥平台若已設定 A2A 助理委派或額外工具，請先向管理員確認實際權限與計費。'));
}

const verdicts={complete:'自審通過',revise:'需要修訂',needs_input:'需要補充'};
function expired(deadline){return !!deadline&&Date.parse(deadline)<=Date.now();}
function pausing(w){
 return w.authority?.version===3&&w.task?.state==='running'&&!!w.task.payload?.pause_requested;
}
function pauseInfo(w){
 if(pausing(w))return '已要求本批後暫停。請保持程式開啟，等候已派發的請求結束。若工作已完成、失敗或取消，以實際結果為準。';
 if(w.task?.state!=='paused')return '';
 if(expired(w.budget?.deadline))return '原截止時間已過，無法接續。已保存的草稿可供查看，尚未完成驗收。';
 if(w.busy)return '正在完成暫停程序，請稍候。';
 if(!w.recovery?.eligible)return w.recovery?.message||'目前無法接續，請核對原工作紀錄。';
 return '已保存進度，現在可以退出程式。暫停期間仍會計時，請在原期限內從「我的工作」核對後接續。';
}
function brief(panel,w){
 const rows=w.steps_status||[],deep=w.authority.deep;
 const latest=rows.at(-1)?.input?.definition;
 const current=rows.filter(s=>s.state==='running').map(s=>s.input?.definition?.title).filter(Boolean);
 const draft=rows.filter(s=>s.state==='succeeded'&&s.input?.definition?.action==='compose'&&s.output?.text).at(-1);
 const reviews=rows.filter(s=>s.state==='succeeded'&&s.input?.definition?.action==='assess'&&s.output?.decision);
 const box=e('section','deep-brief');
 box.append(e('h4','',latest?'記錄到第 '+latest.round+' 輪 · 最多 '+deep.rounds+' 輪':'尚無步驟紀錄'));
 if(current.length&&w.task.state==='running')box.append(e('p','muted','執行中　'+current.join('、')));
 if(!reviews.length)box.append(e('p','muted','尚無完成的自審紀錄。'));
 for(const review of reviews){
  const decision=review.output.decision;
  box.append(e('strong','','第 '+review.input.definition.round+' 輪 · '+(verdicts[decision.decision]||'請核對紀錄')),
   e('p','plain-text',decision.reason));
  if(decision.replan)box.append(e('p','plain-text deep-replan','修訂建議　'+decision.replan));
 }
 if(draft){
  const note=w.task.state==='succeeded'?'最近整合內容 · 請自行核實':'最近草稿 · 尚未完成驗收';
  box.append(e('h4','',note+'（第 '+draft.input.definition.round+' 輪）'),e('div','plain-text deep-draft',draft.output.text));
 }else box.append(e('p','muted','尚無整合草稿。各步驟已保存的內容可在工作紀錄查看。'));
 panel.append(box);
}
function progress(parent,w){
 const section=e('section','deep-progress');
 const rows=w.steps_status||[],rounds=new Map();
 section.append(e('h4','','各輪進度與修訂'));
 for(const row of rows){
  const def=row.input?.definition;
  if(!def?.round)continue;
  if(!rounds.has(def.round))rounds.set(def.round,[]);
  rounds.get(def.round).push(row);
 }
 if(!rounds.size)section.append(e('p','muted','尚無已記錄的步驟。'));
 for(const [round,steps] of rounds){
  const block=e('section','deep-round');
  const checks=steps.filter(row=>row.input.definition.action==='parallel'&&row.state==='succeeded').length;
  const review=steps.find(row=>row.input.definition.action==='assess'&&row.state==='succeeded')?.output?.decision;
  const head=e('div','deep-round-head');
  head.append(e('strong','','第 '+round+' 輪'),e('span','muted','平行核對已完成 '+checks+'／'+w.authority.deep.parallel+' 路'));
  if(review)head.append(e('strong','',verdicts[review.decision]||'請核對自審結果'));
  block.append(head);
  const list=e('ol','deep-round-list');
  for(const row of steps){
   const item=e('li');
   const title=row.input.definition.title?.replace(/^第 \d+ 輪 · /,'');
   item.append(U.badge(row.state),e('span','',title||row.step_id));
   list.append(item);
  }
  block.append(list);
  if(review?.reason)block.append(e('p','plain-text','自審理由　'+review.reason));
  if(review?.replan)block.append(e('p','plain-text deep-replan','修訂建議　'+review.replan));
  section.append(block);
 }
 parent.append(section);
}
window.qaDeepWork={addEntry,settings,limits,scope,progress,brief,pausing,pauseInfo,expired};
})();
