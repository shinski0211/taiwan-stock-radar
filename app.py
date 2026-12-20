import streamlit as st
import pandas as pd
import requests
import io
import numpy as np
from market_history import history
from theme_radar import render as render_theme_radar
from float_panel import render as render_float_panel
from backtest import run, chips
from combined import vcp_events, confluence
from broker_profile import profiles, profile_signals
from sector_flow import collect_sector_views
try:
 import altair as alt
except Exception:
 alt=None
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
st.set_page_config(page_title='台股主力籌碼雷達',layout='wide',initial_sidebar_state='collapsed',page_icon='📈')
st.title('台股主力籌碼雷達')
st.caption('V0.13.1｜公開資料與自備歷史資料｜非即時交易訊號')
@st.cache_data(ttl=300)
def get(url):
 r=requests.get(url,timeout=40); r.raise_for_status(); return pd.DataFrame(r.json())
@st.cache_data(ttl=300)
def institutional():
 today=datetime.now(ZoneInfo('Asia/Taipei')).date()
 for i in range(10):
  day=today-timedelta(days=i)
  if day.weekday()>4: continue
  response=requests.get('https://www.twse.com.tw/rwd/zh/fund/T86',params={'date':day.strftime('%Y%m%d'),'selectType':'ALLBUT0999','response':'json'},headers={'User-Agent':'Mozilla/5.0'},timeout=25)
  response.raise_for_status(); obj=response.json()
  if obj.get('data') and obj.get('fields'): return pd.DataFrame(obj['data'],columns=obj['fields']),day.isoformat()
 raise ValueError('最近十日無法人資料')
def load(url):
 try: return get(url)
 except Exception as e: st.warning(f'資料取得失敗：{e}'); return pd.DataFrame()
def csv(label):
 f=st.file_uploader(label,type='csv'); return pd.read_csv(f,dtype={'stock':str,'broker':str}) if f else None
st.markdown("""<style>
.stApp {background: radial-gradient(1200px 600px at 20% -10%, #16263f 0%, #0b1220 55%);}
.block-container {max-width: 1440px; padding-top: 2rem; padding-bottom: 3rem;}
h1 {letter-spacing: .02em;}
h2, h3 {color: #dbe7f5;}
[data-testid="stCaptionContainer"] {color: #93a5bb;}
[data-testid="stMetric"] {background: #121c2e; border:1px solid #24344d; border-radius:14px; padding:15px 16px; box-shadow: 0 6px 18px rgba(0,0,0,.25);}
[data-testid="stMetricLabel"] {color: #93a5bb;}
[data-testid="stMetricValue"] {color: #f2f7fc; font-size: 1.55rem;}
.stTabs [data-baseweb="tab-list"] {gap:6px; overflow-x:auto; border-bottom:1px solid #24344d; scrollbar-width: thin;}
.stTabs [data-baseweb="tab"] {padding:12px 14px; color:#a9bccd; white-space:nowrap; border-radius:10px 10px 0 0;}
.stTabs [aria-selected="true"] {color:#ffffff; background:#16263f; box-shadow: inset 0 -3px 0 #e5484d;}
[data-testid="stDataFrame"] {border:1px solid #24344d; border-radius:12px; overflow:hidden;}
[data-testid="stExpander"] {border:1px solid #24344d; border-radius:12px; background:#0f1929;}
.stSelectbox label, .stRadio label, .stTextInput label, .stNumberInput label, .stCheckbox label {color:#c4d3e4;}
.stButton button {border-radius:10px; border:1px solid #2c425f; background:#16263f; color:#e6edf3;}
.stButton button:hover {border-color:#e5484d; color:#ffffff;}
@media (max-width: 720px) {
 .block-container {padding-top: 1rem; padding-left: .8rem; padding-right: .8rem;}
 [data-testid="stMetric"] {padding:10px 12px;}
 [data-testid="stMetricValue"] {font-size: 1.2rem;}
 .stTabs [data-baseweb="tab"] {padding:10px 10px;}
 .stTabs [data-baseweb="tab"], .stButton button, .stDownloadButton button {min-height: 44px;}
 [data-testid="stHorizontalBlock"] {flex-wrap: wrap;}
 [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] {min-width: min(100%, 145px); flex: 1 1 145px;}
}
</style>""",unsafe_allow_html=True)
@st.cache_data(ttl=3600)
def stock_choices():
 options={}
 for url,code,name in [
  ('https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL','Code','Name'),
  ('https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes','SecuritiesCompanyCode','CompanyName')]:
  try:
   q=get(url)
   for _,v in q.iterrows():
    k=str(v[code]).strip()
    if len(k)==4 and k.isdigit(): options[k]=str(v.get(name,k))
  except Exception: continue
 return options
