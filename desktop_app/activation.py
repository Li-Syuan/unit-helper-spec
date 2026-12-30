"""Deployment defaults and explicit two-turn activation. No metadata prerequisite."""
import json
import ipaddress
import os
import re
import ssl
import uuid
import threading
from pathlib import Path
from urllib.parse import unquote, urlsplit
from .assistant_errors import AssistantFailure
from .dialogue_service import stamp
from .connection_diagnostics import measured, diagnostic_respond, failure_details

DAVINCI_PATH='/api/assts/v1'


def davinci_endpoint(value):
    """Expand a deployment origin only when the user selects the platform shortcut."""
    if not isinstance(value,str) or len(value)>4096-len(DAVINCI_PATH):
        raise ValueError('請填達哥的 HTTPS 主機網址。')
    origin=_https_url(value.strip())
    _check_service(origin)
    if origin.path.rstrip('/') not in ('',DAVINCI_PATH):
        raise ValueError('已有自訂路徑，請保留公司提供的完整 Assistants 端點。')
    return origin._replace(path=DAVINCI_PATH).geturl()


def _check_service(url):
    if url.hostname.lower().rstrip('.').endswith('.atlassian.net'):
        raise ValueError('這是文件網站。請改填公司達哥的 HTTPS Assistants API 端點。')
    path=url.path.rstrip('/').lower()
    if (path.endswith(('/chat/completions','/responses','/pluginapi','/login','/api/dispatch-available-models'))
            or DAVINCI_PATH+'/' in path):
        raise ValueError('請填 Assistants API 根網址，例如公司主機加 /api/assts/v1。請勿填登入、模型或工具路徑。')


def _https_url(value):
    """Validate locally before showing a destination or changing any credential."""
    try:
        if (not isinstance(value,str) or not value.isprintable() or
                any(c.isspace() or c in '\\?#' for c in value)):
            raise ValueError()
        url=urlsplit(value)
        # The SDK appends operations to the original raw path. Decode only for
        # validation, including each segment separately so escaped '/' is invalid.
        for part in url.path.split('/'):
            if part in ('.', '..'):
                raise ValueError()
            if '%' in part:
                name=unquote(part,errors='strict')
                if (not re.fullmatch(r'[\w.~ -]+',name) or name!=name.strip()
                        or not name.strip('. ')):
                    raise ValueError()
        if url.netloc.startswith('['):
            ipaddress.IPv6Address(url.hostname)
        else:
            # A single trailing root dot is valid. Empty internal labels are not.
            host=(url.hostname or '').removesuffix('.')
            if len(host)>253 or any(not 1<=len(label)<=63 for label in host.split('.')):
                raise ValueError()
        if (url.scheme!='https' or not url.hostname or url.port==0 or
                not re.fullmatch(r'(?:[a-zA-Z0-9_.-]+|\[[0-9a-fA-F:.]+\])(?::[0-9]+)?',url.netloc) or
                url.hostname.rstrip('.') in ('','openai.com','api.openai.com') or
                '//' in url.path):
            raise ValueError()
        return url
    except ValueError:
        raise ValueError('請填組織 HTTPS 網址，不可含帳密、查詢參數或片段。') from None


