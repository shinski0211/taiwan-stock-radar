# 台股潮汐雷達

盤後整理上市／上櫃三大法人資金流向。畫面以主題板塊雷達、漲退潮翻轉與法人榜單為主，不是即時交易訊號，也不是投資建議。

需要 **Python 3.11 以上**（使用標準庫 `tomllib`）。建議依賴見 `requirements.txt`；若要重現環境，可再鎖定次版本，例如 `streamlit>=1.50,<2`、`pandas>=2.0,<3`。

## 執行

```bash
pip install -r requirements.txt
streamlit run app.py
```

每日摘要（只輸出檔案，不對外發送）：

```bash
python alerts.py --format both --output-dir ./out
python notify_digest.py --format markdown
```

## 資料說明

- 官方金額：證交所 BFI82U、櫃買中心三大法人彙總。
- 板塊與個股金額：買賣超股數 × 最新收盤價，畫面標示為估算值。
- 價量四象限：成交比重增減是市場熱度代理，不是三大法人買賣超金額。比較最近兩個完整交易日的官方收盤行情。
- 主題分類見 `themes.py`，每檔只歸一個主要主題。
- 機器人營收占比只保留有公開來源的數字，其餘為「未揭露」。
- 券商分點日報沒有可連續下載的公開歷史檔；未提供 `FINMIND_TOKEN` 時維持不可用。

## 測試

```bash
python -m pytest -q
```
