"""Shared chat/work coordinator. Local links are recoverable; execution is unchanged."""
import json
from .dialogue_routing import VERSION


class WorkspaceTurns:
    def __init__(self,session):
        self.s=session
        session.dialogue.routing_allowed=self.allowed

    def allowed(self,assistant_id):
        binding=self.s.dialogue.validate_assistant(assistant_id)
        if not isinstance(binding,dict):return True
        with self.s.dialogue.store.connect() as db:
            row=db.execute('SELECT * FROM routing_checks WHERE profile_id=?',(binding['profile_id'],)).fetchone()
        return bool(row and row['revision']==binding['revision'] and row['contract']==VERSION and row['passed'])

    def catalog(self):
        from .dialogue_contracts import ASSISTANTS
        rows=getattr(self.s.dialogue.provider,'catalog',lambda:ASSISTANTS)()
        # The routing contract alone is enough to read an existing auto
        # conversation. New conversations should offer work only when this
        # exact assistant revision can also plan and execute it.
        ready=set()
        if any(row['id'].startswith('company:') for row in rows):
            for p in self.s.activation.status()['chat_profiles']:
                if (p['chat_status']==p['routing_status']=='passed' and
                        {'planner','compose','assess','autonomous'}.issubset(p['skill_roles'])):
                    ready.add(p['assistant_id'])
        return [dict(row,automatic=row['id'] in ready if row['id'].startswith('company:')
                     else self.allowed(row['id'])) for row in rows]

    def default_mode(self,assistant_id):
        return 'auto' if any(r['id']==assistant_id and r['automatic'] for r in self.catalog()) else 'chat'

    def jobs(self):
        self.s.assert_identity()
        # One consistent read, including the latest scheduled occurrence. Avoid
        # fetching reports, step contents, prompts and memories for list cards.
        with self.s.store.connection() as db:
            rows=db.execute('''
                WITH latest AS (
                    SELECT json_extract(payload,'$.workflow.id') AS wid, MAX(rowid) AS rid
                    FROM tasks WHERE kind='workflow' GROUP BY wid
                )
                SELECT o.id,w.id AS workflow_id,w.goal,COALESCE(t.state,w.state) AS state,
                    COALESCE(t.id,w.task_id) AS task_id,json_extract(o.data,'$.source_thread') AS source_thread,
                    COALESCE(t.finished_at,t.created_at,w.updated_at) AS updated_at,
                    json_extract(t.payload,'$.workflow.agent.version') AS version,
                    json_array_length(t.payload,'$.workflow.agent.composition_stages') AS stages_count,
                    json_extract(t.payload,'$.workflow.agent.limits') AS limits_json,
                    json_extract(t.payload,'$.agent_budget') AS budget_json,
                    s.step_id,s.state AS step_state,json_extract(s.input,'$.definition.role') AS role
                FROM work_orders o JOIN workflows w ON w.id=json_extract(o.data,'$.workflow_id')
                LEFT JOIN latest l ON l.wid=w.id
                LEFT JOIN tasks t ON t.id=COALESCE((SELECT id FROM tasks WHERE rowid=l.rid),w.task_id)
                LEFT JOIN workflow_steps s ON s.task_id=t.id
                WHERE json_extract(o.data,'$.kind')='agent-v1' AND (t.state IS NULL OR t.state!='deleted')
                ORDER BY w.updated_at DESC,o.rowid DESC,s.position''').fetchall()
        jobs={}
        for row in rows:
            if row['id'] not in jobs:
                job={k:row[k] for k in ('id','workflow_id','goal','state','task_id','source_thread','updated_at')}
                job['progress']=None
                jobs[row['id']]=job
                if row['version'] in (2,3):
                    budget=json.loads(row['budget_json'] or '{}')
                    limits=json.loads(row['limits_json'])
                    mode=self.s.agents.next_action(row['task_id']) if row['state'] in ('failed','paused') else None
                    job['progress']={'completed':0,'last_role':None,'running_role':None,'next':mode,
                        'remaining_actions':max(0,limits['max_actions']-len(budget.get('actions',[]))),
                        'remaining_requests':max(0,limits['max_requests']-len(budget.get('requests',[]))),
                        'deadline':budget.get('deadline')}
                    if row['stages_count']:
                        job['progress']['stages_count']=row['stages_count']
            progress=jobs[row['id']]['progress']
            if progress and row['step_state']=='succeeded' and (row['version']==3 or row['step_id'].startswith('qa_action_')):
                progress['completed']+=1
                progress['last_role']=row['role']
            if progress and row['state']=='running' and row['step_state']=='running':
                progress['running_role']=row['role']
        return list(jobs.values())

    def _target(self,state):
        if not state.get('active_job'):return None
        try:
            job=self.s.agents.state(state['active_job'])
            if job['source_thread']!=state['id']:raise ValueError('工作來源不一致。')
            return job
        except ValueError:return None

    def state(self,tid):
        self.s.assert_identity();state=self.s.dialogue.state(tid)
        state['work']=self._target(state)
        # Reconcile an interrupted local link only; never dispatch on reads/reopen.
        for route in state['routes']:
            if route['job_id']:continue
            import hashlib
            key='turn-'+hashlib.sha256((tid+':'+route['request_id']).encode()).hexdigest()
            try:job=self.s.agents.state(key)
            except ValueError:continue
            route['job_id']=key
        state['composing_work']=bool(state['work'] and not state['work'].get('task') and state['work']['state'] in {'draft','ready','planning'})
        return state

    def select(self,tid,job_id=None,skill_id=None):
        with self.s.engine._lock,self.s.dialogue.lock:
            self.s.engine._ensure_open();self.s.dialogue.state(tid)
            if job_id and self.s.agents.state(job_id)['source_thread']!=tid:raise ValueError('工作屬於其他對話。')
            if skill_id and not self.s.skills.get(skill_id)['enabled']:raise ValueError('Skill 已停用。')
            with self.s.dialogue.store.connect() as db:
                db.execute('INSERT OR IGNORE INTO workspace_views(thread_id) VALUES(?)',(tid,))
                db.execute('UPDATE workspace_views SET active_job=?,skill_id=? WHERE thread_id=?',(job_id,skill_id,tid))
        return self.state(tid)

    def send(self,tid,text,request_id,skill_id=None):
        with self.s.engine._lock,self.s.dialogue.lock:
            self.s.engine._ensure_open();state=self.state(tid)
            with self.s.dialogue.store.connect() as db:
                previous=db.execute('SELECT thread_id,text,status FROM requests WHERE request_id=?',(request_id,)).fetchone()
            if previous:
                if previous['thread_id']!=tid or previous['text']!=text:raise ValueError('請求識別已用於其他內容。')
                if previous['status']=='completed':return state
                raise ValueError('原請求尚未完成，請檢查原請求，不要重新送出。')
            if state['composing_work']:raise ValueError('請補充目前工作，或另開對話。')
            selection={}
            if skill_id:
                skill=self.s.skills.get(skill_id)
                if not skill['enabled']:raise ValueError('Skill 已停用。')
                selection={'skill_id':skill_id,'skill_revision':skill['revision']}
        result=self.s.dialogue.send(tid,text,request_id,routing_input=selection)
        route=next((r for r in result['routes'] if r['request_id']==request_id),None)
        if route and route['proposal'] and route['proposal']['kind']=='work':
            try:return self.propose(tid,request_id)
            except ValueError as exc:
                # A valid conversation remains complete even if work capability is absent.
                result=self.state(tid);result['work_notice']=str(exc);return result
        return self.state(tid)

    def propose(self,tid,request_id):
        s=self.s
        with s.engine._lock,s.dialogue.lock:
            s.engine._ensure_open();state=s.dialogue.state(tid)
            if state['busy'] or s.dialogue.planning_pending(tid):raise ValueError('請等待目前請求結束。')
            with s.dialogue.store.connect() as db:
                row=db.execute('SELECT r.*,q.text,q.status,q.revision FROM dialogue_routes r JOIN requests q USING(request_id) WHERE r.request_id=? AND r.thread_id=?',(request_id,tid)).fetchone()
            if not row or row['status']!='completed' or not row['proposal']:raise ValueError('沒有已完成的工作建議。')
            proposal=json.loads(row['proposal']);selection=json.loads(row['selection'])
            if row['decision']=='chat':raise ValueError('此建議已選擇直接回答。')
            if proposal['kind'] not in {'work','clarify'}:raise ValueError('普通聊天不是工作建議。')
            if not row['job_id'] and state['revision']!=row['revision']+1:raise ValueError('已有較新的對話，請重新提出需求。')
            binding=s.dialogue.validate_assistant(state['assistant_id'])
            pid=binding['profile_id'] if isinstance(binding,dict) else 'demo'
            if row['job_id']:return self.state(tid)
            # Keep the original numbers, exceptions and output format even when
            # the router compresses a long request to a one-line suggestion.
            goal=row['text'].strip()
            hint=proposal['goal'].strip() if proposal['kind']=='work' else ''
            job=s.agents.create(pid,goal,source_thread=tid,search=proposal['search'],source_request_id=request_id,
                                routing_hint=hint if hint!=goal else '',**selection)
            with s.dialogue.store.connect() as db:
                db.execute('UPDATE dialogue_routes SET job_id=?,decision=\'work\' WHERE request_id=?',(job['id'],request_id))
                db.execute('INSERT OR IGNORE INTO workspace_views(thread_id) VALUES(?)',(tid,))
                db.execute('UPDATE workspace_views SET active_job=? WHERE thread_id=?',(job['id'],tid))
        return self.state(tid)

    def restart(self,tid,job_id,prior_task_id,profile_id,goal,**options):
        """An explicit new plan targets the same conversation, never the old run."""
        with self.s.engine._lock,self.s.dialogue.lock:
            self.s.engine._ensure_open()
            state=self.state(tid)
            work=state['work']
            if (not work or work['id']!=job_id or not work.get('task')
                    or work['task']['id']!=prior_task_id or state['busy']
                    or self.s.dialogue.planning_pending(tid)):
                raise ValueError('原工作已變更或仍在處理，請重新開啟再交辦。')
            return self.s.agents.create(profile_id,goal,source_thread=tid,prior_task_id=prior_task_id,
                                        select_source=True,**options)

    def reply(self,tid,job_id,revision,text,answers=None):
        with self.s.engine._lock,self.s.dialogue.lock:
            state=self.state(tid)
            if state['active_job']!=job_id or not state['composing_work']:raise ValueError('目前沒有可補充的計畫。')
            self.s.agents.reply(job_id,revision,text,answers or {})
            with self.s.dialogue.store.connect() as db:
                db.execute("UPDATE thread_views SET draft=CASE WHEN draft=? THEN '' ELSE draft END,revision=revision+1 WHERE thread_id=?",(text,tid))
        return self.state(tid)

    def choose(self,tid,request_id,choice):
        if choice=='work':return self.propose(tid,request_id)
        if choice!='chat':raise ValueError('請選擇直接回答或建立工作計畫。')
        with self.s.dialogue.lock,self.s.dialogue.store.connect() as db:
            state=self.s.dialogue.state(tid)
            row=db.execute('SELECT r.*,q.revision FROM dialogue_routes r JOIN requests q USING(request_id) WHERE r.request_id=? AND r.thread_id=?',(request_id,tid)).fetchone()
            if not row or not row['proposal'] or json.loads(row['proposal'])['kind']!='clarify' or row['job_id'] or row['decision'] or state['busy'] or state['revision']!=row['revision']+1:raise ValueError('此選擇已失效。')
            db.execute("UPDATE dialogue_routes SET decision='chat' WHERE request_id=?",(request_id,))
        return dict(self.state(tid),suggested_draft='請直接回答上一個問題，不要建立工作計畫。')
