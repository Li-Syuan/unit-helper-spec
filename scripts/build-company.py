"""Private Windows WebView distribution from reviewed source and a clean CPython tree.

Local delivery only. Never copies an existing venv, app data, Git metadata,
network configuration, site packages or activation settings.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from code_zip_bundle import materialize

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT/'artifacts'/'QA-agent-WebView2.zip'
# git ls-files still lists unstaged deletions. Keep this exact so an unrelated
# missing source (including a future view) still stops the build.
RETIRED_SOURCES = {
    'desktop_app/'+name+'.py' for name in (
        'ui','login_view','workspace','dialogs','navigation','notifications','window_chrome','keyboard',
        'action_views','assistant_views','conversation_views','draft_views','outcome_views','report_views',
        'team_views','todo_views','workflow_views')
}
FILES = {
    'desktop_app/office_source.py','desktop_app/office_routines.py',
    'desktop_app/office.py','desktop_app/office_analysis.py','desktop_app/office_files.py',
    'desktop_app/web_assets/office.js','desktop_app/web_assets/office-brief.js',
    'desktop_app/office_briefs.py','desktop_app/office_digest.py',
    'desktop_app/office_coverage.py','desktop_app/office_editions.py','desktop_app/web_assets/office-editions.js',
    'desktop_app/deep_tools.py','desktop_app/deep_run.py','desktop_app/deep_work.py',
    'desktop_app/web_assets/deep-work.js',
    'start-app.bat', 'start-agent-demo.bat', 'company-start.bat', 'requirements.lock',
    'deployment.example.json', 'config.example.json', 'publisher.example.json',
    'scripts/doctor.py', 'scripts/check-launch.py', 'scripts/check-python.py',
    'scripts/manifest.py', 'scripts/install-offline.py', 'scripts/offline_bundle.py',
    'scripts/code_zip_bundle.py', 'offline-app/bundle-manifest.json',
    'docs/USER-GUIDE.md', 'docs/DATA-USAGE.md', 'docs/THIRD-PARTY-NOTICES.md',
    'docs/SKILLS.md', 'docs/AGENT-WORK.md', 'docs/ASSISTANT-INTEGRATION.md',
    'docs/LOGIN-AND-APP-ACCESS.md'
}
START = (b'@echo off\r\nsetlocal EnableExtensions DisableDelayedExpansion\r\n'
         b'cd /d "%~dp0app" || exit /b 1\r\n'
         b'if /i "%~1"=="--check" goto check\r\n'
         b'call company-start.bat\r\nexit /b %ERRORLEVEL%\r\n'
         b':check\r\ncall company-start.bat --check\r\nexit /b %ERRORLEVEL%\r\n')
GUIDE = """QA agent  ·  Windows x64  ·  WebView2

1. 完整解壓到新的本機資料夾，建議短路徑如 D:\\QA。不要直接在壓縮檔中執行。
2. 雙擊 START.bat，首次會用隨包 Python 3.10.4 與 69 個鎖定套件離線建立環境。
   首次安裝可能需要幾分鐘。請勿關閉安裝視窗。完成後不要移動已安裝目錄。
3. 第一次在「設定助理」輸入三欄
   Endpoint       公司提供的完整 HTTPS Assistants API 根網址，達哥通常以 /api/assts/v1 結尾
                  如果只有主機網址，可按「補上達哥 API 路徑」後核對。自訂 API 路徑請原樣保留。
   Assistant ID   公司提供的助理識別碼
   API key        個人金鑰，只存於 Windows 認證管理員
4. 「保存並同意基本檢查」最多 8 次合成模型請求，可能計費。聊天通過後按「開始使用」。
   若只想保存，請選「只保存，稍後檢查」。搜尋需另核准並實測。批准計畫才會執行。