def resolve_destination(assistant_id,endpoint=None,*,current='',wire_mode='unconfigured'):
    """Resolve a bare ID or a full Assistants resource URL, without any I/O."""
    if not isinstance(assistant_id,str) or not assistant_id.isprintable() or len(assistant_id)>4400:
        raise ValueError('請填有效 Assistant ID 或完整助理網址。')
    if endpoint is not None and (not isinstance(endpoint,str) or not endpoint.isprintable()):
        raise ValueError('請填有效 HTTPS endpoint。')
    aid=assistant_id.strip()
    target=current if endpoint is None else endpoint.strip()
    resource=None
    if '/' in aid:
        resource=_https_url(aid)
        path,marker,aid=resource.path.removesuffix('/').rpartition('/assistants/')
        if not marker or '/' in aid:
            raise ValueError('請貼上以 /assistants/<ID> 結尾的完整 HTTPS 助理網址。')
        if not target:
            target=current or resource._replace(path=path).geturl()
    if not re.fullmatch(r'[\w.~:-]{1,256}',aid) or aid in ('.','..'):
        raise ValueError('請填有效 Assistant ID 或完整助理網址。')
    if not target:
        raise ValueError('尚未設定端點。請貼上完整 HTTPS 助理網址，或填入 Endpoint。')
    if len(target)>4096:
        raise ValueError('請填有效 HTTPS endpoint。')
    base=_https_url(target)
    _check_service(base)
    if resource and (base.hostname,base.port or 443,base.path.rstrip('/'))!=(resource.hostname,resource.port or 443,path):
        raise ValueError('助理網址與端點不符。請核對網址，若要更換端點請填入新端點並確認。')
    changed=bool(current and current!=target) or wire_mode not in ('unconfigured','assistants')
    return {'assistant_id':aid,'endpoint':target,'changed':changed}


def deployment(path=None):
    path=Path(path or os.environ.get('UNITHELPER_DEPLOYMENT_FILE') or Path(__file__).resolve().parents[1]/'deployment.json')
    if not path.exists():return None
    try:
        if path.stat().st_size>16384:raise ValueError()
        data=json.loads(path.read_text('utf-8-sig'))
        if set(data)!={'version','protocol','endpoint','ca_bundle'} or data['version']!=1 or data['protocol']!='assistants':raise ValueError()
        _https_url(data['endpoint'])
        if data['ca_bundle'] is not None:
            if not isinstance(data['ca_bundle'],str) or not data['ca_bundle']:raise ValueError()
            ca=Path(data['ca_bundle']);ca=ca if ca.is_absolute() else path.parent/ca
            ssl.create_default_context(cafile=str(ca))
            data['ca_bundle']=str(ca.resolve())
        return data
    except Exception:raise ValueError('部署設定或 CA 無效，請聯絡部署者；沒有停用 TLS 或改送其他端點。') from None


