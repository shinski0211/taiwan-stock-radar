"""Self-contained, touch-friendly turnover-share animation for Streamlit."""
import json
from pathlib import Path

import requests
import streamlit as st
import streamlit.components.v1 as components
from official_turnover import SOURCE

@st.cache_data(ttl=300)
def load_snapshot(url):
    response = requests.get(url, timeout=4)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    data = response.json()
    frames = data.get("frames")
    if data.get("schema") != 1 or data.get("source") != SOURCE or not frames or frames[-1]["date"] != data.get("as_of"):
        raise ValueError("更新檔格式錯誤")
    return data

def render(data):
    template = Path(__file__).with_name("rotation_bubbles.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c")
    components.html(template.replace("__SNAPSHOT_JSON__", payload), height=520, scrolling=True)