choices=stock_choices()
st.caption('市場總覽 · 籌碼追蹤 · 策略驗證')
with st.expander('iPhone 安裝方式'):
 st.write('部署後以 Safari 開啟網站，點分享 → 加入主畫面。此版本為手機友善網站，尚未提供離線功能或推播。')
if not choices: st.warning('市場名單暫時無法下載')
stock=st.selectbox('個股快速瀏覽（可直接選股票名稱）',list(choices) or ['2313','2383'],format_func=lambda k:f'{choices.get(k, {"2313":"華通","2383":"台光電"}.get(k,k))} · {k}',index=None,placeholder='選擇公司，不必輸入代號')
stock=stock or ''

if st.sidebar.button('立即重新抓取'): st.cache_data.clear(); st.rerun()
@st.cache_data(ttl=3600,show_spinner=False)
def sector_flow_cached():
 return collect_sector_views(20)
def render_sector_radar():
 st.subheader('板塊資金雷達｜三大法人資金流向')
 st.caption('橫軸：近5日三大法人淨買超估算金額（億元，右＝流入）｜縱軸：力道變化＝近5日－前5日（億元，上＝轉強）｜泡泡大小：近20日資金規模｜紅＝流入、綠＝流出')
 try:
  with st.spinner('抓取近20個交易日上市／上櫃三大法人資料，首次載入較久，請稍候…'):
   views,meta=sector_flow_cached()
 except Exception as err:
  st.warning(f'板塊資金資料取得失敗，其他分頁不受影響：{err}'); return
 for warning in meta.get('warnings',[]): st.warning(warning)
 mode=st.radio('分類方式',['主題子板塊','官方產業'],horizontal=True,key='sector_classification')
 sector,stocks=views['theme' if mode=='主題子板塊' else 'industry']
 if sector.empty:
  st.info('目前無足夠資料繪製板塊泡泡圖，請稍後重新抓取。'); return
 markets='＋'.join(meta.get('markets',[])) or '無'
 st.caption(f"資料期間：{meta.get('date_start')} ～ {meta.get('date_end')}（實際取得 {meta.get('trading_days')} 個交易日）｜市場：{markets}｜板塊數：{len(sector)}｜來源：證交所 T86、櫃買中心三大法人買賣明細、官方產業別分類")
 if mode=='主題子板塊':
  st.caption(f"主題分類為人工整理，每檔只歸一個主要主題，未對照個股歸官方產業（部分拆分產業標示未分類）。覆蓋率：已對照 {meta.get('theme_mapped_stocks',0)}／{meta.get('total_stocks',0)} 檔（{meta.get('theme_stock_coverage_pct',0):.1f}%），占近20日絕對流量 {meta.get('theme_flow_coverage_pct',0):.1f}%。")
 st.caption('金額為估算值：三大法人買賣超股數 × 最新收盤價（非逐日成交價）；僅納入4碼普通股。')
 top_in=sector.iloc[0]; top_out=sector.iloc[-1]
 for col,label,value,delta in zip(st.columns(4),
   ['最大流入板塊（近5日）','最大流出板塊（近5日）','流入板塊數','流出板塊數'],
   [f"{top_in['sector']}",f"{top_out['sector']}",int((sector.net_5d>0).sum()),int((sector.net_5d<0).sum())],
   [f"{top_in.net_5d:+.1f} 億元",f"{top_out.net_5d:+.1f} 億元",None,None]):
  col.metric(label,value,delta)
 plot=sector.copy()
 plot['label']=plot.sector.where(plot.size_20d>=plot.size_20d.nlargest(min(12,len(plot))).min(),'')
 if alt is not None:
  x_min,x_max=float(plot.net_5d.min()),float(plot.net_5d.max())
  y_min,y_max=float(plot.momentum.min()),float(plot.momentum.max())
  pad_x=max((x_max-x_min)*0.08,1); pad_y=max((y_max-y_min)*0.08,1)
  quad=pd.DataFrame([
   {'net_5d':x_max,'momentum':y_max,'text':'流入加速'},
   {'net_5d':x_max,'momentum':y_min,'text':'流入放緩'},
   {'net_5d':x_min,'momentum':y_max,'text':'流出放緩'},
   {'net_5d':x_min,'momentum':y_min,'text':'流出加速'}])
  base=alt.Chart(plot).encode(
   x=alt.X('net_5d:Q',title='近5日法人淨買超估算金額（億元）',scale=alt.Scale(type='symlog',constant=10,domain=[x_min-pad_x,x_max+pad_x])),
   y=alt.Y('momentum:Q',title='力道變化：近5日－前5日（億元）',scale=alt.Scale(type='symlog',constant=10,domain=[y_min-pad_y,y_max+pad_y])))
  zero_x=alt.Chart(pd.DataFrame({'v':[0]})).mark_rule(color='#5b718c',strokeDash=[4,4]).encode(x='v:Q')
  zero_y=alt.Chart(pd.DataFrame({'v':[0]})).mark_rule(color='#5b718c',strokeDash=[4,4]).encode(y='v:Q')
  bubbles=base.mark_circle(opacity=.72,stroke='#e6edf3',strokeWidth=.6).encode(
   size=alt.Size('size_20d:Q',title='近20日資金規模（億元）',scale=alt.Scale(range=[90,2600])),
   color=alt.Color('direction:N',title='方向',scale=alt.Scale(domain=['流入','流出','平衡'],range=['#e5484d','#30a46c','#8b9bb4'])),
   tooltip=[alt.Tooltip('sector:N',title='板塊'),alt.Tooltip('quadrant:N',title='狀態'),
    alt.Tooltip('net_5d:Q',title='近5日（億元）',format='+.1f'),
    alt.Tooltip('prev_5d:Q',title='前5日（億元）',format='+.1f'),
    alt.Tooltip('momentum:Q',title='力道變化（億元）',format='+.1f'),
    alt.Tooltip('net_20d:Q',title='近20日淨額（億元）',format='+.1f'),
    alt.Tooltip('size_20d:Q',title='近20日資金規模（億元）',format=',.1f'),
    alt.Tooltip('stock_count:Q',title='成份股數')])
  labels=base.mark_text(dy=-14,color='#e6edf3',fontSize=12).encode(text='label:N')
  quad_labels=alt.Chart(quad).mark_text(color='#7e93ad',fontSize=14,fontWeight='bold').encode(
   x=alt.X('net_5d:Q',scale=alt.Scale(type='symlog',constant=10,domain=[x_min-pad_x,x_max+pad_x])),
   y=alt.Y('momentum:Q',scale=alt.Scale(type='symlog',constant=10,domain=[y_min-pad_y,y_max+pad_y])),text='text:N')
  chart=(zero_x+zero_y+bubbles+labels+quad_labels).properties(height=560).configure_view(stroke=None).configure_axis(gridColor='#1d2c42',labelColor='#a9bccd',titleColor='#c4d3e4',domainColor='#2c425f').configure_legend(labelColor='#c4d3e4',titleColor='#c4d3e4')
  st.altair_chart(chart,use_container_width=True)
 else:
  st.scatter_chart(plot,x='net_5d',y='momentum',size='size_20d',color='direction')
 st.caption('象限判讀：右上＝流入加速、右下＝流入放緩、左上＝流出放緩、左下＝流出加速。泡泡標籤僅顯示資金規模最大的板塊，滑鼠停留可看全部數值。座標軸採 symlog 壓縮尺度，避免單一極端板塊擠壓其他泡泡；判讀金額請以軸標與 tooltip 為準。')
 summary=sector[['sector','quadrant','net_5d','prev_5d','momentum','net_20d','size_20d','stock_count']].copy()
 summary.columns=['板塊','狀態','近5日（億元）','前5日（億元）','力道變化（億元）','近20日淨額（億元）','近20日資金規模（億元）','成份股數']
 st.dataframe(summary.round(2),hide_index=True,use_container_width=True)
 options=list(sector.sector)
 chosen=st.selectbox('查看板塊成份股（依近5日法人淨買超估算金額排序）',options,index=0,key='sector_detail_'+mode)
 detail=stocks[stocks.sector==chosen].copy()
 if detail.empty:
  st.info('此板塊無成份股資料')
 else:
  detail=detail[['code','name','market','industry','net_5d','net_20d','close']]
  detail.columns=['代號','公司','市場','官方產業','近5日（億元）','近20日（億元）','最新收盤價']
  st.dataframe(detail.round({'近5日（億元）':2,'近20日（億元）':2}),hide_index=True,use_container_width=True)
 if meta.get('unmapped_stocks') or meta.get('missing_price_stocks'):
  st.caption(f"未納入：無產業分類 {meta.get('unmapped_stocks',0)} 檔、無最新收盤價 {meta.get('missing_price_stocks',0)} 檔。")
