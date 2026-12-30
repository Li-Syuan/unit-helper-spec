import argparse
import sys

def main():
    parser = argparse.ArgumentParser(description="QA agent 本機版")
    parser.add_argument('--ui',choices=['web'],default='web',help='使用 WebView 介面')
    parser.add_argument('--login-preview',action='store_true',help='僅預覽登入畫面，不驗證 AD、不啟動工作區')
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--agent-demo",action="store_true",help="離線三欄啟用與長任務中斷恢復示範")
    source.add_argument("--demo-login",action="store_true",help="admin/admin 離線登入展示，只開暫存合成資料")
    source.add_argument("--config", help="本機 JSON 設定路徑")
    source.add_argument("--groq-trial", action="store_true", help="使用 .env 與獨立資料區試用 Groq 外部 AI")
    args = parser.parse_args()
    if sys.version_info[:3] != (3, 10, 4):
        raise SystemExit("請使用專案 Python 3.10.4 環境；先執行 scripts/setup.ps1。")
    if (args.agent_demo or args.demo_login) and args.login_preview:
        parser.error('展示模式不能混用登入預覽。')
    if args.login_preview:
        from .web_login import preview
        preview()
        return
    from .web_app import launch
    if not launch(args.config, groq_trial=args.groq_trial, **({'agent_demo':True} if args.agent_demo else {'demo_login':True} if args.demo_login else {})):
        raise SystemExit(1)

if __name__ == "__main__": main()
