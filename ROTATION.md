# 手機題材熱度泡泡圖

在 Streamlit 的「題材資金輪動」頁籤可播放最近 25 個有效交易日（約一個月），也可拖曳日期。預設停在最新資料。泡泡面積代表近 5 日平均的觀察名單成交金額占比。橘／藍表示相對於此前 20 日升溫／降溫，粒子方向只示意熱度輪動，不代表跨個股、跨族群逐筆資金流向。

使用證交所（TWSE）與櫃買中心（TPEx）公告的每日成交金額（元）；重疊個股平均分配。同一段歷史使用相同樣本。僅有交易所明列的數字 0 才視為零成交；缺漏不補零，也不降低覆蓋率門檻。若交易日或資料不完整，保留最近成功發布的日期及快照；網站不以今天日期掩蓋舊資料。

- CI 驗證：`python -m unittest discover -s tests -v`，`node tests/rotation_bubbles_test.cjs`。
- 歷史日期重跑：`python rotation_snapshot.py --date YYYY-MM-DD --output /tmp/rotation-latest.json`；可加 `--input-csv export.csv` 測試既有匯出資料，欄位為 stock（含每個交易日 TSE 日曆列）、date、turnover_twd（交易所公告金額，以元為單位）。
- 發布後：預設分支的 GitHub Actions 平日台灣 16:30、18:15 嘗試更新，不需 OpenAI API Key；快照寫到 `radar-data` 分支，不改主分支程式碼。草稿 PR 僅跑檢查，不會排程或發布。第一次要確認 workflow 成功並且 UI 顯示相同的交易日期；網站快取最長 5 分鐘。
