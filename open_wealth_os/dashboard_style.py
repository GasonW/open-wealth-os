"""Shared offline Nocturne / Daylight styles for the home and monthly reports."""

DASHBOARD_CSS = """
/* =====================================================================
   1. TOKENS — Daylight Architecture（亮）为 :root 默认；Nocturne（暗）在
      prefers-color-scheme: dark 且未强制 light 时，或 data-theme="dark" 时生效
   ===================================================================== */
:root{
  color-scheme:light;
  --page:#E6EAEF; --bg:#F3F5F8; --surface:#FFFFFF; --surface-2:#EEF2F6; --surface-3:#E4E9EF;
  --track:rgba(30,52,82,.065); --thumb:#FFFFFF;
  --line:rgba(24,40,64,.09); --line-2:rgba(24,40,64,.16); --line-3:rgba(24,40,64,.28);
  --text:#0F1620; --text-2:#435061; --text-3:#5F6B7C;
  --accent:#34527A; --accent-2:#233C5E; --accent-soft:rgba(52,82,122,.08); --on-accent:#FFFFFF;
  --up:#C4513F; --up-soft:rgba(196,81,63,.09); --down:#2E7D5B; --down-soft:rgba(46,125,91,.09);
  --ok:#2F7380; --warn:#9C6A1A; --warn-soft:rgba(156,106,26,.10); --danger:#B4432F; --danger-soft:rgba(180,67,47,.09);
  --pending-line:rgba(24,40,64,.22); --pending-text:#5F6B7C; --disabled:#C3CAD3;
  --focus:#34527A; --hatch:rgba(24,40,64,.30); --grid:rgba(52,82,122,.07);
  --chart-line:#34527A; --chart-area:rgba(52,82,122,.13); --chart-grid:rgba(24,40,64,.08); --chart-compare:#8FA6C2; --chart-ring:rgba(52,82,122,.28);
  --a-broad:#2B4F81; --a-stock:#1F3B63; --a-sector:#3D73A8; --a-bond:#7E6EA8; --a-cash:#4E8A84; --a-gold:#B5842A; --a-other:#6B7584;
  --mk-1:#1F3B63; --mk-2:#4E8A84; --mk-3:#B5842A; --mk-4:#7E6EA8;
  --shadow-card:0 1px 2px rgba(16,28,45,.04);
  --shadow-thumb:0 1px 2px rgba(16,28,45,.14),0 0 0 .5px rgba(16,28,45,.06);
  --w-display:300; --w-stat:400;

  --font:-apple-system,BlinkMacSystemFont,"SF Pro Text","SF Pro Display","Helvetica Neue","PingFang SC","Hiragino Sans GB","Microsoft YaHei",system-ui,sans-serif;
  --r-card:18px; --r-well:12px; --r-seg:11px; --r-thumb:8px; --r-chip:7px; --r-cell:2px;
  --nav-h:44px; --filter-h:50px;
  --ease:cubic-bezier(.22,1,.36,1);
}
@media (prefers-color-scheme:dark){
  :root:not([data-theme="light"]){
    color-scheme:dark;
    --page:#06080B; --bg:#0C1015; --surface:#121820; --surface-2:#1A212C; --surface-3:#222B38;
    --track:rgba(150,172,200,.08); --thumb:#252F3D;
    --line:rgba(150,172,200,.11); --line-2:rgba(150,172,200,.20); --line-3:rgba(150,172,200,.32);
    --text:#EBF0F6; --text-2:#A0AEBF; --text-3:#8290A3;
    --accent:#A8BFDB; --accent-2:#C9D8EA; --accent-soft:rgba(168,191,219,.10); --on-accent:#0C1015;
    --up:#EC8B7B; --up-soft:rgba(236,139,123,.12); --down:#71B697; --down-soft:rgba(113,182,151,.12);
    --ok:#86B5BD; --warn:#D9A95B; --warn-soft:rgba(217,169,91,.12); --danger:#E58373; --danger-soft:rgba(229,131,115,.12);
    --pending-line:rgba(150,172,200,.24); --pending-text:#8290A3; --disabled:#3A4452;
    --focus:#A8BFDB; --hatch:rgba(150,172,200,.38); --grid:rgba(150,172,200,.06);
    --chart-line:#A8BFDB; --chart-area:rgba(168,191,219,.16); --chart-grid:rgba(150,172,200,.10); --chart-compare:#6A83A3; --chart-ring:rgba(168,191,219,.35);
    --a-broad:#C6DCF5; --a-stock:#7CA9DF; --a-sector:#5584B8; --a-bond:#A394D1; --a-cash:#5DB3A6; --a-gold:#D6B06A; --a-other:#7D8A9C;
    --mk-1:#7CA9DF; --mk-2:#5DB3A6; --mk-3:#D6B06A; --mk-4:#A394D1;
    --shadow-card:none;
    --shadow-thumb:inset 0 1px 0 rgba(255,255,255,.06),0 1px 2px rgba(0,0,0,.45);
    --w-display:200; --w-stat:300;
  }
}
:root[data-theme="dark"]{
  color-scheme:dark;
  --page:#06080B; --bg:#0C1015; --surface:#121820; --surface-2:#1A212C; --surface-3:#222B38;
  --track:rgba(150,172,200,.08); --thumb:#252F3D;
  --line:rgba(150,172,200,.11); --line-2:rgba(150,172,200,.20); --line-3:rgba(150,172,200,.32);
  --text:#EBF0F6; --text-2:#A0AEBF; --text-3:#8290A3;
  --accent:#A8BFDB; --accent-2:#C9D8EA; --accent-soft:rgba(168,191,219,.10); --on-accent:#0C1015;
  --up:#EC8B7B; --up-soft:rgba(236,139,123,.12); --down:#71B697; --down-soft:rgba(113,182,151,.12);
  --ok:#86B5BD; --warn:#D9A95B; --warn-soft:rgba(217,169,91,.12); --danger:#E58373; --danger-soft:rgba(229,131,115,.12);
  --pending-line:rgba(150,172,200,.24); --pending-text:#8290A3; --disabled:#3A4452;
  --focus:#A8BFDB; --hatch:rgba(150,172,200,.38); --grid:rgba(150,172,200,.06);
  --chart-line:#A8BFDB; --chart-area:rgba(168,191,219,.16); --chart-grid:rgba(150,172,200,.10); --chart-compare:#6A83A3; --chart-ring:rgba(168,191,219,.35);
  --a-broad:#C6DCF5; --a-stock:#7CA9DF; --a-sector:#5584B8; --a-bond:#A394D1; --a-cash:#5DB3A6; --a-gold:#D6B06A; --a-other:#7D8A9C;
  --mk-1:#7CA9DF; --mk-2:#5DB3A6; --mk-3:#D6B06A; --mk-4:#A394D1;
  --shadow-card:none;
  --shadow-thumb:inset 0 1px 0 rgba(255,255,255,.06),0 1px 2px rgba(0,0,0,.45);
  --w-display:200; --w-stat:300;
}

/* =====================================================================
   2. BASE
   ===================================================================== */
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--page);color:var(--text);font:400 14px/1.45 var(--font);-webkit-font-smoothing:antialiased;font-variant-numeric:tabular-nums}
.num{font-variant-numeric:tabular-nums;font-feature-settings:"tnum" 1}
button{font:inherit;color:inherit;background:none;border:0;padding:0;cursor:pointer;-webkit-tap-highlight-color:transparent}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
:focus-visible{outline:2px solid var(--focus);outline-offset:2px;border-radius:6px}
.up{color:var(--up)} .down{color:var(--down)} .muted{color:var(--text-2)} .faint{color:var(--text-3)} .warn{color:var(--warn)}
.state-radio{position:fixed;top:0;left:0;opacity:0;width:1px;height:1px;margin:0;pointer-events:none}
[hidden]{display:none!important}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}

/* stage = 桌面外围；建筑网格只出现在 shell 之外 */
.stage{background-color:var(--page);background-image:linear-gradient(var(--grid) 1px,transparent 1px),linear-gradient(90deg,var(--grid) 1px,transparent 1px);background-size:48px 48px;background-position:-1px -1px}
.shell{container:shell / inline-size;max-width:1180px;margin:0 auto;background:var(--bg);min-height:100vh;padding:0 0 8px}
@media (min-width:1200px){.shell{border-left:1px solid var(--line);border-right:1px solid var(--line)}}
/* =====================================================================
   3. MASTHEAD / 分段控件
   ===================================================================== */
.masthead{padding:18px 16px 4px;display:grid;gap:12px}
.mh-row{display:flex;align-items:center;justify-content:space-between;gap:12px}
.mh-title h1{margin:0;font-size:19px;line-height:24px;font-weight:600;letter-spacing:-.01em}
.mh-sub{margin:2px 0 0;font-size:11.5px;line-height:16px;color:var(--text-2)}
.mh-tools{display:flex;gap:6px;align-items:center}
.icon-btn{height:32px;width:32px;padding:0;display:inline-flex;align-items:center;justify-content:center;gap:6px;border-radius:9px;border:1px solid var(--line-2);color:var(--text-2);font-size:11.5px;font-weight:500}
.icon-btn:hover{color:var(--text);background:var(--surface-2)}
.icon-btn svg{width:15px;height:15px}
.icon-btn .i-sun{display:none}
:root[data-theme="dark"] .icon-btn .i-sun{display:block} :root[data-theme="dark"] .icon-btn .i-moon{display:none}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .icon-btn .i-sun{display:block}:root:not([data-theme="light"]) .icon-btn .i-moon{display:none}}
.toolbar{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
.seg{display:inline-flex;background:var(--track);border-radius:var(--r-seg);padding:3px;gap:2px}
.seg label{padding:5px 12px;border-radius:var(--r-thumb);font-size:12.5px;line-height:18px;font-weight:500;color:var(--text-2);cursor:pointer;user-select:none;white-space:nowrap;transition:background-color 160ms var(--ease),color 160ms var(--ease)}
.seg.sm label{padding:4px 10px;font-size:11.5px;line-height:16px}
.seg label:hover{color:var(--text)}
@container shell (min-width:768px){
  .masthead{align-items:end;padding:28px 28px 6px}
  .mh-title h1{font-size:24px;line-height:30px;letter-spacing:-.02em}
  .mh-sub{font-size:12.5px}
  .masthead .toolbar{justify-content:flex-end}
}

.panel,.scope,.fbscope,.v-orig{display:none}
#ccy-orig:checked ~ .shell .v-orig{display:inline} #ccy-orig:checked ~ .shell .v-cny{display:none}
/* =====================================================================
   4. KPI（4 张：Hero + 3 Tile）与抽屉
   ===================================================================== */
.kpi-strip{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;padding:12px 12px 0}
.kpi-box{display:block;min-width:0;background:var(--surface);border:1px solid var(--line);border-radius:16px;box-shadow:var(--shadow-card);cursor:pointer;user-select:none;-webkit-tap-highlight-color:transparent;transition:border-color 160ms var(--ease)}
.kpi-box:hover{border-color:var(--line-3)}
.kpi-clickable:first-child{grid-column:1/-1;padding:16px 16px 10px;border-radius:var(--r-card)}
.kpi-clickable:not(:first-child){padding:11px 11px 12px;min-width:0}
.kpi-head-row{display:flex;justify-content:space-between;align-items:center;gap:6px}
.kpi-label{font-size:11.5px;line-height:16px;color:var(--text-2);font-weight:500;display:flex;align-items:center;gap:7px;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.kpi-clickable:first-child .kpi-label::before{content:"";width:6px;height:6px;border-radius:2px;background:var(--accent);flex:none}
.kpi-hint{font-size:10.5px;color:var(--text-3);white-space:nowrap}
.kpi-hint::after{content:" ▾";font-size:9px}
.k-big{font-size:clamp(36px,11cqi,56px);font-weight:var(--w-display);letter-spacing:-.045em;line-height:1;margin-top:10px;display:flex;align-items:flex-start}
.k-big .cur{font-size:.42em;font-weight:300;color:var(--text-2);margin:.2em .14em 0 0;letter-spacing:0}
.kpi-foot{font-size:11.5px;line-height:16px;color:var(--text-2)}
.k-spark{display:block;width:100%;height:40px;margin-top:8px}
.kpi-clickable:not(:first-child) .kpi-val{font-size:clamp(14px,4.15cqi,22px);font-weight:var(--w-stat);letter-spacing:-.025em;line-height:1.2;margin-top:7px;white-space:nowrap}
.kpi-clickable:not(:first-child) .kpi-foot{font-size:10.5px;line-height:14px;color:var(--text-3);margin-top:4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.kpi-clickable:not(:first-child) .kpi-hint{display:none}
@container shell (min-width:768px){
  .kpi-strip{grid-template-columns:minmax(0,1.55fr) repeat(3,minmax(0,1fr));gap:12px;padding:16px 28px 0}
  .kpi-clickable:first-child{grid-column:auto;grid-row:span 1}
  .kpi-clickable:not(:first-child){padding:16px}
  .kpi-clickable:not(:first-child) .kpi-hint{display:inline}
  .kpi-clickable:not(:first-child) .kpi-val{font-size:24px;margin-top:12px}
  .kpi-clickable:not(:first-child) .kpi-foot{font-size:11.5px;white-space:normal;margin-top:8px;line-height:16px;color:var(--text-2)}
  .k-big{font-size:44px}
}
/* drawer = L1 平级卡片，不嵌套进 KPI */
.kpi-drawer{display:none;margin:8px 12px 0;padding:14px 14px 12px;background:var(--surface);border:1px solid var(--line-2);border-radius:var(--r-card);box-shadow:var(--shadow-card);animation:rise 200ms var(--ease)}
.kpi-drawer-head{display:flex;justify-content:space-between;align-items:center;gap:8px;padding-bottom:10px;border-bottom:1px solid var(--line)}
.kpi-drawer-head h3{margin:0;font-size:14px;line-height:20px;font-weight:600}
.kpi-close{font-size:11.5px;color:var(--text-2);padding:4px 10px;border-radius:999px;border:1px solid var(--line-2);cursor:pointer}
.kpi-rows{display:grid;margin-top:4px}
.kpi-row{display:flex;justify-content:space-between;align-items:baseline;gap:12px;font-size:13px;line-height:18px;padding:7px 0}
.kpi-row > span:first-child{min-width:0}
.kpi-row-val{font-weight:500;white-space:nowrap}
.kpi-row-sub{font-size:12px;color:var(--text-2);padding:4px 0 4px 12px}
.kpi-row-total{border-top:1px solid var(--line);margin-top:4px;padding-top:10px;font-weight:600;font-size:14px}
.kpi-drawer-note{margin:8px 0 0;font-size:11.5px;line-height:17px;color:var(--text-3)}
@container shell (min-width:768px){.kpi-drawer{margin:12px 28px 0;padding:18px 20px 16px}.dr-body{display:grid;grid-template-columns:minmax(0,1.2fr) minmax(0,1fr);gap:28px;align-items:start}}

/* 状态条（attention / market check 合并为一行） */
.status{margin:10px 12px 0;border:1px solid var(--line);border-radius:12px;background:var(--surface);padding:0 12px}
.status > summary{list-style:none;display:flex;align-items:center;justify-content:space-between;gap:8px;min-height:38px;font-size:12.5px;font-weight:500;cursor:pointer}
.status > summary::-webkit-details-marker{display:none}
.status .dot{width:6px;height:6px;border-radius:50%;background:var(--ok);flex:none}
.status .txt{display:flex;align-items:center;gap:8px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.status ul{list-style:none;margin:0;padding:4px 0 8px;border-top:1px solid var(--line)}
.status li{font-size:12px;line-height:17px;color:var(--text-2);padding:6px 0}
@container shell (min-width:768px){.status{margin:12px 28px 0}}

/* 五栏导航（sticky） */
.nav-tabs{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));padding:0 12px;background:var(--bg);border-bottom:1px solid var(--line)}
.tab-item{position:relative;text-align:center;height:var(--nav-h);line-height:var(--nav-h);font-size:14px;font-weight:500;color:var(--text-3);cursor:pointer;user-select:none;white-space:nowrap;transition:color 160ms var(--ease)}
.tab-item:hover{color:var(--text-2)}
.tab-item::after{content:"";position:absolute;left:28%;right:28%;bottom:-1px;height:2px;border-radius:2px;background:var(--accent);opacity:0;transition:opacity 160ms var(--ease)}
@container shell (min-width:768px){.nav-tabs{display:flex;gap:8px;padding:0 28px}.tab-item{padding:0 14px}.tab-item::after{left:14px;right:14px}}

/* =====================================================================
   5. CARD（L1）· 反套娃：card 内只允许 行 / 发丝线 / well(仅控件)
   ===================================================================== */
.panel{padding:12px 12px 0}
.panel-block{background:var(--surface);border:1px solid var(--line);border-radius:var(--r-card);box-shadow:var(--shadow-card);padding:14px 14px 4px;margin-bottom:12px}
.block-head{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px 10px;min-height:28px;margin-bottom:4px}
.block-head .block-title-wrap{display:flex;align-items:baseline;gap:8px;min-width:0}
.block-head h2{margin:0;font-size:15px;line-height:20px;font-weight:600;letter-spacing:-.005em;white-space:nowrap}
.block-head .block-meta{font-size:12px;color:var(--text-2);font-weight:500;white-space:nowrap}
.info-btn{font-size:11px;color:var(--text-3);cursor:pointer;white-space:nowrap}
.info-btn::before{content:"ⓘ ";opacity:.8}
.tip-toggle:checked ~ .info-tip-body{display:block}
.info-tip-body{display:none;margin:2px 0 10px;font-size:11.5px;line-height:17px;color:var(--text-2);padding:8px 10px;border-left:2px solid var(--line-2)}
.sub-h{margin:14px 0 2px;font-size:11px;line-height:14px;font-weight:600;letter-spacing:.06em;color:var(--text-3);text-transform:uppercase}
.panel-block > .sub-h:first-of-type{margin-top:6px}
.note{font-size:11.5px;line-height:17px;color:var(--text-3);margin:6px 0 10px}
@container shell (min-width:768px){.panel{padding:16px 28px 0}.panel-block{padding:18px 20px 8px;margin-bottom:16px}.block-head h2{font-size:16px}}
@container shell (min-width:1024px){.cols-2{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px;align-items:start}.cols-2 > .panel-block{margin-bottom:16px}}

/* =====================================================================
   6. DENSE ROW（双行紧凑行）——全站列表唯一行组件
   ===================================================================== */
.list{margin:2px 0 6px}
.dx{box-shadow:inset 0 -1px var(--line)}
.dx:last-child{box-shadow:none}
.dx > summary{display:block;list-style:none;cursor:pointer;-webkit-tap-highlight-color:transparent}
.dx > summary::-webkit-details-marker{display:none}
.dx > summary:focus-visible{outline-offset:-2px}
.drow{display:grid;grid-template-columns:var(--mcols,[main] minmax(0,1fr) [aside] auto [chev] 10px);grid-template-rows:auto auto;column-gap:12px;row-gap:1px;align-items:center;min-height:52px;padding:7px 0}
.drow > .g{grid-column:g;grid-row:1/span 2;width:28px;height:28px;border-radius:8px;background:var(--surface-2);display:grid;place-items:center;font-size:11px;font-weight:600;color:var(--accent);letter-spacing:.02em}
.drow > .t{grid-column:main;grid-row:1;font-size:14px;line-height:20px;font-weight:500;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.drow > .m{grid-column:main;grid-row:2;font-size:11.5px;line-height:16px;color:var(--text-2);min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.drow > .v{grid-column:aside;grid-row:1;justify-self:end;font-size:14.5px;line-height:20px;font-weight:500;letter-spacing:-.01em;white-space:nowrap}
.drow > .v small{line-height:1;font-size:10.5px;color:var(--text-3);font-weight:500;margin-left:3px;letter-spacing:.02em}
.drow > .s{grid-column:aside;grid-row:2;justify-self:end;font-size:11.5px;line-height:16px;color:var(--text-2);white-space:nowrap}
.drow > .sp{grid-column:sp;grid-row:1/span 2;width:44px;height:16px;align-self:center}
.drow > .w{display:none}
.drow > .chev{grid-column:chev;grid-row:1/span 2;width:10px;height:10px;align-self:center;color:var(--text-3);transition:transform 160ms var(--ease)}
.drow > .chev::before{content:"";display:block;width:6px;height:6px;margin:1px auto 0;border-right:1.25px solid currentColor;border-bottom:1.25px solid currentColor;transform:rotate(45deg)}
.dx[open] .chev{transform:rotate(180deg)}
.chip-s{display:inline-block;font-size:10px;line-height:14px;padding:0 5px;border-radius:5px;border:1px solid var(--line-2);color:var(--text-2);margin-left:6px;vertical-align:1px;font-weight:500}
.chip-s.info{border-color:transparent;background:var(--accent-soft);color:var(--accent)}
.vdot{display:inline-block;width:5px;height:5px;border-radius:50%;background:var(--warn);margin-right:5px;vertical-align:1px}
.dkv{margin:0;padding:2px 0 12px var(--kv-indent,0);display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px 16px;animation:rise 180ms var(--ease)}
.dkv > div{min-width:0}
.dkv .wide{grid-column:1/-1}
.dkv dt{font-size:11px;line-height:14px;color:var(--text-3)}
.dkv dd{margin:1px 0 0;font-size:12.5px;line-height:18px;color:var(--text);overflow-wrap:anywhere}
.list.has-g{--mcols:[g] 28px [main] minmax(0,1fr) [aside] auto [chev] 10px;--kv-indent:40px}
.list.hold{--mcols:[g] 28px [main] minmax(0,1fr) [sp] 40px [aside] auto [chev] 10px;--kv-indent:40px}
.list.hold .drow{column-gap:10px}
@container shell (max-width:767px){
 .list.hold .drow:not(:has(.sp)){--mcols:[g] 28px [main] minmax(0,1fr) [aside] auto [chev] 10px}
}
.dhead{display:none}
@container shell (max-width:359px){.list.hold{--mcols:[g] 28px [main] minmax(0,1fr) [aside] auto [chev] 10px}.drow > .sp{display:none}}
@container shell (min-width:768px){
  .drow{grid-template-columns:var(--dcols,var(--mcols));column-gap:10px;min-height:52px}
  .drow > .w{display:block;grid-row:1/span 2;font-size:13px;line-height:18px;color:var(--text-2);white-space:nowrap;justify-self:end;text-align:right}
  .drow > .w1{grid-column:w1} .drow > .w2{grid-column:w2} .drow > .w3{grid-column:w3}
  .dkv{grid-template-columns:repeat(4,minmax(0,1fr))}
  .dhead{display:grid;grid-template-columns:var(--dcols,var(--mcols));column-gap:10px;align-items:end;padding:4px 0 8px;border-bottom:1px solid var(--line);font-size:11px;line-height:14px;font-weight:600;color:var(--text-3);letter-spacing:.04em}
  .dhead > *{grid-row:1}
  .dhead .h-main{grid-column:main} .dhead .h-w1{grid-column:w1;justify-self:end} .dhead .h-w2{grid-column:w2;justify-self:end} .dhead .h-w3{grid-column:w3;justify-self:end} .dhead .h-aside{grid-column:aside;justify-self:end} .dhead .h-sp{grid-column:sp}
  .list.hold{--dcols:[g] 28px [main] minmax(140px,1.5fr) [sp] 52px [w1] minmax(84px,.75fr) [w2] minmax(72px,.6fr) [w3] minmax(96px,.75fr) [aside] minmax(120px,1fr) [chev] 10px}
  .list.fund{--dcols:[g] 28px [main] minmax(140px,1.5fr) [w1] minmax(88px,.7fr) [w2] minmax(96px,.8fr) [aside] minmax(120px,1fr) [chev] 10px}
  .list.trade{--dcols:[g] 28px [main] minmax(140px,1.5fr) [w1] minmax(76px,.6fr) [w2] minmax(88px,.7fr) [w3] minmax(84px,.6fr) [aside] minmax(120px,1fr) [chev] 10px}
  .list.exp{--dcols:[g] 28px [main] minmax(140px,1.5fr) [w1] minmax(100px,1fr) [w2] minmax(100px,1fr) [aside] minmax(112px,1fr) [chev] 10px}
  .list.pol{--dcols:[g] 28px [main] minmax(140px,1.5fr) [w1] minmax(96px,1fr) [w2] minmax(96px,.8fr) [aside] minmax(120px,1fr) [chev] 10px}
  .list.acct{--dcols:[g] 28px [main] minmax(140px,1.5fr) [w1] minmax(96px,1fr) [w2] minmax(96px,.8fr) [aside] minmax(120px,1fr) [chev] 10px}
  .cols-2 .list .drow{grid-template-columns:var(--mcols);column-gap:12px}
  .cols-2 .list .drow > .w,.cols-2 .dhead{display:none}
  .cols-2 .list .dkv{grid-template-columns:repeat(2,minmax(0,1fr))}
}
.dhead button{font:inherit;color:inherit;letter-spacing:inherit}
.dhead [aria-sort="ascending"] button::after{content:" ↑"} .dhead [aria-sort="descending"] button::after{content:" ↓"}

/* 分组头（月份 / 账户 / 被保人 / 资产大类）——不是卡片，只是一条 28px 文字带 */
.grp{display:flex;justify-content:space-between;align-items:baseline;gap:8px;height:30px;padding-top:8px;font-size:11.5px;line-height:16px;font-weight:600;color:var(--text-2);border-bottom:1px solid var(--line)}
.grp .r{font-weight:500;color:var(--text-3);white-space:nowrap}
.grp.sticky{position:sticky;top:calc(var(--nav-h) + var(--filter-h));z-index:2;background:var(--surface)}


/* 排序条（移动端） */
.sortbar{display:none;align-items:center;gap:6px;margin:2px 0 2px;font-size:11px;color:var(--text-3);flex-wrap:wrap}
.sortbar button{font-size:11.5px;line-height:16px;padding:4px 9px;border-radius:999px;color:var(--text-2);border:1px solid transparent;white-space:nowrap}
.sortbar button[aria-pressed="true"]{border-color:var(--line-2);color:var(--text);font-weight:600}
.sortbar button[data-dir="asc"]::after{content:" ↑"} .sortbar button[data-dir="desc"]::after{content:" ↓"}

/* 更多 */
.more{display:block;width:100%;text-align:center;font-size:12px;line-height:16px;color:var(--text-2);padding:11px 0 10px;border-top:1px solid var(--line);font-weight:500}
.more:hover{color:var(--text)}


/* =====================================================================
   7. 100 格配置方阵 + 图例 + 市场条
   ===================================================================== */
.alloc{display:grid;gap:14px;margin:8px 0 10px}
.waffle{display:grid;grid-template-rows:repeat(4,auto);grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);gap:3px}
.waffle i{display:block;aspect-ratio:1;border-radius:var(--r-cell)}
.wleg{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));column-gap:16px}
.wleg > div{display:grid;grid-template-columns:8px minmax(0,1fr) auto;column-gap:8px;align-items:center;min-height:34px;border-bottom:1px solid var(--line)}
.wleg i{width:8px;height:8px;border-radius:2px}
.wleg .n{font-size:12.5px;line-height:16px;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wleg .n small{display:block;font-size:10.5px;line-height:13px;color:var(--text-3)}
.wleg .p{font-size:17px;font-weight:var(--w-stat);letter-spacing:-.03em;line-height:1}
.wleg .p small{font-size:10.5px;color:var(--text-2);margin-left:1px}
.mstrip{border-top:1px solid var(--line);padding-top:10px}
.mstrip .lbl{display:flex;justify-content:space-between;font-size:11.5px;color:var(--text-2);margin-bottom:7px}
.bar{display:flex;height:6px;border-radius:3px;overflow:hidden;gap:2px}
.bar i{display:block;height:100%}
.mstrip ul{list-style:none;margin:8px 0 0;padding:0;display:flex;flex-wrap:wrap;gap:4px 14px;font-size:11.5px;color:var(--text-2)}
.mstrip li b{font-weight:500;color:var(--text);margin-left:3px}
.mstrip li i{display:inline-block;width:7px;height:7px;border-radius:2px;margin-right:5px;vertical-align:0}
@container shell (min-width:768px){
  .alloc{grid-template-columns:240px minmax(0,1fr);gap:28px;align-items:start}
  .waffle{grid-template-rows:repeat(10,auto)}
  .wleg{grid-template-columns:minmax(0,1fr)}
  .wleg > div{grid-template-columns:8px minmax(0,1fr) auto 110px;min-height:36px}
  .wleg .amt{display:block!important;text-align:right;font-size:12.5px;color:var(--text-2)}
}
.wleg .amt{display:none}

/* =====================================================================
   8. 资产负债：等式 Hero + 剖面条（负债用建筑剖面斜线）
   ===================================================================== */
.bs-hero{padding:4px 0 12px}
.bs-hero .lbl{font-size:11.5px;color:var(--text-2);font-weight:500}
.bs-hero .big{font-size:clamp(32px,9.5cqi,48px);font-weight:var(--w-display);letter-spacing:-.045em;line-height:1;margin-top:8px}
.bs-hero .big .cur{font-size:.45em;color:var(--text-2);font-weight:300;margin-right:.12em;letter-spacing:0;vertical-align:.55em}
.bs-eq{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));border-top:1px solid var(--line);border-bottom:1px solid var(--line);margin-top:2px}
.bs-eq > div{padding:10px 0 10px 10px;min-width:0}
.bs-eq > div:first-child{padding-left:0}
.bs-eq > div + div{border-left:1px solid var(--line)}
.bs-eq .k{font-size:11px;color:var(--text-2);white-space:nowrap}
.bs-eq .v{font-size:clamp(14px,4.3cqi,20px);font-weight:var(--w-stat);letter-spacing:-.025em;margin-top:4px;white-space:nowrap}
.bs-eq .s{font-size:10.5px;color:var(--text-3);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.section-bar{margin:12px 0 4px}
.section-bar .row{display:grid;grid-template-columns:44px minmax(0,1fr);align-items:center;gap:10px;font-size:11px;color:var(--text-3);margin-top:6px}
.section-bar .track{height:10px;display:flex;gap:2px}
.section-bar .track i{display:block;height:100%;border-radius:2px}
.hatch{background:repeating-linear-gradient(135deg,var(--hatch) 0 1px,transparent 1px 5px);box-shadow:inset 0 0 0 1px var(--hatch)}
.section-bar .legend{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:11px;color:var(--text-2);margin-top:8px;padding-left:54px}
.section-bar .legend i{display:inline-block;width:10px;height:8px;border-radius:2px;margin-right:5px;vertical-align:0}
@container shell (min-width:768px){.bs-top{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.3fr);gap:32px;align-items:end}.bs-hero{padding-bottom:4px}}

/* =====================================================================
   9. 收支：月度条形行 + 分类占比行
   ===================================================================== */
.mrow .drow{--mcols:[g] 62px [main] minmax(0,1fr) [aside] auto [chev] 10px}
.mrow .g{background:transparent!important;color:var(--text)!important;font-size:13px!important;font-weight:600!important;width:auto!important;justify-self:start}
.mbars{grid-column:main;grid-row:1/span 2;display:grid;gap:3px;align-self:center}
.mbars span{display:block;height:5px;border-radius:3px}
.mbars .in{background:var(--accent)}
.mbars .ex{background:var(--line-3)}
.mleg{display:flex;gap:14px;font-size:11px;color:var(--text-3);margin:2px 0 4px}
.mleg i{display:inline-block;width:10px;height:5px;border-radius:3px;margin-right:5px;vertical-align:1px}
.cat{display:grid;grid-template-columns:minmax(0,7.5em) minmax(0,1fr) auto 3.7em;align-items:center;column-gap:10px;min-height:34px;border-bottom:1px solid var(--line);font-size:12.5px}
.cat:last-child{border-bottom:0}
.cat .n{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.cat .trk{height:4px;border-radius:2px;background:var(--track);overflow:hidden}
.cat .trk i{display:block;height:100%;background:var(--accent);border-radius:2px}
.cat .a{font-weight:500;white-space:nowrap}
.cat .p{white-space:nowrap;font-size:11px;color:var(--text-3);text-align:right}

/* =====================================================================
   10. 筛选条（sticky，单行）
   ===================================================================== */
.filter-bar{position:sticky;top:var(--nav-h);z-index:3;background:var(--surface);display:flex;align-items:center;gap:6px;height:var(--filter-h);margin:0 -14px;padding:0 14px;border-bottom:1px solid var(--line);flex-wrap:nowrap}
.fseg{display:inline-flex;background:var(--track);border-radius:9px;padding:2px;flex:none}
.fseg button{font-size:12px;line-height:16px;padding:5px 9px;border-radius:7px;color:var(--text-2);font-weight:500;white-space:nowrap}
.fseg button[aria-pressed="true"]{background:var(--thumb);color:var(--text);box-shadow:var(--shadow-thumb);font-weight:600}
.fchip{position:relative;flex:none;display:inline-flex;align-items:center;gap:4px;height:30px;padding:0 9px;border:1px solid var(--line-2);border-radius:9px;font-size:12px;color:var(--text-2);white-space:nowrap}
.fchip::after{content:"";width:5px;height:5px;border-right:1.25px solid currentColor;border-bottom:1.25px solid currentColor;transform:rotate(45deg) translateY(-2px);margin-left:2px}
.fchip.on{color:var(--text);border-color:var(--line-3);font-weight:600}
.fchip select{position:absolute;inset:0;opacity:0;font-size:16px;cursor:pointer;width:100%}
.fsearch{flex:none;width:30px;height:30px;border-radius:9px;border:1px solid var(--line-2);display:grid;place-items:center;color:var(--text-2)}
.fsearch svg{width:14px;height:14px}
.filter-bar output{margin-left:auto;flex:none;font-size:11px;color:var(--text-3);padding-left:6px;white-space:nowrap}
.fsearch-row{display:none;padding:8px 0;border-bottom:1px solid var(--line)}
.fsearch-row.open{display:flex;gap:8px}
.fsearch-row input{flex:1;min-width:0;height:36px;border:1px solid var(--line-2);border-radius:10px;background:var(--surface-2);color:var(--text);font:inherit;font-size:16px;padding:0 10px}
.fsearch-row button{font-size:12.5px;color:var(--text-2);padding:0 4px}
@container shell (min-width:768px){.filter-bar{margin:0 -20px;padding:0 20px}}

/* 深度分析（details 外展，不套卡） */
.xp{border-top:1px solid var(--line);margin:0 -14px;padding:0 14px}
.xp > summary{list-style:none;display:flex;justify-content:space-between;align-items:center;min-height:46px;font-size:13px;font-weight:500;cursor:pointer;color:var(--text)}
.xp > summary::-webkit-details-marker{display:none}
.xp > summary .r{font-size:11.5px;color:var(--text-3);font-weight:400}
.xp > summary::after{content:"";width:6px;height:6px;border-right:1.25px solid var(--text-3);border-bottom:1.25px solid var(--text-3);transform:rotate(45deg);margin:0 2px 3px 10px;transition:transform 160ms var(--ease)}
.xp[open] > summary::after{transform:rotate(225deg);margin-bottom:-3px}
@container shell (min-width:768px){.xp{margin:0 -20px;padding:0 20px}}
.dashboard-footer{padding:18px 16px 24px;text-align:center;font-size:10.5px;color:var(--text-3);letter-spacing:.04em}

@keyframes rise{from{opacity:0;transform:translateY(-3px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:reduce){
  *,*::before,*::after{animation:none!important;transition:none!important;scroll-behavior:auto!important}
}
/* Household controls and supplementary reports */
:root{--chart-a:var(--a-stock);--chart-b:var(--a-cash);--chart-c:var(--a-bond);--pos:var(--up);--neg:var(--down)}
body{font-feature-settings:"tnum" 1;overflow-wrap:anywhere}
button,select,input{font-variant-numeric:tabular-nums}
summary{cursor:pointer}
nav{position:sticky;top:0;z-index:5;margin-top:12px}
.nav-tabs{height:var(--nav-h)}
.kpi-box p,.perf-kpi p,.timing-cell p{margin:0}
.kpi-box .kpi-val,.k-big{max-width:100%;overflow-wrap:anywhere}
.kpi-clickable:not(:first-child) .kpi-val{white-space:normal}
.kpi-drawer-head{margin-bottom:10px}
.kpi-clickable:first-child .kpi-foot{margin-top:9px}
.kpi-box .pending{margin-top:9px;color:var(--pending-text);font-size:15px!important;font-weight:400!important}
.seg{max-width:100%;flex-wrap:wrap}
.seg label{padding-inline:9px}
.seg[aria-label="计价币种"] label,.block-head .seg label{font-size:11.5px;padding:4px 9px;line-height:16px}
.mh-row,.block-title-wrap{min-width:0}
.mh-tools{flex:none}
.block-title-wrap{flex-wrap:wrap}
.block-head h2{white-space:normal}
h3{font-size:13px;font-weight:600;margin:12px 0 6px}
.tip-toggle:focus-visible ~ .block-head .info-btn,.fchip:focus-within{outline:2px solid var(--focus)}
.pos,.pill-hi{color:var(--up)}
.neg{color:var(--down)}
.notice-line,.asset-sub,.cell-note,.home-note small,.list-item-sub,.quote-check p,.quote-check time,.attn-why,.stmt-mini-s,.kpi-sub{font-size:11.5px;line-height:17px;color:var(--text-2)}
.notice-line{margin:8px 0 12px}
.badge,.attn-pill{font-size:11px;white-space:nowrap;font-weight:500}
.badge-ok{color:var(--ok)}
.badge-info{color:var(--accent)}
.badge-danger,.is-danger > summary{color:var(--danger)}
.badge-warn,.warn-text,.pill-md{color:var(--warn)}
.attn-item,.list-item,.quote-check > div{display:flex;align-items:baseline;gap:8px;justify-content:space-between;font-size:13px;padding:8px 0;border-top:1px solid var(--line)}
.list-value{text-align:right;flex:none}
.status > summary .txt{display:block;text-overflow:ellipsis}
.status > summary .dot{display:inline-block;margin-right:7px;vertical-align:2px}
.status.is-danger .dot{background:var(--danger)}
.status.needs-action .dot{background:var(--warn)}
.status[open] > summary .arrow{transform:rotate(180deg)}
.status .arrow{color:var(--text-3)}
.market-check{font-size:12px;border-top:1px solid var(--line)}
.market-check > summary{padding:9px 0}
.market-check .badge{margin-left:8px}
.quote-check p{margin:0 0 8px}
.mstrip{padding-bottom:10px}
.wleg .n small{overflow:hidden;text-overflow:ellipsis}
.wleg .amt{overflow-wrap:anywhere}
.ledger-expand > summary,.home-note > summary{padding:12px 0;font-size:13px;font-weight:500}
.panel > .ledger-expand{margin-bottom:12px;border-top:1px solid var(--line-2)}
.home-note + .home-note{border-top:1px solid var(--line)}
.home-note small{display:block;font-weight:400}
.home-note article{white-space:pre-wrap;font-size:13px;line-height:1.65;padding-bottom:14px}
.archive-links,.coverage-strip,.policy-alert-box ul{display:flex;flex-wrap:wrap;gap:6px 14px;list-style:none;padding:0;font-size:12px}
.coverage-strip li{display:flex;gap:6px}
.policy-alert-box{font-size:12px;color:var(--text-2)}
.bs-top{margin-bottom:10px}
.bs-eq .v,.drow > .s,.drow > .v,.drow > .w,.grp > span:first-child,.fchip span{min-width:0;max-width:100%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.drow > .s,.drow > .v{max-width:min(36cqi,100%)}
.drow .g{white-space:nowrap}
.drow:has(.mbars){grid-template-rows:20px 16px}
.drow .mbars{min-width:0}
.has-js .sortbar,.has-js .sort-select{display:flex}
.sort-select{display:none;position:relative;align-items:center;font-size:11.5px;color:var(--text-2);white-space:nowrap;cursor:pointer}
.sort-select select{position:absolute;inset:0;opacity:0;width:100%;cursor:pointer}
.sort-select:focus-within{outline:2px solid var(--focus)}
.sortbar{gap:4px}
.sortbar button{padding:4px 6px}
.sortbar button[aria-pressed="true"]{color:var(--accent)}
.dhead button{cursor:default}
.has-js .dhead button{cursor:pointer}
.pol .t{display:flex;align-items:center}
.pol .t > :first-child{overflow:hidden;text-overflow:ellipsis}
.pol .chip-s{flex:none}
.has-js .block-head .sortbar{margin-left:auto}
.block-head .sort-select > span{max-width:7em;overflow:hidden;text-overflow:ellipsis}
.sort-select + button{font-size:12px}
.wk-plot .wk-anomaly{stroke:var(--danger)}
.dr-body > :only-child{grid-column:1/-1}
#own-all:not(:checked) ~ .shell .dr-body{display:block}
.fchip{min-width:0;flex:0 1 auto}
.fchip::after{flex:none}
.fsearch-row.open{position:sticky;top:calc(var(--nav-h) + var(--filter-h));background:var(--surface);z-index:4}
.fsearch-row.open ~ .list .grp.sticky{top:calc(var(--nav-h) + var(--filter-h) + 53px)}
.filter-bar output{padding:0}
.filter-bar:has(+ .fsearch-row.open) .fsearch{background:var(--accent-soft);color:var(--accent)}
.drow:hover{box-shadow:inset 2px 0 var(--line-2)}
.inline-thread .shell{min-height:0}
.k-short{display:none}
@container shell (max-width:767px){
 .k-short{display:inline}
 .k-long{display:none}
}
@container shell (max-width:359px){
 .kpi-clickable:not(:first-child) .kpi-foot{font-size:10.5px}
 .kpi-clickable:not(:first-child) .kpi-val{letter-spacing:-.04em}
}

@container shell (max-width:420px){
 .filter-bar{gap:4px}
 .fseg button{padding-inline:7px}
 .fchip{padding-inline:7px}
 .fchip span{max-width:42px}
 .drow{column-gap:8px}
 .seg label{padding-inline:7px}
}
@container shell (max-width:359px){
 .fseg button{padding-inline:4px}
 .fchip{padding-inline:5px}
 .filter-bar output{font-size:10px}
 .kpi-clickable:not(:first-child){padding-inline:7px}
 .drow,.list.hold .drow{column-gap:6px}
 .drow > .s{max-width:39cqi}
 .wleg{column-gap:9px}
 .wleg > div{column-gap:5px}
 .wleg .p{font-size:14px}
}
@container shell (min-width:768px){
 .wleg .n small{display:none}
 .mh-tools{order:3}
 .mh-row{display:contents}
 .masthead{grid-template-columns:minmax(190px,1fr) auto auto}
 .masthead .toolbar{justify-content:end}
 .drow > .s,.drow > .v{max-width:100%}
 .cols-2 .list .drow > .s,.cols-2 .list .drow > .v{max-width:160px}
}
@container shell (min-width:768px) and (max-width:1000px){
 .kpi-clickable:not(:first-child){padding-inline:10px}
 .kpi-clickable:not(:first-child) .kpi-hint{display:none}
 .kpi-clickable:not(:first-child) .kpi-val{font-size:19px}
 .k-big{font-size:34px}
}
@container shell (min-width:1024px){
 #own-all:not(:checked) ~ .shell .cols-2:has(> [data-owner]){grid-template-columns:minmax(0,1fr)}
}

/* Analytics keep their axes and landmarks, with rules between sections. */
.conc-row,.attr-row{display:grid;grid-template-columns:minmax(0,7em) minmax(0,1fr) auto;gap:8px;align-items:center;min-height:30px;font-size:12px}
.conc-name{white-space:nowrap;text-overflow:ellipsis;overflow:hidden}
.conc-track{background:var(--track);height:4px}
.conc-fill{height:100%;background:var(--accent)}
.attr-track{position:relative;height:8px}
.attr-mid{position:absolute;left:50%;top:-2px;bottom:-2px;border-left:1px solid var(--line-2)}
.attr-bar{position:absolute;top:1px;bottom:1px;border-radius:2px}
.perf-kpis,.timing-strip,.stmt-mini-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(128px,100%),1fr));gap:12px;margin:10px 0;padding:12px 0;border-block:1px solid var(--line)}
.perf-kpi-label,.perf-kpi-sub,.timing-lbl,.stmt-mini-k{font-size:11.5px;color:var(--text-2)}
.perf-kpi-val,.timing-val,.stmt-mini-v{font-size:18px;font-weight:var(--w-stat);letter-spacing:-.02em}
.chart-card{min-width:0;padding:10px 0}
.chart-title{font-size:13px;font-weight:600;margin:0}
.chart-legend{display:flex;flex-wrap:wrap;gap:6px 12px;font-size:11.5px;color:var(--text-2);margin:8px 0}
.chart-legend .dot{display:inline-block;width:8px;height:8px;margin-right:5px;border-radius:2px}
.perf-svg{display:block;width:100%;height:auto}
.svg-grid{stroke:var(--chart-grid);stroke-width:1}
.svg-axis{stroke:var(--line-2);stroke-width:1}
.svg-txt,.svg-val{fill:var(--text-3);font-size:11px}
.svg-val{font-weight:600}
.data-table{border-collapse:collapse;width:100%;font-size:12px}
.data-table :is(th,td){padding:8px 4px;text-align:start;border-bottom:1px solid var(--line)}
.data-table th{font-size:11px;color:var(--text-2);font-weight:500}
@container shell (min-width:1024px){
 .perf-charts,.split-two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}
}
@container shell (max-width:767px){
 .data-table,.data-table tbody{display:block}
 .data-table thead{display:none}
 .data-table tr{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));padding:5px 0;border-top:1px solid var(--line)}
 .data-table td{display:block;border:none;padding:3px 4px}
 .data-table td:first-child{grid-column:1/-1}
 .data-table td::before{display:block;content:attr(data-label);color:var(--text-3);font-size:10.5px}
}
"""

