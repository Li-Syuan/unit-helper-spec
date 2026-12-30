## 純 WebView2 公司包與開發驗證

拿到 `QA-agent-WebView2.zip` 請整包解壓，首次雙擊 `START.bat`，日後從同一位置啟動。此版本內附 Python 3.10.4 x64 與 69 個鎖定套件，仍需 Windows x64、WebView2 Runtime、.NET Framework 4.6.2 以上、允許執行與可寫入目錄。執行 `START.bat --check` 可檢查本機環境。下方的開發測試入口屬於完整原始碼目錄。

開發時執行 `test-company.bat ui`，會依序檢查工作區、辦公流程、深度工作、登入、部分能力、分段接續。使用專案 Python 執行 `scripts/restart-smoke.py` 可在隔離的測試子程序驗證一般與深度工作的中斷恢復，不讀公司金鑰。用同一個解壓目錄的 Python 執行原始碼裡的 `scripts/web-smoke.py --deep-only --package <解壓版 app>` 可核對實際封裝的深度工作畫面。

辦公流程有五種本機驗證。從原始碼目錄執行下列腳本，若要核對解壓版，使用該版的 Python 並附加 `--package <解壓版 app>`。

| 腳本 | 核對內容 |
| --- | --- |
| `scripts/web-smoke.py --office-only` | 在實際 WebView2 視窗操作報告、例行核對、提醒、暫停、重新啟用及移除。檔案選擇由測試指定暫存檔 |
| `scripts/office-replay.py` | 使用 156 週合成報表、會議及規格，確認反覆開關工作區後仍能讀回報告，重複加入待辦不增加筆數 |
| `scripts/office-replay.py --scheduled` | 在暫存目錄定期替換三個固定來源，推進模擬時間，逐期核對基準、報告及提醒。各期多次檢查不得重複寫入 |
| `scripts/office-replay.py --briefs` | 模擬 156 週保存日期與待辦狀態。核對每一週的報告識別、待辦、主管稿和重複保存。每季重開，確認第一週紀錄保持不變 |
| `scripts/office-replay.py --editions` | 連接三個例行核對與一份定時稿。模擬 156 週，每週換檔、重複檢查到期時間、核對三個報告識別和本週數字，再確認只新增一份稿件。每季重開並比對第一週 |

