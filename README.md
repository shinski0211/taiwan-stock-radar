# 台股潮汐雷達

盤後整理上市／上櫃三大法人資金流向。畫面以主題板塊雷達、漲退潮翻轉與法人榜單為主，不是即時交易訊號，也不是投資建議。

需要 **Python 3.11 以上**（使用標準庫 `tomllib`）。建議依賴見 `requirements.txt`；若要重現環境，可再鎖定次版本，例如 `streamlit>=1.50,<2`、`pandas>=2.0,<3`。

## 執行

Grok Build 以 FastAPI 提供網頁（純 HTTP，不含 WebSocket）：

```bash
pip install -r requirements.txt
python scripts/build_snapshot.py
uvicorn app:app --port 8502
```

網頁預設讀取 `data/snapshot/` 內已打包的真實盤後 JSON，避免冷啟動時卡住。需要時可用 `?refresh=1` 嘗試即時更新，失敗會退回快取。

本機若要沿用原本的 Streamlit 畫面：

```bash
streamlit run streamlit_app.py
```

每日摘要（只輸出檔案，不對外發送）：

```bash
python alerts.py --format both --output-dir ./out
python notify_digest.py --format markdown
```

盤中監看與 Discord 通知（預設 dry-run，且 `[intraday] enabled = false`）：

```bash
python intraday_watch.py
python notifier.py
```

### Discord Webhook

通道使用 Discord Webhook，以 `requests.post` 送出，不另裝 SDK。

請在本機環境變數或 GitHub Secrets 設定，不要把網址寫進程式或提交到 git：

- `DISCORD_WEBHOOK_URL`：實際發送時必填。
- `DISCORD_THREAD_ID`：選填；論壇／媒體頻道可附加 `thread_id`。
- `ALERT_CHANNEL`：`discord` 或 `none`，預設 `discord`。
- `ALERT_DRY_RUN`：預設 `true`。只有明確設成 `false`，且通道不是 `none`、Webhook 非空時，才會發出 HTTP POST。

`notify_digest.py --send` 也遵守同一組條件；未滿足時維持只寫檔。

### 盤中排程（Architecture A）

`.github/workflows/intraday-watch.yml` 在台北時間週一至週五 `09:02–13:57` 每 5 分鐘執行，cron 為 `2-59/5 9-13 * * 1-5`，並設定 `timezone: "Asia/Taipei"`。程式在 `13:30` 之後會提早結束。可用 `workflow_dispatch` 手動 dry-run。

GitHub Actions 的 `schedule` 要等合併進預設分支 `main` 後才會啟動。公開 repo 若連續 60 天沒有活動，排程會被自動停用。

Architecture A 的 runner 無狀態。workflow 以動態 cache key 盡力保存 `.cache/intraday_state.json`，但 cache key 不可變，只能當輔助。正式環境較穩的做法是 `radar-data` 分支，或 Architecture B 常駐 runner。

`config/alert_rules.toml` 的 `[intraday]` 目前為 `enabled = false`，`watchlist` 與 `rules` 皆空白，等待規則與觀察名單定案後再填。報價超過 `max_quote_age_seconds`（900 秒）會標示延遲並略過推播。

## 資料說明

- 官方金額：證交所 BFI82U、櫃買中心三大法人彙總。
- 板塊與個股金額：買賣超股數 × 最新收盤價，畫面標示為估算值。
- 價量四象限：成交比重增減是市場熱度代理，不是三大法人買賣超金額。比較最近兩個完整交易日的官方收盤行情。
- 主題分類見 `themes.py`，每檔只歸一個主要主題。
- 機器人營收占比只保留有公開來源的數字，其餘為「未揭露」。
- 券商分點：沒有可合法自動下載的免費成交來源。請在自己的瀏覽器完成證交所／櫃買中心查詢（驗證碼或非機器人驗證），再把官方原始 CSV 上傳到「券商分點」頁。網頁預覽把匯入結果存在瀏覽器 IndexedDB，並可下載轉換後 CSV；伺服器不長期保存。不破解驗證碼，也不使用付費 FinMind 分點資料。

## 測試

```bash
python -m pytest -q
```