5. 自動交辦可用後，開新對話點「試產週報」。範例只會填入草稿。按 Enter 送出，核對計畫後按「確認執行」。
   若計畫只有一段，可以先補充「請分成批次表、核對良率、交班摘要三段」。範例的整體良率應為 781 / 800，即 97.625%。
   「我的工作」可搜尋名稱、依狀態篩選或查看階段進度。中斷時先檢查原請求，未知送出不重送。
   一般自主工作最多 6 個動作、12 次執行請求、600 秒。
   長任務請選「我的工作」裡的「新增深度工作」。先核對資料摘要及計畫，再按「確認執行」。
   每次可選 6、24 或 48 小時、2 到 4 路平行核對、2 到 5 輪修訂。可提前完成或遇到缺口停止。
   深度工作最多 120 個動作及 160 次執行請求。平台內部委派及費用由公司管理。
   可縮到系統匣，工作期間請保持電腦喚醒、有網路且登入有效。關閉程式會停止執行。
6. 再次開啟仍雙擊 START.bat。新對話的「查看待處理工作」會列出可核對或補充的工作。
   點進工作後按「工作摘要」，可離線查看已保存的成果、未完成段落、用量與原期限。
   若卡在補問或隔天才重開，看到「以原需求重新交辦」時可先打開草稿。
   單一助理的分段工作可按「選入已完成成果」勾選或節錄，放入草稿後核對全文再同意送出規劃。
   若不確定請求有沒有送出，請勿重新交辦。請到「我的工作」篩選「未完成」查看紀錄。

不接公司 API 也能用「我的工作 → 辦公流程」。首次設定按「返回工作區」就能試做。
選 Excel 報表、會議紀錄或規格比對，按「試做範例」。換成自己的資料後按「本機核對」。
試產報表範例應是 1,105 件降到 1,042 件，MT-102 少 55 件。核對後可匯出新檔或勾選待辦。
「保存本期」會在電腦留下兩期文字和成果。下次開啟紀錄按「開始下期」即可沿用。
交週報時打開「工作彙整」，按日期與名稱選範圍，可選入辦公待辦，先核對明細再複製或匯出。
彙整稿保存後是獨立副本。從「已保存的彙整稿」按「沿用到本週」，可依相同條件重做新稿。
想自動備好週報，先為每份檔案設定例行核對，再到「工作彙整 → 定時備稿」選來源與時間。
請核對試排內容再授權。到期時有缺件會在 App 內提醒，不會寄信。請保持程式開啟。
若每次更新同一份本機檔案，按「設定例行核對」選頻率、台北時間與單一檔案。
核對試讀結果後再授權。程式保持開啟即可自動整理，有待處理事項時看「辦公流程」的提醒。
同一位置換檔也會讀取。有需要可暫停或移除設定，無須提供 API 金鑰。
個別催辦稿不會自動寄信。匯出含兩份稿件及完整明細，分享前請先核對。
操作及限制見 app/docs/USER-GUIDE.md。

長任務離線示範（安裝完成後）雙擊 app\\start-agent-demo.bat，只用預填示範值。
示範中的中斷是刻意安排，請按「檢查原請求（不重送）」再「取回／接續原工作」。

