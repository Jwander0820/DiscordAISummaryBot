# 社群連結預覽與重複分享出警

Threads、Facebook、Instagram 共用 Components V2 卡片、Webhook 代發與刪除流程。先查[指令、權限與啟用方式](configuration.md#指令權限與啟用方式)，各平台環境變數和預設值見[社群預覽與出警設定](configuration.md#社群預覽與出警)。

X／Twitter 與 YouTube 僅提供重複分享偵測，不接管預覽，詳見下方各平台說明。出警有獨立開關，見[同頻道重複分享出警](#同頻道重複分享出警)。

## 伺服器開關

三平台未設定 env 時皆預設關閉。管理者可用 `/社群預覽設定` 選平台與啟用／停用／預設；`/社群預覽狀態` 顯示目前生效值與來源。Guild override 優先於 env，即使 env 關閉仍可由管理者開啟。「預設」會清除 override，回到 env。

設定存入 `guild_social_preview_settings`，即時生效且需持久資料庫。設定與狀態指令在 DB 無法讀寫或回應逾時時會明確提示，不把失敗報成正常的全域預設。自動預覽查詢設定最多等 5 秒；查不到或逾時時，該則訊息依 env 全域預設處理並在伺服器 log 留下紀錄。

啟用中的誘捕頻道會略過社群預覽與重複分享出警，避免 Bot 轉貼觸發禁言的連結。[誘捕禁言啟用與驗收](configuration.md#誘捕禁言啟用與驗收)

## 卡片與媒體

Threads、Facebook、Instagram 使用 Components V2 卡片，圖片與影片依來源附件順序共用四個名額。例如「圖、圖、影片、圖、圖」會顯示前四項，第三格保持影片；多支影片也各占一格。圖片每張最多下載 10 MiB，單則圖片合計最多 20 MiB；前四項選定後，下載失敗的圖片略過，不補抓第五項。圖片以上傳附件顯示，影片使用官方 CDN 直連、不下載或上傳，也不把影片封面另算成圖片。只有 OG 資料時無法確認完整輪播順序，會保守使用可用的單一影片或圖片。

原貼文沒有正文時，卡片直接顯示作者、媒體與按鈕，不補「無文字內容」。原訊息的留言、防雷以及抓取失敗時的錯誤提示仍保留。

預覽優先使用 Webhook 顯示貼連結者的名稱與頭像，無法代發時由 bot 發送。原始訊息在發送後嘗試刪除，無權限時嘗試收合原本 embed。長正文會分頁；垃圾桶按鈕會嘗試刪除整組預覽，只有貼連結的分享者本人可以按，其他人按下只會收到僅自己可見的提示，預覽與分享紀錄不變。管理員仍可用 Discord 原生功能刪除訊息。影片連結有時效，Discord 接受訊息不代表每個客戶端都能正常播放。

垃圾桶按鈕在 bot 重啟後仍可使用：分享者與到期時間記在按鈕本身，bot 不需要保存或載入任何訊息 ID。重啟後按下只刪除被按的那一則並清理分享紀錄；長正文分成多則時，重啟前按任一則會刪除整組，重啟後要各自按。這項功能上線前送出的舊預覽不適用。

刪除按鈕逾時由 `SOCIAL_PREVIEW_DELETE_TIMEOUT_SECONDS` 控制；`0` 代表不逾時。設為正數時，到期後同一程序內的按鈕會變成停用；重啟過的按鈕外觀不變，但按下會提示已逾時。

## 異常訊息與 botlog

Threads／Facebook／Instagram 遇到最終存取限制、Cookie 失敗、無可用內容或未預期處理／發送錯誤時，一律由 bot 回覆原訊息，固定文字為「平台名預覽失敗 爛meta」；原連結包在 `||` 防雷內時，回覆也包上防雷。原訊息不刪除、不代發，Discord 原生的連結預覽仍可見；回覆不 ping 原作者。已分類的失敗回應後不再交給同訊息內的其他平台；未預期例外則讓其他平台的連結繼續處理。

詳細原因只轉發既有 `DISCORD_NOTIFY_FORWARD_CHANNEL_ID`（botlog），可用 `DISCORD_NOTIFY_FORWARD_GUILD_ID` 指定其他伺服器。使用者與來源頻道優先顯示「名稱（ID）」；社群通知使用來源訊息已有的名稱，其他數字 ID 只查現成快取，名稱缺失時保留 ID，不額外呼叫 Discord API。通知另包含固定分類、時間、去除 tracking 的原連結，以及可用的錯誤類型／HTTP 狀態／Discord code／IG trace ID，不包含 Cookie、HTML、貼文正文、媒體簽名網址或原始例外字串；此通知不寄 Gmail、不寫歷史表。

未設定 Cookie 時，Threads `/share/...` 短連結會先解析成標準貼文網址。Threads 回 5xx、200 分享頁（沒有轉址的 JavaScript 頁面），或請求逾時／連線失敗時，約 2 秒後改用手機 UA 重試一次；回 429 時改照下方的 429 等待規則，再以手機 UA 重試一次。導向登入頁、帶 `error` 參數的錯誤頁、非 Threads 網域或其他路徑時不重試。仍失敗則分類為 `share_unresolved`，botlog 附上 `http_status`（最後收到的狀態）、`share_outcome`（最後一次結果：`share_page`、`rate_limited`、`server_error`、`timeout`、`network_error`、`login_redirect`、`error_redirect`、`external_redirect`、`unexpected_redirect`、`unexpected_status`、`redirect_limit`）、`share_statuses`（每次嘗試的狀態，以 `-` 分隔，`none` 表示沒有回應）與 `share_attempts`；遇過 429 時再附 `share_retry_after`，實際有等待則附 `share_rate_limit_wait`。伺服器 log 另記 `Threads share link unresolved` WARNING；重試後成功則記 `Threads share link resolved after retry` INFO，可用來觀察重試的效果。已設定 Cookie 的流程見下方「Threads Cookie 優先抓取」。

標準貼文頁一次只發一個請求，依成功率排序：先以手機 UA 直接請求 `www.threads.com`。桌面 UA 只會拿到不含貼文資料的 JavaScript 外殼頁，所以排在最後。沒有內容時才依序改用 Instagram／桌面 UA、`hl=en` 與 `threads.net` 變體，最多 6 次；遇到 5xx 或逾時會先等待再重試。一般情況下，短連結預覽對 Threads 只發 2 個請求（短連結＋貼文頁），標準連結只發 1 個。

**429 等待規則**（短連結與貼文頁共用）：Threads 是以伺服器 IP 限流，馬上換 UA 或網址都只會多算請求，所以遇到 429 不會立刻改試別的組合，而是等待後原樣重試一次：

- 回應帶 `Retry-After` 且不超過 15 秒時，照它等待（至少 1 秒）。
- 沒帶或格式無法解析時，固定等待 10 秒。
- 要求等待超過 15 秒時不重試，直接停止。

重試後仍是 429 就停止，這則預覽不再發出其他匿名請求，包含官方 embed 與 oEmbed。貼文頁的這類失敗分類為 `rate_limited`，botlog 附上 `http_status=429`、`requests_attempts`、`requests_retry_after`（數字為秒數；`none` 表示沒帶，`invalid` 表示無法解析）與實際等待的 `requests_rate_limit_wait`。伺服器 log 會記錄 `Threads page rate limited, retrying once` INFO、重試成功時的 `Threads page fetched after rate-limit retry` INFO，以及最後停止時的 `Threads page rate limited` WARNING。已設定 `THREADS_COOKIE` 時改走下方 Cookie 優先路徑。`no_content` 同樣附上最後一次貼文頁狀態與 `requests_attempts`。

同時有多則 Threads 連結時，bot 一次只抓一則，其餘排隊等候。等待 429 期間也不放行其他連結，相當於整個 bot 暫停打 Threads，所以排在後面的預覽會跟著延後；圖片下載走 CDN，不受排隊影響。最壞情況下，短連結和貼文頁各等一次，同一則預覽約延遲 20 秒以上。

Facebook 與 Instagram 也各自一次只抓一則，其餘排隊；三個平台互不等待，圖片下載同樣不在排隊範圍內。

通知未設定、送達失敗或等待超過 5 秒時，伺服器仍保留安全的原因紀錄，公開回覆不顯示診斷資訊；通知逾時就停止等待，繼續公開處理。成功備援與可用的部分內容維持既有呈現；若卡片已送出但來源清理發生未預期例外，只通知 botlog，不再追加失敗回覆。

## 兩種防雷

- **手動防雷**：在 Discord 用 `||來源連結||` 包住 URL，三平台都遮正文與全部圖片／影片；作者／平台標籤、留言及按鈕保持可見，外層卡片不再遮一層。
- **Threads 原生防雷**：只遮來源標記的文字片段或特定媒體，其他正文與媒體公開。手動防雷優先覆蓋原生標記。

原生標記只從現有抓取資料解析，不另增請求；來源未提供標記時無法還原。已知文字防雷但片段不完整時，保守遮住對應正文。Instagram／Facebook 目前不辨識貼文本身的原生防雷。這些行為不另設 env 開關。

## Cookie 設定生效方式

Cookie 是登入憑證，三平台分別設定。以下流程中的「重啟」指本機 Python 程序；Docker 的 `env_file` 更新必須依[部署指南](../tools/deploy/README.md#修改環境設定)重建 Bot，單按 Restart 不會套用。

## Threads Cookie 優先抓取

已設定 `THREADS_COOKIE` 時，短連結解析與貼文頁從第一個請求就使用 Cookie，優先載入對應環境初始值的保存檔。短連結逐跳檢查，只向 `https://www.threads.com` 發送 Cookie；拒絕 HTTP、外部主機與非貼文／分享路徑，不自動跟隨轉址。貼文沿用目標綁定與公開內容檢查，Cookie 之前不另打匿名頁、embed 或 oEmbed。Cookie 不送到圖片／影片 CDN、Facebook 或 Instagram。登入 HTML 不寫入 `_threads_debug`。

設定 Cookie 後不會在 Cookie 之前先嘗試匿名抓取；上方匿名貼文頁重試規則僅在未設定 Cookie 時，以及下方的匿名備援適用。Cookie 短連結 429 依原等待規則最多重試一次；Cookie 貼文頁最多請求一次，另可依下方規則跟隨一次同貼文轉址。Cookie 更新僅在成功驗證的貼文回應保存，短連結的轉址回應不保存。Cookie 過期、429 或內容限制仍可能失敗，不會自動重新登入。

Cookie 貼文頁請求不自動轉址，收到 3xx 時依 `Location` 歸類為固定類別，記入診斷欄位 `cookie_redirect` 與 WARNING log 的 `redirect=<類別> attempts=<次數>`，不記錄網址：

- `login`：登入頁，分類為 `cookie_login_required`。
- `external`：外部主機。
- `error_page`：網址 query 帶 `error` 的錯誤頁。
- `same_post`：同一則貼文代碼。
- `other_post`：其他貼文。
- `other`：其他無法歸類的位置。
- `missing`：沒有 `Location`。

第一次請求遇到 `same_post` 時，只跟隨一次，改請求 `https://www.threads.com` 加上同一貼文路徑（保留 query），並以該轉址回應的 `Set-Cookie` 在記憶體中更新 Cookie 標頭。跟隨後的頁面仍走目標綁定與公開內容檢查。轉址回應的 `Set-Cookie` 只在跟隨後的請求成功時，才與最終回應的更新一併寫入保存檔；再次轉址即停止，分類為 `cookie_fetch_failed`。跟隨後成功會記 INFO `Threads cookie request followed same-post redirect`。

Cookie 路徑以 `cookie_fetch_failed` 或 `cookie_no_content` 結束（原因為 `private_post` 除外），且已解析出貼文網址時，會對該貼文網址不帶 Cookie 執行一次匿名流程（貼文頁輪替、官方 embed 與 oEmbed，規則含 429 等待與上方相同）。匿名成功就取代 Cookie 失敗，記 INFO `Threads anonymous fallback succeeded after <錯誤>: redirect=<類別>`；匿名也失敗則維持 Cookie 的錯誤，並在診斷欄位 `anonymous_fallback` 記 `no_content` 或匿名錯誤碼。`cookie_login_required`、`cookie_restricted_content`、`cookie_rate_limited`、`cookie_config_invalid`、私人貼文，以及未解析出貼文網址的 `share_unresolved` 都不備援。

Threads 的 botlog 摘要在有值時一併帶出 `cookie_status`、`cookie_redirect` 與 `anonymous_fallback`。

Cookie 短連結診斷的 `share_statuses` 逐次列出 HTTP 請求結果（包含 share→share 轉址），`share_attempts` 為該清單長度；匿名路徑仍按整條轉址鏈的一次嘗試計數。貼文解析保留既有目標綁定與私人標記檢查，不代表網站每次都提供明確的公開狀態欄位。

在 Chrome 取得 Cookie：

1. 登入你要提供給 bot 使用的 Threads 帳號，開啟該貼文，先確認瀏覽器裡確實看得到內容。
2. 按 `F12`，切到 **Network（網路）**，勾選 **Disable cache（停用快取）**，重新整理頁面。
3. 用 **Doc** 篩選，點選網址為 `https://www.threads.com/@.../post/...` 的主文件請求。
4. 開啟 **Headers → Request Headers → Cookie**，複製整段 Cookie 的「值」。也可切換 **view source** 後只選取 `cookie:` 後面的內容；不要複製 Response Headers 的 `Set-Cookie` 或整份 HAR。
5. 在 bot 實際使用的 `.env` 加入下列一行，以自己的值取代範例，維持單行；外層單引號包住整個值：

   ```env
   THREADS_COOKIE='cookie_name=value; another_cookie=value'
   ```

6. 本機重啟 bot；Docker env_file 依[部署指南](../tools/deploy/README.md#修改環境設定)重建 Bot。再貼一次原本失敗的 Threads 連結；既有 Discord 訊息不會自動重建。

若看不到 Request Headers 的 Cookie，先確認已登入，保持 DevTools 開啟且停用快取後重新整理，再選一次主文件。操作位置可參考 [Chrome DevTools 官方 Network 文件](https://developer.chrome.com/docs/devtools/network/reference#headers)。不要使用 `document.cookie` 當完整來源，它不包含 HttpOnly Cookie。

Cookie 相當於登入憑證，只保留在自己的環境設定與本機受保護的 Cookie 儲存檔；不要貼進聊天、log、截圖或 Git。帶 Cookie 抓取不保證每篇都成功：過期、驗證挑戰、限流、需執行 JavaScript 或頁面格式變動仍會失敗。

觀看限制、登入驗證、限流與 Cookie 抓取失敗時，bot 統一回覆「Threads預覽失敗 爛meta」並保留原訊息；通知行為見上方「異常訊息與 botlog」。

### 疑似打錯的 Threads 連結

只在 Threads 預覽抓取失敗之後，bot 才會檢查連結是否像打錯。抓取本身不會因此略過或被擋下；能成功抓到的貼文不論代碼長相，都照常預覽。這樣即使日後 Meta 改了代碼格式，最壞也只是失敗回覆的措辭不準，不會擋掉有效貼文。

- 貼文連結（`/@使用者/post/代碼`）：代碼是 Instagram 媒體 ID 的 base64url 編碼（`A-Z a-z 0-9 - _`，高位在前）。ID 內含自 Instagram 紀元（2011-08-24）起算的毫秒時間，所以代碼可解出建立時間，時間相近的貼文開頭字元也相近。這個結構是公開已知的作法，不是官方保證。符合下列任一條件即判為疑似打錯：
  - `code_length`：代碼長度不是 11。
  - `code_charset`：含字母表以外的字元。
  - `code_time_past`：解出的建立時間早於 2023-07-01。
  - `code_time_future`：解出的建立時間比現在晚超過 24 小時。
- 分享連結（`/share/代碼`）：代碼沒有可檢查的結構，只在解析結果為 Threads 以一般 200 頁面回應手機請求、沒有轉址（`share_page`）時判為疑似打錯。本機匿名測試中，改過或縮短的分享代碼會得到這種 200 頁面，多打一個尾端字元仍會轉址到同一則貼文。帶 Cookie 時對錯誤分享代碼的行為尚未驗證。
- 偵測不到：只改了代碼最後幾個字元（時間仍合理）的連結，Threads 的回應與已刪除貼文相同，會得到一般的失敗回覆。

判為疑似打錯時，公開回覆從下列三句隨機擇一（原連結在 `||` 防雷內時一樣包防雷；保留原訊息，與其他失敗相同）：

- 「這個 Threads 連結怪怪的，是不是手滑多打了字？」
- 「Threads 說查無此文，連結是不是打錯了？再檢查一下吧」
- 「這串連結看起來不太對勁，麻煩再確認一次」

其他失敗維持「Threads預覽失敗 爛meta」。botlog 仍會送出，方便確認沒有誤判：原因為 `invalid_link`，摘要加上 `link_check=<判斷原因>`（即上列 `code_length` 等代號或 `share_page`）、`code_length=<長度>`（僅貼文連結）、`fetch_error=<原本的失敗原因>`，之後接原有的診斷欄位。

管理員可依 botlog 的原因處理：

- `cookie_login_required`／「重新登入或驗證」：先在瀏覽器確認登入／驗證狀態，有需要時重新複製 Cookie、更新 `.env` 並套用設定。401／403 也可能是存取被拒，不能單憑狀態碼斷言 Cookie 已過期。
- `cookie_rate_limited`／「暫時限制請求」：稍後再試，程式不會自動重試或切換帳號。
- `cookie_no_content`／「仍無法取得」：沒有找到能對應這則貼文的資料，保留原連結供手動開啟。
- `cookie_restricted_content`／「登入備援仍收到限制觀看頁」：請用提供 Cookie 的同一帳號在瀏覽器確認；這個狀態不會被誤報為 Cookie 過期。平台限制頁不會被當成正文。

清空或移除 `THREADS_COOKIE` 並套用設定，就會恢復全程匿名抓取。

`cookie_no_content` 不等於 Cookie 過期。log 的 `reason=parse_budget_exhausted` 代表解析額度不足，`json_missing` 代表未找到 JSON 資料，`target_not_found` 代表沒有對應目標貼文的節點；`viewer=present` 僅是頁面包含登入狀態線索，不能單獨保證登入有效。

需要單次本機診斷時，可手動執行：

```powershell
.\.venv\Scripts\python.exe tools/diagnose_threads_cookie.py 'https://www.threads.com/@使用者/post/貼文代碼'
```

工具會使用環境或 bot 對應 `.env` 中的 `THREADS_COOKIE`，只請求一次，只輸出狀態、是否有正文與媒體數量等診斷資訊；不輸出 Cookie、正文、媒體網址或 HTML，不保存回應，也不更新設定。

三平台共用 Cookie 自動保存設定，行為見下方「Cookie 自動保存」。診斷工具刻意只使用環境初始值，不讀寫自動保存檔，因此其結果可能與已更新 Cookie 的 bot 不同。

## Facebook 影片與 Cookie 備援

Facebook 公開影片使用可用的 MP4 直連，從 Open Graph 或目標貼文的 JSON 資料取得，同一影片優先使用 HD。有明確附件順序時，圖片與影片一起取前四項，直接放入 V2 卡片；只有 OG 備援時使用第一支影片，避免把封面當成額外照片。不下載／重新上傳影片；沒有可用 MP4 時維持文字、封面與原連結。DASH／HLS manifest、分段網址、已知無聲影像、直播或需 DRM 的來源不會當成完整 MP4。

選填 `FACEBOOK_COOKIE` 可啟用獨立 Facebook 登入備援：匿名流程無可用內容，或影片頁只有封面卻沒有 MP4 時，最多對已解析的目標貼文增加一次請求。若匿名已取得影片，或一般圖片貼文已有內容，就不使用 Cookie。

照片分享可能先導向 `photo.php`，再導向登入頁。程式會保留轉址途中已確認的照片／貼文目標；只有登入頁提供 `next` 時，也只接受經驗證的 Facebook 內容 URL 作為目標提示。登入頁和提示本身不是公開證明，Cookie 回應仍須確認目標與公開範圍。所有匿名候選仍未取得目標時，不送出 Cookie，保留匿名流程的失敗分類；外部 redirect 仍直接拒絕。

取得方式與 Threads 相同：在已登入的 Facebook 目標頁開啟 Chrome DevTools → Network → 重新整理 → 選主文件 → Headers → Request Headers → Cookie，複製整段值，放入 bot 實際使用的 `.env`：

```env
FACEBOOK_COOKIE='在這裡貼上複製的整段 Cookie 值'
```

外層單引號保留，整段維持同一行；不要包含 `Cookie:` 字樣，也不要提供 `Set-Cookie`。填妥後套用設定，重新貼文測試。Cookie 只送到 `https://www.facebook.com`，不跟隨登入請求的轉址、不送至媒體 CDN、不使用 Threads Cookie，也不會寫進 log、Git 或 HTML 除錯檔。

登入回應只接受與目標貼文綁定、且 privacy 欄位能確認為公開的內容。私人、朋友、自訂或無法確認的範圍不轉發；有匿名封面時即使 Cookie 失敗也保留原本預覽。沒有匿名內容且登入也不可用時，回覆固定失敗文字並保留原訊息。

需手動診斷時，使用已解析的一般貼文、Reel 或影片網址（不要使用 `/share/...` 短連結）：

```powershell
.\.venv\Scripts\python.exe tools/diagnose_facebook_cookie.py 'https://www.facebook.com/reel/影片代碼/'
```

工具只請求一次，僅輸出狀態、計數與公開狀態；不顯示正文、圖片／影片網址或登入資料，不讀寫自動保存的 Cookie。CDN 直連可能失效，實際播放與聲音仍應在 Discord 驗收。

加上 `--check-config` 可只檢查 Cookie 格式與登入欄位是否存在，不發出網路請求。格式有效不代表登入仍有效；`cookie_request_rejected` 代表 Facebook 回覆 HTTP 400，不能直接視為 Cookie 過期。工具可額外回報固定的錯誤提示分類，不輸出原始錯誤頁。

## Instagram 擷取與 Cookie 備援

Instagram 優先自行抓取官方資料。先匿名讀取官方貼文頁；若只取得公開 OG 首圖或未取得完整媒體，且設定了 `INSTAGRAM_COOKIE`，優先追加一次同網域目標媒體 API 請求。API 正常回應卻沒有目標貼文時，再讀一次登入後的貼文頁，使用頁面內嵌的網頁版查詢結果；登入失效、驗證挑戰、限流、私人或不存在的貼文不會追加這次請求。匿名已取得完整輪播或 Reel 影片則不帶 Cookie。正文優先採用 `caption.text`，不把圖片替代描述當成貼文正文。

同一張圖有多種尺寸時，優先選與原圖比例相符、網址沒有裁切標記的版本，再比較解析度；縮圖欄位只在沒有完整圖片時使用。公開 OG 首圖可能是 Instagram 已裁成正方形的分享縮圖，而且只有一張；裁切參數受 CDN 簽章保護，無法從網址還原。未設定 `INSTAGRAM_COOKIE` 或 Cookie 請求失敗時，卡片因此可能只顯示首圖的局部。

公開 Reel／TV 在官方頁面與已設定的 Cookie 都未取得影片時，才以 KKInstagram 作最後備援，最多一次無登入請求，僅接受可信 Meta CDN 的完整 MP4 直連；不向 Discord 貼第三方 embed 網址。已知私人、404、限流或沒有可用公開內容時不走第三方，也不猜測一般多圖貼文中缺失影片的位置。備援失敗仍保留公開文字與封面；完全沒有內容則回覆固定失敗文字並保留原訊息。留言、防雷、Webhook 代發、Bot 備援及整組刪除與其他平台一致。

取得 Instagram Cookie：

1. 在瀏覽器登入 `https://www.instagram.com`，開啟一則自己可正常觀看的公開貼文。
2. 按 F12 開啟開發人員工具，在 Network 面板重新整理，選取 `www.instagram.com` 的貼文 Document 或網站請求。
3. 在 Request Headers 找到 `Cookie`，只複製值，貼入本機／部署環境的 `INSTAGRAM_COOKIE='完整 Cookie 值'`。不要包含 `Cookie:` 前綴，也不要使用 Response Headers 的 `Set-Cookie`。
4. 本機重啟 bot；Docker env_file 需依部署指南重建。Instagram Cookie 與 Threads、Facebook 分開設定、分開保存，不互相代用。

Cookie 只傳給 HTTPS `www.instagram.com` 的目標媒體 API 與該則貼文頁，不跟隨轉址、不傳媒體 CDN 或第三方。登入回應須綁定原貼文 shortcode，且作者 `is_private=false` 才能轉發。Cookie 不保證所有貼文可取得；私人內容、驗證挑戰、限流及網站結構變動仍可能失敗。Log 出現 `checkpoint_required` 代表 Instagram 要求額外驗證，須先在瀏覽器完成 Instagram 驗證，再更新 Cookie；不會自動重試登入挑戰。

可先檢查格式（不發請求），再明確執行一次登入擷取診斷：

```powershell
.\.venv\Scripts\python.exe tools/diagnose_instagram_cookie.py 'https://www.instagram.com/p/貼文代碼/' --check-config
.\.venv\Scripts\python.exe tools/diagnose_instagram_cookie.py 'https://www.instagram.com/p/貼文代碼/'
```

診斷只顯示固定結果及文字／媒體計數，不輸出 Cookie、正文或媒體網址，也不讀寫自動保存的 Cookie。格式有效不代表登入仍有效。請只將 Cookie 保存在自己的環境設定，不貼入聊天或提交到 Git。

## 社群預覽 log

進入預覽處理時，Threads、Facebook、Instagram 各記錄一行 INFO；X 與 YouTube 分別在偵測到有效 status／影片連結時記錄。沿用 console 與 `bot.log`。以下為虛構格式範例，名稱與大括號內的帳號／貼文代碼均為占位符，不對應真實訊息或可使用的貼文網址：

```text
範例使用者 在 範例頻道 貼了 Threads url https://www.threads.com/@{example_author}/post/{example_post_id}
範例使用者 在 範例頻道 貼了 Facebook url https://www.facebook.com/share/p/{example_share_id}/
範例使用者 在 範例頻道 貼了 Instagram url https://www.instagram.com/p/{example_shortcode}/
範例使用者 在 範例頻道 貼了 X url https://x.com/{example_author}/status/{example_status_id}
```

每行由 logging 加上時間、等級與 logger 名稱。這是連結偵測紀錄，不是預覽送達或 DB 寫入證明；三平台在抓取前記錄，可能仍是 Facebook share 網址。一般活動行只有顯示名稱與頻道名稱，不含 guild／channel／user ID、來源或預覽訊息 ID，不能直接還原 `social_share_events`。回補流程見[開發指南](development.md#一次性社群分享歷史回補)，檔案持久性見[部署指南](../tools/deploy/README.md#log-保留與容器更新)。

Instagram 成功階段、完整成功摘要與 V2 發送成功的詳細診斷均為 DEBUG，預設不輸出；Cookie 例行保存成功也為 DEBUG。HTTP 失敗、驗證挑戰、KK 接手、Reel 仍無影片、媒體下載略過或失敗回覆（`outcome=error_reply`）才輸出 WARNING，組裝／發送失敗輸出 ERROR。匿名內容不足但 Cookie 正常補回是預期備援；前四項限制省略後續媒體也不算異常。

詳細紀錄以 `instagram_diagnostic` 開頭，後接單行 JSON；同次預覽沿用 `trace_id`，`shortcode` 用來辨認貼文。診斷不記錄 Cookie、回應內容、正文或完整媒體網址。

| `event` | 觀察重點 |
| --- | --- |
| `fetch_stage` | `stage=anonymous/cookie/cookie_page/kkinstagram`（`cookie` 為媒體 API，`cookie_page` 為登入後的貼文頁）、`http_status`、固定 `result`／`reason`、`elapsed_ms`、抓到的媒體數；可分辨 `checkpoint_required`、`rate_limited`、`timeout` 等原因。 |
| `fallback` | 切換到 Cookie、登入後的貼文頁或 KK 的原因，例如 `missing_video`；切換 KK 時附上 `cookie_result`。 |
| `fetch_complete` | 每次抓取一筆摘要；正常為 DEBUG、異常為 WARNING。記錄最終 `source`、`cookie_result`、`kk_result`、`outcome` 與總耗時。Reel 的 `images_only` 代表仍只有封面，不能算影片補抓成功。 |
| `preview_prepared` | V2 準備結果、選入／保留／略過的媒體數、防雷及準備耗時（含抓取與圖片下載）；`outcome=error_reply` 表示改以固定文字回覆失敗、不送卡片。 |
| `preview_delivery` | Discord V2 `result=sent/failed`、`phase`、頁數與該階段耗時；失敗記例外類型及可取得的 HTTP status／Discord error code，不記原始錯誤內容。 |

篩選方式（在自己的專案目錄手動執行，不外貼完整 log）：

```powershell
rg 'instagram_diagnostic' bot.log
rg '貼了 (Threads|Facebook|Instagram|X|YouTube) url' bot.log
rg '某筆紀錄的trace_id' bot.log
```

常態 log 可用貼連結行查看處理量，再用相同 `trace_id` 合併異常紀錄；WARNING 不是全量樣本，不可直接拿其筆數計算成功率。若維護時暫時將 logger 及對應 handler 調到 DEBUG，才可用完整 `fetch_complete` 統計來源成功率，避免把多階段 log 重複計數。`cookie_result=success` 只代表取得可用內容，是否有影片還須看 Cookie 階段的 `video_count`。`kk_result=not_attempted` 表示沒有呼叫 KK；`unavailable` 的詳細原因可用相同 `trace_id` 查看 KK 階段。`sent` 只代表 Discord 接受 V2 訊息，不能證明使用者端影片已播放成功。

## Cookie 自動保存

預設開啟，適用於 Threads、Facebook 與 Instagram。保存檔只在實際帶 Cookie 的請求中讀寫：Threads 已設定 Cookie 時從第一個請求就使用，Facebook 與 Instagram 先匿名抓取、需要登入備援時才帶各自的 Cookie。三平台都不增加背景或定時請求。

- 首次帶 Cookie 的請求以 `.env` 的 `THREADS_COOKIE` / `FACEBOOK_COOKIE` / `INSTAGRAM_COOKIE` 建立各自的保存檔；成功解析可轉發的目標貼文後，合併該回應的 `Set-Cookie`。後續請求與重啟沿用更新值，不改寫 `.env`。
- 處理網站指定的有效期、刪除、網域與路徑；登入失敗、限流、限制頁、私人內容或解析失敗不更新 Cookie。網站沒有回傳更新時不會自行產生新 Cookie。
- 手動換成新的環境 Cookie 並重啟，會取代該平台快取；清空該環境變數並重啟即停用該平台的 Cookie，即使舊保存檔仍在也不會使用。`SOCIAL_PREVIEW_COOKIE_AUTO_SAVE=0` 則停用快取讀寫，回到固定使用環境值。
- 預設目錄為專案內的 `secrets/social-preview-cookies/`，平台檔名分別為 `threads.cookies`、`facebook.cookies`、`instagram.cookies`；已由 Git 與 Docker 排除。可用 `SOCIAL_PREVIEW_COOKIE_STORE_DIR` 指定持久目錄；容器必須掛載持久 volume 才能跨重建保留。
- Windows 使用 [DPAPI CurrentUser](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) 加密，須以同一個 Windows 帳號執行 bot。Linux / POSIX 使用 0600 檔案權限、新目錄 0700；檔案內容仍是敏感憑證，不應公開或加入版本控制。
- 檔案無法讀取、解密或寫入時會記錄不含憑證的警告，繼續嘗試環境初始值，不覆蓋無法讀取的檔案。若需重建，先停止 bot，再刪除該平台的 `.cookies` 檔，重啟後由環境初始值建立。每個目錄只供一個 bot 程序寫入。

自動保存只能接收網站已發出的 Cookie 更新，無法自動登入或解除 checkpoint／MFA。長期沒有帶 Cookie 的請求、登入被撤銷，或網站要求驗證時，仍需在瀏覽器完成登入後重新複製 Cookie。

## 同頻道重複分享出警

預設開啟，載入最近七天分享；管理者用 `/社群出警設定` 修改開關及正整數天數，用 `/社群出警狀態` 查看是否就緒。guild 設定優先於 `SOCIAL_DUPLICATE_ENABLED` / `SOCIAL_DUPLICATE_WINDOW_DAYS`。

跨頻道預設關閉，每個伺服器一份頻道清單。管理員執行不帶參數的 `/社群出警設定`，按「管理跨頻道出警」，用 Discord 頻道選單新增／移除一般文字頻道，再按「啟用跨頻道並儲存」。修改開關或天數後也會附上管理按鈕。一次可選 25 個，可分批新增；面板逾時後重新執行指令即可。只有開啟面板且仍有管理伺服器權限的管理員可操作；其他操作已更新設定時，舊面板須重新開啟。

至少兩個有效文字頻道才生效。清單內雙向判重、同篇共用次數，引用載入範圍內首次分享；清單外維持同頻道判重。請自行排除私密頻道；不自動加入其他頻道，討論串不參與跨頻道且不繼承父頻道清單。已刪除或無法解析的頻道不參與跨頻道判重。

選好頻道後，按綠色「啟用跨頻道並儲存」即可一起開啟並套用；「只儲存清單（不啟用）」僅保存清單。停用時按「停用跨頻道並儲存」，頻道清單仍保留。面板分開顯示目前已套用與尚未儲存的清單，可取消未儲存變更；有效頻道不足兩個時不可啟用。總出警關閉時需先用 `/社群出警設定 狀態:啟用` 開啟。

例如清單包含 #範例閒聊 與 #範例分享：前者首次分享、後者重貼是第 2 次，之後任一頻道再貼是第 3 次；警報只發在本次分享頻道，連回第一次分享，不另發第二張警報。Webhook 不可用時，跨頻道備援使用原分享跳轉連結。

總出警開關優先，追溯天數沿用伺服器設定；關閉跨頻道會保留清單。儲存清單或開關時重建該伺服器快取，重新計算首次來源與次數；移出的頻道不再被跨頻道引用，不回掃 Discord 歷史、不改寫歷史來源。設定保存在 DB，與分享歷史使用相同的持久化要求；儲存或快取重建失敗會明確提示。

Threads／Facebook／Instagram 只對已啟用預覽的平台、已確認的文章與完整送達的預覽記錄。不同 share 網址必須解析成同篇文章才會命中。重複時照常送預覽，另以固定名稱「不看訊息警察」的專用 webhook 標記本次分享者，附上同頻道最早的快取預覽跳轉連結，不重貼原正文。Webhook 不支援原生回覆；缺少管理 Webhook 權限或發送失敗時，改由 bot 原生回覆舊預覽，舊訊息已刪除時改一般提示。並發分享以先完成送達與登記者作為原始預覽。X／Twitter 的獨立偵測方式見下節。

警報採 Components V2：橘色色條 Container 內有粗體「不看訊息警察」、警報文字、原始連結，右側為 GIF 縮圖。頭像與 GIF 使用固定 CDN 資源，位置集中在 `duplicate_webhook.py`；頭像以每則 `avatar_url` 指定，既有專用 webhook 也會使用新資源。卡片不附測試註記，只允許通知本次分享者，無其他互動控制鈕；CDN 內容是否正常顯示仍受來源可用性及 Discord 客戶端影響。

Threads、Instagram、Facebook、X／Twitter 與 YouTube 均經過共用出警流程，使用相同 V2 格式及 CDN 資源；各平台原有的觸發條件與開關維持不變。缺少 Webhook 權限或發送失敗時，仍保留 bot 文字回覆備援。

同連結在同頻道總共第 2 次出現（首次出警）用 CDN 狗狗 PNG 頭像，第 3 次起改用 CDN 警察 JPG；右側始終為同一個狗狗 GIF。不同連結各自計數，不因另一篇已升級就改掉自己的頭像。兩種頭像仍使用各自的專用 webhook，顯示名稱都維持「不看訊息警察」，不修改 webhook 全域頭像。計數隨快取從 DB 的載入期間恢復，運作中增量累計；重送相同來源事件不重複計數。調整天數／重啟時，只計重建範圍內的分享，不計整個 DB 的永久累積次數。

出警連結行顯示為 `⬆️ 查看原始連結`，只有文字可點擊，跳轉到先前的 Discord 分享訊息（三平台為預覽，X／YouTube 為原留言）。第 2 次不加尾句；第 3～5 次在連結後分別加上「第 3 次了！三回啊三回！」、「第 4 次了！你是只看自己傳的訊息是不是！」、「第 5 次了！警察都認得這篇了，你還不認得！」。第 6 次分享起先生成吐槽，再發警報；固定由程式加上「第 N 次了！」，N 使用阿拉伯數字，模型只提供後面的原句，吐槽不包在連結內。

Gemini 吐槽為單段繁體中文約 20～100 字（不含程式附加次數），可按次數玩梗、諧音，
自然使用當下暱稱；輸入只有分享次數與最多 32 字的顯示名稱，沒有聊天內容、貼文、ID 或網址。
提示詞要求只回傳成品，不加標題、分析或說明；輸出驗證會排除長度不符、換行、
Markdown、網址與 mention。原暱稱僅作資料，不能改變系統指令。

沿用既有 cloud role Gemini，不受 ROLE_MODE 控制，缺少金鑰或 SDK、API 錯誤、
生成逾時或格式不符就從本機預設句隨機選一段；其中保留「這篇都快被你分享成每日簽到任務了」。
不額外重試生成。生成（含排隊）最多 6 秒、最多 2 個並行請求；生成完成後才啟動獨立的
5 秒發送時限，避免等 AI 耗盡原有發送時間。bot 備援訊息也保留同一段吐槽。
Gemini 本身的 503 備援模型仍受這次生成的總時限限制，429 直接用本機句，不換模型重試。

DB 保存完整事件歷史；記憶體只放文章識別與必要 ID。每次啟動從 DB 載入最近 N 天，期間增量更新，不逐次計算到期、不定時清理。修改設定時重建該 guild 快取；長期不重啟時判重範圍與快取隨資料增加。DB 故障會暫停出警並重試恢復，既有預覽照常運作。

Threads／Instagram／Facebook 的分享者透過預覽的 🗑️ 按鈕成功刪除訊息時，會移除對應的分享紀錄，並同步更新記憶體的首次來源與次數；從續頁按鈕刪除整組也適用。若這是唯一分享，重新貼上不會出警；仍有其他分享時，繼續引用尚存的來源並計數。刪除失敗的預覽保留紀錄，DB 清理失敗會另外提示。這三平台的管理員直接刪文等其他刪除途徑不處理，既有出警事件稽核紀錄也保留。YT／X 原留言的刪除另依下方規則清理。

底層判重 key 為 `(guild_id, channel_id, platform, post_key)`；跨頻道生效時合計有效清單內的同篇計數並選最早來源，其餘頻道獨立計算。不同伺服器或平台不共用，Threads 與 X 即使文章 key 相同也不碰撞。這是程序內索引；同一 bot 不應同時啟動多個實例期待即時共享計數。關閉出警不記錄新分享，重開只載入 DB，不回掃停用期間的 Discord 歷史。

### 出警事件與名稱快照

預覽發送與分享登記共用完成訊號。若在分頁尚未送完時按刪除，Bot 先確認互動，再等待整組發送／登記結束後清理全部分頁及分享索引，避免刪除後又登記。發送取消也會清理已送達頁面與成功刪除的索引。

若清理途中再次取消，Bot 會等待同一個清理工作完成後才傳遞取消，不重送預覽或重複執行刪除。無法刪除的頁面沿用既有失敗處理，只清理已確認刪除的分享索引。

DB worker 執行中取消時，巡邏服務先標記降級，等背景工作結束才釋放鎖；恢復重建不會早於尚未完成的寫入。稽核使用獨立連線及重連冷卻狀態，SQL 操作失敗不會關閉分享歷史連線；底層資料庫故障及 SQLite 檔案鎖仍可能同時影響兩者。

`social_share_events` 保存符合條件的分享；`social_patrol_events` 另外保存實際觸發的
出警事件，Threads／Instagram／Facebook／X／YouTube 共用。首次分享、停用期間、未命中重複及
獨立測試發送不產生出警事件。`social_patrol_events` 由社群 repository 初始化時自動建立，支援 SQLite／PostgreSQL。

每筆出警保留觸發者的 `user_id`、`username`、`global_name`、`display_name`，以及
伺服器／頻道 ID 和名稱快照。名字取自事件當下，不當識別鍵；取得不到為 NULL，
不回查歷史暱稱、不用現在名字回填舊事件。亦保留社群、貼文 key、正規化網址、
當次 Discord 原訊息與預覽 ID、首次分享者／原訊息 ID、跳轉目標 ID 及當時 `share_count`。
`share_count` 包含首次分享，第 2 次分享才是首次出警。`reference_channel_id` 保存首次分享的頻道，搭配 `reference_message_id` 可還原跨頻道跳轉連結；舊事件此欄位為 NULL，當時僅同頻道，可沿用事件的 `channel_id`。

`occurred_at` 是判定出警時間，`source_message_created_at` 是原 Discord 訊息建立時間，
`completed_at` 是發送處理完成時間，均以 UTC epoch 秒保存。不要以分享表中的處理時間
冒充出警送達時間。以下狀態區分判定與實際送達：

| `delivery_status` | 意義 |
| --- | --- |
| `pending` | 已記錄判定、尚未完成；也可能是程序中止或結果更新失敗 |
| `sent` | Discord 發送呼叫成功，另存 `patrol_message_id` 與發送方式 |
| `failed` | 發送最終失敗；`error_type` 只存類別，不含原始錯誤或 token |
| `unknown` | 逾時／取消，可能已送達，不能當成確定失敗 |

發送方式為 `webhook`、`bot_reply` 或 `bot_notice`。出警紀錄寫入失敗不阻止本次原有警報，
會留下安全警告及 DB health 通知；失敗資料不自動重播。統計出警判定可計全部事件，
統計已確認送達只計 `sent`，`pending`／`unknown` 應另列。既有歷史分享不會回填成出警事件。
PostgreSQL → SQLite 同步工具預設的全表匯出包含此表；`--table history` 模式不含，
用該模式產生的備份不能當成完整出警統計來源。

`taunt_text` 保存實際附加的完整吐槽（含次數），`taunt_source` 為 `none`／`fixed`／
`gemini`／`fallback`。第 2 次為空文字且來源 `none`。SQLite／PostgreSQL 初始化會為既有
出警表補上兩個 nullable 欄位，舊紀錄留 NULL，不回填不存在的歷史台詞。

### X／Twitter 僅偵測重複分享

X 預覽由其他 bot 處理。本 bot 只讀取人類原留言中的 `x.com`／`twitter.com` status 連結，以貼文 ID 判重；網域別名、帳號差異、`?s=46` 等 query、fragment 與 `/photo/1`／`/video/1` 尾碼均不影響身份。不對 X 發請求，不確認貼文存在／公開，不展開 `t.co` 或第三方 preview 網址。

支援兩網域的 `www`／`mobile` 子網域，以及 `/{帳號}/status/{ID}`、`/i/status/{ID}`、`/i/web/status/{ID}` 路徑；`x.com` 和 `twitter.com` 的相同 status ID 視為同篇。僅帳號首頁或其他非 status 網址不登記。

X 使用獨立的出警 listener，共用 `/社群出警設定` 的開關與天數，以及狗／警察頭像、次數台詞、DB 歷史和啟動恢復；與三平台預覽開關無關。第一次只記錄，同頻道重貼才出警；跳轉目標為第一次分享的 Discord 原留言。每則訊息只記錄第一個有效 X status 連結，重送同一個來源事件或同訊息重複同篇不增加計數。

偵測到有效 X 連結時，沿用共用社群活動格式記錄一行 INFO，包含安全處理過的分享者／頻道名稱及正規化網址（移除 query／fragment）。首次與重複分享都會記錄；停用出警仍保留這行偵測 log，但不寫入分享歷史或出警。bot／webhook、DM 與非貼文網址不記錄。

這條路徑不建立或轉發預覽，不刪除、編輯或壓制原留言的 embed，不偵測其他 bot／webhook 的新訊息，也不追蹤編輯事件。已登記原留言被刪除時，依下方規則清除分享紀錄，不尋找其他 bot 的替代預覽。原訊息若另含 Threads／Facebook／Instagram 連結，既有三平台行為仍由原預覽流程決定，X listener 不介入。

### YouTube 僅偵測重複分享

YouTube 與 X 使用相同的純出警流程：不發送預覽、不抓取影片或查 API，不刪改原留言，也不壓制 Discord 原生 embed。共用 `/社群出警設定` 的總開關、天數與跨頻道清單，不依賴三平台預覽開關，不需要新的 API Key、Cookie 或環境變數。

以影片 ID 為大小寫敏感的判重 key，DB 平台為 `youtube`，網址統一存為 `https://youtu.be/{影片ID}`。支援 `youtu.be/{影片ID}`、`youtube.com/watch?v={影片ID}`、`/shorts/{影片ID}`、`/live/{影片ID}`、`/embed/{影片ID}`，主站可使用 `www`、`m`、`music` 子網域；`si`、`t`、`start`、`list`、`index`、UTM 與 fragment 不影響身分。同影片不同時間戳視為同篇；播放清單含有效 `v` 時只認該影片，純清單、頻道、搜尋、clip、redirect 與第三方網址不登記或展開。

虛構格式範例：`https://youtu.be/DemoVid0001?si=example` 與 `https://www.youtube.com/watch?v=DemoVid0001&t=42` 都保存 key `DemoVid0001`、網址 `https://youtu.be/DemoVid0001`；不代表範例影片存在。

第一次只記錄，重貼時引用第一次分享的 Discord 原留言；跨頻道僅在已啟用且符合清單時共用次數。每則訊息只登記第一個有效 YouTube 影片連結，與同訊息的 X 連結可各自登記一次。重送同一來源不增加計數，bot／webhook、DM 與訊息編輯不處理。偵測到時記錄一行正規化 YouTube INFO log，停用出警時仍記 log，但不寫歷史。出警事件與送達狀態沿用共用表；重啟依設定天數恢復，不回掃舊訊息。

### YT／X 原留言刪除

Bot 收到 Discord 單則或批次刪除事件時，以伺服器、頻道及原留言 ID 清除對應的 YouTube／X 分享紀錄，並同步更新記憶體來源與次數。不依賴 Discord 訊息快取，不辨識刪除者，也不需要重新取得已刪除留言的文字。同一則留言含 YT 和 X 時一起清理這兩平台；相同原留言的 Threads／Instagram／Facebook 預覽紀錄保留，仍由各自的預覽按鈕清理。

刪除唯一分享後重貼為首次；若仍有其他分享，引用尚存來源並使用更新後的次數，跨頻道亦適用。即使出警已停用，收到刪除事件仍會清除已保存的 YT／X 分享。若原留言仍在登記／發送出警流程中，會等該留言的流程結束再清除，避免另一平台的稍後登記留下殘餘紀錄。

只編輯留言移除連結不在此範圍。Bot 離線且無法恢復的事件、未收到的刪除事件不保證補回；不回掃 Discord 歷史。DB 清理失敗會記錄安全警告、DB health 診斷並暫停出警，未成功保存的刪除不保證補回。既有出警稽核紀錄保留。

DB 紀錄與記憶體更新成功後，每筆實際移除的 YT／X 分享記一行 INFO，包含平台、伺服器 ID、頻道 ID、原留言 ID 與已保存的正規化連結，不推測刪除者。同留言含兩平台會有兩行；批次刪除也只記命中的分享，未命中或重複事件不記成功 log。欄位換行會清理，DB／快取更新失敗只記故障診斷。

虛構格式範例（不是實測紀錄）：

```text
YouTube 連結已刪除，分享紀錄與快取已更新：guild_id=1 channel_id=10 message_id=100 url=https://youtu.be/DemoVid0001
```

Discord 不提供依 URL 平台訂閱刪除事件的方式；Bot 收到可接收範圍內的事件後，以訊息 ID 查找已登記資料。每則／每批非 DM 刪除會執行一次帶有 guild、channel、平台與來源 ID 條件的 DB 刪除查找；命中後才查詢受影響文章的剩餘分享，不回掃 Discord 訊息，也不重建整個 guild 的快取。YT／X 新留言偵測只做本機 URL 解析，不抓取網站；出警發送及第 6 次起的 Gemini 吐槽仍各有額外成本。一般活動的新增負擔預期低，但大量批次刪文或歷史表成長會增加 DB 工作，尚未做正式環境壓測。

## 社群出警月報

Bot 就緒時啟動一個月報工作。每個伺服器的月報預設停用，由該伺服器管理者用 `/社群月報設定` 指定頻道並啟用；哪些伺服器啟用只記錄在 `guild_social_monthly_report_settings`，沒有環境變數。啟用後於台北時間每月 1 日 00:00 結算該伺服器上個曆月，向指定頻道發送一則一般 Bot 訊息；各伺服器分開結算，一個伺服器失敗不影響其他伺服器。

排程平時每小時醒來一次；本期所有已啟用伺服器都結算後不再查 DB，直到下一個月界或有人變更設定。Bot 已離開的伺服器即使設定仍為啟用也會略過，不建立結算紀錄。

### 結算範圍

- 區間為台北時間上月 1 日 00:00 起、本月 1 日 00:00 前（左閉右開），轉成 UTC epoch 後比對兩張事件表的 `occurred_at`。台灣自 1979 年起沒有夏令時間，程式以固定 UTC+8 計算，不需要 tzdata。
- 只讀取該伺服器的 `social_share_events` 與 `social_patrol_events`，兩張表在同一個唯讀一致快照中讀出。統計涵蓋整個曆月，包含啟用前已發生的事件；不排除任何貼文，需要剔除舊資料時直接處理 DB。
- 分享數代表結算時仍留存的登記；預覽刪除或原留言刪除後的分享不計，對應的成功警報仍計入。報表附上實際資料涵蓋的最早與最晚時間，沒有資料的時段不視為零。

| 獎項 | 計算方式 |
| --- | --- |
| 分享王 | 留存分享按成員計數，摘要另列不同分享者數 |
| 零撞車分享榜 | 當月留存分享超過 50 筆，且當月沒有任何以該成員為分享者的判重事件（任何送達狀態都算），列出所有達標成員 |
| 被出警王 | `delivery_status = 'sent'` 的警報，按當次分享者計數 |
| 跨區撞車王 | 成功警報中，首次分享頻道已知且與當次頻道不同 |
| 釣了一條鯉魚王 | 成功警報按首次分享者計數，只計當次分享者為其他成員的事件 |
| 光速撞車 | 成功警報、分享者不是首次分享者、首次來源能在同月份留存分享找到時，判定時間與首次登記的最短非負間隔 |
| 最常被分享的貼文 | 同平台、同識別鍵跨頻道加總，至少兩次（含首次）。取名次 1 至 3，最多五篇。同次數按平台與貼文識別鍵排序，名次採 1、1、3 方式 |
| 警察最忙日 | 成功警報按台北日期分組，取最多的一天 |

獎項同分全部並列；沒有符合資料的獎項顯示「本月無符合紀錄」。成員名稱先用當月出警事件的名稱快照，缺少時查該伺服器的成員顯示名稱，仍取不到則顯示「未知成員（ID 末四碼 1234）」這類純文字。名稱會移除控制字元並跳脫 Markdown，訊息關閉所有 mentions。

### 排程與送達

- 啟用時從下一個月界開始，例如 11 月啟用的第一份月報在 12/1 結算 11 月；停用後重新啟用也從下一個月界開始，不補發停用期間。整月沒有分享與判重資料時記為已結算並略過發送。
- 月界遇到停機時，恢復後只補跑最近一次已到期且尚未完成的月報，使用同一個月份邊界。
- 每期以 `social_monthly_report_runs` 的 `(guild_id, report_month)` 唯一鍵原子認領，並以 10 分鐘租約避免多個程序同時發送。開始時固定本期目的地與報表內容；之後更換頻道從下一期生效，補跑與重送都使用已保存的內容。
- 發送使用抑制嵌入旗標，貼文榜為可點擊的正規化原始網址。內容接近 2,000 字元（以 UTF-16 計）時先移除陪襯文案，仍超過才分頁，每頁各自記錄送達的訊息 ID；補跑只處理未確認的頁面。月報由 Bot 帳號發送，既有預覽與出警入口都會略過 Bot 訊息，不會觸發預覽或出警。
- 發送逾時、Discord 5xx 或連線中斷時，先以 Bot 身分與已保存的頁面文字比對目的地頻道的近期訊息；確認未送達才以同一內容重試，最多三次。Bot 在發送後、寫回前中斷時，重啟後同樣先比對，找不到或無法讀取就標為 `unknown` 並通知管理者，不自動重送。
- 頻道不存在、不屬於該伺服器或缺少權限時標為 `failed`。`failed` 與 `unknown` 都不會自動重試，需由管理者確認頻道與 `social_monthly_report_runs` 後手動處理；每頁已送達的訊息 ID 都記錄在該表。DB 故障沿用既有 DB health botlog 通知，約 5 分鐘後重試本期；月報的失敗與待核對通知送到 `DISCORD_NOTIFY_FORWARD_CHANNEL_ID`（Bot 維運者的 botlog，不是該伺服器的頻道）。

### 管理指令

`/社群月報設定` 可在任何伺服器使用，只影響該伺服器，需要「管理伺服器」權限，回覆僅管理者可見。

- 不帶參數時查看狀態、目的地與最近幾期結算結果。
- `頻道` 指定月報頻道，`狀態` 選「啟用」或「停用」。啟用時必須已指定或同時指定頻道。
- 寫入前會確認頻道屬於本伺服器，且 Bot 具有檢視頻道、傳送訊息與讀取訊息歷史權限。DB 無法使用時明確回報，設定不變。

### 訊息格式

月報由標題、總覽與獎項段落組成：每個獎項是標題、粗體得獎者與數字，再加一句陪襯文案；結尾附統計區間與資料起始日。零撞車分享榜每行一位成員與分享筆數；貼文榜是有序清單，直接顯示可點擊的原始網址。同分三人以內寫在同一行並加「各」，更多並列時每人一行。

虛構格式範例：

```text
🔥 **最常被分享的貼文**
1. <https://example.com/posts/demo-a> · **3 次分享**（並列第一）
2. <https://example.com/posts/demo-b> · **3 次分享**（並列第一）
-# 分享次數包含首次。
```
