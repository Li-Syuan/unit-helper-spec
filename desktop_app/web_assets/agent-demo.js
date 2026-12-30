// Bundled only by the isolated --agent-demo launcher. No credential crosses the bridge.
(() => {
 'use strict';
 const U=window.qaSkillUI,e=U.el,goal='__EXERCISE__';
 function start(){
  if(!window.qaDialogueContext?.().id){setTimeout(start,100);return;}
  const body=U.modal('長任務示範'),panel=e('section','demo-exercise');
  body.append(panel);
  panel.append(e('p','muted','QA agent   /   離線工作區'),e('h2','','中斷後，接著做完試產週報'),
   e('p','',goal),e('p','notice','使用合成資料，關閉即清除。請勿輸入真實金鑰。'));
  const endpoint=U.field(panel,'Endpoint','https://demo.invalid/v1','url');
  endpoint.id='demo-endpoint';endpoint.previousElementSibling.htmlFor=endpoint.id;
  const fields=e('div','demo-fields');panel.append(fields);
  const id=U.field(fields,'Assistant ID','demo','text'),key=U.field(fields,'API key','demo','password');
  id.id='demo-id';key.id='demo-key';key.autocomplete='off';
  for(const node of [id,key])node.previousElementSibling.htmlFor=node.id;
  panel.append(e('p','muted','示範網址與 demo / demo 已填好，不會連線。'),
   e('p','','① 預覽計畫並確認執行　→　② 巡檢表保存後模擬中斷　→　③ 檢查原請求並接續'));
  const error=e('p','error');error.setAttribute('role','alert');panel.append(error);
  const begin=e('button','button primary','建立示範計畫'),skip=e('button','button','自行探索');
  begin.id='demo-begin';skip.onclick=()=>U.closeModal();
  let job;
  begin.onclick=async()=>{
   if(!job&&(endpoint.value!=='https://demo.invalid/v1'||id.value!=='demo'||key.value!=='demo')){error.textContent='請使用 https://demo.invalid/v1 和 demo / demo。';endpoint.value='https://demo.invalid/v1';key.value='';return;}
   begin.disabled=true;skip.disabled=true;
   try{
    if(!job)job=await U.call('agent_create',{profile_id:'demo',goal,search:true,autonomous:true});
    key.value='';await window.qaAgentUI.openJob(job.id);U.closeModal();
   }catch(err){error.textContent=err.message;}
   finally{begin.disabled=false;skip.disabled=false;}
  };
  U.modalButtons(skip,begin);
 }
 window.addEventListener('pywebviewready',()=>setTimeout(start,300));
 document.addEventListener('qa-work-updated',({detail:w})=>{
  if(w.goal!==goal)return;
  const action=document.getElementById('agent-inspect')||document.getElementById('agent-preview');
  if(action)setTimeout(()=>action.scrollIntoView({block:'nearest'}),0);
  if(w.task?.state==='succeeded')document.getElementById('agent-job-result')?.scrollIntoView({block:'start'});
 });
})();
