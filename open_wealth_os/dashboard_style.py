"""Shared offline Daylight / Nocturne Design System v2 styles for home and monthly reports."""

DASHBOARD_CSS = """
/* =====================================================================
   1. DESIGN TOKENS — Design System v2 (Apple HIG + Material Design 3)
      Daylight Architecture（亮）为 :root 默认；Nocturne（暗）自动或手动切换
   ===================================================================== */
:root{
  color-scheme:light;
  --page:#E7EBF0; --bg:#F4F6F9; --surface:#FFFFFF; --surface-2:#F0F3F7; --surface-3:#E5EAF1;
  --track:rgba(24,44,72,.07); --thumb:#FFFFFF;
  --line:rgba(20,36,58,.09); --line-2:rgba(20,36,58,.16); --line-3:rgba(20,36,58,.28);
  --text:#0F1722; --text-2:#475467; --text-3:#5D6B7E;
  --accent:#2C4C75; --accent-2:#1E3757; --accent-soft:rgba(44,76,117,.09); --on-accent:#FFFFFF;
  --up:#C24130; --up-soft:rgba(194,65,48,.09); --down:#1F7A54; --down-soft:rgba(31,122,84,.09);
  --ok:#2A6E7B; --warn:#9A630E; --warn-soft:rgba(154,99,14,.10); --danger:#B93829; --danger-soft:rgba(185,56,41,.10);
  --pending-line:rgba(20,36,58,.22); --pending-text:#5D6B7E; --disabled:#C3CAD3;
  --focus:#2C4C75; --hatch:rgba(20,36,58,.28); --grid:rgba(44,76,117,.065);
  --chart-line:#2C4C75; --chart-area:rgba(44,76,117,.13); --chart-grid:rgba(20,36,58,.08); --chart-compare:#8EA5C0; --chart-ring:rgba(44,76,117,.28);
  --a-broad:#3F72A5; --a-stock:#224670; --a-sector:#A8624F; --a-bond:#447466; --a-cash:#8F9FB0; --a-gold:#B88835; --a-other:#768290;
  --mk-1:#224670; --mk-2:#447466; --mk-3:#B88835; --mk-4:#A8624F;
  --shadow-card:0 1px 2px rgba(15,23,34,.04);
  --shadow-thumb:0 1px 2px rgba(15,23,34,.13),0 0 0 .5px rgba(15,23,34,.06);
  --shadow-sticky:4px 0 10px -6px rgba(15,23,34,.16);
  --w-display:300; --w-stat:500;

  --font:-apple-system,BlinkMacSystemFont,"SF Pro Text","SF Pro Display","Helvetica Neue","PingFang SC","Hiragino Sans GB","Microsoft YaHei",system-ui,sans-serif;
  --fs-heading:16px; --lh-heading:22px;
  --fs-body:14.5px; --lh-body:20px;
  --fs-meta:12.5px; --lh-meta:18px;
  --fs-stat:20px;

  --r-card:16px; --r-well:12px; --r-seg:10px; --r-thumb:8px; --r-badge:6px; --r-cell:2px;
  --nav-h:46px; --filter-h:52px;
  --ease-standard:cubic-bezier(.2,0,0,1);
  --ease-decelerate:cubic-bezier(0,0,0,1);
  --ease-accelerate:cubic-bezier(.3,0,1,1);
  --ease:var(--ease-standard);
}
@media (prefers-color-scheme:dark){
  :root:not([data-theme="light"]){
    color-scheme:dark;
    --page:#07090D; --bg:#0D1117; --surface:#131922; --surface-2:#1B2330; --surface-3:#232D3D;
    --track:rgba(155,177,204,.09); --thumb:#263142;
    --line:rgba(155,177,204,.12); --line-2:rgba(155,177,204,.22); --line-3:rgba(155,177,204,.34);
    --text:#EDF2F7; --text-2:#A3B1C2; --text-3:#8796A8;
    --accent:#9DB9DA; --accent-2:#C2D5EB; --accent-soft:rgba(157,185,218,.13); --on-accent:#0D1117;
    --up:#F08A7B; --up-soft:rgba(240,138,123,.13); --down:#6DC09C; --down-soft:rgba(109,192,156,.13);
    --ok:#83B5BF; --warn:#E3B25E; --warn-soft:rgba(227,178,94,.13); --danger:#EE7D70; --danger-soft:rgba(238,125,112,.13);
    --pending-line:rgba(155,177,204,.24); --pending-text:#8796A8; --disabled:#3A4452;
    --focus:#9DB9DA; --hatch:rgba(155,177,204,.38); --grid:rgba(155,177,204,.06);
    --chart-line:#9DB9DA; --chart-area:rgba(157,185,218,.16); --chart-grid:rgba(155,177,204,.10); --chart-compare:#6A83A3; --chart-ring:rgba(157,185,218,.35);
    --a-broad:#9ABCE0; --a-stock:#6895C9; --a-sector:#BE8270; --a-bond:#6D978A; --a-cash:#C7D2DF; --a-gold:#D9B675; --a-other:#808C9B;
    --mk-1:#6895C9; --mk-2:#6D978A; --mk-3:#D9B675; --mk-4:#BE8270;
    --shadow-card:none;
    --shadow-thumb:inset 0 1px 0 rgba(255,255,255,.06),0 1px 2px rgba(0,0,0,.45);
    --shadow-sticky:4px 0 12px -4px rgba(0,0,0,.55);
    --w-display:200; --w-stat:400;
  }
}
:root[data-theme="dark"]{
  color-scheme:dark;
  --page:#07090D; --bg:#0D1117; --surface:#131922; --surface-2:#1B2330; --surface-3:#232D3D;
  --track:rgba(155,177,204,.09); --thumb:#263142;
  --line:rgba(155,177,204,.12); --line-2:rgba(155,177,204,.22); --line-3:rgba(155,177,204,.34);
  --text:#EDF2F7; --text-2:#A3B1C2; --text-3:#8796A8;
  --accent:#9DB9DA; --accent-2:#C2D5EB; --accent-soft:rgba(157,185,218,.13); --on-accent:#0D1117;
  --up:#F08A7B; --up-soft:rgba(240,138,123,.13); --down:#6DC09C; --down-soft:rgba(109,192,156,.13);
  --ok:#83B5BF; --warn:#E3B25E; --warn-soft:rgba(227,178,94,.13); --danger:#EE7D70; --danger-soft:rgba(238,125,112,.13);
  --pending-line:rgba(155,177,204,.24); --pending-text:#8796A8; --disabled:#3A4452;
  --focus:#9DB9DA; --hatch:rgba(155,177,204,.38); --grid:rgba(155,177,204,.06);
  --chart-line:#9DB9DA; --chart-area:rgba(157,185,218,.16); --chart-grid:rgba(155,177,204,.10); --chart-compare:#6A83A3; --chart-ring:rgba(157,185,218,.35);
  --a-broad:#9ABCE0; --a-stock:#6895C9; --a-sector:#BE8270; --a-bond:#6D978A; --a-cash:#C7D2DF; --a-gold:#D9B675; --a-other:#808C9B;
  --mk-1:#6895C9; --mk-2:#6D978A; --mk-3:#D9B675; --mk-4:#BE8270;
  --shadow-card:none;
  --shadow-thumb:inset 0 1px 0 rgba(255,255,255,.06),0 1px 2px rgba(0,0,0,.45);
  --shadow-sticky:4px 0 12px -4px rgba(0,0,0,.55);
  --w-display:200; --w-stat:400;
}

/* =====================================================================
   2. BASE
   ===================================================================== */
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;max-width:100%;overflow-x:clip}
body{margin:0;background:var(--page);color:var(--text);font:400 var(--fs-body)/var(--lh-body) var(--font);-webkit-font-smoothing:antialiased;font-variant-numeric:tabular-nums;font-feature-settings:"tnum" 1;overflow-wrap:anywhere;max-width:100%;overflow-x:clip}
.num{font-variant-numeric:tabular-nums;font-feature-settings:"tnum" 1}
button{font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer;-webkit-tap-highlight-color:transparent}
button,select,input{font-variant-numeric:tabular-nums}
summary{cursor:pointer}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
:focus-visible{outline:2px solid var(--focus);outline-offset:2px;border-radius:6px}
.up,.pos,.pill-hi{color:var(--up)} .down,.neg{color:var(--down)} .muted{color:var(--text-2)} .faint{color:var(--text-3)} .warn,.warn-text,.pill-md{color:var(--warn)}
.state-radio{position:fixed;top:0;left:0;opacity:0;width:1px;height:1px;margin:0;pointer-events:none}
[hidden]{display:none!important}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}

.stage{background-color:var(--page);background-image:linear-gradient(var(--grid) 1px,transparent 1px),linear-gradient(90deg,var(--grid) 1px,transparent 1px);background-size:48px 48px;background-position:-1px -1px;overflow-x:clip}
.shell{container:shell / inline-size;width:100%;max-width:1180px;margin:0 auto;background:var(--bg);min-height:100vh;padding:0 0 12px;overflow-x:clip}
@media (min-width:1200px){.shell{border-left:1px solid var(--line);border-right:1px solid var(--line)}}
@container shell (min-width:768px){
  .shell{--fs-heading:17px;--lh-heading:24px;--fs-body:14px;--lh-body:20px;--fs-meta:12px;--lh-meta:17px;--fs-stat:22px}
}

/* =====================================================================
   3. MASTHEAD & 分段控件
   ===================================================================== */
.masthead{padding:18px 14px 4px;display:grid;gap:12px}
.mh-row{display:flex;align-items:center;justify-content:space-between;gap:12px;min-width:0}
.mh-title h1{margin:0;font-size:20px;line-height:26px;font-weight:600;letter-spacing:-.015em}
.mh-sub{margin:3px 0 0;font-size:var(--fs-meta);line-height:var(--lh-meta);color:var(--text-2)}
.mh-tools{display:flex;gap:8px;align-items:center;flex:none}
.icon-btn{height:36px;width:36px;padding:0;display:inline-flex;align-items:center;justify-content:center;border-radius:var(--r-thumb);border:1px solid var(--line-2);color:var(--text-2);transition:background-color 180ms var(--ease-standard),color 180ms var(--ease-standard),transform 90ms var(--ease-standard)}
.icon-btn:hover{color:var(--text);background:var(--surface-2)}
.icon-btn:active{transform:scale(0.95);background:var(--surface-3)}
.icon-btn svg{width:16px;height:16px}
.icon-btn .i-sun{display:none}
:root[data-theme="dark"] .icon-btn .i-sun{display:block} :root[data-theme="dark"] .icon-btn .i-moon{display:none}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .icon-btn .i-sun{display:block}:root:not([data-theme="light"]) .icon-btn .i-moon{display:none}}
.toolbar{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
.seg{display:inline-flex;background:var(--track);border-radius:var(--r-seg);padding:3px;gap:2px;max-width:100%;flex-wrap:wrap}
.seg label{padding:6px 12px;border-radius:var(--r-thumb);font-size:var(--fs-meta);line-height:18px;font-weight:500;color:var(--text-2);cursor:pointer;user-select:none;white-space:nowrap;transition:background-color 180ms var(--ease-standard),color 180ms var(--ease-standard),transform 90ms var(--ease-standard)}
.seg label:hover{color:var(--text)}
.seg label:active{transform:scale(0.98)}
.sub-nav-wrap{margin:0 0 12px;display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.sub-nav-wrap .seg{background:var(--surface);border:1px solid var(--line)}
.sub-nav-wrap .seg label{padding:7px 14px;font-size:13.5px}
@container shell (min-width:768px){
  .masthead{grid-template-columns:minmax(200px,1fr) auto auto;align-items:end;padding:26px 28px 6px}
  .mh-row{display:contents}
  .mh-tools{order:3}
  .mh-title h1{font-size:24px;line-height:30px;letter-spacing:-.02em}
  .masthead .toolbar{justify-content:flex-end}
}

.panel,.invscope,.scope,.fbscope,.v-orig{display:none}
#ccy-orig:checked ~ .shell .v-orig{display:inline} #ccy-orig:checked ~ .shell .v-cny{display:none}

/* =====================================================================
   4. KPI（4 张：Hero + 3 Tile）与抽屉
   ===================================================================== */
.kpi-strip{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;padding:12px 12px 0}
.kpi-box{display:block;min-width:0;background:var(--surface);border:1px solid var(--line);border-radius:var(--r-card);box-shadow:var(--shadow-card);cursor:pointer;user-select:none;-webkit-tap-highlight-color:transparent;transition:border-color 180ms var(--ease-standard),background-color 180ms var(--ease-standard),transform 90ms var(--ease-standard)}
.kpi-box:hover{border-color:var(--line-3)}
.kpi-box:active{transform:scale(0.988);background:var(--surface-2)}
.kpi-box p,.perf-kpi p,.timing-cell p,.insight-cell p{margin:0}
.kpi-clickable:first-child{grid-column:1/-1;padding:16px 16px 12px}
.kpi-clickable:not(:first-child){padding:12px 11px;min-width:0}
.kpi-head-row{display:flex;justify-content:space-between;align-items:center;gap:6px}
.kpi-label{font-size:var(--fs-meta);line-height:var(--lh-meta);color:var(--text-2);font-weight:500;display:flex;align-items:center;gap:6px;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.kpi-clickable:first-child .kpi-label::before{content:"";width:6px;height:6px;border-radius:2px;background:var(--accent);flex:none}
.kpi-hint{font-size:12px;color:var(--text-3);white-space:nowrap}
.kpi-hint::after{content:" ▾";font-size:10px}
.k-big{font-size:clamp(34px,9.8cqi,46px);font-weight:var(--w-display);letter-spacing:-.04em;line-height:1.02;margin-top:10px;display:flex;align-items:flex-start}
.k-big .cur{font-size:.42em;font-weight:400;color:var(--text-2);margin:.18em .12em 0 0;letter-spacing:0}
.kpi-foot{font-size:var(--fs-meta);line-height:var(--lh-meta);color:var(--text-2)}
.kpi-clickable:first-child .kpi-foot{margin-top:9px}
.k-spark{display:block;width:100%;height:38px;margin-top:8px}
.kpi-clickable:not(:first-child) .kpi-val{font-size:clamp(15px,4.3cqi,20px);font-weight:var(--w-stat);letter-spacing:-.025em;line-height:1.25;margin-top:6px;white-space:normal}
.kpi-clickable:not(:first-child) .kpi-foot{font-size:12px;line-height:16px;color:var(--text-3);margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.kpi-clickable:not(:first-child) .kpi-hint{display:none}
.kpi-box .pending{margin-top:8px;color:var(--pending-text);font-size:15px!important;font-weight:400!important}
.k-short{display:none}
@container shell (max-width:767px){.k-short{display:inline}.k-long{display:none}}
@container shell (min-width:768px){
  .kpi-strip{grid-template-columns:minmax(0,1.55fr) repeat(3,minmax(0,1fr));gap:12px;padding:16px 28px 0}
  .kpi-clickable:first-child{grid-column:auto;padding:18px 18px 14px}
  .kpi-clickable:not(:first-child){padding:16px 18px}
  .kpi-clickable:not(:first-child) .kpi-hint{display:inline}
  .kpi-clickable:not(:first-child) .kpi-val{font-size:23px;margin-top:12px}
  .kpi-clickable:not(:first-child) .kpi-foot{font-size:12px;white-space:normal;margin-top:8px;line-height:17px;color:var(--text-2)}
  .k-big{font-size:42px}
}
@container shell (min-width:768px) and (max-width:1000px){
  .kpi-clickable:not(:first-child){padding-inline:12px}
  .kpi-clickable:not(:first-child) .kpi-hint{display:none}
  .kpi-clickable:not(:first-child) .kpi-val{font-size:19px}
  .k-big{font-size:34px}
}

/* KPI 抽屉 */
.kpi-drawer{display:none;margin:10px 12px 0;padding:16px;background:var(--surface);border:1px solid var(--line-2);border-radius:var(--r-card);box-shadow:var(--shadow-card);animation:rise 220ms var(--ease-decelerate)}
.kpi-drawer-head{display:flex;justify-content:space-between;align-items:center;gap:8px;padding-bottom:10px;margin-bottom:10px;border-bottom:1px solid var(--line)}
.kpi-drawer-head h3{margin:0;font-size:15px;line-height:22px;font-weight:600}
.kpi-close{font-size:var(--fs-meta);color:var(--text-2);padding:5px 12px;border-radius:999px;border:1px solid var(--line-2);cursor:pointer;transition:background-color 160ms var(--ease-standard)}
.kpi-close:hover{background:var(--surface-2);color:var(--text)}
.kpi-rows{display:grid;margin-top:4px}
.kpi-row{display:flex;justify-content:space-between;align-items:baseline;gap:12px;font-size:var(--fs-body);line-height:var(--lh-body);padding:7px 0}
.kpi-row > span:first-child{min-width:0}
.kpi-row-val{font-weight:500;white-space:nowrap}
.kpi-row-sub{font-size:var(--fs-meta);color:var(--text-2);padding:4px 0 4px 12px}
.kpi-row-total{border-top:1px solid var(--line);margin-top:4px;padding-top:10px;font-weight:600}
.kpi-drawer-note{margin:10px 0 0;font-size:var(--fs-meta);line-height:var(--lh-meta);color:var(--text-3)}
@container shell (min-width:768px){
  .kpi-drawer{margin:12px 28px 0;padding:18px 22px 16px}
  .dr-body{display:grid;grid-template-columns:minmax(0,1.25fr) minmax(0,1fr);gap:28px;align-items:start}
  .dr-body > :only-child{grid-column:1/-1}
}
#own-all:not(:checked) ~ .shell .dr-body{display:block}

/* 状态条（No News Is Good News：无异常时不刺眼） */
.status{margin:10px 12px 0;border:1px solid var(--line);border-radius:var(--r-well);background:var(--surface);padding:0 14px}
.status > summary{list-style:none;display:flex;align-items:center;justify-content:space-between;gap:8px;min-height:42px;font-size:13px;font-weight:500;cursor:pointer}
.status > summary::-webkit-details-marker{display:none}
.status .dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:var(--line-3);margin-right:8px;vertical-align:1px}
.status.is-danger .dot{background:var(--danger)}
.status.needs-action .dot{background:var(--warn)}
.status.is-danger > summary{color:var(--danger)}
.status .txt{display:block;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.status .arrow{color:var(--text-3);transition:transform 180ms var(--ease-standard)}
.status[open] > summary .arrow{transform:rotate(180deg)}
.status ul{list-style:none;margin:0;padding:4px 0 10px;border-top:1px solid var(--line)}
.status li{font-size:var(--fs-meta);line-height:var(--lh-meta);color:var(--text-2);padding:6px 0}
@container shell (min-width:768px){.status{margin:12px 28px 0}}

/* 四栏主导航（sticky） */
nav{position:sticky;top:0;z-index:6;margin-top:12px}
.nav-tabs{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));height:var(--nav-h);padding:0 12px;background:var(--bg);border-bottom:1px solid var(--line)}
.tab-item{position:relative;text-align:center;height:var(--nav-h);line-height:var(--nav-h);font-size:15px;font-weight:500;color:var(--text-3);cursor:pointer;user-select:none;white-space:nowrap;transition:color 180ms var(--ease-standard)}
.tab-item:hover{color:var(--text-2)}
.tab-item::after{content:"";position:absolute;left:24%;right:24%;bottom:-1px;height:2.5px;border-radius:2px;background:var(--accent);opacity:0;transition:opacity 180ms var(--ease-standard)}
@container shell (min-width:768px){
  .nav-tabs{display:flex;gap:10px;padding:0 28px}
  .tab-item{padding:0 16px;font-size:14.5px}
  .tab-item::after{left:14px;right:14px}
}

/* =====================================================================
   5. L1 卡片、可折叠卡片、洞察条（反套娃）
   ===================================================================== */
.panel{padding:12px 12px 0;min-width:0;max-width:100%}
.panel-block{background:var(--surface);border:1px solid var(--line);border-radius:var(--r-card);box-shadow:var(--shadow-card);padding:14px 16px 8px;margin-bottom:12px;min-width:0;max-width:100%;overflow-x:clip}
.block-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px 10px;min-height:30px;margin-bottom:6px}
.block-head .block-title-wrap{display:flex;align-items:baseline;flex-wrap:wrap;gap:8px;min-width:0}
.block-head h2{margin:0;font-size:var(--fs-heading);line-height:var(--lh-heading);font-weight:600;letter-spacing:-.01em}
.block-head .block-meta{font-size:var(--fs-meta);color:var(--text-2);font-weight:500;white-space:nowrap}
.info-btn{display:inline-flex;align-items:center;justify-content:center;width:22px;height:22px;border-radius:999px;font-size:13px;line-height:1;color:var(--text-3);cursor:pointer;flex:none;transition:background-color 140ms var(--ease-standard),color 140ms var(--ease-standard)}
.info-btn:hover{background:var(--surface-2);color:var(--accent)}
.info-btn::before{content:"ⓘ"}
.tip-toggle:checked ~ .info-tip-body,.tip-toggle:checked ~ .block-fold .info-tip-body{display:block}
.info-tip-body{display:none;margin:4px 0 12px;font-size:var(--fs-meta);line-height:var(--lh-meta);color:var(--text-2);padding:10px 12px;border-left:2px solid var(--accent);background:var(--surface-2);border-radius:0 var(--r-thumb) var(--r-thumb) 0}
.tip-list{list-style:none;margin:0;padding:0;display:grid;gap:6px}
.tip-list li{display:grid;grid-template-columns:auto minmax(0,1fr);column-gap:8px;align-items:baseline;font-size:12.5px;line-height:18px}
.tip-list strong{color:var(--text);font-weight:600;white-space:nowrap}
.tip-list span{color:var(--text-2)}
.notice-line,.asset-sub,.cell-note,.home-note small,.list-item-sub,.quote-check p,.quote-check time,.attn-why,.stmt-mini-s,.kpi-sub{font-size:var(--fs-meta);line-height:var(--lh-meta);color:var(--text-2)}
.notice-line{margin:8px 0 12px}
.note{font-size:var(--fs-meta);line-height:var(--lh-meta);color:var(--text-3);margin:6px 0 10px}
h3{font-size:14px;font-weight:600;margin:14px 0 6px;color:var(--text)}

/* 可一键折叠卡片（证券持仓 / 基金理财 / 成员保单等） */
.block-fold > summary{list-style:none;display:flex;align-items:center;justify-content:space-between;gap:10px;min-height:34px;cursor:pointer;-webkit-tap-highlight-color:transparent}
.block-fold > summary::-webkit-details-marker{display:none}
.block-fold .fold-left{display:flex;align-items:baseline;flex-wrap:wrap;gap:8px;min-width:0}
.block-fold .fold-left h2{margin:0;font-size:var(--fs-heading);line-height:var(--lh-heading);font-weight:600;letter-spacing:-.01em}
.block-fold .fold-right{display:inline-flex;align-items:center;gap:8px;font-size:var(--fs-meta);color:var(--text-3);flex:none}
.block-fold .fold-chev{width:14px;height:14px;display:inline-grid;place-items:center;transition:transform 200ms var(--ease-standard)}
.block-fold .fold-chev::before{content:"";width:7px;height:7px;border-right:1.5px solid currentColor;border-bottom:1.5px solid currentColor;transform:rotate(45deg) translateY(-1px)}
.block-fold[open] > summary .fold-chev{transform:rotate(180deg)}
.block-fold-body{margin-top:8px}
.fold-ctrl-bar{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;margin-bottom:8px}

/* 洞察摘要条（资产负债 / 收支 / 流水 / 保险共用） */
.insight-strip{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px 14px;margin:8px 0 12px;padding:12px 0;border-block:1px solid var(--line)}
.insight-cell{min-width:0}
.insight-k{font-size:var(--fs-meta);color:var(--text-2);line-height:17px}
.insight-v{font-size:18px;font-weight:600;letter-spacing:-.02em;line-height:1.3;margin-top:2px;color:var(--text)}
.insight-s{font-size:12px;color:var(--text-3);line-height:17px;margin-top:2px}
.insight-takeaway{margin:6px 0 10px;padding:10px 12px;background:var(--surface-2);border-radius:var(--r-well);font-size:13px;line-height:19px;color:var(--text-2)}
.insight-takeaway strong{color:var(--text);font-weight:600}
@container shell (min-width:768px){
  .panel{padding:16px 28px 0}
  .panel-block{padding:18px 22px 10px;margin-bottom:16px}
  .insight-strip{grid-template-columns:repeat(4,minmax(0,1fr));gap:14px 20px}
  .insight-v{font-size:20px}
}

/* =====================================================================
   6. 金融横滑表（Sticky-First-Column Table，对标富途并优化）
   ===================================================================== */
.ht-wrap{min-width:0;max-width:100%}
.ht-hint{font-size:12px;color:var(--text-3);margin:0 0 6px;display:flex;align-items:center;justify-content:space-between;gap:8px}
.ht-scroll{width:100%;max-width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch;padding:0 0 4px;scrollbar-width:thin}
@container shell (min-width:768px){.ht-hint .ht-swipe-cue{display:none}}
.htable{width:100%;min-width:590px;border-collapse:separate;border-spacing:0;font-size:var(--fs-body);line-height:var(--lh-body)}
.htable th{position:sticky;top:0;padding:8px 8px 9px;font-size:12px;font-weight:600;color:var(--text-3);text-align:right;border-bottom:1px solid var(--line);white-space:nowrap;background:var(--surface)}
.htable th:first-child{position:sticky;left:0;z-index:3;text-align:left;padding-left:0;padding-right:10px;min-width:136px;max-width:176px;box-shadow:var(--shadow-sticky)}
.htable th button{font:inherit;color:inherit;display:inline-flex;align-items:center;gap:2px}
.htable th[aria-sort="ascending"] button::after{content:" ↑";color:var(--accent)}
.htable th[aria-sort="descending"] button::after{content:" ↓";color:var(--accent)}
.ht-main td{padding:10px 8px;border-bottom:1px solid var(--line);text-align:right;vertical-align:middle;white-space:nowrap;background:var(--surface);cursor:pointer;transition:background-color 140ms var(--ease-standard)}
.ht-main td:first-child{position:sticky;left:0;z-index:2;text-align:left;padding-left:0;padding-right:10px;min-width:136px;max-width:176px;white-space:normal;box-shadow:var(--shadow-sticky)}
.ht-main:hover td{background:var(--surface-2)}
.ht-main.is-open td{background:var(--surface-2);border-bottom-color:transparent}
.ht-name-cell{display:grid;grid-template-columns:26px minmax(0,1fr);column-gap:8px;align-items:center}
.ht-stamp{width:26px;height:26px;border-radius:7px;background:var(--surface-2);display:grid;place-items:center;font-size:12px;font-weight:600;color:var(--accent);flex:none}
.ht-title{font-size:var(--fs-body);font-weight:500;color:var(--text);line-height:19px;display:flex;align-items:center;gap:4px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ht-sub{font-size:12px;color:var(--text-3);line-height:16px;margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ht-pri{display:block;font-weight:500;color:var(--text)}
.ht-sec{display:block;font-size:12px;color:var(--text-2);margin-top:2px}
.ht-detail td{padding:0 0 10px;border-bottom:1px solid var(--line);background:var(--surface-2)}
.ht-detail-box{position:sticky;left:0;max-width:calc(100cqi - 56px);padding:10px 12px;border-radius:0 0 var(--r-thumb) var(--r-thumb);display:grid;gap:8px;white-space:normal;animation:rise 180ms var(--ease-decelerate)}
@container shell (min-width:768px){.ht-detail-box{position:static;max-width:none}}
.ht-formula{display:flex;flex-wrap:wrap;align-items:center;gap:6px 14px;font-size:13px;line-height:19px;padding-bottom:8px;border-bottom:1px solid var(--line)}
.ht-formula-item{display:inline-flex;align-items:baseline;gap:5px}
.ht-formula-item span{color:var(--text-3);font-size:12px}
.ht-formula-item strong{font-weight:600}
.ht-meta-row{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:12.5px;line-height:18px;color:var(--text-2)}
.ht-meta-row b{font-weight:500;color:var(--text);margin-left:4px}
.ht-sp{vertical-align:middle;margin-left:6px}
.ht-group-row td{padding:10px 0 6px;font-size:12.5px;font-weight:600;color:var(--text-2);border-bottom:1px solid var(--line);background:var(--surface);text-align:left}
.ht-group-row .ht-group-flex{display:flex;justify-content:space-between;align-items:baseline;gap:8px}
tr.ht-clipped{display:none}
@container shell (min-width:768px){
  .htable{min-width:0}
  .htable th:first-child,.ht-main td:first-child{box-shadow:none;max-width:260px}
}

/* =====================================================================
   7. DENSE ROW（通用紧凑行：收支、保单、资产负债、流水）
   ===================================================================== */
.list{margin:2px 0 6px}
.dx{box-shadow:inset 0 -1px var(--line)}
.dx:last-child{box-shadow:none}
.dx > summary{display:block;list-style:none;cursor:pointer;-webkit-tap-highlight-color:transparent;transition:background-color 140ms var(--ease-standard)}
.dx > summary::-webkit-details-marker{display:none}
.dx > summary:active{background:var(--surface-2)}
.drow{display:grid;grid-template-columns:var(--mcols,[main] minmax(0,1fr) [aside] auto [chev] 12px);grid-template-rows:auto auto;column-gap:12px;row-gap:3px;align-items:center;min-height:56px;padding:9px 0}
.drow:hover{box-shadow:inset 2px 0 var(--accent)}
.drow > .g{grid-column:g;grid-row:1/span 2;width:30px;height:30px;border-radius:var(--r-thumb);background:var(--surface-2);display:grid;place-items:center;font-size:12px;font-weight:600;color:var(--accent);white-space:nowrap}
.drow > .t{grid-column:main;grid-row:1;font-size:var(--fs-body);line-height:var(--lh-body);font-weight:500;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.drow > .m{grid-column:main;grid-row:2;font-size:var(--fs-meta);line-height:var(--lh-meta);color:var(--text-2);min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.drow > .v{grid-column:aside;grid-row:1;justify-self:end;font-size:var(--fs-body);line-height:var(--lh-body);font-weight:600;letter-spacing:-.01em;white-space:nowrap}
.drow > .v small{line-height:1;font-size:12px;color:var(--text-3);font-weight:500;margin-left:3px}
.drow > .s{grid-column:aside;grid-row:2;justify-self:end;font-size:var(--fs-meta);line-height:var(--lh-meta);color:var(--text-2);white-space:nowrap}
.drow > .s:empty{display:none}
.drow > .sp{grid-column:sp;grid-row:1/span 2;width:44px;height:16px;align-self:center}
.drow > .w{display:none}
.drow > .chev{grid-column:chev;grid-row:1/span 2;width:12px;height:12px;align-self:center;color:var(--text-3);transition:transform 180ms var(--ease-standard)}
.drow > .chev::before{content:"";display:block;width:6px;height:6px;margin:2px auto 0;border-right:1.4px solid currentColor;border-bottom:1.4px solid currentColor;transform:rotate(45deg)}
.dx[open] .chev{transform:rotate(180deg)}
.chip-warn{display:inline-block;font-size:12px;line-height:16px;padding:1px 6px;border-radius:var(--r-badge);background:var(--warn-soft);color:var(--warn);margin-left:6px;font-weight:600}
.chip-danger{display:inline-block;font-size:12px;line-height:16px;padding:1px 6px;border-radius:var(--r-badge);background:var(--danger-soft);color:var(--danger);margin-left:6px;font-weight:600}
.vdot{display:inline-block;width:6px;height:6px;border-radius:50%;background:var(--warn);margin-right:6px;vertical-align:1px}
.dkv{margin:0;padding:6px 12px 12px;margin-bottom:8px;background:var(--surface-2);border-radius:var(--r-thumb);display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px 16px;animation:rise 180ms var(--ease-decelerate)}
.dkv > div{min-width:0}
.dkv .wide{grid-column:1/-1}
.dkv dt{font-size:12px;line-height:16px;color:var(--text-3)}
.dkv dd{margin:2px 0 0;font-size:13.5px;line-height:19px;color:var(--text);overflow-wrap:anywhere}
.list.has-g{--mcols:[g] 30px [main] minmax(0,1fr) [aside] auto [chev] 12px}
.dhead{display:none}
@container shell (min-width:768px){
  .drow{grid-template-columns:var(--dcols,var(--mcols));column-gap:12px;min-height:54px}
  .drow > .w{display:block;grid-row:1/span 2;font-size:13px;line-height:18px;color:var(--text-2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;justify-self:end;text-align:right;max-width:100%}
  .drow > .w1{grid-column:w1} .drow > .w2{grid-column:w2} .drow > .w3{grid-column:w3}
  .dkv{grid-template-columns:repeat(4,minmax(0,1fr))}
  .dhead{display:grid;grid-template-columns:var(--dcols,var(--mcols));column-gap:12px;align-items:end;padding:6px 0 8px;border-bottom:1px solid var(--line);font-size:12px;line-height:16px;font-weight:600;color:var(--text-3)}
  .dhead > *{grid-row:1}
  .dhead .h-main{grid-column:main} .dhead .h-w1{grid-column:w1;justify-self:end} .dhead .h-w2{grid-column:w2;justify-self:end} .dhead .h-w3{grid-column:w3;justify-self:end} .dhead .h-aside{grid-column:aside;justify-self:end}
  .list.trade{--dcols:[g] 30px [main] minmax(150px,1.5fr) [w1] minmax(76px,.6fr) [w2] minmax(92px,.7fr) [w3] minmax(84px,.6fr) [aside] minmax(120px,1fr) [chev] 12px}
  .list.exp{--dcols:[g] 30px [main] minmax(150px,1.5fr) [w1] minmax(100px,1fr) [w2] minmax(100px,1fr) [aside] minmax(112px,1fr) [chev] 12px}
  .list.pol{--dcols:[g] 30px [main] minmax(180px,1.8fr) [w1] minmax(96px,.9fr) [w2] minmax(104px,.8fr) [aside] minmax(110px,.9fr) [chev] 12px}
  .list.acct{--dcols:[g] 30px [main] minmax(160px,1.5fr) [w1] minmax(90px,.8fr) [w2] minmax(130px,1fr) [aside] minmax(120px,1fr) [chev] 12px}
}
.dhead button{font:inherit;color:inherit;cursor:default}
.has-js .dhead button{cursor:pointer}
.dhead [aria-sort="ascending"] button::after{content:" ↑"} .dhead [aria-sort="descending"] button::after{content:" ↓"}

/* 分组头（含成员可折叠分组） */
.grp{display:flex;justify-content:space-between;align-items:baseline;gap:8px;min-height:34px;padding:10px 0 6px;font-size:13px;line-height:18px;font-weight:600;color:var(--text-2);border-bottom:1px solid var(--line)}
.grp .r{font-weight:500;color:var(--text-3);white-space:nowrap}
.grp.sticky{position:sticky;top:calc(var(--nav-h) + var(--filter-h));z-index:2;background:var(--surface)}
.member-fold{border-bottom:1px solid var(--line)}
.member-fold:last-child{border-bottom:0}
.member-fold > summary{list-style:none;display:flex;justify-content:space-between;align-items:center;gap:8px;min-height:44px;padding:8px 0;font-size:14px;font-weight:600;color:var(--text);cursor:pointer}
.member-fold > summary::-webkit-details-marker{display:none}
.member-fold > summary .r{font-size:var(--fs-meta);font-weight:500;color:var(--text-2);margin-left:auto}
.member-fold > summary::after{content:"";width:6px;height:6px;border-right:1.4px solid var(--text-3);border-bottom:1.4px solid var(--text-3);transform:rotate(45deg);margin-left:8px;transition:transform 180ms var(--ease-standard)}
.member-fold[open] > summary::after{transform:rotate(225deg)}

/* 排序条 */
.sortbar{display:none;align-items:center;gap:6px;margin:2px 0 4px;font-size:12px;color:var(--text-3);flex-wrap:wrap}
.has-js .sortbar,.has-js .sort-select{display:flex}
.sortbar button{font-size:12px;line-height:17px;padding:5px 9px;border-radius:999px;color:var(--text-2);border:1px solid transparent;white-space:nowrap;transition:background-color 140ms var(--ease-standard),border-color 140ms var(--ease-standard)}
.sortbar button[aria-pressed="true"]{border-color:var(--line-2);color:var(--accent);font-weight:600;background:var(--accent-soft)}
.sortbar button[data-dir="asc"]::after{content:" ↑"} .sortbar button[data-dir="desc"]::after{content:" ↓"}
.sort-select{display:none;position:relative;align-items:center;font-size:12px;color:var(--text-2);white-space:nowrap;cursor:pointer;padding:4px 6px}
.sort-select select{position:absolute;inset:0;opacity:0;width:100%;cursor:pointer}
.has-js .block-head .sortbar{margin-left:auto}
.more{display:block;width:100%;text-align:center;font-size:13px;line-height:18px;color:var(--accent);padding:12px 0 10px;border-top:1px solid var(--line);font-weight:500;transition:background-color 140ms var(--ease-standard)}
.more:hover{background:var(--surface-2)}

/* =====================================================================
   8. 100 格配置方阵 + 图例 + 市场条
   ===================================================================== */
.alloc{display:grid;gap:14px;margin:8px 0 10px}
.waffle{display:grid;grid-template-rows:repeat(4,auto);grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);gap:3px}
.waffle i{display:block;aspect-ratio:1;border-radius:var(--r-cell)}
.wleg{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));column-gap:16px}
.wleg > div{display:grid;grid-template-columns:8px minmax(0,1fr) auto;column-gap:8px;align-items:center;min-height:38px;border-bottom:1px solid var(--line)}
.wleg i{width:8px;height:8px;border-radius:2px}
.wleg .n{font-size:13px;line-height:18px;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wleg .n small{display:block;font-size:12px;line-height:15px;color:var(--text-3)}
.wleg .p{font-size:17px;font-weight:var(--w-stat);letter-spacing:-.025em;line-height:1}
.wleg .p small{font-size:12px;color:var(--text-2);margin-left:1px}
.wleg .amt{display:none}
.mstrip{border-top:1px solid var(--line);padding:10px 0 6px}
.mstrip .lbl{display:flex;justify-content:space-between;font-size:var(--fs-meta);color:var(--text-2);margin-bottom:7px}
.bar{display:flex;height:7px;border-radius:3.5px;overflow:hidden;gap:2px}
.bar i{display:block;height:100%}
.mstrip ul{list-style:none;margin:8px 0 0;padding:0;display:flex;flex-wrap:wrap;gap:6px 16px;font-size:var(--fs-meta);color:var(--text-2)}
.mstrip li b{font-weight:500;color:var(--text);margin-left:4px}
.mstrip li i{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:5px;vertical-align:0}
@container shell (min-width:768px){
  .alloc{grid-template-columns:236px minmax(0,1fr);gap:28px;align-items:start}
  .waffle{grid-template-rows:repeat(10,auto)}
  .wleg{grid-template-columns:minmax(0,1fr)}
  .wleg > div{grid-template-columns:8px minmax(0,1fr) auto 116px;min-height:38px}
  .wleg .n small{display:none}
  .wleg .amt{display:block!important;text-align:right;font-size:13px;color:var(--text-2)}
}

/* =====================================================================
   9. 全家保障矩阵（保险减法核心组件）
   ===================================================================== */
.cov-matrix-wrap{overflow-x:auto;-webkit-overflow-scrolling:touch;margin:6px 0 12px}
.cov-matrix{width:100%;border-collapse:collapse;font-size:13px}
.cov-matrix th,.cov-matrix td{padding:9px 6px;border-bottom:1px solid var(--line);text-align:center;white-space:nowrap}
.cov-matrix th{font-size:12px;font-weight:600;color:var(--text-3)}
.cov-matrix th:first-child,.cov-matrix td:first-child{text-align:left;padding-left:0;font-weight:600;color:var(--text)}
.cov-matrix td:last-child,.cov-matrix th:last-child{text-align:right;padding-right:0}
.cov-ok{color:var(--accent);font-weight:600}
.cov-base{color:var(--text-2)}
.cov-gap{color:var(--warn);font-weight:600}
.cov-none{color:var(--text-3)}
.policy-alert-box{margin:0 0 12px;padding:10px 12px;border-radius:var(--r-well);background:var(--warn-soft);font-size:13px;line-height:19px;color:var(--text)}
.policy-alert-box strong{color:var(--warn)}
.policy-alert-box ul{margin:6px 0 0;padding:0;list-style:none;display:grid;gap:4px}

/* =====================================================================
   10. 资产负债 & 收支
   ===================================================================== */
.bs-top{margin-bottom:10px}
.bs-hero{padding:4px 0 12px}
.bs-hero .lbl{font-size:var(--fs-meta);color:var(--text-2);font-weight:500}
.bs-hero .big{font-size:clamp(32px,9.2cqi,46px);font-weight:var(--w-display);letter-spacing:-.04em;line-height:1;margin-top:8px}
.bs-hero .big .cur{font-size:.44em;color:var(--text-2);font-weight:400;margin-right:.12em;letter-spacing:0;vertical-align:.52em}
.bs-eq{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));border-top:1px solid var(--line);border-bottom:1px solid var(--line);margin-top:4px}
.bs-eq > div{padding:11px 0 11px 10px;min-width:0}
.bs-eq > div:first-child{padding-left:0}
.bs-eq > div + div{border-left:1px solid var(--line)}
.bs-eq .k{font-size:12px;color:var(--text-2);white-space:nowrap}
.bs-eq .v{font-size:clamp(15px,4.3cqi,20px);font-weight:var(--w-stat);letter-spacing:-.025em;margin-top:4px;white-space:nowrap}
.bs-eq .s{font-size:12px;color:var(--text-3);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.section-bar{margin:12px 0 4px}
.section-bar .row{display:grid;grid-template-columns:44px minmax(0,1fr);align-items:center;gap:10px;font-size:12px;color:var(--text-3);margin-top:6px}
.section-bar .track{height:10px;display:flex;gap:2px}
.section-bar .track i{display:block;height:100%;border-radius:2px}
.hatch{background:repeating-linear-gradient(135deg,var(--hatch) 0 1px,transparent 1px 5px);box-shadow:inset 0 0 0 1px var(--hatch)}
.section-bar .legend{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:12px;color:var(--text-2);margin-top:8px;padding-left:54px}
.section-bar .legend i{display:inline-block;width:10px;height:8px;border-radius:2px;margin-right:5px;vertical-align:0}
@container shell (min-width:768px){.bs-top{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.3fr);gap:32px;align-items:end}.bs-hero{padding-bottom:4px}}

.mrow .drow{--mcols:[g] 66px [main] minmax(0,1fr) [aside] auto [chev] 12px}
.mrow .g{background:transparent!important;color:var(--text)!important;font-size:13.5px!important;font-weight:600!important;width:auto!important;justify-self:start}
.mbars{grid-column:main;grid-row:1/span 2;display:grid;gap:4px;align-self:center;min-width:0}
.mbars span{display:block;height:6px;border-radius:3px}
.mbars .in{background:var(--accent)}
.mbars .ex{background:var(--line-3)}
.mleg{display:flex;gap:16px;font-size:12px;color:var(--text-3);margin:2px 0 6px}
.mleg i{display:inline-block;width:10px;height:6px;border-radius:3px;margin-right:5px;vertical-align:1px}
.cat{display:grid;grid-template-columns:minmax(0,7.5em) minmax(0,1fr) auto 3.8em;align-items:center;column-gap:10px;min-height:38px;border-bottom:1px solid var(--line);font-size:13.5px}
.cat:last-child{border-bottom:0}
.cat .n{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cat .trk{height:5px;border-radius:2.5px;background:var(--track);overflow:hidden}
.cat .trk i{display:block;height:100%;background:var(--accent);border-radius:2.5px}
.cat .a{font-weight:500;white-space:nowrap}
.cat .p{white-space:nowrap;font-size:12px;color:var(--text-3);text-align:right}

/* =====================================================================
   11. 筛选条（sticky，单行） & 折叠外展
   ===================================================================== */
.filter-bar{position:sticky;top:var(--nav-h);z-index:3;background:var(--surface);display:flex;align-items:center;gap:8px;height:var(--filter-h);margin:0 -16px;padding:0 16px;border-bottom:1px solid var(--line);flex-wrap:nowrap}
.fseg{display:inline-flex;background:var(--track);border-radius:9px;padding:2px;flex:none}
.fseg button{font-size:12.5px;line-height:17px;padding:6px 10px;border-radius:7px;color:var(--text-2);font-weight:500;white-space:nowrap}
.fseg button[aria-pressed="true"]{background:var(--thumb);color:var(--text);box-shadow:var(--shadow-thumb);font-weight:600}
.fchip{position:relative;flex:0 1 auto;min-width:0;display:inline-flex;align-items:center;gap:4px;height:34px;padding:0 10px;border:1px solid var(--line-2);border-radius:9px;font-size:12.5px;color:var(--text-2);white-space:nowrap}
.fchip::after{content:"";width:5px;height:5px;border-right:1.3px solid currentColor;border-bottom:1.3px solid currentColor;transform:rotate(45deg) translateY(-2px);margin-left:2px;flex:none}
.fchip.on{color:var(--text);border-color:var(--line-3);font-weight:600}
.fchip span{min-width:0;overflow:hidden;text-overflow:ellipsis}
.fchip select{position:absolute;inset:0;opacity:0;font-size:16px;cursor:pointer;width:100%}
.fsearch{flex:none;width:34px;height:34px;border-radius:9px;border:1px solid var(--line-2);display:grid;place-items:center;color:var(--text-2)}
.fsearch svg{width:15px;height:15px}
.filter-bar output{margin-left:auto;flex:none;font-size:12px;color:var(--text-3);white-space:nowrap}
.fsearch-row{display:none;padding:8px 0;border-bottom:1px solid var(--line)}
.fsearch-row.open{display:flex;gap:8px;position:sticky;top:calc(var(--nav-h) + var(--filter-h));background:var(--surface);z-index:4}
.fsearch-row.open ~ .list .grp.sticky{top:calc(var(--nav-h) + var(--filter-h) + 55px)}
.fsearch-row input{flex:1;min-width:0;height:38px;border:1px solid var(--line-2);border-radius:10px;background:var(--surface-2);color:var(--text);font:inherit;font-size:16px;padding:0 12px}
.fsearch-row button{font-size:13px;color:var(--text-2);padding:0 6px}
.filter-bar:has(+ .fsearch-row.open) .fsearch{background:var(--accent-soft);color:var(--accent)}
@container shell (min-width:768px){.filter-bar{margin:0 -22px;padding:0 22px}}
@container shell (max-width:420px){
  .filter-bar{gap:5px}
  .fseg button{padding-inline:8px}
  .fchip{padding-inline:8px}
  .fchip span{max-width:48px}
}

.xp{border-top:1px solid var(--line);margin:8px -16px 0;padding:0 16px}
.xp > summary{list-style:none;display:flex;justify-content:space-between;align-items:center;min-height:46px;font-size:13.5px;font-weight:500;cursor:pointer;color:var(--text-2)}
.xp > summary:hover{color:var(--text)}
.xp > summary::-webkit-details-marker{display:none}
.xp > summary::after{content:"";width:6px;height:6px;border-right:1.4px solid var(--text-3);border-bottom:1.4px solid var(--text-3);transform:rotate(45deg);margin:0 2px 3px 10px;transition:transform 180ms var(--ease-standard)}
.xp[open] > summary::after{transform:rotate(225deg);margin-bottom:-3px}
@container shell (min-width:768px){.xp{margin:10px -22px 0;padding:0 22px}}

/* =====================================================================
   12. 深度分析（核心图表 + 精简归因 + 折叠低频表）
   ===================================================================== */
.conc-row,.attr-row{display:grid;grid-template-columns:minmax(0,8.2em) minmax(0,1fr) auto;gap:10px;align-items:center;min-height:36px;font-size:13px}
.attr-row.is-bench{min-height:44px;padding:4px 0;border-bottom:1px solid var(--line)}
.attr-row.is-bench:last-child{border-bottom:0}
.attr-name-wrap{min-width:0}
.attr-name-wrap .conc-name{display:block}
.attr-ref-tag{display:block;font-size:12px;color:var(--text-3);line-height:15px}
.attr-amt-wrap{text-align:right;white-space:nowrap}
.attr-amt-wrap .attr-amt{display:block;font-weight:600;line-height:18px}
.attr-amt-wrap .attr-sub{display:block;font-size:12px;color:var(--text-3);line-height:16px}
.conc-name{white-space:nowrap;text-overflow:ellipsis;overflow:hidden}
.conc-track{background:var(--track);height:5px;border-radius:3px;overflow:hidden}
.conc-fill{height:100%;background:var(--accent);border-radius:3px}
.attr-track{position:relative;height:9px}
.attr-mid{position:absolute;left:50%;top:-2px;bottom:-2px;border-left:1px solid var(--line-2)}
.attr-bar{position:absolute;top:1px;bottom:1px;border-radius:2px}
.perf-kpis,.timing-strip,.stmt-mini-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px 12px;margin:8px 0 12px;padding:12px 0;border-block:1px solid var(--line)}
.perf-kpi,.timing-cell{min-width:0}
.perf-kpi-label,.perf-kpi-sub,.timing-lbl,.stmt-mini-k{font-size:12px;color:var(--text-2);line-height:17px}
.perf-kpi-val,.timing-val,.stmt-mini-v{font-size:clamp(18px,4.8cqi,22px);font-weight:600;letter-spacing:-.025em;margin:3px 0;white-space:nowrap}
.perf-kpi-line{font-size:12px;line-height:17px;color:var(--text-2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.perf-kpi-line.muted-line{color:var(--text-3)}
.chart-card{min-width:0;padding:10px 0}
.chart-title{font-size:14px;font-weight:600;margin:0}
.chart-sub{font-size:12px;color:var(--text-3);margin:3px 0 0;line-height:17px}
.chart-legend{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:12px;color:var(--text-2);margin:8px 0}
.chart-legend .dot{display:inline-block;width:8px;height:8px;margin-right:5px;border-radius:2px}
.perf-svg{display:block;width:100%;height:auto}
.svg-grid{stroke:var(--chart-grid);stroke-width:1}
.svg-axis{stroke:var(--line-2);stroke-width:1}
.svg-txt,.svg-val{fill:var(--text-3);font-size:12px}
.svg-val{font-weight:600}
.data-table{border-collapse:collapse;width:100%;font-size:13px}
.data-table :is(th,td){padding:9px 6px;text-align:start;border-bottom:1px solid var(--line)}
.data-table th{font-size:12px;color:var(--text-2);font-weight:600}
.table-wrap{overflow-x:auto;-webkit-overflow-scrolling:touch}
@container shell (min-width:1024px){
  .perf-charts,.split-two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:24px}
}

/* 通用列表项、专题、巡检底栏 */
.badge,.attn-pill{font-size:12px;white-space:nowrap;font-weight:600}
.badge-ok{color:var(--ok)}
.badge-info{color:var(--accent)}
.badge-danger{color:var(--danger)}
.badge-warn{color:var(--warn)}
.attn-item,.list-item,.quote-check > div{display:flex;align-items:baseline;gap:10px;justify-content:space-between;font-size:var(--fs-body);padding:9px 0;border-top:1px solid var(--line)}
.list-value{text-align:right;flex:none}
.market-check{font-size:13px;border-top:1px solid var(--line)}
.market-check > summary{padding:10px 0}
.market-check .badge{margin-left:8px}
.quote-check p{margin:0 0 8px}
.ledger-expand > summary,.home-note > summary{padding:12px 0;font-size:14px;font-weight:500}
.home-note + .home-note{border-top:1px solid var(--line)}
.home-note small{display:block;font-weight:400;margin-top:2px}
.home-note article{white-space:pre-wrap;font-size:14px;line-height:1.68;padding-bottom:14px;color:var(--text)}
.archive-links{display:flex;flex-wrap:wrap;gap:8px 16px;list-style:none;padding:0;font-size:13px}
.system-check-footer{margin:16px 12px 0;border:1px solid var(--line);border-radius:var(--r-card);background:var(--surface);padding:4px 16px}
.system-check-footer > summary{list-style:none;display:flex;justify-content:space-between;align-items:center;min-height:46px;font-size:13.5px;font-weight:500;color:var(--text-2);cursor:pointer}
.system-check-footer > summary::-webkit-details-marker{display:none}
.system-check-footer > summary::after{content:"";width:6px;height:6px;border-right:1.4px solid var(--text-3);border-bottom:1.4px solid var(--text-3);transform:rotate(45deg);margin-left:8px;transition:transform 180ms var(--ease-standard)}
.system-check-footer[open] > summary::after{transform:rotate(225deg)}
@container shell (min-width:768px){.system-check-footer{margin:16px 28px 0;padding:4px 22px}}
.dashboard-footer{padding:18px 16px 28px;text-align:center;font-size:12px;color:var(--text-3);letter-spacing:.03em}
.inline-thread .shell{min-height:0}
.wk-plot .wk-anomaly{stroke:var(--danger)}

:root{--chart-a:var(--a-stock);--chart-b:var(--a-cash);--chart-c:var(--a-bond);--pos:var(--up);--neg:var(--down)}

@keyframes rise{from{opacity:0;transform:translateY(-4px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:reduce){
  *,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}
}
"""

