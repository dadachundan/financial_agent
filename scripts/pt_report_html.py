"""Interactive HTML rendering for scripts/pt_ticker_report.py.

One self-contained page (Plotly from cdn.plot.ly, same version the
market-complacency charts use) with: KPI tiles, a targets-vs-price history
chart (log/linear, range buttons), the PDF-verified per-broker step chart
(click a dot to open the broker PDF), implied-vs-realized scatter, a by-year
bar chart, sortable broker / call / yfinance-agreement tables, and the
method notes. Every chart carries its data source inside the figure.

Served by the reports viewer at /claude-reports/view/pt_accuracy/<file>.html.
"""
from __future__ import annotations

import html
import json
import math

import numpy as np
import pandas as pd

PLOTLY = "https://cdn.plot.ly/plotly-3.0.1.min.js"


def _clean(v):
    if v is None:
        return None
    if isinstance(v, (float, np.floating)):
        return None if math.isnan(v) else round(float(v), 4)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.bool_,)):
        return bool(v)
    return v


def _deep(v):
    """_clean applied through nested dicts / lists (NaN → null, numpy → Python)."""
    if isinstance(v, dict):
        return {k: _deep(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_deep(x) for x in v]
    return _clean(v)


def _records(df: pd.DataFrame, cols) -> list[dict]:
    return [{c: _clean(r[c]) for c in cols if c in df} for _, r in df.iterrows()]


def build_html(*, ticker, name, asof, px, sc, sc_ver, cons, overall12, by_year, brokers, xc,
               dropped, src_all, src_ver, kpi, cohorts=(), revisions=(), peak=None, colors=None,
               follow=None, above=None, cons_gap=None, events=None, sector=None, holders=None) -> str:
    first = max(px.index.min(), cons["month"].min())
    p = px.loc[first:]
    payload = {
        "ticker": ticker, "name": name, "asof": asof,
        "price": {"d": [d.strftime("%Y-%m-%d") for d in p.index], "c": [round(float(x), 2) for x in p.values]},
        "calls": _records(sc[pd.to_datetime(sc["date"]) >= first],
                          ["date", "broker", "rating", "pt", "layer", "p0", "implied", "ret_3m", "ret_6m",
                           "ret_12m", "xs_sec_12m", "touched_12m", "days_to_touch", "window_complete", "vs_pt_today", "pdf_url"]),
        # Every call with a full 12 months (no price-window cut), for the scatter — matches the by-year counts.
        "calls12": _records(sc[sc["ret_12m"].notna()],
                            ["date", "broker", "rating", "pt", "layer", "p0", "implied", "ret_3m", "ret_6m",
                             "ret_12m", "xs_sec_12m", "touched_12m", "days_to_touch", "window_complete", "vs_pt_today", "pdf_url"]),
        "ver": _records(sc_ver, ["date", "broker", "rating", "pt", "prior_pt", "p0", "implied", "ret_3m",
                                 "ret_6m", "ret_12m", "days_to_touch", "window_complete", "vs_pt_today",
                                 "pdf_url"]),
        "cons": {"d": [d.strftime("%Y-%m-%d") for d in cons["month"]],
                 "pt": [_clean(x) for x in cons["consensus_pt"]],
                 "fwd": [_clean(x) for x in cons["price_12m_later"]],
                 "n": [int(x) for x in cons["brokers"]]},
        "years": [{k: _clean(v) for k, v in r.items()} for r in by_year],
        "brokers": [{k: _clean(v) for k, v in r.items()} for r in brokers],
        "xc": _records(xc, ["date", "broker", "pdf_pt", "yf_pt", "status", "lag_days"]),
        "dropped": [{k: _clean(v) for k, v in d.items()} for d in dropped],
        "sector": dict(sector or {"sym": "^SOX", "label": "PHLX Semiconductor index", "short": "SOX"}),
        "src_all": src_all, "src_ver": src_ver, "kpi": {k: _clean(v) for k, v in kpi.items()},
        "o12": {k: _clean(v) for k, v in overall12.items()},
        "coh": [{k: _clean(v) for k, v in r.items()} for r in cohorts],
        "rev": [{k: _clean(v) for k, v in r.items()} for r in revisions],
        "peak": {k: _clean(v) for k, v in (peak or {}).items()},
        "bcol": dict(colors or {}),
        "fol": _deep(follow or {}),
        "abv": _deep(above or {}),
        "impl": [round(float(x), 4) for x in sc["implied"]],
        "cons_gap": _clean(cons_gap),
        "ev": events or None,
        "hold": _deep(holders) if holders else None,
    }
    data = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    title = html.escape(f"{name} Targets vs Price")
    return TEMPLATE.replace("__TITLE__", title).replace("__PLOTLY__", PLOTLY).replace("__DATA__", data)


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<script src="__PLOTLY__" charset="utf-8"></script>
<style>
:root{--bg:#f7f7f5;--panel:#ffffff;--ink:#16181d;--muted:#5d6470;--line:#e3e4e8;--grid:#eceef2;
--price:#16181d;--pt:#a3a9b5;--ver:#d97706;--cons:#2563eb;--fwd:#059669;--pos:#047857;--neg:#b91c1c;
--chip:#f1f2f4;--accent:#2563eb}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0f1115;--panel:#171a21;--ink:#e8eaef;
--muted:#9aa1ad;--line:#2a2f39;--grid:#232831;--price:#e8eaef;--pt:#5b6270;--ver:#f59e0b;--cons:#60a5fa;
--fwd:#34d399;--pos:#34d399;--neg:#f87171;--chip:#20242c;--accent:#60a5fa}}
:root[data-theme="dark"]{--bg:#0f1115;--panel:#171a21;--ink:#e8eaef;--muted:#9aa1ad;--line:#2a2f39;--grid:#232831;
--price:#e8eaef;--pt:#5b6270;--ver:#f59e0b;--cons:#60a5fa;--fwd:#34d399;--pos:#34d399;--neg:#f87171;--chip:#20242c;--accent:#60a5fa}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
main{max-width:1180px;margin:0 auto;padding:28px 16px 56px}
header h1{font-size:26px;line-height:1.25;margin:0 0 6px;letter-spacing:-.01em}
.sub{color:var(--muted);margin:0 0 22px;font-size:14px}
.lede{font-size:17px;margin:0 0 22px;max-width:860px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:0 0 28px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.kpi .v{font-size:24px;font-weight:650;font-variant-numeric:tabular-nums;letter-spacing:-.01em}
.kpi .l{color:var(--muted);font-size:12.5px;margin-top:2px}
section{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:18px 18px 10px;margin:0 0 20px}
section h2{font-size:17px;margin:0 0 4px}
section p.note{color:var(--muted);font-size:13.5px;margin:0 0 10px;max-width:900px}
.chart{width:100%;height:520px}
.chart.sm{height:430px}
.chart.xs{height:360px}
section h3{font-size:14.5px;margin:10px 0 4px}
.grid2.inner{gap:28px}
ol.tl{list-style:none;margin:8px 0 6px;padding:0 0 0 18px;border-left:2px solid var(--line)}
ol.tl>li{position:relative;margin:0 0 16px;padding-left:10px}
ol.tl>li .n{position:absolute;left:-31px;top:0;width:22px;height:22px;border-radius:50%;background:var(--ver);color:#111;font-size:12px;font-weight:700;display:flex;align-items:center;justify-content:center}
ol.tl .d{color:var(--muted);font-size:12.5px}ol.tl .t{font-weight:600;margin:1px 0 4px}
ol.tl ul{margin:0;padding-left:16px;font-size:13.5px}ol.tl ul li{margin:3px 0}
.popwrap{position:relative}
.evpop{position:absolute;z-index:5;width:min(460px,calc(100% - 16px));max-height:92%;overflow:auto;background:var(--panel);border:1px solid var(--ver);border-radius:10px;box-shadow:0 8px 28px rgba(0,0,0,.35);padding:12px 14px 10px;font-size:13.5px}
.evpop .x{position:absolute;top:6px;right:8px;border:0;background:none;color:var(--muted);font-size:20px;line-height:1;cursor:pointer;padding:2px 6px}
.evpop .d{color:var(--muted);font-size:12.5px;padding-right:24px}.evpop .t{font-weight:600;margin:2px 0 6px;padding-right:20px}
.evpop .n{display:inline-flex;width:20px;height:20px;border-radius:50%;background:var(--ver);color:#111;font-size:11px;font-weight:700;align-items:center;justify-content:center;margin-right:6px}
.evst{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin:0 0 8px;font-size:12px}.evst>div{background:var(--chip);border-radius:6px;padding:5px 7px}.evst span{display:block;color:var(--muted);font-size:11px}.evst b{font-variant-numeric:tabular-nums}.evpop .pos{color:var(--pos)}.evpop .neg{color:var(--neg)}
.evpt{margin:8px 0 2px}.evpt .h{color:var(--muted);font-size:12px;margin-bottom:2px}.evpt table{font-size:12.5px}.evpt td{padding:4px 6px}.evpt .dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px}
@media (max-width:600px){.evst{grid-template-columns:repeat(2,1fr)}.evpop{left:4px!important;width:calc(100% - 8px)}.evpt td{white-space:normal}}
.kd{display:inline-block;font-size:10.5px;font-weight:600;padding:0 6px;border-radius:999px;margin:0 4px 0 2px;vertical-align:1px;background:var(--chip);color:var(--muted);white-space:nowrap}.kd-pdf{background:color-mix(in srgb,var(--ver) 22%,transparent);color:var(--ink)}.kd-call{background:color-mix(in srgb,var(--accent) 18%,transparent);color:var(--accent)}.kd-filing{background:color-mix(in srgb,var(--pos) 16%,transparent);color:var(--pos)}
.evpop ul{margin:0;padding-left:16px}.evpop ul li{margin:4px 0}.evpop .more{font-size:12px;margin-top:6px;display:inline-block}
ol.tl>li.hl{background:color-mix(in srgb,var(--ver) 14%,transparent);border-radius:6px;transition:background .3s}
table.fr td{white-space:normal;vertical-align:top;min-width:200px;font-size:13px;line-height:1.45}table.fr td:first-child{min-width:130px}
table.fr .srcs{margin-top:3px}.st{display:inline-block;font-size:11px;font-weight:600;padding:0 7px;border-radius:999px;margin-bottom:3px;background:var(--chip);color:var(--muted)}
.st-positive{background:color-mix(in srgb,var(--pos) 18%,transparent);color:var(--pos)}.st-concern{background:color-mix(in srgb,var(--neg) 18%,transparent);color:var(--neg)}.st-neutral{background:color-mix(in srgb,var(--accent) 16%,transparent);color:var(--accent)}.st-absent{background:none;border:1px dashed var(--line)}
a.src{font-size:12px;white-space:nowrap}.grid2>*{min-width:0}
.tw{overflow-x:auto;margin:6px 0 10px}
table{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums}
th,td{padding:7px 9px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{cursor:pointer;user-select:none}th:hover{color:var(--accent)}th .sa{color:var(--accent)}th .sa2{color:var(--muted);font-size:11px}
table caption{caption-side:top;text-align:left;color:var(--muted);font-size:12.5px;padding:0 2px 6px}table caption b{color:var(--ink);font-weight:600}
th:first-child,td:first-child,th.l,td.l{text-align:left}
th{color:var(--muted);font-weight:600;cursor:pointer;user-select:none;position:sticky;top:0;background:var(--panel)}
th:hover{color:var(--ink)}
.pos{color:var(--pos)}.neg{color:var(--neg)}
.chip{display:inline-block;padding:1px 8px;border-radius:999px;background:var(--chip);font-size:12px}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:20px}
@media (max-width:860px){.grid2{grid-template-columns:1fr}.chart{height:440px}}
.hleg{display:none}
@media (max-width:600px){.hleg{display:flex;flex-wrap:wrap;gap:4px 12px;font-size:12px;margin:0 0 6px}.hleg span{cursor:pointer;white-space:nowrap}.hleg span.off{opacity:.35}.hleg i{font-style:normal;margin-right:4px}}
ul.m{color:var(--muted);font-size:13.5px;padding-left:18px;margin:6px 0 10px}
ul.m li{margin:4px 0}
.ctrls{display:flex;flex-wrap:wrap;gap:8px 20px;font-size:12.5px;color:var(--muted);margin:4px 0 10px}
.ctrls button{font:inherit;color:var(--ink);background:var(--chip);border:1px solid var(--line);border-radius:6px;padding:3px 10px;margin-left:4px;cursor:pointer}
.ctrls button.on{border-color:var(--accent);color:var(--accent)}
</style>
</head>
<body>
<main>
<header>
<h1 id="h1"></h1>
<p class="sub" id="sub"></p>
<p class="lede" id="lede"></p>
</header>
<div class="kpis" id="kpis"></div>

<section>
<h2>Targets vs the actual share price</h2>
<div class="ctrls"><span>Range <button data-y="1">1Y</button><button data-y="3">3Y</button><button data-y="5">5Y</button><button data-y="0" class="on">All</button></span><span>Scale <button id="bLog" class="on">Log</button><button id="bLin">Linear</button></span><span>Brokers <button id="bShowAll">Show all</button><button id="bHideAll">Hide all</button><button id="bPdfOnly">PDF only</button></span></div>
<p class="note">Each dot is one broker target, <b>coloured by broker</b> (grey = other brokers). <b>Circles</b> come from the Yahoo analyst history (pre-split targets divided by the split ratio); <b>diamonds</b> were re-read in the broker PDF (click one to open it). Click a broker in the legend to hide it, double-click to show only that broker; <b>Hide all</b> clears every broker so you can click one back on; <b>PDF only</b> keeps just the diamonds (targets read in a broker PDF). Blue: consensus (median of each broker's latest target, trailing 180 days). Green dashed: where the stock actually was 12 months after each point on the blue line — green below blue means the targets were too high. Drag across the chart to zoom; double-click to reset.</p>
<div id="hLeg" class="hleg"></div>
<div id="cHist" class="chart"></div>
</section>

<section id="sCoh">
<h2>Calls by half-year</h2>
<p class="note">What each half-year's targets implied vs what the stock did. 12-month columns use only calls whose full year has passed. <b>Today vs PT</b> = today's close against the median call's target (negative = stock below target). Click a header to sort; click another to sort within it (PT, then Broker = each broker's targets, highest first).</p>
<div class="tw"><table id="tCoh"></table></div>
</section>

<section id="sRev">
<h2>Target raises vs cuts</h2>
<p class="note" id="revNote"></p>
<div id="cRev" class="chart sm"></div>
<div class="tw"><table id="tRev"></table></div>
</section>

<section id="sBeh">
<h2>How the targets behave</h2>
<div class="grid2 inner">
<div>
<h3>Do targets follow the price?</h3>
<p class="note" id="folNote"></p>
<div id="cFol" class="chart xs"></div>
<div class="tw"><table id="tFol"></table></div>
</div>
<div>
<h3>Why the target is almost always above the price</h3>
<p class="note" id="abvNote"></p>
<div id="cImp" class="chart xs"></div>
<div class="tw"><table id="tAbv"></table></div>
</div>
</div>
<p class="note" id="belowNote"></p>
</section>

<section>
<h2>Recent targets, verified in broker PDFs</h2>
<p class="note">Each step is one broker's target over time. Click a diamond to open the broker PDF in the local library, or a numbered circle for what happened that day. Table: click a header to sort; click another to sort within it (PT, then Broker = each broker's targets, highest first).</p>
<div class="popwrap"><div id="cVer" class="chart"></div><div id="evPop" class="evpop" hidden role="dialog" aria-label="Event details"></div></div>
<div class="tw"><table id="tVer"></table></div>
</section>

<section id="sEv">
<h2 id="evTitle"></h2>
<p class="note" id="evNote"></p>
<ol class="tl" id="evList"></ol>
<h3 id="bpTitle">Were these risks visible before the high?</h3>
<p class="note" id="bpNote"></p>
<ul class="m" id="bpList"></ul>
<h3 id="frTitle"></h3>
<p class="note" id="frNote"></p>
<div class="tw"><table id="tFr" class="fr"></table></div>
</section>

<section id="sHold">
<h2>Who owns it — institutions, funds and insiders</h2>
<p class="note" id="holdNote"></p>
<h3>Top institutions (latest 13F)</h3>
<p class="note" id="instNote"></p>
<div class="tw"><table id="tInst"></table></div>
<h3>Top funds</h3>
<div class="tw"><table id="tFund"></table></div>
<h3>Insider buying and selling (Form 4)</h3>
<p class="note" id="insNote"></p>
<div id="cIns" class="chart xs"></div>
<div class="tw"><table id="tIns"></table></div>
</section>

<div class="grid2">
<section>
<h2>Did the stock do what the target said?</h2>
<div class="ctrls"><span class="trendSw">Show <button data-tr="raw" class="on">Stock's return</button><button data-tr="adj">Stock vs sector</button></span><span>Colour by <button data-cb="year" class="on">Year of the call</button><button data-cb="out">Outcome</button></span><span>Dots <button data-sv="all">Show all</button><button data-sv="none">Hide all</button></span></div>
<p class="note" id="scatNote"></p>
<div id="cScat" class="chart sm"></div>
</section>
<section>
<h2>Targets vs results, by year of the call</h2>
<div class="ctrls trendSw"><span>Show <button data-tr="raw" class="on">Stock's return</button><button data-tr="adj">Stock vs sector</button></span></div>
<p class="note" id="yearNote"></p>
<div id="cYear" class="chart sm"></div>
</section>
</div>

<section>
<h2>Broker scorecard</h2>
<p class="note">Brokers with ≥8 calls that have 12 months of history. Click a header to sort; click another to sort within it (PT, then Broker = each broker's targets, highest first).</p>
<div class="tw"><table id="tBro"></table></div>
</section>

<section>
<h2>How reliable is the free Yahoo history?</h2>
<p class="note" id="xcNote"></p>
<div class="tw"><table id="tXc"></table></div>
</section>

<section>
<h2>Method &amp; caveats</h2>
<ul class="m" id="method"></ul>
</section>
</main>
<script>
const D = __DATA__;
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const pct = (v, s=true) => v==null ? '–' : (s && v>0 ? '+' : '') + (v*100).toFixed(1) + '%';
const pct0 = v => v==null ? '–' : Math.round(v*100) + '%';
const usd = v => v==null ? '–' : '$' + Number(v).toLocaleString('en-US', {maximumFractionDigits: 2});
const cls = v => v==null ? '' : (v>=0 ? 'pos' : 'neg');
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

function baseLayout(src, extra={}) {
  // Source footer sits a fixed pixel distance under the x-axis labels; the bottom
  // margin grows with its line count so it is never clipped.
  const lines = src.split('<br>').length, xTitle = !!(extra.xaxis && extra.xaxis.title);
  const shift = (xTitle ? 58 : 38) + (extra.footerPad || 0);  // footerPad: room for multi-line tick labels
  delete extra.footerPad;
  const extraAnn = extra.annotations || []; delete extra.annotations;  // appended after the source footer
  // Plotly 3 dropped string axis titles: wrap them so they render.
  Object.keys(extra).filter(k => /^[xy]axis\d*$/.test(k) && typeof (extra[k] || {}).title === 'string').forEach(k => { extra[k].title = {text: extra[k].title}; });
  const lay = Object.assign({
    paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)',
    font: {color: css('--ink'), size: 12},
    xaxis: {gridcolor: css('--grid'), linecolor: css('--line'), zeroline: false},
    yaxis: {gridcolor: css('--grid'), linecolor: css('--line'), zeroline: false},
    legend: {orientation: 'h', y: 1.02, x: 0, yanchor: 'bottom', font: {size: 11}},
    hoverlabel: {font: {size: 12}},
    annotations: [{text: src, xref: 'paper', yref: 'paper', x: 0, y: 0, yshift: -shift, xanchor: 'left', yanchor: 'top',
                   showarrow: false, align: 'left', font: {size: 10, color: css('--muted')}}],
  }, extra);
  lay.margin = Object.assign({l: 58, r: 18, t: 10}, extra.margin || {}, {b: shift + 14 * lines + 12});
  lay.annotations = lay.annotations.concat(extraAnn);
  return lay;
}
const LOG_TICKS = [1, 2, 3, 5, 10, 20, 30, 50, 100, 200, 300, 500, 1000];
const cfg = {displaylogo: false, responsive: true, displayModeBar: false};
const fitW = id => Math.max(40, Math.floor((document.getElementById(id).clientWidth - 90) / 6.2));
const wrap = (s, n=150) => s.replace(new RegExp(`(.{1,${n}})(\\s|$)`, 'g'), '$1<br>').replace(/<br>$/, '');

// ---------- header + KPIs
const o = D.o12, k = D.kpi;
document.getElementById('h1').textContent = `${D.name} (${D.ticker}) — analyst price targets vs actual price moves`;
document.getElementById('sub').textContent = `As of ${D.asof} · ${k.n_calls} broker calls scored since ${k.first_call} · ${D.ver.length} recent calls re-checked in broker PDFs`;
const verdict = o.ret_12m > o.median_implied ? 'too conservative' : 'too optimistic';
document.getElementById('lede').innerHTML =
  `Over the long run ${D.ticker}'s targets were <b>${verdict}</b>: the median call implied <b>${pct(o.median_implied)}</b>, ` +
  `the stock actually returned <b>${pct(o.ret_12m)}</b> over the next 12 months. ` +
  (k.recent_gap == null ? '' : `Today the stock trades <b>${(Math.abs(k.recent_gap) * 100).toFixed(1)}%</b> ${k.recent_gap < 0 ? 'below' : 'above'} the median PDF-verified target.`);
const tiles = [
  [pct(o.median_implied), 'Median implied upside (12m-complete calls)'],
  [pct(o.ret_12m), 'Median actual 12-month return'],
  [pct0(o.dir_12m), 'Stock moved the way the target implied (12m)'],
  [pct0(o.touched_12m), 'Reached the target within 12 months'],
  [(o.ic_12m>0?'+':'') + (o.ic_12m ?? 0).toFixed(2), 'Rank correlation, implied vs actual'],
  [usd(k.last_price), `Last close (${k.last_date})`],
  [usd(Math.round(k.cons_pt)), `Consensus target, ${k.cons_n} brokers (${pct(k.cons_pt / k.last_price - 1)})`],
];
document.getElementById('kpis').innerHTML = tiles.map(([v, l]) => `<div class="kpi"><div class="v">${v}</div><div class="l">${l}</div></div>`).join('');

// ---------- history chart
const yfc = D.calls.filter(c => c.layer === 'yfinance'), vc = D.calls.filter(c => c.layer !== 'yfinance');
const callText = c => `${c.broker}<br>${c.date} · ${c.rating ?? ''}<br>PT ${usd(c.pt)} (implied ${pct(c.implied)})` +
  (c.ret_12m != null ? `<br>12m later: ${pct(c.ret_12m)}` : '');
// Colour = broker (grey = other brokers); shape = source (circle Yahoo history, diamond broker PDF).
const OTHER = 'Other brokers', bOf = c => c.broker in D.bcol ? c.broker : OTHER;
const bColor = b => D.bcol[b] || css('--pt');
const hist = [
  {x: D.price.d, y: D.price.c, name: `${D.ticker} close`, type: 'scattergl', mode: 'lines', line: {color: css('--price'), width: 1.3}, hovertemplate: '%{x}<br>$%{y:,.2f}<extra></extra>'},
  {x: D.cons.d, y: D.cons.pt, name: 'Consensus target', type: 'scatter', mode: 'lines', line: {color: css('--cons'), width: 2.2, shape: 'hv'}, customdata: D.cons.n, hovertemplate: '%{x}<br>Consensus $%{y:,.0f} (%{customdata} brokers)<extra></extra>'},
  {x: D.cons.d, y: D.cons.fwd, name: 'Actual price 12 months later', type: 'scatter', mode: 'lines', line: {color: css('--fwd'), width: 1.6, dash: 'dash'}, hovertemplate: 'Target set %{x}<br>Price a year later $%{y:,.2f}<extra></extra>', connectgaps: false},
  // Shape key (legend only).
  {x: [null], y: [null], name: 'Yahoo history', type: 'scatter', mode: 'markers', marker: {symbol: 'circle', size: 7, color: css('--muted')}, hoverinfo: 'skip', legendgroup: '_key_y'},
  {x: [null], y: [null], name: 'Verified in broker PDF', type: 'scatter', mode: 'markers', marker: {symbol: 'diamond', size: 9, color: css('--muted')}, hoverinfo: 'skip', legendgroup: '_key_v'},
];
[OTHER, ...Object.keys(D.bcol)].forEach(b => {
  const y = yfc.filter(c => bOf(c) === b), v = vc.filter(c => bOf(c) === b), col = bColor(b === OTHER ? null : b);
  // Plotly drops legend entries of empty traces, so a PDF-only broker gets its entry from the diamond trace.
  if (y.length) hist.push({x: y.map(c => c.date), y: y.map(c => c.pt), name: b, legendgroup: b, type: 'scattergl', mode: 'markers',
    marker: {symbol: 'circle', size: b === OTHER ? 5 : 6, color: col, opacity: b === OTHER ? .55 : .85},
    text: y.map(callText), hovertemplate: '%{text}<extra>Yahoo</extra>'});
  if (v.length) hist.push({x: v.map(c => c.date), y: v.map(c => c.pt), name: b, legendgroup: b, showlegend: !y.length, type: 'scatter', mode: 'markers',
    marker: {symbol: 'diamond', size: 10, color: col, line: {width: 1, color: css('--panel')}},
    text: v.map(callText), customdata: v.map(c => c.pdf_url), hovertemplate: '%{text}<extra>PDF · click to open</extra>'});
});
const histLayout = baseLayout(wrap(D.src_all, fitW('cHist')), {
  yaxis: {type: 'log', title: 'US$', gridcolor: css('--grid'), zeroline: false, tickmode: 'array',
          tickvals: LOG_TICKS, ticktext: LOG_TICKS.map(v => '$' + v)},
  xaxis: {gridcolor: css('--grid'), range: [D.price.d[0], D.price.d[D.price.d.length-1]]},
  legend: {orientation: 'h', y: 1.02, x: 0, yanchor: 'bottom', font: {size: 11}},
  // Phones: the long broker legend would squeeze the plot, so an HTML legend (#hLeg) replaces it.
  showlegend: document.getElementById('cHist').clientWidth >= 600,
});
Plotly.newPlot('cHist', hist, histLayout, cfg);
document.getElementById('cHist').on('plotly_click', e => {
  const u = e.points[0] && e.points[0].customdata;
  if (typeof u === 'string' && u) window.open(u, '_blank');
});
if (!histLayout.showlegend) {
  const items = hist.map((t, i) => [t, i]).filter(([t]) => t.showlegend !== false), leg = document.getElementById('hLeg');
  leg.innerHTML = items.map(([t], j) => {
    const c = t.mode === 'lines' ? t.line.color : t.marker.color, sym = t.mode === 'lines' ? (t.line.dash ? '- -' : '—') : (t.marker.symbol === 'diamond' ? '◆' : '●');
    return `<span data-j="${j}"><i style="color:${c}">${sym}</i>${esc(t.name)}</span>`;
  }).join('');
  leg.querySelectorAll('span').forEach(el => el.onclick = () => {
    const t = items[+el.dataset.j][0], idx = hist.map((u, i) => [u, i]).filter(([u]) => t.legendgroup ? u.legendgroup === t.legendgroup : u === t).map(([, i]) => i);
    const off = !el.classList.toggle('off');
    Plotly.restyle('cHist', {visible: off ? true : 'legendonly'}, idx);
  });
}
// Show all / Hide all broker targets (price + consensus lines stay on).
const brokerIdx = hist.map((t, i) => [t, i]).filter(([t]) => t.legendgroup && !t.legendgroup.startsWith('_key')).map(([, i]) => i);
function setBrokers(on) {
  Plotly.restyle('cHist', {visible: on ? true : 'legendonly'}, brokerIdx);
  document.querySelectorAll('#hLeg span').forEach(el => {
    const t = hist.find(u => u.name === el.textContent.slice(el.querySelector('i').textContent.length));
    if (t && t.legendgroup && !t.legendgroup.startsWith('_key')) el.classList.toggle('off', !on);
  });
}
bShowAll.onclick = () => setBrokers(true);
bHideAll.onclick = () => setBrokers(false);
// PDF only: keep the diamond (broker-PDF) traces, hide every Yahoo circle trace.
bPdfOnly.onclick = () => {
  const isPdf = i => hist[i].marker && hist[i].marker.symbol === 'diamond';
  Plotly.restyle('cHist', {visible: brokerIdx.map(i => isPdf(i) ? true : 'legendonly')}, brokerIdx);
  const pdfB = new Set(brokerIdx.filter(isPdf).map(i => hist[i].legendgroup));
  document.querySelectorAll('#hLeg span').forEach(el => {
    const t = hist.find(u => u.name === el.textContent.slice(el.querySelector('i').textContent.length));
    if (t && t.legendgroup && !t.legendgroup.startsWith('_key')) el.classList.toggle('off', !pdfB.has(t.legendgroup));
  });
};
let scale = 'log', win = [D.price.d[0], D.price.d[D.price.d.length-1]];
function yFit() {
  const inW = d => d >= win[0] && d <= win[1], v = [];
  D.price.d.forEach((d, i) => inW(d) && v.push(D.price.c[i]));
  D.calls.forEach(c => inW(c.date) && v.push(c.pt));
  D.cons.d.forEach((d, i) => { if (inW(d)) { v.push(D.cons.pt[i]); if (D.cons.fwd[i] != null) v.push(D.cons.fwd[i]); } });
  const lo = Math.min(...v), hi = Math.max(...v);
  return scale === 'log' ? [Math.log10(lo * 0.92), Math.log10(hi * 1.08)] : [lo - (hi - lo) * 0.05, hi + (hi - lo) * 0.05];
}
const FINE_TICKS = [100, 150, 200, 250, 300, 350, 400, 450, 500, 600, 700, 800, 1000];
function redraw() {
  const r = yFit(), ticks = scale === 'log' && 10 ** (r[1] - r[0]) < 6 ? FINE_TICKS : LOG_TICKS;
  Plotly.relayout('cHist', Object.assign({'xaxis.range': win, 'yaxis.autorange': false, 'yaxis.range': r}, scale === 'log'
    ? {'yaxis.type': 'log', 'yaxis.tickmode': 'array', 'yaxis.tickprefix': '', 'yaxis.tickvals': ticks, 'yaxis.ticktext': ticks.map(v => '$' + v)}
    : {'yaxis.type': 'linear', 'yaxis.tickmode': 'auto', 'yaxis.tickprefix': '$'}));
  bLog.classList.toggle('on', scale === 'log'); bLin.classList.toggle('on', scale !== 'log');
}
bLog.onclick = () => { scale = 'log'; redraw(); };
bLin.onclick = () => { scale = 'linear'; redraw(); };
document.querySelectorAll('.ctrls button[data-y]').forEach(b => b.onclick = () => {
  const n = +b.dataset.y, end = D.price.d[D.price.d.length-1], st = new Date(end);
  st.setFullYear(st.getFullYear() - n);
  win = [n ? st.toISOString().slice(0, 10) : D.price.d[0], end];
  document.querySelectorAll('.ctrls button[data-y]').forEach(x => x.classList.toggle('on', x === b));
  redraw();
});

// ---------- verified step chart
const pal = ['#2563eb', '#d97706', '#059669', '#dc2626', '#7c3aed', '#0891b2', '#db2777', '#65a30d'];
const v0 = new Date(D.ver[0].date); v0.setDate(v0.getDate() - 20);
const vStart = v0.toISOString().slice(0, 10), lastD = D.price.d[D.price.d.length-1];
const pi = D.price.d.findIndex(d => d >= vStart);
const verTr = [{x: D.price.d.slice(pi), y: D.price.c.slice(pi), name: `${D.ticker} close`, mode: 'lines', line: {color: css('--price'), width: 1.5}, hovertemplate: '%{x}<br>$%{y:,.2f}<extra></extra>'}];
[...new Set(D.ver.map(v => v.broker))].forEach((b, i) => {
  const g = D.ver.filter(v => v.broker === b);
  const col = D.bcol[b] || pal[i % pal.length];
  verTr.push({x: [...g.map(v => v.date), lastD], y: [...g.map(v => v.pt), g[g.length-1].pt], name: `${b} (${usd(g[g.length-1].pt)})`,
    mode: 'lines+markers', line: {shape: 'hv', color: col, width: 1.6},
    marker: {symbol: 'diamond', size: [...g.map(() => 9), 0], color: col},
    customdata: [...g.map(v => v.pdf_url), null],
    text: [...g.map(v => `${b} · ${v.date}<br>PT ${usd(v.pt)}${v.prior_pt && v.prior_pt !== v.pt ? ' (from ' + usd(v.prior_pt) + ')' : ''}<br>Close before: ${usd(v.p0)} · implied ${pct(v.implied)}<br>Today vs PT: ${pct(v.vs_pt_today)}<br><i>click to open PDF</i>`), ''],
    hovertemplate: '%{text}<extra></extra>'});
});
Plotly.newPlot('cVer', verTr, baseLayout(wrap(D.src_ver, fitW('cVer')), {yaxis: {title: 'US$', gridcolor: css('--grid'), zeroline: false}, xaxis: {range: [vStart, lastD], gridcolor: css('--grid')}}), cfg);
document.getElementById('cVer').on('plotly_click', e => {
  // Event markers sit on the close line, so a click there may report the price point instead: match by date too.
  const evHit = e.points.find(q => typeof q.customdata === 'string' && q.customdata.startsWith('evt:'));
  const evDay = D.ev && !evHit ? (window.evX || []).indexOf(e.points[0].x) : -1;
  const u = evHit ? evHit.customdata : evDay >= 0 ? 'evt:' + evDay : e.points[0].customdata;
  if (typeof u === 'string' && u.startsWith('evt:')) showEvPop(+u.slice(4), e.event);
  else if (typeof u === 'string' && u.startsWith('http')) window.open(u, '_blank');
});
// Event info box: opened by clicking a numbered marker; closes on ×, Escape or a click elsewhere.
// Price context (close on the day, vs the high, 5 days before/20 days after) comes from the same yfinance closes as the chart.
function evStats(e) {
  const d = D.price.d, c = D.price.c;
  let j = d.findIndex(x => x > e.date); j = j < 0 ? d.length - 1 : Math.max(0, j - 1);
  const chg = (a, b) => (a >= 0 && b < c.length && b > a) ? c[b] / c[a] - 1 : null;
  const cell = (l, v) => `<div><span>${l}</span><b class="${v == null ? '' : v >= 0 ? 'pos' : 'neg'}">${v == null ? '—' : pct(v)}</b></div>`;
  const pk = D.ev.peak ? c[j] / D.ev.peak.price - 1 : null;
  return `<div class="evst"><div><span>Close ${d[j]}</span><b>${usd(c[j])}</b></div>` +
    (pk != null ? cell('vs high', pk) : '') + cell('5 days before', chg(j - 5, j)) +
    cell('next 20 days', j + 20 < c.length ? chg(j, j + 20) : null) + '</div>';
}
// Verified target changes from 3 days before to 10 days after the event.
function evPts(e) {
  const t = new Date(e.date), lo = new Date(t - 3 * 864e5).toISOString().slice(0, 10), hi = new Date(+t + 10 * 864e5).toISOString().slice(0, 10);
  const g = D.ver.filter(v => v.date >= lo && v.date <= hi);
  if (!g.length) return '';
  return `<div class="evpt"><div class="h">Verified target changes, ${lo} to ${hi}</div><table>` + g.map(v => {
    const ch = v.prior_pt && v.prior_pt !== v.pt ? v.pt / v.prior_pt - 1 : null;
    return `<tr><td>${v.date}</td><td style="text-align:left"><span class="dot" style="background:${D.bcol[v.broker] || 'var(--ver)'}"></span>${esc(v.broker)}</td>` +
      `<td>${v.prior_pt && v.prior_pt !== v.pt ? usd(v.prior_pt) + ' → ' : ''}<b>${usd(v.pt)}</b></td>` +
      `<td class="${ch == null ? '' : ch >= 0 ? 'pos' : 'neg'}">${ch == null ? (v.prior_pt ? 'held' : 'new') : pct(ch)}</td>` +
      `<td><a class="src" href="${esc(v.pdf_url)}" target="_blank">PDF</a></td></tr>`;
  }).join('') + '</table></div>';
}
// Citation link with a source-kind chip (broker note / company filing / earnings call / news / Yahoo).
const KIND = {pdf: 'Broker note', filing: 'Company filing', call: 'Earnings call', news: 'News', yahoo: 'Yahoo history'};
const srcLink = it => `<span class="kd kd-${esc(it.kind || 'pdf')}">${KIND[it.kind] || 'Source'}</span><a class="src" href="${esc(it.pdf_url || it.url)}" target="_blank">${esc(it.label)}</a>`;
const evPop = document.getElementById('evPop');
function hideEvPop() { evPop.hidden = true; }
function showEvPop(i, ev) {
  const e = D.ev.events[i], srcA = srcLink;
  evPop.innerHTML = `<button class="x" aria-label="Close">×</button>` +
    `<div class="d"><span class="n">${i + 1}</span>${e.date}${e.price_note ? ' · ' + esc(e.price_note) : ''}</div>` +
    `<div class="t">${esc(e.title)}</div>${evStats(e)}<ul>${e.items.map(it => `<li>${esc(it.text)} ${srcA(it)}</li>`).join('')}</ul>${evPts(e)}` +
    `<a class="more" href="#ev${i + 1}">Show in the timeline below ↓</a>`;
  evPop.hidden = false;
  const wrap = evPop.parentElement.getBoundingClientRect(), w = evPop.offsetWidth, h = evPop.offsetHeight;
  let x = (ev && ev.clientX != null ? ev.clientX - wrap.left : wrap.width / 2) + 14;
  if (x + w > wrap.width - 8) x = Math.max(8, x - w - 28);
  let y = (ev && ev.clientY != null ? ev.clientY - wrap.top : 60) - h / 2;
  y = Math.max(8, Math.min(y, wrap.height - h - 8));
  evPop.style.left = x + 'px'; evPop.style.top = y + 'px';
  evPop.querySelector('.x').onclick = ev2 => { ev2.stopPropagation(); hideEvPop(); };
  evPop.querySelector('.more').onclick = ev2 => {
    ev2.preventDefault(); hideEvPop();
    const li = document.getElementById('ev' + (i + 1)); li.scrollIntoView({behavior: 'smooth', block: 'center'});
    li.classList.add('hl'); setTimeout(() => li.classList.remove('hl'), 1800);
  };
}
document.addEventListener('keydown', k => { if (k.key === 'Escape') hideEvPop(); });
document.addEventListener('click', k => { if (!evPop.hidden && !evPop.contains(k.target) && !k.target.closest('#cVer')) hideEvPop(); });

// ---------- why the stock moved (curated events, each point cites its broker PDF)
if (!D.ev) document.getElementById('sEv').remove();
else {
  const E = D.ev, srcA = srcLink;
  document.getElementById('evTitle').textContent = E.title;
  document.getElementById('evNote').innerHTML = (E.peak ? `High: <b>${usd(E.peak.price)}</b> on ${E.peak.date}. ` : '') +
    'Each point paraphrases the linked source — the chip says which kind: a broker note, a company filing, an earnings call, a news report or Yahoo\'s analyst history. The numbers appear in that source. The numbered markers match the circles on the chart above.' +
    (E.note ? `<br><i>${esc(E.note)}</i>` : '');
  document.getElementById('evList').innerHTML = E.events.map((e, i) =>
    `<li id="ev${i + 1}"><span class="n">${i + 1}</span><div class="d">${e.date}${e.price_note ? ' · ' + esc(e.price_note) : ''}</div><div class="t">${esc(e.title)}</div>` +
    `<ul>${e.items.map(it => `<li>${esc(it.text)} ${srcA(it)}</li>`).join('')}</ul></li>`).join('');
  if (E.before_peak) {
    if (E.before_peak.title) document.getElementById('bpTitle').textContent = E.before_peak.title;
    document.getElementById('bpNote').textContent = E.before_peak.summary;
    document.getElementById('bpList').innerHTML = E.before_peak.items.map(it => `<li>${esc(it.text)} ${srcA(it)}</li>`).join('');
  } else { ['bpTitle', 'bpNote', 'bpList'].forEach(id => document.getElementById(id).remove()); }
  // Optional "how a broker's framing changed" table (concerns × periods, every cell cited).
  const F = E.framing;
  if (F) {
    const SL = {absent: 'not mentioned', 'risk list': 'standard risk list', positive: 'framed as a plus', neutral: 'mentioned, neutral', concern: 'stated concern'};
    document.getElementById('frTitle').textContent = F.title || 'How the framing changed';
    document.getElementById('frNote').textContent = F.summary || '';
    document.getElementById('tFr').innerHTML = '<thead><tr><th class="l">Concern</th>' + F.columns.map(c => `<th class="l">${esc(c)}</th>`).join('') + '</tr></thead><tbody>' +
      F.rows.map(r => `<tr><td class="l"><b>${esc(r.concern)}</b></td>` + r.cells.map(c =>
        `<td class="l">${c.stance ? `<span class="st st-${esc(c.stance).replace(/ /g, '-')}">${esc(SL[c.stance] || c.stance)}</span>` : ''}` +
        `<div>${esc(c.text)}</div><div class="srcs">${(c.sources || []).map(srcA).join(' · ')}</div></td>`).join('') + '</tr>').join('') + '</tbody>';
  } else { ['frTitle', 'frNote', 'tFr'].forEach(id => document.getElementById(id).remove()); }
  // Numbered markers on the verified-targets chart at each event's close.
  const closeOn = d => { let j = D.price.d.findIndex(x => x > d); j = j < 0 ? D.price.d.length - 1 : Math.max(0, j - 1); return [D.price.d[j], D.price.c[j]]; };
  const pts = E.events.map((e, i) => [...closeOn(e.date), i + 1, `${e.date}: ${esc(e.title)}<br><i>click for details</i>`]);
  window.evX = pts.map(p => p[0]);
  Plotly.addTraces('cVer', {x: pts.map(p => p[0]), y: pts.map(p => p[1]), mode: 'markers+text', name: 'Events (see list below)',
    text: pts.map(p => String(p[2])), textposition: 'middle center', textfont: {size: 10, color: '#111'},
    marker: {size: 18, color: css('--ver'), line: {width: 1, color: css('--panel')}},
    customdata: pts.map((p, i) => 'evt:' + i), hovertext: pts.map(p => p[3]), hovertemplate: '%{hovertext}<extra>event %{text}</extra>'});
}

// ---------- scatter + by year, each with an own-return / minus-sector switch (synced)
// Own return ('raw'): the 12-month return. Minus sector ('adj'): the return minus the sector index, and (by year) the
// same-quarter rank correlation — calls compared only with calls from the same quarter.
const s12 = D.calls12 || D.calls.filter(c => c.ret_12m != null);
const SEC = D.sector.short, O = D.o12;
const SECL = D.sector.label.includes(`(${SEC})`) ? D.sector.label : `${D.sector.label} (${SEC})`;
const ic2 = v => v == null ? '–' : (v > 0 ? '+' : '') + v.toFixed(2);
const sp = v => (v > 0 ? '+' : '') + Math.round(v) + '%';
const lo = Math.min(-0.6, ...s12.map(c => c.implied)), hi = Math.max(...s12.map(c => c.implied), ...s12.map(c => c.ret_12m)) + .1;
// Scatter: one dot per call, coloured by year (default; click a legend year to hide or isolate it) or by outcome.
const OUT = {
  raw: [['Beat the target', c => c.ret_12m >= c.implied, '--pos'],
        ['Rose, but less than the target', c => c.ret_12m < c.implied && c.ret_12m >= 0, '--cons'],
        ['Fell', c => c.ret_12m < c.implied && c.ret_12m < 0, '--neg']],
  adj: [[`Beat ${SEC}`, c => c.xs_sec_12m >= 0, '--pos'], [`Lagged ${SEC}`, c => c.xs_sec_12m < 0, '--neg']],
};
const YRS = [...new Set(s12.map(c => c.date.slice(0, 4)))].sort();
// Ordered hues, oldest purple → newest red, so any number of years stays distinct and in order.
const yCol = i => `hsl(${Math.round(265 - 255 * i / Math.max(1, YRS.length - 1))}, 72%, 62%)`;
let colorBy = 'year';
const outcome = (mode, c) => OUT[mode].find(([, f]) => f(c))[0];
const scatTraces = mode => {
  const yv = c => (mode === 'raw' ? c.ret_12m : c.xs_sec_12m) * 100;
  const ok = s12.filter(c => mode === 'raw' || c.xs_sec_12m != null);
  const sets = colorBy === 'year'
    ? YRS.map((yr, i) => { const g = ok.filter(c => c.date.startsWith(yr)); return [g, `${yr}: ${Math.round(100 * g.filter(c => OUT[mode][0][1](c)).length / (g.length || 1))}% beat (n=${g.length})`, yCol(i)]; })
    : OUT[mode].map(([name, f, col]) => { const g = ok.filter(f); return [g, `${name} (${Math.round(100 * g.length / ok.length)}%)`, css(col)]; });
  const groups = sets.filter(([g]) => g.length).map(([g, name, col]) => ({x: g.map(c => c.implied * 100), y: g.map(yv), mode: 'markers', type: 'scattergl',
      name, marker: {size: 6, opacity: .8, color: col},
      text: g.map(c => callText(c) + `<br>12m minus ${SEC}: ${pct(c.xs_sec_12m)}<br><b>${outcome(mode, c)}</b>`), hovertemplate: '%{text}<extra></extra>'}));
  return [...groups, {x: [lo*100, hi*100], y: mode === 'raw' ? [lo*100, hi*100] : [0, 0], mode: 'lines', showlegend: false,
    name: mode === 'raw' ? 'Return = implied upside' : `Return = ${SEC}`, line: {dash: 'dash', color: css('--ver'), width: 1.2}, hoverinfo: 'skip'}];
};
const scatLayout0 = mode => baseLayout(wrap(D.src_all, fitW('cScat')), {showlegend: true,
  legend: {orientation: 'h', y: 1.02, x: 0, yanchor: 'bottom', font: {size: 11}, entrywidth: colorBy === 'year' ? 0.5 : 1, entrywidthmode: 'fraction'},
  xaxis: {title: 'Upside the target implied when published (%)', ticksuffix: '%', gridcolor: css('--grid'), zerolinecolor: css('--line')},
  yaxis: {title: mode === 'raw' ? 'What the stock did in the next 12 months (%)' : `12-month return minus ${SEC} (%)`, ticksuffix: '%',
          gridcolor: css('--grid'), zeroline: true, zerolinecolor: css('--line'), zerolinewidth: 1},
  margin: {l: 64, r: 10, t: 24 + 21 * (colorBy === 'year' ? Math.ceil(YRS.length / 2) : OUT[mode].length)},
  annotations: mode === 'raw' ? [{x: hi*100*.92, y: hi*100*.92, text: 'return = target', showarrow: false, xanchor: 'right', yanchor: 'bottom',
                                  font: {size: 10, color: css('--ver')}}] : []});
// Grow the chart with its legend so a long list of years never squeezes the plot.
const scatLayout = mode => { const L = scatLayout0(mode); L.height = L.margin.t + 330 + L.margin.b;
  document.getElementById('cScat').style.height = L.height + 'px'; return L; };
Plotly.newPlot('cScat', scatTraces('raw'), scatLayout('raw'), cfg);

// By year: two bars per year, no second axis. Hit-rate / correlation go in the year label.
const Y = D.years.filter(y => y.n_12m > 0);
// More than 7 years: the label is just the year; count and hit rate move to the hover.
const MANY = Y.length > 7;
const yInfo = mode => Y.map(y => `${y.n_12m} call${y.n_12m === 1 ? '' : 's'}` + (mode === 'raw'
  ? ` · ${y.touched_12m == null ? '–' : Math.round(y.touched_12m * 100) + '%'} hit`
  : ` · corr ${ic2(y.wq_ic_12m)}`));
const yLab = mode => MANY ? Y.map(y => y.group) : Y.map((y, i) => `<b>${y.group}</b><br>` + yInfo(mode)[i].replace(' · ', '<br>'));
const bar = (mode, v, name, col) => ({x: yLab(mode), y: v, type: 'bar', name, marker: {color: css(col)}, customdata: yInfo(mode),
  text: MANY ? null : v.map(sp), textposition: 'outside', cliponaxis: false, textfont: {size: 11},
  hovertemplate: `%{x}: %{y:.1f}% (%{customdata})<extra>${name}</extra>`});
const yearTraces = mode => [
  bar(mode, Y.map(y => y.median_implied * 100), 'Upside the targets implied', '--pt'),
  mode === 'raw' ? bar(mode, Y.map(y => y.ret_12m * 100), 'What the stock did (next 12m)', '--cons')
                 : bar(mode, Y.map(y => (y.xs_sec_12m || 0) * 100), `Stock minus ${SEC} (next 12m)`, '--fwd'),
];
// Pad the range so the value labels above/below the bars never touch the year labels.
const yRange = mode => { const v = yearTraces(mode).flatMap(t => t.y).filter(x => x != null);
  const mx = Math.max(0, ...v), mn = Math.min(0, ...v), pad = 0.18 * (mx - mn || 10); return [mn < 0 ? mn - pad : 0, mx + pad]; };
const yearLayout = mode => baseLayout(wrap(D.src_all, fitW('cYear')), {barmode: 'group', footerPad: MANY ? 4 : 30,
  margin: {l: 52, r: 12, t: 40},
  yaxis: {title: 'Median, %', ticksuffix: '%', gridcolor: css('--grid'), zeroline: true, zerolinecolor: css('--line'), range: yRange(mode)},
  xaxis: {type: 'category', gridcolor: css('--grid'), tickfont: {size: 11}, tickangle: MANY ? -45 : 0, automargin: false}});
Plotly.newPlot('cYear', yearTraces('raw'), yearLayout('raw'), cfg);

const NOTES = {
  raw: [`<b>Stock's return:</b> each dot is one broker call with a full year of history; colours show the year it was made, and the legend gives each year's share of calls that beat their target (click a year to hide or show it, double-click to show only that year; <b>Hide all</b> then click the years you want). <b>Across:</b> the upside the target implied when it was published. <b>Up:</b> what the stock actually did over the next 12 months. Dots above the dashed line beat the target. ${pct0(O.pos_12m)} of calls were followed by a rise and ${pct0(O.beat_12m)} beat their target${O.pos_12m >= 0.7 ? ' — mostly because the stock was in a long rally, not because brokers were precise' : O.pos_12m <= 0.3 ? ' — the stock was in a long slide, so most calls missed' : ''}. Did bigger upside calls do better? Rank correlation ${ic2(O.ic_12m)} (0 = no link, 1 = perfect order).`,
        `<b>Stock's return:</b> for calls made in each year: the typical (median) upside the targets implied, next to the typical return the stock delivered over the following 12 months. ${MANY ? 'Hover a bar' : 'Under each year'}: how many calls, and how often the stock hit (touched) the target within a year.`],
  adj: [`<b>Stock vs ${SEC}:</b> ${SEC} is the ${esc(SECL)}, an exchange-traded fund holding the stock's sector. Same calls, but each one's return minus ${SEC}'s return over the same 12 months, so a rally or slump that lifted or sank the whole sector is taken out. Above zero = the stock beat ${SEC}. ${pct0(O.beat_sec_12m)} of calls beat ${SEC}. Did bigger upside calls beat the sector by more? Rank correlation ${ic2(O.ic_xs_12m)}; comparing only calls made in the same quarter, ${ic2(O.wq_ic_12m)} (positive in ${pct0(O.wq_pos)} of ${O.wq_n} quarters).`,
        `<b>Stock vs ${SEC}:</b> ${SEC} is the ${esc(SECL)}, a fund holding the stock's sector. The green bar is the stock's 12-month return minus ${SEC}'s over the same months. ${MANY ? 'Hover a bar' : 'Under each year'}, "corr": within each quarter, did calls with more upside beat calls with less (median of that year's quarters; above 0 = yes, — = too few calls).`],
};
function setTrend(mode) {
  document.querySelectorAll('.trendSw button').forEach(b => b.classList.toggle('on', b.dataset.tr === mode));
  document.getElementById('scatNote').innerHTML = NOTES[mode][0];
  document.getElementById('yearNote').innerHTML = NOTES[mode][1];
  Plotly.react('cScat', scatTraces(mode), scatLayout(mode), cfg);
  Plotly.react('cYear', yearTraces(mode), yearLayout(mode), cfg);
}
// Button text names the sector fund, with a hover explanation of each view.
document.querySelectorAll('.trendSw button').forEach(b => {
  if (b.dataset.tr === 'adj') { b.textContent = `Stock vs its sector fund (${SEC})`; b.title = `${SEC} = ${SECL}, a fund holding the stock's sector. Shows the stock's 12-month return minus ${SEC}'s over the same 12 months, so a market- or sector-wide rally or slump is taken out.`; }
  else { b.textContent = "Stock's return"; b.title = "What the stock itself did in the 12 months after each call, rallies and slumps included."; }
  b.onclick = () => setTrend(b.dataset.tr);
});
// Show / hide every group at once (then click legend entries to bring back the years you want).
document.querySelectorAll('[data-sv]').forEach(b => b.onclick = () => {
  const g = document.getElementById('cScat'), idx = g.data.map((t, i) => i).filter(i => g.data[i].showlegend !== false);
  Plotly.restyle(g, {visible: b.dataset.sv === 'all' ? true : 'legendonly'}, idx);
});
document.querySelectorAll('[data-cb]').forEach(b => b.onclick = () => {
  colorBy = b.dataset.cb;
  document.querySelectorAll('[data-cb]').forEach(x => x.classList.toggle('on', x === b));
  const mode = document.querySelector('.trendSw button.on').dataset.tr;
  Plotly.react('cScat', scatTraces(mode), scatLayout(mode), cfg);
});
setTrend('raw');

// ---------- sortable tables (multi-column)
// Click a header: it becomes the main sort and earlier sorts stay as tie-breakers (so "PT" then "Broker"
// = grouped by broker, highest target first). Click the main column again to flip it; Shift-click adds a
// tie-breaker instead. The caption shows the current order and a Reset link.
function table(id, cols, rows) {
  const t = document.getElementById(id); let keys = [];
  const colOf = k => cols.find(c => c.k === k);
  const isNum = k => rows.some(r => typeof r[k] === 'number');
  const cmp = (a, b) => {
    for (const {k, dir} of keys) {
      const x = a[k], y = b[k];
      if ((x == null) !== (y == null)) return x == null ? 1 : -1;      // blanks always last
      if (x == null) continue;
      const d = typeof x === 'string' ? x.localeCompare(y, undefined, {sensitivity: 'base', numeric: true}) : (x > y) - (x < y);
      if (d) return d * dir;
    }
    return 0;
  };
  const draw = () => {
    const r = keys.length ? [...rows].sort(cmp) : rows;
    const mark = k => { const i = keys.findIndex(q => q.k === k); if (i < 0) return '';
      const a = keys[i].dir > 0 ? '▲' : '▼'; return i === 0 ? ` <span class="sa">${a}</span>` : ` <span class="sa2">${a}${i + 1}</span>`; };
    const cap = keys.length ? `<caption>Sorted by ${keys.map(q => `<b>${colOf(q.k).h}</b> ${q.dir > 0 ? '▲' : '▼'}`).join(', then ')} · <a href="#" class="rs">Reset</a></caption>` : '';
    t.innerHTML = cap + '<thead><tr>' + cols.map((c, i) => `<th class="${c.l ? 'l' : ''}" data-i="${i}" title="Click to sort; Shift-click to add a tie-breaker">${c.h}${mark(c.k)}</th>`).join('') + '</tr></thead><tbody>' +
      r.map(row => '<tr>' + cols.map(c => `<td class="${c.l ? 'l' : ''} ${c.c ? c.c(row[c.k]) : ''}">${c.f ? c.f(row[c.k], row) : esc(row[c.k])}</td>`).join('') + '</tr>').join('') + '</tbody>';
    t.querySelectorAll('th').forEach(th => th.onclick = ev => {
      const k2 = cols[+th.dataset.i].k, i = keys.findIndex(q => q.k === k2), dflt = isNum(k2) ? -1 : 1;
      if (ev.shiftKey) { if (i >= 0) keys[i].dir *= -1; else keys.push({k: k2, dir: dflt}); }
      else if (i === 0) keys[0].dir *= -1;
      else { const old = i > 0 ? keys.splice(i, 1)[0] : null; keys.unshift({k: k2, dir: old ? old.dir : dflt}); }
      keys = keys.slice(0, 3); draw();
    });
    const rs = t.querySelector('a.rs'); if (rs) rs.onclick = ev => { ev.preventDefault(); keys = []; draw(); };
  };
  draw();
}
// ---------- who owns it (13F holders, funds, Form 4 insider trades)
if (!D.hold) document.getElementById('sHold').remove();
else {
  const H = D.hold, mj = H.major || {}, money = v => v == null ? '–' : Math.abs(v) >= 1e9 ? '$' + (v / 1e9).toFixed(2) + 'bn' : Math.abs(v) >= 1e5 ? '$' + (v / 1e6).toFixed(1) + 'm' : '$' + Math.round(v / 1e3) + 'k';
  const num = v => v == null ? '–' : Math.round(v).toLocaleString('en-US');
  const chg = (v, r) => r.shares_change == null ? 'new or n/a' : r.shares_change === 0 ? 'unchanged' :
    `<span class="${r.shares_change > 0 ? 'pos' : 'neg'}">${r.shares_change > 0 ? 'bought' : 'sold'} ${num(Math.abs(r.shares_change))} (${pct(r.pct_change)})</span>`;
  const hn = (v, r) => esc(v) + (r.dup_of ? ` <span class="chip" title="Identical position and change — a parent and its subsidiary filing the same holding">same as ${esc(r.dup_of)}</span>` : '');
  document.getElementById('holdNote').innerHTML = (mj.institutionsPercentHeld != null ?
    `Insiders hold <b>${pct0(mj.insidersPercentHeld)}</b> of the shares; ${num(mj.institutionsCount)} institutions hold <b>${pct0(mj.institutionsPercentHeld)}</b> (${pct0(mj.institutionsFloatPercentHeld)} of the float). ` : '') +
    `Source: <a href="${esc(H.holders_url)}" target="_blank">Yahoo Finance holders</a> (13F / fund filings) and <a href="${esc(H.insider_url)}" target="_blank">insider transactions</a> (Form 4).`;
  document.getElementById('instNote').textContent = `As of ${H.inst.length ? H.inst[0].date : '–'}. 13F filings report share counts, not prices, so nobody's average cost is public. "Est. price" is the average close over the quarter the position changed — roughly what that quarter's buying or selling cost. Yahoo lists only the top 10, so most hedge funds are below the cut.`;
  const holdCols = monthly => [
    {h: monthly ? 'Fund' : 'Holder', k: 'holder', l: 1, f: hn}, ...(monthly ? [{h: 'Report date', k: 'date', l: 1}] : []),
    {h: 'Shares', k: 'shares', f: num}, {h: '% of shares', k: 'pct_held', f: v => (v * 100).toFixed(2) + '%'},
    {h: monthly ? 'Last period' : 'Last quarter', k: 'shares_change', l: 1, f: chg},
    {h: 'Est. price of that change', k: 'est_price', f: usd}, {h: "Value at today's close", k: 'value_now', f: money}];
  if (H.inst.length) table('tInst', holdCols(false), H.inst); else document.getElementById('tInst').remove();
  if (H.funds.length) table('tFund', holdCols(true), H.funds); else document.getElementById('tFund').remove();
  const S = H.ins_sum, sl = S.sell, by = S.buy, top = (S.sellers || [])[0];
  document.getElementById('insNote').innerHTML = H.ins.length ?
    `Last ${H.months} months: <b>${sl.people}</b> insiders sold <b>${num(sl.shares)}</b> shares for <b>${money(sl.value)}</b> in ${sl.n} filings at an average <b>${usd(sl.avg_price)}</b>; ` +
    (by.n ? `${by.people} bought ${num(by.shares)} shares for ${money(by.value)}.` : 'no open-market purchases.') +
    (top ? ` Largest seller: ${esc(top.insider)} (${esc(top.position)}), ${money(top.value)} across ${top.n} filings, latest ${top.last}.` : '') +
    ' Prices are from the filings. Bubble size = value of the trade.' : 'No insider sales or purchases in the period.';
  if (H.ins.length) {
    const i0 = D.price.d.findIndex(d => d >= H.since), px = {d: D.price.d.slice(i0), c: D.price.c.slice(i0)};
    const side = s => H.ins.filter(r => r.side === s);
    const mk = (rows, name, col) => ({type: 'scatter', mode: 'markers', name, x: rows.map(r => r.date), y: rows.map(r => r.avg_price),
      marker: {color: col, opacity: .75, line: {width: 1, color: css('--panel')}, size: rows.map(r => Math.max(7, Math.min(34, Math.sqrt(r.value / 1e4))))},
      text: rows.map(r => `${esc(r.insider)} (${esc(r.position)})<br>${r.side} ${num(r.shares)} sh @ ${usd(r.avg_price)} · ${money(r.value)}`), hovertemplate: '%{x}<br>%{text}<extra></extra>'});
    const srcIns = `Source: Form 4 filings via Yahoo Finance insider transactions (${H.since} – ${D.asof}); prices: Yahoo Finance daily close.`;
    Plotly.newPlot('cIns', [{type: 'scatter', mode: 'lines', name: `${D.ticker} close`, x: px.d, y: px.c, line: {color: css('--price'), width: 1.4}, hovertemplate: '%{x}<br>$%{y:.2f}<extra></extra>'},
      mk(side('sell'), 'Insider sale', css('--neg')), mk(side('buy'), 'Insider purchase', css('--pos'))].filter(t => t.x.length),
      baseLayout(wrap(srcIns, fitW('cIns')), {yaxis: {title: 'US$', gridcolor: css('--grid'), linecolor: css('--line')}, xaxis: {range: [H.since, D.asof], gridcolor: css('--grid'), linecolor: css('--line')}}), cfg);
    table('tIns', [{h: 'Date', k: 'date', l: 1}, {h: 'Insider', k: 'insider', l: 1}, {h: 'Role', k: 'position', l: 1},
      {h: 'Buy/sell', k: 'side', l: 1, c: v => v === 'buy' ? 'pos' : 'neg'}, {h: 'Shares', k: 'shares', f: num},
      {h: 'Price', k: 'avg_price', f: (v, r) => r.price_hi && r.price_hi !== r.price_lo ? `${usd(r.price_lo)}–${usd(r.price_hi)}` : usd(v)},
      {h: 'Value', k: 'value', f: money}, {h: 'Held', k: 'ownership', l: 1}], H.ins);
  } else { document.getElementById('cIns').remove(); document.getElementById('tIns').remove(); }
}
const touchF = (v, r) => r.days_to_touch != null ? `yes (${r.days_to_touch}d)` : (r.window_complete ? 'no' : '<span class="chip">not yet</span>');
table('tVer', [
  {h: 'Date', k: 'date', l: 1, f: (v, r) => r.pdf_url ? `<a href="${esc(r.pdf_url)}" target="_blank">${v}</a>` : v},
  {h: 'Broker', k: 'broker', l: 1}, {h: 'Rating', k: 'rating', l: 1},
  {h: 'PT', k: 'pt', f: usd}, {h: 'Prior', k: 'prior_pt', f: usd}, {h: 'Close before', k: 'p0', f: usd},
  {h: 'Implied', k: 'implied', f: v => pct(v), c: cls}, {h: '3m', k: 'ret_3m', f: v => pct(v), c: cls},
  {h: '6m', k: 'ret_6m', f: v => pct(v), c: cls}, {h: '12m', k: 'ret_12m', f: v => pct(v), c: cls},
  {h: 'Reached PT', k: 'days_to_touch', f: touchF}, {h: 'Today vs PT', k: 'vs_pt_today', f: v => pct(v), c: cls},
], D.ver);
table('tBro', [
  {h: 'Broker', k: 'group', l: 1}, {h: 'Calls', k: 'calls'}, {h: 'Median implied', k: 'median_implied', f: v => pct(v), c: cls},
  {h: '12m return', k: 'ret_12m', f: v => pct(v), c: cls}, {h: `12m vs ${D.sector.short}`, k: 'xs_sec_12m', f: v => pct(v), c: cls},
  {h: 'Right direction', k: 'dir_12m', f: pct0}, {h: 'On pace', k: 'pace_12m', f: pct0},
  {h: 'Reached PT', k: 'touched_12m', f: pct0}, {h: 'IC 12m', k: 'ic_12m', f: v => v == null ? '–' : (v > 0 ? '+' : '') + v.toFixed(2)},
], D.brokers);
const nm = D.xc.filter(x => x.status === 'match').length;
document.getElementById('xcNote').textContent = `Of ${D.xc.length} PDF-verified calls, Yahoo's history has the same broker and target within ±21 days for ${nm} (${pct0(nm / D.xc.length)}). Matched calls are counted once and drawn as PDF diamonds; PDF calls it lacks are added to the scored set.`;
table('tXc', [
  {h: 'Date', k: 'date', l: 1}, {h: 'Broker', k: 'broker', l: 1}, {h: 'PDF PT', k: 'pdf_pt', f: usd},
  {h: 'Yahoo PT(s) ±21d', k: 'yf_pt', l: 1}, {h: 'Status', k: 'status', l: 1, f: v => `<span class="chip">${esc(v)}</span>`},
  {h: 'Yahoo lag (days)', k: 'lag_days', f: v => v ?? ''},
], D.xc);

// ---------- half-year cohorts + raises vs cuts
if (!D.coh.length) document.getElementById('sCoh').remove();
else table('tCoh', [
  {h: 'Half-year', k: 'period', l: 1}, {h: 'Calls', k: 'calls'},
  {h: 'Stock move', k: 'stock_move', f: v => pct(v), c: cls},
  {h: 'Median implied', k: 'median_implied', f: v => pct(v), c: cls},
  {h: 'Median 12m return', k: 'ret_12m', f: (v, r) => v == null ? '<span class="chip">not yet</span>' : `${pct(v)} <span style="color:var(--muted)">(n=${r.n_12m})</span>`, c: cls},
  {h: 'Reached PT (12m)', k: 'touched_12m', f: pct0},
  {h: 'Today vs PT', k: 'vs_pt_today', f: v => pct(v), c: cls},
], D.coh);
if (!D.rev.length) document.getElementById('sRev').remove();
else {
  const P = D.peak;
  document.getElementById('revNote').innerHTML = (P.peak_date ? `${D.ticker} peaked at <b>${usd(P.peak)}</b> on ${P.peak_date} and is <b>${pct(P.drawdown)}</b> since. Over that stretch brokers raised targets <b>${P.raises}</b> times, cut <b>${P.cuts}</b> and held <b>${P.unchanged}</b>. ` : '') +
    'Bars count calls by quarter where the broker\'s prior target is known (a change under ±0.5% counts as held); the line is the stock\'s move over the same quarter.';
  const R = D.rev, q = R.map(r => r.period.replace(/\d{2}(\d{2}) (Q\d)/, "$2<br>'$1"));
  // Line up the zero of the call-count axis with the zero of the stock-move axis.
  // Keep at least a third of the height below zero so a falling stock's line isn't squashed.
  const up = Math.max(1, ...R.map(r => r.raises + r.unchanged)) * 1.1, dn = Math.max(up / 2, ...R.map(r => r.cuts * 1.1));
  const fr = dn / (up + dn), mv = R.map(r => (r.stock_move ?? 0) * 100);
  const S = Math.max(Math.max(0, ...mv.map(v => -v)) / fr, Math.max(0, ...mv) / (1 - fr), 5) * 1.1;
  const srcRev = `Source: target changes (prior → new PT) from Yahoo Finance analyst history (yfinance upgrades_downgrades) + broker PDFs in the zsxq library; stock move: Yahoo Finance closes, ${R[0].period}–${k.last_date}`;
  Plotly.newPlot('cRev', [
    {x: q, y: R.map(r => r.raises), type: 'bar', name: 'Target raised', marker: {color: css('--pos')}, customdata: R.map(r => r.median_raise), hovertemplate: '%{x}: %{y} raises (median %{customdata:+.1%})<extra></extra>'},
    {x: q, y: R.map(r => -r.cuts), type: 'bar', name: 'Target cut', marker: {color: css('--neg')}, textposition: 'none', text: R.map(r => r.largest_cut ? 'largest: ' + r.largest_cut : ''), customdata: R.map(r => r.cuts), hovertemplate: '%{x}: %{customdata} cuts<br>%{text}<extra></extra>'},
    {x: q, y: R.map(r => r.unchanged), type: 'bar', name: 'Held', marker: {color: css('--pt')}, hovertemplate: '%{x}: %{y} held<extra></extra>'},
    {x: q, y: R.map(r => r.stock_move * 100), type: 'scatter', mode: 'lines+markers', name: `${D.ticker} move in quarter`, yaxis: 'y2', line: {color: css('--price'), width: 1.8}, hovertemplate: '%{x}: %{y:+.1f}%<extra>stock</extra>'},
  ], baseLayout(wrap(srcRev, fitW('cRev')), {barmode: 'relative', margin: {l: 52, r: 56, t: 10}, footerPad: 16,
    yaxis: {title: 'Calls (cuts below zero)', range: [-dn, up], gridcolor: css('--grid'), zerolinecolor: css('--line')},
    yaxis2: {overlaying: 'y', side: 'right', title: 'Stock move %', range: [-fr * S, (1 - fr) * S], showgrid: false, zeroline: false, ticksuffix: '%'},
    xaxis: {type: 'category', tickangle: 0, gridcolor: css('--grid')}}), cfg);
  table('tRev', [
    {h: 'Quarter', k: 'period', l: 1}, {h: 'Stock move', k: 'stock_move', f: v => pct(v), c: cls},
    {h: 'Raises', k: 'raises'}, {h: 'Cuts', k: 'cuts'}, {h: 'Held', k: 'unchanged'},
    {h: 'Median raise', k: 'median_raise', f: v => pct(v), c: cls}, {h: 'Median cut', k: 'median_cut', f: v => pct(v), c: cls},
    {h: 'Largest cut', k: 'largest_cut', l: 1, f: v => v ? esc(v) : '–'},
  ], R);
}

// ---------- how the targets behave
if (!D.fol.rows || !D.abv.rows) document.getElementById('sBeh').remove();
else {
  const F = D.fol, A = D.abv, [fu, fd] = F.rows;
  const ic = v => v == null ? '–' : (v > 0 ? '+' : '') + v.toFixed(2);
  document.getElementById('folNote').innerHTML =
    `Across ${F.n} calls since ${F.since} where the broker's previous target is known, the size of the target change correlates <b>${ic(F.ic_before60)}</b> with ${D.ticker}'s move over the 60 days <b>before</b> the call and <b>${ic(F.ic_after90)}</b> with its move over the 90 days <b>after</b> (rank correlation). ` +
    `Quarter by quarter, the raise-vs-cut balance correlates ${ic(F.ic_q_same)} with that quarter's stock move and ${ic(F.ic_q_next)} with the next. Target changes record the move that already happened; they don't forecast the next one.`;
  const grp = ['After a rise<br>(prior 60 days)', 'After a fall<br>(prior 60 days)'];
  const srcFol = `Source: target changes (prior → new PT) from Yahoo Finance analyst history + broker PDFs in the zsxq library; ${D.ticker} closes: Yahoo Finance, ${F.since}–${k.last_date}`;
  Plotly.newPlot('cFol', [
    {x: grp, y: [fu.raise * 100, fd.raise * 100], type: 'bar', name: 'Raised', marker: {color: css('--pos')}, customdata: [fu.calls, fd.calls], hovertemplate: '%{y:.0f}% raised (of %{customdata} calls)<extra></extra>'},
    {x: grp, y: [fu.held * 100, fd.held * 100], type: 'bar', name: 'Held', marker: {color: css('--pt')}, hovertemplate: '%{y:.0f}% held<extra></extra>'},
    {x: grp, y: [fu.cut * 100, fd.cut * 100], type: 'bar', name: 'Cut', marker: {color: css('--neg')}, hovertemplate: '%{y:.0f}% cut<extra></extra>'},
  ], baseLayout(wrap(srcFol, fitW('cFol')), {barmode: 'stack', margin: {l: 48, r: 10, t: 10}, footerPad: 16,
    legend: {orientation: 'h', y: 1.02, x: 0, yanchor: 'bottom', font: {size: 11}, traceorder: 'normal'},
    yaxis: {title: '% of calls', range: [0, 100], ticksuffix: '%', gridcolor: css('--grid')}, xaxis: {tickangle: 0}}), cfg);
  table('tFol', [
    {h: 'Before the call', k: 'group', l: 1}, {h: 'Calls', k: 'calls'}, {h: 'Raised', k: 'raise', f: pct0},
    {h: 'Cut', k: 'cut', f: pct0}, {h: 'Held', k: 'held', f: pct0},
    {h: 'Median raise', k: 'median_raise', f: v => pct(v), c: cls}, {h: 'Median cut', k: 'median_cut', f: v => pct(v), c: cls},
  ], F.rows);

  document.getElementById('abvNote').innerHTML =
    `<b>${pct0(A.above)}</b> of ${A.n} calls set a target above the close before the note. Half of all calls implied <b>${pct(A.q25)}</b> to <b>${pct(A.q75)}</b> (median ${pct(A.q50)}); ` +
    `today's consensus implies <b>${pct(D.cons_gap)}</b>. A 12-month target is an expected price, so a Buy target sits above the price by construction — read the upside against its usual range, not on its own.`;
  const iv = D.impl.map(v => v * 100), cg = D.cons_gap == null ? null : D.cons_gap * 100;
  const xmax = Math.max(Math.min(Math.max(...iv), 120), (cg ?? 0) + 10), xmin = Math.max(Math.min(...iv), -40) - 5;
  const shapes = [{type: 'rect', xref: 'x', yref: 'paper', x0: A.q25 * 100, x1: A.q75 * 100, y0: 0, y1: 1, fillcolor: css('--cons'), opacity: .12, line: {width: 0}, layer: 'below'},
                  {type: 'line', xref: 'x', yref: 'paper', x0: 0, x1: 0, y0: 0, y1: 1, line: {color: css('--muted'), width: 1}}];
  const notes = [{x: (A.q25 + A.q75) * 50, y: 1, xref: 'x', yref: 'paper', yanchor: 'bottom', showarrow: false, text: 'middle half of calls', font: {size: 10, color: css('--muted')}}];
  if (cg != null) {
    shapes.push({type: 'line', xref: 'x', yref: 'paper', x0: cg, x1: cg, y0: 0, y1: 1, line: {color: css('--ver'), width: 2, dash: 'dot'}});
    notes.push({x: cg, y: .92, xref: 'x', yref: 'paper', xanchor: 'right', showarrow: false, text: `today's consensus ${pct(D.cons_gap)} `, font: {size: 11, color: css('--ver')}});
  }
  const srcImp = `Source: broker PTs from Yahoo Finance analyst history + broker PDFs in the zsxq library; implied upside = PT ÷ close before the call − 1 (${A.n} calls, ${k.first_call}–${D.ver[D.ver.length - 1].date}); prices: Yahoo Finance to ${k.last_date}`;
  const lay = baseLayout(wrap(srcImp, fitW('cImp')), {showlegend: false, margin: {l: 48, r: 10, t: 22}, bargap: .05,
    xaxis: {title: 'Implied upside at the call (%)', range: [xmin, xmax], ticksuffix: '%', gridcolor: css('--grid'), zeroline: false},
    yaxis: {title: 'Calls', gridcolor: css('--grid')}, shapes});
  lay.annotations = lay.annotations.concat(notes);
  Plotly.newPlot('cImp', [{x: iv, type: 'histogram', xbins: {size: 5}, marker: {color: css('--pt'), line: {width: .5, color: css('--panel')}}, hovertemplate: '%{x}: %{y} calls<extra></extra>'}], lay, cfg);
  table('tAbv', [
    {h: 'Rating', k: 'group', l: 1}, {h: 'Calls', k: 'calls'}, {h: 'Share', k: 'share', f: pct0},
    {h: 'Target above price', k: 'above', f: pct0}, {h: 'Median implied', k: 'median_implied', f: v => pct(v), c: cls},
  ], A.rows);
  const open = (A.below_open || []).map(r => `${esc(r.broker)} ${esc(r.rating)} ${usd(r.pt)} on ${r.date} (close ${usd(r.p0)}; today ${pct(r.vs_pt_today)} vs that target)`);
  document.getElementById('belowNote').innerHTML =
    `<b>Targets below the price are rare:</b> ${A.n_below} of ${A.n}, ${A.below_neutral} of them Hold-type. ` +
    (A.below_done ? `Of the ${A.below_done} with a full year of history, ${D.ticker} rose after ${pct0(A.below_done_rose)} (median ${pct(A.below_done_median)}). ` : '') +
    (open.length ? `Still within their year: ${open.join('; ')}.` : '');
}

// ---------- method
const drop = D.dropped.map(d => `${esc(d.broker)} ${d.date} PT ${usd(d.pt)} vs close ${usd(d.p0)}`).join('; ') || 'none';
document.getElementById('method').innerHTML = [
  `Base price is the close <b>before</b> the call date (most notes publish pre-market). Returns are price only; excess return subtracts the ${esc(D.sector.label)} (${esc(D.sector.sym)}).`,
  '<b>Reached PT</b> = any daily close at or above the target (at or below for targets under the price) within 365 days; only calls with a full year of history count in the rates.',
  'Recent targets are string-matched in the broker PDF (cover box or valuation sentence; OCR for image-only notes). Undated PDFs are dated from the note text or the cover price.',
  `Dropped as data errors (implied upside outside −70%/+200%): ${drop}.`,
  'Brokers reiterate the same target many times; each reiteration is a row, so busy periods weigh more. One stock, mostly one long AI-driven bull run — not a general verdict on analyst skill.',
  'The dashed "price 12 months later" line stops a year before today by construction.',
].map(s => `<li>${s}</li>`).join('');
</script>
</body>
</html>
"""
