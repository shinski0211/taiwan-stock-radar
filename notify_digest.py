#!/usr/bin/env python3
"""每日盤後資金流摘要入口。與 alerts.py 使用同一套規則。

預設只輸出檔案。加上 --send 時，仍須 ALERT_DRY_RUN=false 且已設定
DISCORD_WEBHOOK_URL 才會呼叫 notifier.py。
"""
from alerts import main

if __name__ == "__main__":
    raise SystemExit(main())
