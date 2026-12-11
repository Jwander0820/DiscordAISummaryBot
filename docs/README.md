# 文件索引

要在 Discord 使用或管理機器人，從[指令、權限與啟用方式](configuration.md#指令權限與啟用方式)開始。環境變數的完整範本見 [`.env.example`](../.env.example)。

| 文件 | 內容 |
| --- | --- |
| [專案 README](../README.md) | 功能與本機快速啟動 |
| [使用與設定指南](configuration.md) | 完整指令、啟用方式、操作者與 Bot 權限、身分組順位及環境變數 |
| [社群預覽](social-preview.md) | 三平台預覽、X／Twitter 與 YouTube 出警、出警月報、防雷、Cookie、持久保存與診斷 |
| [開發與工具](development.md) | 架構、指令限制、測試、歷史備份與一次性分享回補 |
| [GitHub 部署](../tools/deploy/README.md) | main 自動部署、修改 env、Cookie／log 持久性與回退 |

## 文件維護

- 指令名稱、選項、呼叫權限、Bot 權限或預設開關有變更時，更新使用與設定指南。README 和開發指南連回同一份指令表。
- 修改 env 名稱或行為時，同步 `.env.example` 與環境變數指南；明確區分省略預設與範本值。
- 修改預覽呈現或來源策略時，更新社群預覽指南，不把詳細診斷堆回根 README。
- 維護部署操作只保留一份現行命令；其他文件連到部署指南，避免遺漏 image 覆寫。
- 維護公開文件時回讀原始碼，推送前在本機跑[文件一致性檢查](development.md#靜態與文件檢查)。測試以當次結果為準，在規格或維運紀錄分別註明本機測試、CI、部署和 Discord 實測的日期與範圍。

本機另有 `AGENTS.md`、`docs/maintenance.md`、`docs/specs/README.md`、`docs/operations/README.md` 及 `docs/research/`，保存維護規則、模組與測試對照、設計沿革、維運及歷史研究。這些檔案由 Git 忽略。公開文件集中在上表與本索引。
