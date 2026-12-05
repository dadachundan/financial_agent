"""Run: streamlit run volatility_dashboard.py --server.port 5002."""
from pathlib import Path
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from volatility_tracker import GROUPS, read_history
from volatility_analytics import MATURITIES, IV_COLUMNS, comparison, demo_history, forward_curve

ROOT = Path(__file__).resolve().parent
st.set_page_config(page_title='Volatility / Risk observatory', layout='wide')
st.title('Volatility / Risk observatory')
st.caption('Cross-asset expectations · constant-maturity ATM volatility · daily snapshots')
source = st.sidebar.radio('Data source', ['Demo', 'Saved CSV'])
if source == 'Demo':
    st.warning('SYNTHETIC DEMO — all curves, history and events are illustrative, not market observations.')
    history = demo_history(GROUPS)
else:
    path = st.sidebar.text_input('History CSV', str(ROOT/'volatility_history.csv'))
    try:
        history = read_history(Path(path))
        history['date'] = pd.to_datetime(history.date, errors='coerce')
    except (ValueError, OSError) as exc:
        st.error(str(exc)); st.stop()
    if history.empty:
        st.info('No saved history. Collect snapshots with volatility_tracker.py.'); st.stop()
    st.caption('Saved observations only; opening this page does not fetch quotes.')
for col in IV_COLUMNS:
    if col not in history:
        history[col] = float('nan')
sector = st.sidebar.multiselect('Groups', list(GROUPS), default=list(GROUPS))
allowed = [t for g in sector for t in GROUPS[g]]
available = sorted(set(history.ticker) & set(allowed))
selected = st.sidebar.multiselect('Assets', available, default=[t for t in ['TEM','META','SPY'] if t in available])
if not selected:
    st.info('Select at least one asset.'); st.stop()
history = history[history.ticker.isin(selected)]
session = st.sidebar.selectbox('Snapshot session', sorted(history.date.dropna().dt.date.unique(), reverse=True))
st.caption(f'Snapshot session: {session}. Comparisons use this exact session; absent assets are not carried forward.')
latest = comparison(history, session, 'Absolute IV')
normalized = st.checkbox('Normalize curves (30-day IV = 100)')
curves = latest.div(latest.iv30, axis=0)*100 if normalized else latest
fig = go.Figure()
for symbol, row in curves.iterrows():
    fig.add_scatter(x=MATURITIES, y=row, mode='lines+markers', name=symbol, connectgaps=False)
fig.update_layout(title='1 · Cross-stock IV term structure', xaxis_title='Calendar days', yaxis_title='30-day IV = 100' if normalized else 'Annualized IV (%)')
st.plotly_chart(fig, use_container_width=True)
st.subheader('2 · Cross-sectional volatility heatmap')
mode = st.selectbox('Heatmap metric', ['Absolute IV','Daily change','Historical percentile'])
sort = st.selectbox('Sort maturity', IV_COLUMNS, index=2)
heat = comparison(history, session, mode).sort_values(sort, ascending=False)
fig = go.Figure(go.Heatmap(z=heat.values, x=MATURITIES, y=heat.index, colorscale='RdBu' if mode=='Daily change' else 'Viridis', zmid=0 if mode=='Daily change' else None, colorbar_title='pp' if mode=='Daily change' else '%', hoverongaps=False))
st.plotly_chart(fig, use_container_width=True)
st.caption('Blank cells mean unavailable data. Percentiles require 60 prior valid observations; daily changes require the exact previous NYSE session.')
st.subheader('3 · Historical IV versus realized volatility')
symbol = st.selectbox('History asset', selected)
series = history[(history.ticker==symbol)&(history.date<=pd.Timestamp(session))].sort_values('date')
fig = px.line(series, x='date', y=['iv7','iv30','hv20'])
fig.update_yaxes(tickformat='.0%', title='Annualized volatility')
st.plotly_chart(fig, use_container_width=True)
st.subheader('4 · Estimated forward IV and event calendar')
fig = go.Figure()
for symbol, row in latest.iterrows():
    fig.add_bar(x=['0–7','7–14','14–30','30–60','60–90','90–180'], y=forward_curve(row/100)*100, name=symbol)
fig.update_layout(xaxis_title='Calendar-day interval from snapshot', yaxis_title='Estimated annualized forward IV (%)', barmode='group')
st.plotly_chart(fig, use_container_width=True)
st.caption('Derived from differences in ATM total variance; a proxy, not a model-free forward volatility measure. Negative variance differences remain blank.')
upload = st.file_uploader('Event calendar CSV: date, event, ticker (use ALL for macro)', type='csv')
if upload:
    try:
        events = pd.read_csv(upload)
        if not {'date','event','ticker'} <= set(events):
            raise ValueError('Required columns: date, event, ticker')
        events['date'] = pd.to_datetime(events.date, errors='raise')
    except (ValueError, TypeError) as exc:
        st.error(str(exc)); events = pd.DataFrame()
elif source=='Demo':
    events = pd.DataFrame({'date':[pd.Timestamp(session)+pd.Timedelta(days=d) for d in [5,12,25]], 'event':['Illustrative earnings','Illustrative CPI','Illustrative FOMC'], 'ticker':['TEM','ALL','ALL']})
else:
    events = pd.DataFrame()
if not events.empty:
    events['days'] = (events.date-pd.Timestamp(session)).dt.days
    events = events[(events.days>=0)&(events.days<=180)&events.ticker.isin(selected+['ALL'])]
    st.plotly_chart(px.scatter(events, x='days', y='ticker', text='event', title='Events aligned to calendar days from snapshot'), use_container_width=True)
else:
    st.info('Upload a sourced calendar to align upcoming events. No live calendar is configured.')
st.subheader('5 · Volatility anomaly monitor')
threshold = st.slider('Absolute daily IV30 change threshold (pp)', 0.0, 10.0, 2.0, .5)
changes = comparison(history, session, 'Daily change')['iv30'].dropna().sort_values()
changes = changes[changes.abs()>=threshold]
if changes.empty:
    st.info('No qualifying changes, or previous-session data is unavailable.')
else:
    st.plotly_chart(px.bar(x=changes.values,y=changes.index,orientation='h',labels={'x':'Daily IV30 change (pp)','y':'Asset'}),use_container_width=True)
st.caption('Threshold flags describe changes, not validated predictive trading signals. Yahoo quotes may be stale or delayed.')
