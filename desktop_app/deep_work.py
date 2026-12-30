"""Local options and consent boundaries for a single deep work order."""
from concurrent.futures import Future
import copy
import secrets
import time

from . import deep_tools


def execution_limits(hours):
    if type(hours) is not int or hours not in (6, 24, 48):
        raise ValueError('深度工作限 6、24 或 48 小時。')
    return dict(max_actions=120, max_requests=160, timeout_seconds=hours * 3600)


def options(value):
    if (not isinstance(value, dict) or set(value) != {'hours', 'parallel', 'rounds', 'learn', 'tool_token'}
            or type(value['parallel']) is not int or not 2 <= value['parallel'] <= 4
            or type(value['rounds']) is not int or not 2 <= value['rounds'] <= 5
            or type(value['learn']) is not bool or not isinstance(value['tool_token'], str)):
        raise ValueError('請選擇深度工作的時數、平行路數、驗收輪數與資料範圍。')
    return execution_limits(value['hours'])


class DeepPreviews:
    """Keep only a short-lived summary here. The caller owns the single work order."""

    def __init__(self, jobs):
        self.jobs = jobs
        self.engine = jobs.engine
        self.tokens = {}

    def _bind(self, profile_id):
        self.engine._ensure_open()
        binding = self.jobs.profiles.snapshot(profile_id)
        self.jobs.profiles.validate(binding)
        return binding

    def catalog(self, profile_id):
        with self.engine._lock:
            binding = self._bind(profile_id)
            return dict(tools=deep_tools.catalog(self.engine, profile_id),
                        lessons=deep_tools.lessons(self.engine.store, binding))

    def preview(self, profile_id, tool_id, parameters, consent):
        if consent is not True:
            raise ValueError('請確認本次資料工具與條件。')
        with self.engine._lock:
            binding = self._bind(profile_id)
            future = Future()
            self.engine._futures.add(future)
        try:
            summary = deep_tools.run_tool(self.engine, profile_id, tool_id, parameters)
            with self.engine._lock:
                if self._bind(profile_id) != binding:
                    raise ValueError('助理已變更，請重新預覽。')
                now = time.monotonic()
                self.tokens = {k: v for k, v in self.tokens.items() if v[0] > now}
                if len(self.tokens) >= 32:
                    self.tokens.pop(next(iter(self.tokens)))
                token = secrets.token_urlsafe(32)
                self.tokens[token] = (now + 600, binding, copy.deepcopy(summary))
                return dict(token=token, summary=summary)
        finally:
            with self.engine._lock:
                future.set_result(None)
                self.engine._futures.discard(future)

    def snapshot(self, value, profile_id):
        # Called under Engine._lock on the creation path only. Never rebuild an
        # approved snapshot from today's query results or recent job history.
        binding = self._bind(profile_id)
        tools = []
        if value['tool_token']:
            record = self.tokens.get(value['tool_token'])
            if not record or record[0] <= time.monotonic() or record[1] != binding:
                raise ValueError('工具預覽已使用、到期或助理修訂不同，請重新預覽。')
            tools.append(copy.deepcopy(record[2]))
        lessons = deep_tools.lessons(self.engine.store, binding) if value['learn'] else []
        return dict(hours=value['hours'], parallel=value['parallel'], rounds=value['rounds'],
                    lessons=lessons, tools=tools)