合成週次回放未涵蓋連續三年常駐、公司權限和休眠行為。請另依[現場核對步驟](../COMPANY-HANDOFF.md#定時核對同名檔案)用公司電腦實測。

## GitHub Code ZIP 離線入口（2026-10-01）

公司允許 GitHub Code → Download ZIP 時，下載目前 main 並解壓**整個資料夾**到新位置；不需要 Release。根目錄 `install-offline.bat` 會驗證 `offline-app/packages` 的全部69個 wheels，依根目錄 `requirements.lock` 安裝。不連網補件、不覆蓋既有 `.venv`，既有 wheelhouse 若失效仍停止。最短步驟及前置條件見 [Code ZIP 說明](../offline-app/README.md)。

## 離線登入展示

安裝後執行 `start-demo-login.bat`，帳密 admin/admin 只開暫存合成資料，退出後清除；公司連線與金鑰設定被禁用，不能混用公司設定或外部試用。公司AD入口與人事使用資格見 [登入說明](LOGIN-AND-APP-ACCESS.md)。

# 帶到公司的一鍵驗證

保留公司原專案、已修改 adapter、設定及環境。把完整離線包解壓到新資料夾，先關閉舊 App。

1. 公司提供 **Python 恰好 3.10.4 x64 完整安裝（含 venv 和 pip）**、Edge WebView2 Runtime、.NET Framework 4.6.2 以上，以及核准的正式 69 wheels。
2. CMD 執行 `install-offline.bat "C:\approved\Python3104\python.exe"`。已存在環境拒絕覆寫；缺件、雜湊或 lock 不符會停止，不連外補件。
3. 在新專案根目錄執行 **`test-company.bat`**：Python 語法 → doctor／pip／精確 lock → 完整離線回歸 → WebView2 工作區、深度工作暫停接續、登入、三欄設定及分段接續合成測試。首個失敗就停止，非零結束碼；本機通過不等於公司 API 通過。此命令不讀金鑰、不啟用日報排程、不呼叫內網。
4. 離線展示用 `start-demo-login.bat`，admin/admin 只開暫存合成資料。公司既有程式差異需先比對合併。
5. 正式使用先由公司維護者接好 AD 與人事 App 使用資格閘門，再設 identity_mode=company；未接線或未核准就停止，不能回退展示。
6. 使用 `start-app.bat` 完成公司登入，才在該身分設定核准 DVC endpoint／Assistant ID／key／CA；metadata、普通聊天及核准搜尋分開驗收，最後核對來源與已知答案。

`test-company.bat quick` 僅核心離線測試；`test-company.bat ui` 執行 WebView2 工作區、登入、慢速啟動與部分能力、分段接續合成測試。不要把 quick 或 ui 說成 full。

若只要核對慢速啟動與部分能力通過，在原始碼目錄執行 `.venv\Scripts\python.exe -E -X utf8 scripts\company-smoke.py --slow-start --partial`。此測試使用暫存工作區，特意延遲第一次對話載入，檢查正在輸入的設定仍保留。接著用模擬服務讓聊天及辨識通過、工作格式失敗，驗證可以一般聊天，且沒有額外模型請求或交辦。

報告：`artifacts/company-test/latest.json`、`artifacts/testing/latest.json`、`artifacts/web-smoke/result-workspace.json`。合成畫面在 `artifacts/web-smoke/`。可能包含本機路徑，分享前去識別。

## 公司搜尋助理另行驗收

`test-company.bat company-info` 只顯示未驗證界線，結束碼 2。預設不載入公司 hooks，也不讀使用者 profiles。先完成 AD／App 使用資格並登入公司模式，再在 UI 設定現有搜尋助理，分別驗 metadata、普通聊天，再核對並保存唯讀工具核准；未確認服務副作用前不執行 live。

在公司已核准真實測試後，可使用既有獨立入口（替換本機設定檔與 profile 識別，不填 API key）：

```bat
.venv\Scripts\python.exe scripts\check-assistants.py --live --profiles "C:\approved\assistants.json" --profile "LOCAL_PROFILE_ID" --output artifacts\company-chat.json
.venv\Scripts\python.exe scripts\check-assistants.py --live --search --profiles "C:\approved\assistants.json" --profile "LOCAL_PROFILE_ID" --output artifacts\company-search.json
```

上述會呼叫真實 Assistants 並可能建立遠端 thread／run、消耗額度；本次沒有執行。不要用它測有寫入副作用的工具。搜尋還需人工核對日期、來源、權限及事實，metadata 成功不代表搜尋成功。不要啟用財經日報排程作驗收替代。

AD／Oracle／舊資料與多 ID 隔離仍由公司填可信 hook、核准能力後按 `docs/ADAPTER-TEST-KIT.md` 獨立驗收，缺 hook 保持 `not_tested`。

## 我的待辦

「需要我處理」只讀跨對話待確認計畫、條件、未完成工作及主對話最近未解決請求。回來源補齊／核對，或看部分結果與阻塞；不在待辦頁直接派發。失敗歷史最多 50 筆，各流程確認與取消保障沿用原入口。主對話若輸入框尚有文字，來源切換會拒絕，以保留未送出內容。

「我的下一步」由人記錄具體行動、阻塞及完成紀錄，支援今天／逾期、未完成、全部及已完成篩選；台北日期、到期排序、標題及說明搜尋。待辦狀態不標記 AI 工作成功。來源刪除時保留副本，明示失效。工作成果可從活動紀錄開啟。

目前待辦入口為「我的工作 → 待辦」；新版介面見[使用手冊](USER-GUIDE.md)。
