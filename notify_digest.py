#!/usr/bin/env python3
"""每日盤後資金流摘要入口。與 alerts.py 使用同一套規則，不對外發送。"""
from alerts import main

if __name__ == "__main__":
    raise SystemExit(main())
