# 環境變數設定

[`.env.example`](../.env.example) 是完整設定範本。新安裝複製成根目錄 `.env`；既有安裝只補需要的欄位，保留原值。表中的「省略時」是目前程式行為，「範本」是新安裝的起始選擇，兩者不同不代表程式預設已改變。

## 設定來源與格式

- 一行一個 `KEY=value`，相同名稱只寫一次。開關使用 `0` 或 `1`；機率填 `0`～`1` 的數字，不能把說明文字當成值。
- 建議只保留一份根目錄 `.env`。正常從 `bot.py` 啟動時，dotenv 由 bot 模組位置向上尋找，`discord_bot/.env` 會優先於根目錄；既有程序環境不被覆蓋。除錯器／互動執行的搜尋起點可能不同。
- Cookie 診斷工具也是先查程序環境，再找 `discord_bot/.env`、根目錄 `.env`。備份工具則先載入根目錄、再由 `discord_bot/.env` 補缺值，既有環境優先；不要依賴兩份檔案混用。
- 備份工具的 env 解析較簡單。為了共用，避免 `export`、跨行值、行尾註解與變數插值；註解獨立成行。Cookie 整段用單引號包住並保持單行。
- 本機修改後重啟 bot。Docker `env_file` 需重建容器，Restart 不會更新值；依[部署指南](../tools/deploy/README.md#修改環境設定)保留目前 image 與持久資料。

## Discord 與 AI

| 變數 | 省略時 | 範本與用途 |
| --- | --- | --- |
| `DISCORD_BOT_TOKEN` | 無；bot 不啟動 | 留空待填，啟動 bot 必填 |
| `GOOGLE_GENAI_API_KEY` | 無 | 留空待填；摘要、對話問答及 cloud 角色問答需要 |
| `PORT` | `8080` | `8080`；health server 使用。`app.py` 不自行讀 `.env`，本機須設定程序環境，容器由 `env_file` 注入 |
| `ROLE_MODE` | `local` | `cloud`；只控制 `/解答之書`、`/el_psy_kongroo`，不切換摘要指令的來源 |
| `LOCAL_LLM_URL` | 無 | `http://127.0.0.1:9453`；local 模式的 OpenAI-compatible base URL，程式會加上 `/v1/chat/completions` |

選 `local` 前須自行啟動對應 LLM 服務。容器內的 `127.0.0.1` 指向容器自己，需按實際網路填可達的服務位址。角色 prompt 可由本機 `discord_bot/integrations/system_prompt_role.json` 提供；缺檔或缺角色時使用內建 basic prompt，此檔不在 Git 中。

Gemini 模型順序在 `discord_bot/integrations/gemini_client.py` 的 `SUMMARY_MODEL_NAMES`／`ROLE_MODEL_NAMES` 定義，沒有模型 env 開關。只有服務忙線／不可用才切換備援；429 限流不切模型。單次請求最多等 300 秒（同檔的 `GEMINI_REQUEST_TIMEOUT_SECONDS`，沒有 env 開關），逾時回覆逾時訊息，不再換模型重等。

重複分享出警在同篇第 6 次分享起沿用 `ROLE_MODEL_NAMES` 的 cloud Gemini 產生吐槽，
使用相同 `GOOGLE_GENAI_API_KEY`，不受 `ROLE_MODE` 控制。無金鑰／SDK、逾時或生成不合格式
時使用本機隨機備援句，不需要為基本出警另外設定 Gemini。生成最多 6 秒，隨後獨立給發送
5 秒；第 2～5 次分享不呼叫 Gemini。只送分享次數與當下暱稱，不送聊天內容、ID 或貼文。

`DISABLE_DISCORD_BOT`、`DISCORD_GUILD_ID` 是舊範例殘留，目前程式不讀取。停止 bot 請停止程序／容器；slash commands 目前全域同步。

## 資料庫與備份

| 變數 | 省略時 | 範本與用途 |
| --- | --- | --- |
| `DB_TYPE` | `sqlite` | `sqlite`；正式部署建議 `postgres` |
| `SQLITE_PATH` | `summaries.db` | `summaries.db`；僅 SQLite 模式使用，相對於工作目錄 |
| `DATABASE_URL` | 無 | 留空；PostgreSQL 模式與備份工具必填，不把真實連線字串填回範本 |
| `LOCAL_BACKUP_SQLITE_PATH` | 全表模式未設定時為 `postgres_backup_<台北時間>.db` | SQLite 匯出位置，不是 bot 的主資料庫；預設位置已存在時另加時間戳 |
| `BACKUP_SSH_HOST` | 無，直連 | SQLite 備份 SSH 主機或既有 alias，非空即啟用 Tunnel |
| `BACKUP_SSH_USER`／`BACKUP_SSH_KEY` | 沿用 SSH config | SSH 使用者／本機私鑰路徑；程式不讀取私鑰內容 |
| `BACKUP_SSH_PORT` | `0` | 0 沿用 SSH config，通常 22 |
| `BACKUP_SSH_DB_HOST`／`BACKUP_SSH_DB_PORT` | `127.0.0.1`／`5432` | 從 SSH 伺服器看見的 DB 位址，與本機直連位址不同 |

資料庫包含 `summaries`、`deepfaker_events`、`guild_social_preview_settings`、`social_share_events`、`social_patrol_events`、`guild_social_duplicate_settings`、`guild_social_cross_channel_settings`，以及月報的 `guild_social_monthly_report_settings`、`social_monthly_report_runs`。SQLite 放在容器內預設路徑不保證跨重建保留；正式環境使用持久 PostgreSQL，或將 SQLite 檔案置於持久 volume。

摘要、DeepFaker 與社群預覽設定 repository 連線失效後會冷卻 30 秒，在下一次實際 DB 需求時重新初始化；正常連線持續重用，不固定輪詢。摘要／DeepFaker 歷史寫入失敗會先 rollback；連線仍可用時讓下一次寫入繼續使用。出警 repository 發生 SQL 錯誤時關閉連線，由出警服務重建快取恢復，見下方說明。失敗／跳過的紀錄不自動補寫，commit 結果不確定時也不立即重送，避免重複資料。DB 故障與恢復通知見下節。

這三個 repository 的呼叫在專用 thread 執行，指令最多等 10 秒，逾時就略過等待並繼續回覆使用者，該筆紀錄視為未確認。PostgreSQL 連線啟用 client 端 TCP keepalive（閒置 30 秒後每 10 秒探測、3 次失敗即斷線），失聯的連線約一分鐘內報錯並進入上述冷卻重連；沒有對應的 env 開關。

同步工具預設匯出所有使用者資料表到 SQLite，包含社群分享、出警事件及 guild 設定。`--table history` 只增量同步 `summaries` 與 `deepfaker_events` 兩張歷史表。SQLite 不保存 PostgreSQL 原生結構，不能取代 pg_dump 備份。命令與模式見[開發與工具指南](development.md#歷史紀錄備份)。

## 社群預覽與出警

YouTube 與 X 共用出警總開關、天數與跨頻道清單，只登記原留言連結、不製作預覽。YouTube 不需要 API Key 或 Cookie，也不受三平台 `*_PREVIEW_ENABLED` 影響。

跨頻道不新增環境變數，預設停用。管理員用 `/社群出警設定` 的管理按鈕選取一份一般文字頻道清單並儲存；至少兩個有效頻道才生效，討論串不列入。清單內共用次數、引用首次分享，清單外維持同頻道。總出警開關與天數沿用既有設定；跨頻道開關／清單存在 `guild_social_cross_channel_settings`，正式環境同樣需要持久 DB。

| 變數 | 省略時 | 範本與用途 |
| --- | --- | --- |
| `THREADS_PREVIEW_ENABLED` | `0` | `0`；Threads 全域預設 |
| `FACEBOOK_PREVIEW_ENABLED` | `0` | `0`；Facebook 全域預設 |
| `INSTAGRAM_PREVIEW_ENABLED` | `0` | `0`；Instagram 全域預設 |
| `SOCIAL_PREVIEW_DELETE_TIMEOUT_SECONDS` | `0` | `0`；正數為互動刪除按鈕逾時秒數，非正數為不逾時 |
| `SOCIAL_DUPLICATE_ENABLED` | `1` | `1`；同頻道重複分享出警的全域預設，guild 可覆蓋 |
| `SOCIAL_DUPLICATE_WINDOW_DAYS` | `7` | `7`；啟動載入最近 N 天，正整數，無效值退回七天 |
| `THREADS_COOKIE` | 空白 | 選填；設定後短連結與貼文均優先使用 Threads Cookie |
| `FACEBOOK_COOKIE` | 空白 | Facebook 獨立登入備援，可選 |
| `INSTAGRAM_COOKIE` | 空白 | Instagram 獨立登入備援，可選 |
| `SOCIAL_PREVIEW_COOKIE_AUTO_SAVE` | `1` | `1`；有設定該平台 Cookie 才生效，`0` 停用保存檔讀寫 |
| `SOCIAL_PREVIEW_COOKIE_STORE_DIR` | 專案 `secrets/social-preview-cookies` | 留空沿用預設；容器需指定持久掛載中的目錄 |

Guild 管理者可用 `/社群預覽設定` 即時覆蓋全域預設，包括在 env 關閉時開啟；`/社群預覽狀態` 可查看生效來源。設定存 DB，查詢失敗會明確回報。

`/社群出警設定` 可單獨調整開關、天數或恢復環境預設，需管理伺服器權限；`/社群出警狀態` 查看設定與快取是否就緒。Threads／Facebook／Instagram 只處理已啟用平台且成功送達完整預覽的分享；X／Twitter 與 YouTube 直接偵測人類原留言的 status／影片連結，不依賴預覽開關、不製作預覽、不刪改原留言。兩種模式共用出警設定。重複時以專用 webhook「不看訊息警察」發送，附上原分享的 Discord 訊息跳轉連結（X／YouTube 為原留言，三平台為預覽），只標記本次分享者；外觀與台詞見[社群預覽指南](social-preview.md#同頻道重複分享出警)。無法使用 webhook 時由 bot 備援，同頻道原生回覆、跨頻道附跳轉連結。三平台只到登入牆、未展開 share 或失敗卡不記錄／出警，自己重貼也算重複。

分享歷史永久留在 DB，不保存正文或媒體。啟動時按各 guild 最近 N 天重建記憶體索引；期間只增量記錄，不逐次檢查期限、不排程清理。重啟前即使略超過 N 天仍可出警；長期不重啟時記憶體及判重範圍會增加。改設定會即時重建該 guild 快取。關閉時不記錄新分享，既有 DB 歷史保留；重開不回掃 Discord 歷史。

出警 DB 工作在 worker 執行，連線重用；啟動恢復失敗／寫入故障時暫停出警並每 30 秒重試重建，正常時不輪詢。此恢復流程不依賴容器重啟排程。失聯期間未保存的事件不自動補寫；出警失敗不影響預覽送達與原訊息清理。分享歷史、出警事件與出警設定包含在同步工具預設的全表匯出內；`--table history` 只含 `summaries` 與 `deepfaker_events`，不含這些表。

出警月報沒有環境變數。每個伺服器預設停用，由該伺服器管理者用 `/社群月報設定` 同時指定頻道並啟用；哪些伺服器已啟用只記錄在 DB。月報設定與結算紀錄存在 `guild_social_monthly_report_settings`、`social_monthly_report_runs`，正式環境同樣需要持久 DB。行為說明見[社群預覽指南](social-preview.md#社群出警月報)。

防雷和前四項混合媒體不另設 env 開關。手動 `||連結||` 遮全部正文與媒體；Threads 原生防雷依取得的文字片段／單一媒體標記顯示。互動刪除按鈕在 bot 重啟後仍可使用，逾時設定同樣適用於重啟前送出的預覽；細節見[社群預覽指南](social-preview.md#卡片與媒體)。Cookie 取得與保存規則見[社群預覽指南](social-preview.md)。

## 通知與 Gmail 維護

| 變數 | 省略時 | 範本與用途 |
| --- | --- | --- |
| `DISCORD_NOTIFY_FORWARD_CHANNEL_ID` | 無；略過轉發 | 留空；填有效數字頻道 ID 才轉發摘要／問答、三平台預覽異常與 DB 故障／恢復，不是轉發所有 log |
| `DISCORD_NOTIFY_FORWARD_GUILD_ID` | 一般通知使用來源 guild；DB 通知由目標頻道決定 | 留空；可選的通知目標 guild ID，DB 通知會檢查頻道是否符合 |
| `GMAIL_NOTIFY_ENABLED` | `1` | `0`；準備好 OAuth 與收件者後才開啟 |
| `GMAIL_CLIENT_ID` | 無 | 留空待填，Gmail 啟用時需要 |
| `GMAIL_CLIENT_SECRET` | 無 | 留空待填，Gmail 啟用時需要 |
| `GMAIL_REFRESH_TOKEN` | 無 | 留空待填，Gmail 啟用時需要 |
| `GMAIL_SEND_TO` | 無；不寄通知 | 留空待填，Gmail 收件者 |
| `GMAIL_REFRESH_TOKEN_ISSUED_AT` | 無；不附日期提醒 | 留空；需要時填含時區的有效 ISO 8601 日期，例如 `2026-10-12T12:00:00+08:00` |
| `GMAIL_CLIENT_SECRET_PATH` | `../client_secret.json` | `client_secret.json`；僅手動 OAuth 維護 helper 使用，路徑相對於工作目錄 |

Gmail 關閉時完全略過 Gmail API，不影響 Discord 通知。寄信在背景 thread 執行，最多等 30 秒；逾時記為寄信失敗，Discord 通知照常轉發。日期欄位目前只是以輸入日期加 7 天產生郵件提醒，並非向 Google 查得的實際有效期；不需要提醒就留空，不填 `YYYY-MM-DD` 等占位文字。

DB botlog 通知包含資料表、DB 類型、失敗階段、例外型別／SQLSTATE 與恢復方式，不含 SQL、紀錄內容、連線字串或原始例外訊息。啟動故障等 Discord ready 後送出；首次故障與恢復各通知，同一 repository 持續失敗最多每五分鐘提醒一次，沒有操作時不額外查 DB。通知在有限事件佇列中獨立處理，單次送出最多五秒，失敗不影響使用者指令，也不寄 Gmail。詳細 traceback 留在 Server log；持續故障先檢查 DB 服務、網路或 volume／權限，再決定是否重啟容器。恢復不代表舊紀錄已補回。

`generate_gmail_env_tokens()`／`extract_gmail_env_tokens()` 會輸出或寫回敏感資訊，只能在本機明確需要時手動使用，不屬於啟動或日常診斷流程。

## 世界線與 DeepFaker

| 變數 | 省略時與範本 | 用途 |
| --- | --- | --- |
| `WORLDLINE_PROB_DEFAULT` | `0.01048596` | 一般使用者的世界線事件機率 |
| `WORLDLINE_PROB_ADMIN` | `0.1` | 名單內使用者的世界線事件機率 |
| `WORLDLINE_ADMIN_IDS` | 空白 | 逗號分隔的使用者 ID，只影響機率，不授予管理權限 |
| `DEEPFAKER_FAILURE_PROB` | `0.05` | DeepFaker 失敗機率，填 `0`～`1` |
| `DEEPFAKER_FAILURE_NOTICE` | `抓到你了！炸彈魔！` | 多句台詞用 `\|` 分隔，整段可用單引號包住 |