EMPTY_CSS = """
.module-empty{display:grid;grid-template-columns:30px minmax(0,1fr) auto;align-items:center;gap:12px;padding:16px;border:1px dashed var(--pending-line);background:transparent;box-shadow:none}
.module-empty::before,.asset-gap::before{content:"+";display:grid;place-items:center;width:28px;height:28px;border:1px dashed var(--pending-line);border-radius:8px;color:var(--pending-text)}
.module-empty h2{font-size:15px;margin:0;font-weight:500}
.module-empty small{font-size:12px;color:var(--pending-text);margin-left:6px}
.module-empty p,.asset-gap small{display:block;font-size:12.5px;line-height:18px;margin:3px 0 0;color:var(--text-2)}
.asset-gaps{list-style:none;margin:0;padding:0}
.asset-gap{display:flex;gap:10px;align-items:center;padding:10px 0;border-bottom:1px dashed var(--pending-line);font-size:14px}
.asset-gap:last-child{border:0}
.copy-prompt{margin-left:auto;border:1px solid var(--line-2);border-radius:999px;padding:7px 12px;color:var(--accent);font-size:12.5px;white-space:nowrap}
.copy-prompt.copied{color:var(--ok)}
.manual-prompt{grid-column:1/-1}
"""

PERIOD_STMT_CSS = """
.shell{--nav-h:0px}
.statement{padding:12px}
.kpi-strip{grid-template-columns:repeat(2,minmax(0,1fr))}
.kpi-box{padding:14px;cursor:default}
.kpi-val{font-size:clamp(17px,4.5cqi,24px);font-weight:var(--w-stat);letter-spacing:-.025em;margin:6px 0}
.sub-tags{font-size:12px;color:var(--text-2);display:flex;gap:8px;flex-wrap:wrap;padding:6px 0}
@container shell (min-width:768px){
  .kpi-strip{grid-template-columns:repeat(4,minmax(0,1fr))}
  .statement{padding:16px 28px}
}
"""
