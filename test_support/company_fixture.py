"""Synthetic company server shared by GUI and crash-recovery checks."""
import json
import re

import httpx

from test_support.assistants_mock import AssistantsMock
from tests.test_workspace_turns import WorkspaceTurnTests, envelope


class CompanyFixture:
    def __init__(self, directory, *, staged, drop_reply=True):
        self.staged = staged
        self.drop_reply = drop_reply
        self.directory = directory
        self.server = AssistantsMock()
        self.replies = WorkspaceTurnTests()
        self.replies.calls = []
        self.marker = ''
        self.dropped = False
        self.new_thread = None

    def staged_reply(self, pid, i):
        if i == 9:
            steps = [{'id':name, 'role':'compose', 'kind':'assistant', 'profile_id':pid,
                      'title':title, 'instruction':title+'，保留批號', 'inputs':inputs}
                     for name,title,inputs in [('table','整理試產筆記',[]), ('check','核對批號',['table']),
                                                ('report','產出週報',['table','check'])]]
            return json.dumps({'message':'三段整理','questions':[],'steps':steps})
        if i in (10,12,14):
            n = (i-10)//2
            return json.dumps({'action':'compose','role':'compose','profile_id':pid,
                               'instruction':f'依第 {n+1} 段檢查批號','reason':'合成資料',
                               'inputs':[f'qa_action_{k+1}' for k in range(n)]})
        if i in (11,13,15):
            return json.dumps({'text':{11:'原始合成表 A57',13:'核對批號 A57',15:'已完成合成週報 A57'}[i],'facts':{}})
        if i == 16:
            return envelope('work','準備第二份計畫','請整理交班內容')
        if i == 17:
            stages = [('notes','整理交班紀錄',[]), ('review','核對交班項目',['notes']),
                      ('handoff','產出交班清單',['notes','review'])]
            steps = [{'id':name, 'role':'compose', 'kind':'assistant', 'profile_id':pid,
                      'title':title, 'instruction':title+'，標明需要補充的項目', 'inputs':inputs}
                     for name,title,inputs in stages]
            return json.dumps({'message':'交班整理分三段','questions':[],'steps':steps})
        if i in (18,20):
            return json.dumps({'action':'compose','role':'compose','profile_id':pid,
                               'instruction':'整理交班紀錄' if i==18 else '核對交班項目',
                               'inputs':[] if i==18 else ['qa_action_1'],'reason':'依照核准段落整理'})
        if i in (19,21):
            text = '原始交班紀錄 A57-local-ONLY' if i==19 else '已核對交班項目 B92-reviewed'
            return json.dumps({'text':text,'facts':{}})
        if i == 22:
            return json.dumps({'action':'ask','role':'','profile_id':'','instruction':'請指定班別',
                               'inputs':[],'reason':'尚缺班別'})
        if i == 23:
            return json.dumps({'message':'請確認班別','steps':[],
                               'questions':[{'id':'shift','text':'是早班嗎？','type':'boolean','options':[]}]})
        assert i == 24
        return self.replies.activation_reply([], 'synthetic', {'profile_id':pid}, {'step_id':'planner'})

    def request(self, request):
        # Exercise SDK serialization and actual thread/message/run receipts.
        assert request.url.host == 'company-smoke.test'
        assert request.headers.get('authorization') == 'Bearer synthetic-only'
        if request.method == 'POST' and request.url.path.endswith('/messages'):
            content = json.loads(request.content)['content']
            marker = re.search(r'QA-[a-f0-9]+', content)
            if marker:
                self.marker = marker.group()
        if request.method == 'POST' and request.url.path.endswith('/runs'):
            body = json.loads(request.content)
            assert body['assistant_id'] == 'asst_synthetic'
            assert body['tool_choice'] == 'none'
            pid = json.loads((self.directory/'assistants.json').read_text('utf-8'))['default']
            i = len(self.server.runs)
            if i < 2:
                assert self.marker
                reply = envelope('work', self.marker, self.marker) if i else envelope(text='OK')
            elif i == 8:
                reply = envelope('work', '準備計畫', '請整理試產筆記')
            elif self.staged and i>=9:
                reply = self.staged_reply(pid,i)
            elif i == 11:
                reply = json.dumps({'text':'已完成合成週報','facts':{}})
            else:
                step = {2:'planner',3:'compose',4:'assess',5:'decision_1',6:'decision_2',
                        7:'decision_3',9:'planner',10:'decision_1'}[i]
                reply = self.replies.activation_reply([], 'synthetic', {'profile_id':pid}, {'step_id':step})
            self.server.reply = reply
        response = self.server.handle(request)
        if (self.staged and self.drop_reply and not self.dropped and len(self.server.runs)==14
                and request.method=='GET' and request.url.path.endswith('/messages')):
            self.dropped = True
            raise httpx.ReadTimeout('lost synthetic reply after successful run',request=request)
        return response
