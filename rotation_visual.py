import pandas as pd
import streamlit as st

def render_rotation(data, themes):
    d=data.copy()
    d['date']=pd.to_datetime(d.date).dt.normalize()
    d=d[d.stock!='TSE'].drop_duplicates(['stock','date'])
    p=d.pivot(index='date',columns='stock',values='close').sort_index()
    v=d.pivot(index='date',columns='stock',values='volume').reindex_like(p)
    if len(p)<25: return
    p=p.tail(25); v=v.tail(25)
    valid=p.notna().all() & v.notna().all() & (p>0).all() & (v>=0).all()
    amounts=(p.loc[:,valid]*v.loc[:,valid]*1000)
    # Allocate overlapping stocks equally to avoid double counting.
    membership={c:[t for t,cs in themes.items() if c in cs] for c in amounts}
    groups=pd.DataFrame({t:sum((amounts[c]/len(membership[c]) for c in amounts if t in membership[c]),start=pd.Series(0.,index=amounts.index)) for t in themes})
    total=groups.sum(axis=1)
    if (total<=0).any(): return
    shares=groups.div(total,axis=0)*100
    old=shares.iloc[:20].mean(); new=shares.iloc[-5:].mean()
    delta=(new-old).sort_values()
    st.subheader('資金熱度輪動')
    st.caption('觀察名單內成交金額代理占比；非全市場或實際資金轉移。重疊股票平均分配。')
    a,b=st.columns(2)
    with a:
        st.markdown('**熱度下降**')
        for t,x in delta[delta<0].items(): st.metric(t,f'{new[t]:.1f}%',f'{x:+.2f} 百分點')
    with b:
        st.markdown('**熱度上升**')
        for t,x in delta[delta>0].sort_values(ascending=False).items(): st.metric(t,f'{new[t]:.1f}%',f'{x:+.2f} 百分點')
    st.bar_chart(delta.rename('占比變化（百分點）'),horizontal=True)
    st.line_chart(shares)
    st.caption('比較最近5個交易日與之前20日平均；只能推估相對交易熱度轉移，不能判定哪筆錢從何處流向何處。')