需 Windows x64、WebView2 Runtime、.NET Framework 4.6.2 以上、可寫入的本機目錄及組織允許。
若工具已開啟，請先檢查系統匣。新設定使用本機工作區，未接線 AD 不可當成公司登入。
本包未包含公司端點、金鑰、憑證、私人資料、.env、WebView2 或 .NET 安裝程式。
僅支援目前 Assistants Threads / Messages / Runs 契約，不保證任意 API 相容。
失敗時請查看內建連線診斷，不要公開密碼、金鑰、原始回覆或工作區資料。
套件與 Python 授權見 app\\docs\\licenses、app\\runtime\\python3104\\LICENSE.txt。
"""


def sources():
    # git ls-files excludes ignored local overrides. New files are named explicitly.
    reviewed = subprocess.check_output(['git','ls-files','-z'], cwd=ROOT).decode('utf8').split('\0')
    entries = FILES | {'desktop_app/agent_demo.py','desktop_app/web_login.py',
                       'desktop_app/web_assets/agent-demo.js','desktop_app/web_assets/login.html'}
    for name in reviewed:
        p=Path(name)
        if name.startswith('desktop_app/') and p.suffix.lower() in {
            '.py','.js','.css','.html','.ico','.png','.svg'} and name not in RETIRED_SOURCES:
            entries.add(name)
        elif name.startswith('docs/licenses/') and name.endswith('.txt'):
            entries.add(name)
        elif name.startswith('offline-app/packages/') and name.endswith('.whl'):
            entries.add(name)
    for name in sorted(entries):
        file=ROOT/name
        if file.resolve()!=file or not file.is_file():
            raise ValueError('Missing or linked source: '+name)
        yield name,file


def runtime_files(runtime):
    required={'python.exe','pythonw.exe','python310.dll','python3.dll','LICENSE.txt',
              'Lib/venv/__init__.py','Lib/ensurepip/__init__.py','DLLs/_sqlite3.pyd'}
    if not all((runtime/name).is_file() for name in required):
        raise ValueError('Missing CPython files')
    subprocess.run([str(runtime/'python.exe'),'-I','-B',str(ROOT/'scripts/check-python.py')],check=True)
    for path in sorted(runtime.rglob('*')):
        rel=path.relative_to(runtime)
        if path.is_symlink() or path.resolve()!=path:
            raise ValueError('Linked runtime path')
        if not path.is_file() or any(x.startswith('.') or x in ('__pycache__','site-packages') for x in rel.parts):
            continue
        if len(rel.parts)==1:
            if path.name not in required and path.suffix.lower()!='.dll':
                continue
        elif rel.parts[0] not in ('DLLs','Lib'):
            continue
        if rel.parts[0]=='Lib' and rel.parts[1].lower() in {'tkinter','idlelib','turtledemo','turtle.py'}:
            continue
        filename = path.name.lower()
        if filename == '_tkinter.pyd' or (filename.startswith(('tcl','tk')) and filename.endswith('.dll')):
            continue
        if path.name in {'sitecustomize.py','usercustomize.py'} or path.suffix.lower() in {
                '.pyc','.pyo','.pem','.crt','.pfx','.key','.pth','.sqlite3','.db','.env','.log','.json'}:
            raise ValueError('Unexpected runtime file: '+str(rel))
        yield 'runtime/python3104/'+rel.as_posix(),path


def build(runtime, destination):
    with tempfile.TemporaryDirectory() as tmp:
        verified=materialize(ROOT,Path(tmp))
        if len(verified['files'])!=69:
            raise ValueError('Unexpected number of wheels')
    files=dict(sources())
    if {Path(name).name for name in files if name.endswith('.whl')}!=set(verified['files']):
        raise ValueError('Package wheel list differs from lock')
    files.update(runtime_files(runtime.resolve()))
    destination.parent.mkdir(exist_ok=True,parents=True)
    temporary=destination.with_suffix('.partial')
    hashes=[]
    with zipfile.ZipFile(temporary,'w',zipfile.ZIP_DEFLATED,compresslevel=4) as archive:
        def add(name,data):
            hashes.append(hashlib.sha256(data).hexdigest()+'  '+name)
            archive.writestr('QA-agent/'+name,data)
        add('START.bat',START)
        add('README.txt',GUIDE.replace('\n','\r\n').encode('utf-8-sig'))
        for name,file in files.items():
            add('app/'+name,file.read_bytes())
        archive.writestr('QA-agent/SHA256SUMS.txt','\n'.join(hashes)+'\n')
    with zipfile.ZipFile(temporary) as archive:
        if archive.testzip() is not None:
            raise ValueError('Invalid ZIP')
    temporary.replace(destination)
    digest=hashlib.sha256(destination.read_bytes()).hexdigest()
    destination.with_suffix('.zip.sha256').write_text(digest+'  '+destination.name+'\n',encoding='ascii')
    print(json.dumps({'sha256':digest,'files':len(hashes),'bytes':destination.stat().st_size}))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--runtime',type=Path,required=True,help='Clean, approved Windows x64 CPython 3.10.4 tree')
    options=parser.parse_args()
    build(options.runtime,BUNDLE)