@st.fragment(run_every='5m')
def dashboard():
 sector_tab,a,b,c,d,e,profile_tab,supply,theme_tab=st.tabs(['板塊資金雷達','每日行情與法人','集保大戶','VCP 全市場','券商分點','籌碼回測','主力屬性','供應鏈總整理','題材資金輪動'])
 with sector_tab:
  render_sector_radar()
 with theme_tab:
  render_theme_radar(choices)
 with supply:
  st.subheader('雲端大廠產品供應鏈')
  st.caption('媒體報導，非原廠確認；AWS客戶關係不等於特定Trainium世代供貨。')
  sources=[('2026-10-29','https://www.taiwannews.com.tw/news/6467688'),('2025-11','https://money.udn.com/money/story/11162/9163631'),('2025-12-03','https://english.cw.com.tw/article/article.action?id=4491'),('2026-07-06','https://www.investing.com/news/stock-market-news/aws-trainium-3-demand-drives-taiwan-supplier-shipment-hike--digitimes-93CH-4776838')]
  chains={'Google TPU':[('2454','聯發科','ASIC設計',0),('2330','台積電','晶圓代工',1),('2368','金像電','PCB',1),('2383','台光電','CCL',1),('3037','欣興','載板',1),('6510','精測','測試',1),('6223','旺矽','測試',1),('6442','光聖','高速傳輸',1),('3081','聯亞','光通訊驗證',1),('2356','英業達','伺服器',0),('2382','廣達','伺服器',0),('2317','鴻海','伺服器',0)],'Amazon Trainium':[('3661','世芯-KY','ASIC設計',2),('2330','台積電','代工與封裝',2),('6669','緯穎','AWS客製伺服器',2),('2345','智邦','AWS網通',2),('2317','鴻海','AWS伺服器',0),('2382','廣達','AWS伺服器',0),('3017','奇鋐','散熱',3),('2059','川湖','滑軌',3),('8210','勤誠','機殼',3)]}
  selected=st.radio('產品平台',list(chains),horizontal=True,key='supply_theme')
  table=pd.DataFrame([{'代號':code,'公司':name,'環節':stage,'證據':'媒體報導','來源日期':sources[i][0],'來源':sources[i][1]} for code,name,stage,i in chains[selected]])
  query=st.text_input('搜尋公司或代號',key='supply_query').strip()
  if query: table=table[table.astype(str).apply(lambda col:col.str.contains(query,case=False,regex=False)).any(axis=1)]
  st.dataframe(table,hide_index=True,column_config={'來源':st.column_config.LinkColumn('來源')})
  st.download_button('下載供應鏈清單',table.to_csv(index=False).encode('utf-8-sig'),'supply_chain.csv','text/csv',key='supply_export')
 with a:
  st.subheader('市場雷達｜上市＋上櫃')
  scope=st.radio('市場範圍',['上市＋上櫃','上市','上櫃'],horizontal=True,key='radar_market')
  frames=[]
  for market_name,url,rename in [
   ('上市','https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL',{}),
   ('上櫃','https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes',{'SecuritiesCompanyCode':'Code','CompanyName':'Name','Close':'ClosingPrice','TradingShares':'TradeVolume'})]:
   if scope!='上市＋上櫃' and scope!=market_name: continue
   part=load(url).rename(columns=rename)
   if not {'Code','Name','ClosingPrice','Change','TradeVolume'}.issubset(part.columns) or part.empty:
    st.warning(market_name+'行情缺漏，以下統計不包含該市場'); continue
   part=part.copy()
   part['市場']=market_name
   part['Code']=part['Code'].astype(str).str.strip()
   if 'Date' in part: st.caption(market_name+'行情日期：'+str(part['Date'].iloc[0]))
   frames.append(part)
  q=pd.concat(frames,ignore_index=True) if frames else pd.DataFrame()
  if len(frames)==2 and all('Date' in f for f in frames):
   dates=[str(f['Date'].iloc[0]).strip() for f in frames]
   if dates[0]!=dates[1]:
    st.warning('上市與上櫃行情日期不同，請分開查看。')
    q=pd.DataFrame()
  if {'Code','Name','ClosingPrice','Change','TradeVolume'}.issubset(q.columns):
   q=q.copy()
   q=q[q.Code.astype(str).str.fullmatch(r'[1-9][0-9]{3}')]
   for k in ['ClosingPrice','Change','TradeVolume']:
    q[k]=pd.to_numeric(q[k].astype(str).str.replace(',','',regex=False),errors='coerce')
   q=q.dropna(subset=['ClosingPrice','Change','TradeVolume'])
   q=q[q.ClosingPrice-q.Change>0].copy()
   q['漲幅%']=100*q.Change/(q.ClosingPrice-q.Change)
   q['成交張數']=q.TradeVolume/1000
   q['公司']=q.Name+' '+q.Code.astype(str)+' ('+q['市場']+')'
   st.caption('上市 '+str((q['市場']=='上市').sum())+' 家｜上櫃 '+str((q['市場']=='上櫃').sum())+' 家（依所選範圍及有效行情）')
   for col,label,value in zip(st.columns(4),['上漲','下跌','平盤','行情統計家數'],[(q.Change>0).sum(),(q.Change<0).sum(),(q.Change==0).sum(),len(q)]):
    col.metric(label,int(value))
   l,m,r=st.columns(3)
   with l:
    st.subheader('漲幅前12名')
    st.bar_chart(q[q['漲幅%']>0].nlargest(12,'漲幅%').set_index('公司')['漲幅%'],color='#d94b4b',horizontal=True)
   with m:
    st.subheader('跌幅前12名')
    st.bar_chart(q[q['漲幅%']<0].nsmallest(12,'漲幅%').set_index('公司')['漲幅%'],color='#279765',horizontal=True)
   with r:
    st.subheader('成交量前12名')
    st.bar_chart(q.nlargest(12,'成交張數').set_index('公司')['成交張數'],horizontal=True)
   for i,(_,v) in enumerate(q.nlargest(8,'TradeVolume').iterrows()):
    if i%4==0: cards=st.columns(4)
    with cards[i%4]:
     st.metric(v['公司'],f"{v.ClosingPrice:.2f}",f"{v['漲幅%']:+.2f}%")
     if st.button('查看走勢',key='radar_'+str(v.Code)): st.session_state['radar_symbol']=str(v.Code); st.session_state['radar_suffix']='.TWO' if v['市場']=='上櫃' else '.TW'
   if st.session_state.get('radar_symbol'):
    try:
     symbol=st.session_state['radar_symbol']
     with st.spinner('下載歷史行情中…'):
      h,failed=history([symbol+st.session_state.get('radar_suffix','.TW')],365,min_rows=30)
     st.subheader(symbol+' 歷史行情')
     if not h.empty:
      h=h.sort_values('date').set_index('date')
      st.caption(f"近一年共 {len(h)} 個交易日（{h.index.min().date()}～{h.index.max().date()}），還原權息收盤價")
      st.line_chart(h[['close']]); st.bar_chart(h[['volume']])
     else: st.warning('歷史行情無資料（下載失敗或上市未滿 30 個交易日）：'+('、'.join(failed) if failed else symbol))
    except Exception as err: st.warning(str(err))
  st.subheader('上市市場總覽')
  market=load('https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL')
  if not market.empty and 'TradeVolume' in market:
   ranked=market.copy()
   ranked['_volume']=pd.to_numeric(ranked.TradeVolume.astype(str).str.replace(',',''),errors='coerce')
   ranked=ranked.sort_values('_volume',ascending=False).drop(columns='_volume').head(30)
   st.caption('上市成交量前 30 名，可直接點選一列瀏覽')
   selected=st.dataframe(ranked,hide_index=True,on_select='rerun',selection_mode='single-row',key='market_rank')
   if selected.selection.rows: stock_selected=str(ranked.iloc[selected.selection.rows[0]]['Code'])
   else: stock_selected=stock
  else: stock_selected=stock
  for title,url in [('上市每日行情','https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL'),]:
   st.subheader(title); df=load(url)
   if not df.empty:
    mask=df.astype(str).eq(stock_selected).any(axis=1); st.dataframe(df[mask] if mask.any() else df.iloc[0:0],hide_index=True); st.caption('日期依來源欄位。')
  st.subheader('上市三大法人')
  try:
   df,day=institutional(); st.caption('資料日期：'+day); sub=df[df.iloc[:,0].astype(str).str.strip()==stock_selected]; st.dataframe(sub,hide_index=True)
   if sub.empty: st.info('此代號無上市法人資料')
  except Exception as err: st.warning(f'法人資料取得失敗：{err}')
 with b:
  sub=pd.DataFrame()
  if stock:
   try:
    r=tdcc(); sub=r.loc[r['證券代號'].astype(str).str.strip()==stock]
   except (KeyError, ValueError, OSError):
    st.caption('集保資料暫時無法讀取。')
  render_float_panel(stock, sub, get, institutional)
  if not sub.empty:
   st.dataframe(sub,hide_index=True)
   vals=pd.to_numeric(sub.loc[pd.to_numeric(sub['持股分級'],errors='coerce').eq(15),'占集保庫存數比例%'],errors='coerce')
   st.metric('1000 張以上級距',f'{vals.sum():.2f}%' if vals.notna().any() else '無資料')
  st.caption('歷史變化需另存每週快照。')
 with c:
  with st.expander('VCP 三年回測｜初步結果',expanded=True):
   st.caption('2023-11-15 起，20 檔人工選股試跑；非全市場，存在選股偏誤。已扣交易成本，VCP 樣本不足。')
   validation=pd.DataFrame([["單純突破",5,257,0.629907,50.583658,-0.249038],["單純突破",10,257,2.495773,57.198444,0.540741],["單純突破",20,257,8.413159,64.980545,3.99365],["VCP突破",5,2,-0.435713,50,-0.239084],["VCP突破",10,2,-1.031407,50,-1.346763],["VCP突破",20,2,-0.699714,50,-2.001223],["VCP前期",5,7,-2.748743,0,-2.702461],["VCP前期",10,7,-1.679284,42.857143,-3.071645],["VCP前期",20,7,-2.203317,57.142857,-3.067454]],columns=['策略','持有交易日','樣本數','平均淨報酬%','勝率%','超額報酬%'])
   horizon=st.radio('持有期間',[5,10,20],index=2,horizontal=True,key='validation_horizon')
   st.dataframe(validation[validation['持有交易日']==horizon].round(2),hide_index=True)
   st.markdown('[回測執行紀錄與原始資料](https://github.com/shinski0211/taiwan-stock-radar/actions/runs/43701627229)')
  st.write('自動下載上市及上櫃還原權息日線，不需自行準備 CSV。')
  with st.expander('進階：手動上傳 CSV（備用）'):
   f=csv('日線歷史資料')
  seg=st.number_input('每段天數',5,60,25); rs=st.checkbox('要求相對大盤強度',True)
  st.caption('免費歷史來源 Yahoo Finance，可能限流或缺漏；首次掃描耗時較長。')
  universe=st.selectbox('自動下載範圍',['指定股票','上市全部普通股','上櫃全部普通股','上市及上櫃普通股'],index=3)
  years=st.selectbox('歷史資料期間',['約一年半（掃描）','約六年（五年回測含暖機）'])
  codes=st.text_input('指定股票（逗號分隔，上市 .TW／上櫃 .TWO）','2313.TW,2383.TW') if universe=='指定股票' else ''
  if st.button('下載歷史資料並掃描'):
   try:
    symbols=[]
    if universe=='指定股票': symbols=[x.strip().upper() for x in codes.split(',') if x.strip()]
    else:
     if universe in ['上市全部普通股','上市及上櫃普通股']:
      q=get('https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL'); symbols.extend([str(x)+'.TW' for x in q['Code'] if str(x).isdigit() and len(str(x))==4 and not str(x).startswith('0')])
     if universe in ['上櫃全部普通股','上市及上櫃普通股']:
      q=get('https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes'); symbols.extend([str(x)+'.TWO' for x in q['SecuritiesCompanyCode'] if str(x).isdigit() and len(str(x))==4 and not str(x).startswith('0')])
    symbols=list(dict.fromkeys(symbols+['^TWII']))
    with st.spinner('下載歷史行情，請保持頁面開啟'):
     data,failed=history(symbols,550 if years.startswith('約一年') else 2250)
    st.session_state['history_data']=data; st.session_state['history_status']=(len(symbols),failed)
   except Exception as err: st.error(f'自動下載失敗：{err}')
  if f is None and 'history_data' in st.session_state:
   f=st.session_state['history_data']; total,failed=st.session_state['history_status']; st.caption(f'成功 {total-len(failed)} / {total} 個代號（含指數）')
   if failed: st.warning('缺漏代號：'+', '.join(failed))
   if f.empty: f=None
  if f is not None:
   st.download_button('下載還原權息日線 CSV',f.to_csv(index=False).encode('utf-8-sig'),'adjusted_daily.csv','text/csv')
   try: st.dataframe(scan(f,int(seg),rs),hide_index=True)
   except Exception as err: st.error(str(err))
 with d:
  st.write('上傳授權分點資料 CSV：date,stock,broker,buy_qty,sell_qty,buy_price,sell_price（股數與元）。')
  f=csv('分點歷史資料'); broker=st.text_input('分點名稱','凱基-城中'); fee=st.number_input('估算單邊手續費率 %',0.,1.,0.1425,format='%.4f'); tax=st.number_input('賣出稅率 %',0.,1.,0.3)
  if f is not None:
   try: st.dataframe(branch(f,broker,fee/100,tax/100),hide_index=True)
   except Exception as err: st.error(str(err))
  st.caption('以可觀察期間加權成本推估；未知期初庫存、跨分點、當日成交順序都可能造成誤差。')
 with profile_tab:
  st.subheader('主力行為與公司關聯候選')
  st.caption('分點包含多位客戶，無法確認公司派、市場派或實際隔日沖。以下為未校準行為指標，不是身分機率。')
  pf=csv('主力行為歷史 CSV（date,stock,broker,buy_qty,sell_qty）')
  window=st.selectbox('觀察日曆天數',[30,60,90,180],index=1)
  if pf is not None and st.button('分析主力行為'):
   try:
    p=profiles(pf,window)
    if p.empty: st.warning('至少需要15個有分點資料的日期')
    else:
     latest=p.sort_values('date').drop_duplicates(['broker','stock'],keep='last')
     st.dataframe(latest.sort_values('accumulation_score',ascending=False),hide_index=True)
     st.caption('集中度依上傳股票涵蓋率而變動；公司所在地與內部人持股證據尚未串接，身分一律未確認。')
   except Exception as err: st.error(str(err))
 with e:
  st.subheader('歷史籌碼事件回測')
  st.caption('訊號公布日後的下一交易日開盤進場，第 N 個交易日收盤出場；包含手續費與交易稅。賣超訊號也以做多報酬觀察，不代表放空交易。')
  st.write('價格 CSV：stock,date,open,close（還原權息）。分點 CSV：stock,available_date,broker,buy_qty,sell_qty（股數）。集保 CSV：stock,available_date,pct400,pct1000（百分比）。available_date 必須是實際公布日，不是資料統計日。')
  prices=csv('回測股價 CSV'); brokers=csv('回測分點 CSV'); holders=csv('回測大戶 CSV')
  if prices is None and 'history_data' in st.session_state and not st.session_state['history_data'].empty:
   prices=st.session_state['history_data']; st.caption('使用 VCP 頁面已自動下載的歷史行情。')
  lots=st.number_input('分點淨買賣超門檻（張）',1,100000,500)
  change=st.number_input('大戶持股變化門檻（百分點）',0.01,100.,0.5)
  include_vcp=st.checkbox('加入歷史 VCP 突破（價格需含 high,low,volume 張）',False)
  relative=st.checkbox('VCP 要求相對大盤強度（需 TSE 指數）',True)
  lookback=st.number_input('籌碼交叉訊號有效日曆天數',1,60,14)
  if st.button('開始籌碼回測'):
   try:
    if prices is None or (brokers is None and holders is None and not include_vcp): st.warning('必須先提供真實歷史股價及至少一種籌碼資料。')
    else:
     signals=chips(brokers,holders,lots,change)
     if brokers is not None and 'date' in brokers.columns:
      signals=pd.concat([signals,profile_signals(brokers,lots)],ignore_index=True)
     if include_vcp:
      if relative and not prices.stock.eq('TSE').any(): raise ValueError('相對強度需要 TSE 指數資料')
      signals=pd.concat([signals,vcp_events(prices,relative)],ignore_index=True)
     signals=pd.concat([signals,confluence(signals,lookback)],ignore_index=True)
     summary,trades=run(prices,signals)
     if summary.empty: st.warning('沒有足夠可配對的歷史樣本')
     else:
      st.dataframe(summary.sort_values(['days','mean'],ascending=[True,False]),hide_index=True)
      st.caption('排名依平均報酬，未控制樣本數及多重比較；不能直接視為投資建議。')
      st.download_button('下載逐筆回測結果',trades.to_csv(index=False).encode('utf-8-sig'),'backtest.csv','text/csv')
   except Exception as err: st.error(str(err))
  st.caption('事件樣本可能重疊；目前不是資金配置回測，不計算資產最大回撤。尚未加入下市股完整樣本。')
