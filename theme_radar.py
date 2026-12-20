"""Theme rotation prototype: adjusted-price turnover proxy, not net money flow."""
import pandas as pd
import streamlit as st
from market_history import history
from rotation_visual import render_rotation

THEMES = {
    '低軌衛星': ['3491','2313','2367','6285'],
    '光通訊': ['6442','3081','3363','4979'],
    'Google TPU': ['2454','2330','2368','2383','3037','6510','6223','6442','3081','2356','2382','2317'],
    'Amazon Trainium': ['3661','2330','6669','2345','2317','2382','3017','2059','8210'],
}

def calculate(data, themes):
    d=data.copy()
    d['date']=pd.to_datetime(d.date).dt.normalize()
    d=d.sort_values('date').drop_duplicates(['stock','date'],keep='last')
    idx=d[d.stock=='TSE'].set_index('date').close.sort_index()
    if len(idx)<41: return pd.DataFrame()
    dates=idx.index[-41:]
    rows=[]
    for theme,codes in themes.items():
        p=d[d.stock.isin(codes)].pivot(index='date',columns='stock',values='close').reindex(index=dates,columns=codes)
        v=d[d.stock.isin(codes)].pivot(index='date',columns='stock',values='volume').reindex(index=dates,columns=codes)
        valid=p.notna().all() & v.notna().all() & (p>0).all() & (v>=0).all()
        p=p.loc[:,valid]; v=v.loc[:,valid]
        if p.empty: continue
        turnover=(p*v*1000).sum(axis=1)
        base=turnover.iloc[-25:-5].mean()
        if base<=0: continue
        row={'題材':theme,'日期':dates[-1].date(),'有效家數':len(p.columns),'名單家數':len(codes),
             '成交金額代理量比':turnover.tail(5).mean()/base}
        for n in (5,10,20):
            returns=p.iloc[-1]/p.iloc[-n-1]-1
            row[f'{n}日平均漲幅%']=100*returns.mean()
            row[f'{n}日相對大盤%']=100*(returns.mean()-(idx.iloc[-1]/idx.iloc[-n-1]-1))
            row[f'{n}日上漲比例%']=100*(returns>0).mean()
        row['領頭股']=str((p.iloc[-1]/p.iloc[-6]-1).idxmax())
        row['初步升溫']=bool(len(p.columns)>=3 and len(p.columns)/len(codes)>=.75 and row['成交金額代理量比']>=1.5 and row['5日相對大盤%']>0 and row['5日上漲比例%']>=60)
        rows.append(row)
    return pd.DataFrame(rows)

def render(choices):
    st.subheader('題材資金輪動雷達｜試驗版')
    st.caption('人工觀察名單，非完整供應鏈或全市場題材。還原收盤價 × 成交股數為成交金額代理值，並非實際成交額或淨流入。')
    _daily_bubbles()
    if st.button('更新題材行情',key='theme_refresh'):
        symbols=[]
        for code in sorted(set(sum(THEMES.values(),[]))):
            symbols.extend([code+'.TW',code+'.TWO'])
        with st.spinner('下載歷史行情'):
            data,failed=history(symbols+['^TWII'],550)
        st.session_state['theme_history']=data
    data=st.session_state.get('theme_history')
    if data is None: return
    if data.empty:
        st.warning('無歷史行情'); return
    # Only one market suffix should resolve for each code; reject ambiguous duplicates.
    if data.duplicated(['stock','date']).any():
        st.warning('歷史行情有重複代號日期，請檢查來源'); return
    result=calculate(data,THEMES)
    if result.empty:
        st.warning('有效歷史資料不足'); return
    result=result.sort_values(['初步升溫','成交金額代理量比'],ascending=False)
    render_rotation(data, THEMES)
    st.dataframe(result.round(2),hide_index=True)
    st.caption('升溫門檻：5日平均成交金額代理值達前20日均值1.5倍、5日相對大盤為正、至少60%成員上漲、有效覆蓋率75%且至少3檔。未經回測。')
    st.download_button('下載題材排行',result.to_csv(index=False).encode('utf-8-sig'),'theme_radar.csv','text/csv')

def _daily_bubbles():
    from rotation_snapshot import SNAPSHOT_URL
    from rotation_bubbles import load_snapshot, render
    try:
        snapshot = load_snapshot(SNAPSHOT_URL)
    except (ValueError, OSError):
        st.caption("暫時無法讀取盤後快照；可改用下方手動查詢。")
        return
    if snapshot is None:
        st.caption("泡泡圖等待首次盤後更新，尚無資料。")
        return
    st.caption(f"最近成功更新的交易日：{snapshot['as_of']}（台灣時間）")
    render(snapshot)