EMPTY_CSS = """
.module-empty{display:grid;grid-template-columns:28px minmax(0,1fr) auto;align-items:center;gap:10px;padding:14px;border:1px dashed var(--pending-line);background:transparent;box-shadow:none}
.module-empty::before,.asset-gap::before{content:"+";display:grid;place-items:center;width:26px;height:26px;border:1px dashed var(--pending-line);border-radius:8px;color:var(--pending-text)}
.module-empty h2{font-size:14px;margin:0;font-weight:500}
.module-empty small{font-size:11px;color:var(--pending-text);margin-left:6px}
.module-empty p,.asset-gap small{display:block;font-size:11px;line-height:16px;margin:2px 0 0;color:var(--text-2)}
.asset-gaps{list-style:none;margin:0;padding:0}
.asset-gap{display:flex;gap:10px;align-items:center;padding:8px 0;border-bottom:1px dashed var(--pending-line);font-size:13px}
.asset-gap:last-child{border:0}
.copy-prompt{margin-left:auto;border:1px solid var(--line-2);border-radius:999px;padding:6px 9px;color:var(--accent);font-size:11.5px;white-space:nowrap}
.copy-prompt.copied{color:var(--ok)}
.manual-prompt{grid-column:1/-1}
"""

PERIOD_STMT_CSS = """
.shell{--nav-h:0px}
.statement{padding:12px}
.kpi-strip{grid-template-columns:repeat(2,minmax(0,1fr))}
.kpi-box{padding:12px;cursor:default}
.kpi-val{font-size:clamp(16px,4.4cqi,24px);font-weight:var(--w-stat);letter-spacing:-.025em;margin:5px 0}
.sub-tags{font-size:11px;color:var(--text-2);display:flex;gap:8px;flex-wrap:wrap;padding:6px 0}
@container shell (min-width:768px){
 .kpi-strip{grid-template-columns:repeat(4,minmax(0,1fr))}
 .statement{padding:16px 28px}
}
"""