class Activation:
    def __init__(self,session,*,load_defaults=True):
        self.s=session;self.error='';self._lock=threading.RLock();self._runs={}
        if load_defaults:
            try:
                d=deployment()
                if d:
                    current=session.profiles.data
                    # Optional deployment defaults seed an empty installation only.
                    # Explicitly saved user destinations survive reopening unchanged.
                    if not current['endpoint']:
                        session.profiles.set_endpoint(d['endpoint'])
                        if current['wire_mode']=='unconfigured':session.profiles.set_wire_mode('assistants')
                    if session.profiles.data['endpoint']==d['endpoint'] and d['ca_bundle']:
                        session.profiles.legacy['ca_bundle']=d['ca_bundle']
            except ValueError as exc:self.error=str(exc)

    def status(self):
        self.s.assert_identity();p=self.s.profiles;d=getattr(p,'data',{})
        available=bool(not self.error and self.s.activation_enabled and not self.s.trial and not self.s.demo_session)
        configured=bool(available and d.get('endpoint') and d.get('wire_mode')=='assistants')
        rows=[]
        for row in p.items(True):
            if row['id']=='demo':continue
            with self.s.dialogue.store.connect() as db:
                r=db.execute('SELECT * FROM activation_checks WHERE profile_id=?',(row['id'],)).fetchone()
                route=db.execute('SELECT * FROM routing_checks WHERE profile_id=?',(row['id'],)).fetchone()
            proof=self.s.skills.proof(row['id'],row['revision'])
            rows.append({'id':row['id'],'name':row['name'],'revision':row['revision'],
                'assistant_id':f"company:{row['id']}:{row['revision']}",
                'chat_status':'passed' if r and r['revision']==row['revision'] and r['passed'] else 'not_tested',
                'routing_status':'passed' if route and route['revision']==row['revision'] and route['contract']==1 and route['passed'] else 'not_tested',
                'skill_roles':proof['roles'] if proof else [],'search_approved':bool(row.get('search_policy',{}).get('tools'))})
        return {'available':available,'configured':configured,'needed':available and not rows,'chat_profiles':rows,
            'endpoint':d.get('endpoint',''),'wire_mode':d.get('wire_mode','unconfigured'),
            'message':self.error or ('填入 Endpoint、Assistant ID 和 API key。保存後可另行測試。' if available else '此隔離示範／試用入口不設定真實助理；請用一般桌面入口。')}

    def resolve(self,assistant_id,endpoint=None):
        self.s.assert_identity()
        if self.error or not self.s.activation_enabled or self.s.trial or self.s.demo_session:
            raise ValueError(self.status()['message'])
        with self.s.profiles.lock:
            data=self.s.profiles.data
            return resolve_destination(assistant_id,endpoint,current=data['endpoint'],wire_mode=data['wire_mode'])

    def save(self,assistant_id,api_key,endpoint=None,confirm_endpoint_change=False):
        if not isinstance(api_key,str) or not api_key.strip() or len(api_key)>8192:raise ValueError('請填 API key。')
        api_key=re.sub(r'(?i)^Bearer[ ]+','',api_key.strip(),count=1)
        if not re.fullmatch(r'[!-~]+',api_key) or api_key.lower()=='bearer':
            raise ValueError('請只貼一個 API key，不要包含標頭、換行或空白。')
        s=self.s
        with s.engine._lock,s.dialogue.lock,s.company_probe.condition,s.profiles.lock:
            s.engine._ensure_open()
            resolved=self.resolve(assistant_id,endpoint)
            if s.engine.has_inflight() or s.dialogue.has_inflight() or s.company_probe.has_inflight():raise ValueError('請等待背景請求結束，再保存連線。')
            if resolved['changed'] and confirm_endpoint_change is not True:raise ValueError('變更端點或協定會撤銷舊憑證與能力，舊對話保留唯讀；請明確確認。')
            assistant_id=resolved['assistant_id']
            s.profiles.set_endpoint(resolved['endpoint'])
            if s.profiles.data['wire_mode']!='assistants':s.profiles.set_wire_mode('assistants')
            existing=next((p for p in s.profiles.items() if p.get('assistant_id')==assistant_id),None)
            pid=s.profiles.save(existing['name'] if existing else '我的助理',assistant_id,existing.get('notes','') if existing else '',profile_id=existing['id'] if existing else None)
            s.profiles.save_profile_key(pid,api_key);s.profiles.set_default(pid)
            b=s.profiles.snapshot(pid)
            return {'profile_id':pid,'assistant_id':f"company:{pid}:{b['revision']}",'saved':True}

    @measured('chat')
    def test(self,pid,consent,*,routing=False,cancelled=None):
        if consent is not True:raise ValueError('測試會傳送兩輪合成訊息，請先確認。')
        if not self.status()['configured']:raise ValueError(self.status()['message'])
        if pid=='demo':raise ValueError('示範模式不是真實啟用測試。')
        def perform(binding):
            marker='QA-'+uuid.uuid4().hex[:12];cid='activation:'+uuid.uuid4().hex
            history=[];checks=[];passed=False;route_ok=routing;assertion_code=None
            stopped=cancelled or (lambda:False)
            try:
                prompts=(f'這是合成連線測試。請記住測試代號 {marker}，只回答 OK。不要使用工具。','請只回覆上一輪的測試代號，不要使用工具。')
                if routing:
                    from .dialogue_routing import PROMPT,parse
                    history=[{'role':'user','content':PROMPT}]
                    prompts=(f'合成測試，請記住代號 {marker}。這是普通聊天，text只填 OK。',
                        '請幫我把上一輪測試代號整理成一份文字成果，不搜尋。這是工作建議測試，text只填上一輪代號，goal必須包含代號；不執行。')
                for n,prompt in enumerate(prompts):
                    if stopped():raise ValueError('cancelled')
                    s=self.s;s.assert_identity();history.append({'role':'user','content':prompt})
                    result=diagnostic_respond(s,history,'chat',binding,context={'conversation_id':cid,'request_id':cid+':'+str(n),
                        'operation':'activation','search_authorized':False,'cancelled':lambda:s.engine._closed or stopped()})
                    shown=result
                    if routing:
                        try:
                            obj=parse(result);shown=obj['text']
                            route_ok=route_ok and obj['kind']==('chat' if n==0 else 'work') and not obj['search'] and (n==0 or marker in obj['goal'])
                        except ValueError:route_ok=False
                    if stopped():raise ValueError('cancelled')
                    if not isinstance(shown,str) or not shown.strip() or (n==1 and shown.strip()!=marker):
                        assertion_code='CONTEXT_ASSERTION';raise ValueError('context_assertion_failed')
                    history.append({'role':'assistant','content':result});checks.append({'round':n+1,'status':'passed'})
                passed=True;message='聊天兩輪及上下文斷言通過；Skill 與搜尋需另外測試。'
            except Exception as exc:
                detail=failure_details(self.s,exc,'chat_assertion',stopped())
                if assertion_code and not stopped():detail['code']=assertion_code
                code=detail['code']
                hints={'AUTHENTICATION':'檢查 API key。','FORBIDDEN':'確認此金鑰有該助理權限。','NOT_FOUND':'核對 Assistant ID 與部署端點。',
                    'TRANSPORT':'請部署者檢查網路及 CA。','TIMEOUT':'服務等待逾時；沒有自動重送。','RATE_LIMIT':'服務限制請求，請稍後明確測試。'}
                message=hints.get(code,'回覆格式、上下文或本機設定未通過；請查看安全錯誤編號。')
                checks.append({'round':len(checks)+1,'status':'cancelled' if stopped() else 'failed',**detail})
            self.s.assert_identity();self.s.profiles.validate(binding)
            if self.s.engine._closed:raise ValueError('工作區已關閉。')
            with self.s.dialogue.store.connect() as db:
                db.execute('INSERT OR REPLACE INTO activation_checks VALUES(?,?,?,?)',(pid,binding['revision'],int(passed),stamp()))
                if routing:db.execute('INSERT OR REPLACE INTO routing_checks VALUES(?,?,1,?,?)',(pid,binding['revision'],int(passed and route_ok),stamp()))
            return {'passed':passed,'routing_passed':bool(passed and route_ok),'checks':checks,'message':message,'assistant_id':f"company:{pid}:{binding['revision']}"}
        return self.s.skills._remote(pid,perform)

    def progress(self,pid):
        with self._lock:
            r=self._runs.get(pid)
            return {'running':bool(r and r['running']),'stages':list(r['stages']) if r else [],'cancelled':bool(r and r['cancel'].is_set())}

    def cancel(self,pid):
        with self._lock:
            r=self._runs.get(pid)
            if r:r['cancel'].set()
        return self.progress(pid)

    def run(self,pid,consent,*,expected_revision=None):
        if consent is not True:raise ValueError('請明確同意最多八次合成請求。')
        binding=self.s.profiles.snapshot(pid)
        revision=binding['revision']
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision!=revision):
            raise ValueError('助理設定已變更，請重新開啟設定並確認檢查對象。')
        with self._lock:
            if any(r['running'] for r in self._runs.values()):raise ValueError('啟用檢查仍在進行。')
            record={'running':True,'stages':[],'cancel':threading.Event()};self._runs[pid]=record
        try:
            # Carry the original revision through the measured entry points.
            # A save can race the gap between validate() and a probe's reservation.
            options={'cancelled':record['cancel'].is_set,'expected_revision':revision}
            for name,operation in [('chat',lambda:self.test(pid,True,routing=True,**options)),
                    ('work',lambda:self.s.agents.probe(pid,True,**options)),
                    ('autonomous',lambda:self.s.agents.autonomy_probe(pid,True,**options))]:
                self.s.engine._ensure_open();self.s.profiles.validate(binding)
                if record['cancel'].is_set():break
                result=operation()
                record['stages'].append({'stage':name,**result})
                if not result['passed']:break
            return dict(self.progress(pid),running=False,assistant_id=f"company:{pid}:{binding['revision']}",capabilities=self.status())
        finally:
            with self._lock:record['running']=False
