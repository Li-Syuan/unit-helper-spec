"""WebView2 sign-in gate. Never expose the workspace bridge before a grant."""
import html
from pathlib import Path
import secrets
import threading

from .about import publisher_info
from .authentication import authenticate, AuthenticationError
from .demo_login import authenticate_demo
from .web_chrome import seal_navigation


class SignIn:
    def __init__(self, opened, demo_directory=None):
        self._open = opened
        self._demo = demo_directory
        self._lock = threading.Lock()
        self._pending = self._closing = self._done = False
        self._window = None

    def _closing_window(self):
        with self._lock:
            self._closing = True
            return not self._pending

    def submit(self, employee, password):
        with self._lock:
            if self._closing or self._pending or self._done or self._open is None:
                return '此登入視窗無法再次提交。'
            if not isinstance(employee, str) or not employee.strip() or not isinstance(password, str) or not password:
                return '請輸入工號與密碼。'
            self._pending = True
        grant = None
        try:
            if self._demo is not None:
                grant = authenticate_demo(employee.strip(), password, self._demo)
            else:
                grant = authenticate(employee.strip(), password)
            password = None
            with self._lock:
                if self._closing:
                    return '已取消登入。'
                self._done = True
            self._open(grant)
            grant = None  # The workspace owns and closes the identity now.
            return ''
        except AuthenticationError as exc:
            return str(exc)
        except Exception:
            return '登入或開啟工作區失敗，請關閉視窗後檢查設定。'
        finally:
            password = None
            if grant:
                grant.close()
            with self._lock:
                self._pending = False
                closing = self._closing
            if closing:
                self._window.destroy()

    def dismiss(self):
        if self._window:
            self._window.destroy()


def create_login(opened, *, demo_directory=None):
    import webview
    from .company_auth import is_configured
    demo = demo_directory is not None
    preview_only = opened is None
    enabled = not preview_only and (demo or is_configured())
    message = ('預覽模式，不會驗證身分或開啟工作區。' if preview_only else
               '離線展示使用 admin / admin，資料關閉後清除。' if demo else
               '登入密碼不會保存。' if enabled else 'AD 驗證尚未接線，請聯絡組織維護者。')
    author = publisher_info()
    contact = f"作者　{author['name']}　工號 {author['employee_id']}　分機 {author['phone']}"
    template = (Path(__file__).parent/'web_assets/login.html').read_text('utf-8')
    page = (template.replace('__NONCE__', secrets.token_urlsafe(24))
            .replace('__ACCOUNT__', '展示帳號' if demo else '工號')
            .replace('__STATUS__', message).replace('__DISABLED__', '' if enabled else 'disabled')
            .replace('__CONTACT__', html.escape(contact)))
    bridge = SignIn(opened if enabled else None, demo_directory)
    window = webview.create_window('QA agent · 登入', html=page, js_api=bridge, width=520, height=630,
                                   min_size=(410, 460), background_color='#141b27')
    bridge._window = window
    window.events.closing += bridge._closing_window
    window.events.loaded += lambda: seal_navigation(window)
    return window


def preview():
    import webview
    webview.settings['ALLOW_DOWNLOADS'] = False
    webview.settings['OPEN_EXTERNAL_LINKS_IN_BROWSER'] = False
    create_login(None)
    webview.start(gui='edgechromium', debug=False, private_mode=True)