@st.cache_data(ttl=300)
def tdcc():
 r=requests.get('https://opendata.tdcc.com.tw/getOD.ashx?id=1-5',timeout=40); r.raise_for_status(); return pd.read_csv(io.BytesIO(r.content),encoding='utf-8-sig',dtype=str)
def scan(f,seg,rs):
 f=f.copy(); f['date']=pd.to_datetime(f.date); f=f.sort_values('date'); idx=f[f.stock=='TSE'].set_index('date').close; out=[]
 for s,g in f.groupby('stock'):
  if s=='TSE' or len(g)<max(251,3*seg+1): continue
  g=g.sort_values('date'); x=g.iloc[-1]; p=g.iloc[:-1]; c=g.close; ma=lambda n:c.iloc[-n:].mean(); lo=g.low.iloc[-250:].min(); hi=g.high.iloc[-250:].max()
  trend=x.close>ma(50)>ma(150)>ma(200) and ma(200)>c.iloc[-220:-20].mean() and x.close>=lo*1.3 and x.close>=hi*.75
  chunks=[p.iloc[-3*seg:-2*seg],p.iloc[-2*seg:-seg],p.iloc[-seg:]]; depths=[100*(q.high.max()-q.low.min())/q.high.max() for q in chunks]; pivot=chunks[-1].high.max(); v=p.volume.tail(50).mean(); dry=p.volume.tail(10).mean()/v if v>0 else np.nan; vr=x.volume/v if v>0 else np.nan
  roc=c.iloc[-1]/c.iloc[-251]-1; ix=idx.reindex([g.date.iloc[-251],x.date]); ir=ix.iloc[1]/ix.iloc[0]-1 if len(ix)==2 else np.nan
  if not trend or (rs and not (roc>=ir)): continue
  contract=depths[0]>=10 and depths[0]>depths[1]>depths[2] and depths[2]<=10
  setup=contract and dry<.7; breakout=setup and c.iloc[-2]<=pivot<x.close and vr>1.5 and x.volume>=500
  status='突破確認' if breakout else '突破預警' if setup and .95*pivot<=x.close<=pivot else '潛伏觀察' if setup else '強勢股'
  out.append({'代號':s,'日期':str(x.date.date()),'階段':status,'樞紐價':pivot,'末段收縮%':round(depths[-1],2),'量縮比':round(dry,2),'突破量比':round(vr,2),'排序':{'突破確認':0,'突破預警':1,'潛伏觀察':2,'強勢股':3}[status]})
 return pd.DataFrame(out).sort_values('排序') if out else pd.DataFrame(columns=['代號','階段'])
def branch(f,broker,fee,tax):
 f=f[f.broker==broker].sort_values('date'); out=[]
 for s,g in f.groupby('stock'):
  qty=cost=0.; prev=0.
  for _,r in g.iterrows():
   sold=min(qty,r.sell_qty); avg=cost/qty if qty else 0.; pnl=sold*(r.sell_price*(1-fee-tax)-avg); qty-=sold; cost-=sold*avg; unknown=r.sell_qty-sold; qty+=r.buy_qty; cost+=r.buy_qty*r.buy_price*(1+fee)
   out.append({'日期':r.date,'股票':s,'估算剩餘股數':qty,'估算均價':cost/qty if qty else 0,'已配對估算損益':pnl,'未配對賣出股數':unknown,'前筆買量對應賣出比例':min(sold/prev,1) if prev else None}); prev=r.buy_qty
 return pd.DataFrame(out)
dashboard()
