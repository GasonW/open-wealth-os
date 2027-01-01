"""Offline weekly chart. Native controls handle taps even in script-free previews."""
from __future__ import annotations

from html import escape


CSS = """
.weekly-trends {
  margin-bottom: 14px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--line);
  font-variant-numeric: tabular-nums;
}
.wk-card { max-width: 680px; margin: 0 auto; }
.wk-history > summary { cursor: pointer; color: var(--accent); font-size: var(--fs-body); padding: 8px 0 10px; font-weight: 500; }
.wk-history > p { font-size: var(--fs-meta); line-height: 1.6; color: var(--text-2); margin: 0 0 10px; }
.wk-history > p.wk-warning { color: var(--warn); }
.wk-title, .wk-price, .wk-line, .wk-tools, .wk-legend, .wk-shortcuts {
  display: flex; align-items: center; justify-content: space-between; gap: 6px 10px;
}
.wk-title { font-size: var(--fs-body); margin-bottom: 8px; }
.wk-title small, .wk-caption, .wk-price span, .wk-legend, .wk-info, .wk-shortcuts {
  font-size: var(--fs-meta); color: var(--text-2);
}
.wk-card label {
  cursor: pointer; -webkit-user-select: none; user-select: none; -webkit-tap-highlight-color: transparent;
}
.wk-drag, .wk-window, .wk-reading, .wk-multi, .wk-compare:checked ~ .wk-window .wk-solo { display: none; }
.has-js .wk-drag, .wk-compare:checked ~ .wk-window .wk-multi { display: inline; }
.wk-compare:checked ~ .wk-window .wk-legend .wk-multi { display: contents; }
.wk-tools { justify-content: start; flex-wrap: wrap; gap: 6px; }
.wk-tab, .wk-toggle, .wk-shortcuts label {
  padding: 7px 11px; border-radius: var(--r-thumb); font-size: var(--fs-meta); color: var(--text-2);
  line-height: 1.45; white-space: nowrap;
  transition: background-color 180ms var(--ease-standard), color 180ms var(--ease-standard), transform 90ms var(--ease-standard);
}
.wk-tab { background: var(--surface-2); }
.wk-tab:active, .wk-toggle:active, .wk-shortcuts label:active { transform: scale(0.98); }
.wk-toggle { order: 1; margin-left: auto; padding-inline: 8px; }
.wk-toggle::before { content: '＋'; }
.wk-compare:checked + .wk-toggle::before { content: '✓ '; }
.wk-tools > input:checked + label { background: var(--accent-soft); color: var(--accent); font-weight: 600; }
.wk-tools > input:focus-visible + label, .wk-pick:focus-visible + label {
  outline: 2px solid var(--accent); outline-offset: -2px;
}
.wk-range:checked + label + .wk-window {
  display: grid; grid-template-columns: minmax(0, 1fr); order: 2; width: 100%;
}
.wk-head { grid-area: 1 / 1; margin-top: 10px; }
.wk-price { flex-wrap: wrap; align-items: baseline; margin-bottom: 4px; }
.wk-price strong { font-size: clamp(20px, 5.5vw, 24px); letter-spacing: -.03em; font-weight: 500; }
.wk-price b { font-weight: 600; }
.wk-legend { flex-wrap: wrap; justify-content: start; font-size: var(--fs-meta); min-height: 22px; }
.wk-legend i { display: inline-block; width: 10px; border-top: 2px solid; vertical-align: middle; margin-right: 4px; }
.wk-legend span:last-child i { border-top-style: dashed; }
.wk-plot, .wk-hit, .wk-guide { grid-area: 2 / 1; position: relative; }
.wk-plot { width: 100%; align-self: start; }
.wk-plot .svg-txt { font-size: 12px; }
.wk-hit { z-index: 1; touch-action: pan-y pinch-zoom; }
.wk-card .wk-hit { cursor: pointer; }
.wk-pick:checked + label + .wk-reading { display: contents; }
.wk-guide { pointer-events: none; z-index: 2; }
.wk-guide::before {
  content: ''; position: absolute; top: 8%; bottom: 18%; left: var(--x);
  border-left: 1px dashed var(--text-2); opacity: .65;
}
.wk-guide i {
  position: absolute; left: var(--x); transform: translate(-50%,-50%);
  width: 10px; height: 10px; background: currentColor; border: 2px solid var(--surface);
  border-radius: 50%; box-shadow: 0 0 0 2px currentColor;
}
.wk-info { grid-area: 4 / 1; border-block: 1px solid var(--line); padding: 10px 0; }
.wk-line { align-items: baseline; margin: 5px 0; }
.wk-line span { min-width: 0; overflow-wrap: anywhere; }
.wk-line.is-primary { font-weight: 600; color: var(--text); }
.wk-line.is-sub { padding-left: 12px; border-left: 2px solid var(--line); color: var(--text-2); }
.wk-info small { display: block; font-size: var(--fs-meta); color: var(--text-3); margin-top: 2px; line-height: 1.45; }
.wk-info b { white-space: nowrap; font-weight: 600; }
.wk-info strong, .wk-line b:not(.pos):not(.neg) { color: var(--text); }
.wk-line b.wk-unverified { color: var(--warn); font-weight: 600; }
.wk-info p { margin: 5px 0; line-height: 1.55; }
.wk-info .wk-warning { color: var(--warn); font-weight: 500; }
.wk-info .wk-scope-box {
  margin: 0 0 8px; padding: 8px 10px; border-radius: var(--r-thumb);
  background: var(--warn-soft); color: var(--text); font-size: var(--fs-meta); line-height: 1.5;
}
.wk-info .wk-scope-box strong { color: var(--warn); font-weight: 600; }
.wk-info .wk-gap-note {
  margin: 8px 0 2px; padding: 5px 9px; border-left: 2px solid var(--warn);
  font-size: var(--fs-meta); color: var(--text-2); line-height: 1.45;
}
.wk-sub-fold { margin: 4px 0; }
.wk-sub-fold > summary {
  list-style: none; display: flex; align-items: baseline; justify-content: space-between;
  gap: 8px; padding: 2px 0; cursor: pointer; color: var(--text-2); font-weight: 400;
}
.wk-sub-fold > summary::-webkit-details-marker { display: none; }
.wk-sub-fold > summary .wk-sub-lbl { display: inline-flex; align-items: center; gap: 5px; }
.wk-sub-fold > summary .wk-sub-lbl::before {
  content: ""; width: 5px; height: 5px; border-right: 1.3px solid var(--text-3); border-bottom: 1.3px solid var(--text-3);
  transform: rotate(-45deg); transition: transform 160ms var(--ease-standard);
}
.wk-sub-fold[open] > summary .wk-sub-lbl::before { transform: rotate(45deg); }
.wk-sub-body { padding: 4px 0 2px 12px; border-left: 1.5px solid var(--line-2); margin: 4px 0 6px; }
.wk-sub-body .wk-line { margin: 4px 0; font-size: 12px; }
.wk-gap-tag {
  display: inline-block; font-size: 12px; padding: 1px 6px; border-radius: var(--r-badge); margin-left: 6px;
  background: var(--warn-soft); color: var(--warn); font-weight: 600;
}
.wk-line-legend { display: inline-flex; gap: 10px; font-size: var(--fs-meta); color: var(--text-2); align-items: center; }
.wk-line-legend i { display: inline-block; width: 13px; border-top: 2px solid var(--accent); vertical-align: middle; margin-right: 4px; }
.wk-line-legend i.is-dash { border-top-style: dashed; opacity: .75; }
.wk-info summary { cursor: pointer; padding: 7px 0; color: var(--accent); font-weight: 500; }
.wk-rule { border-top: 1px solid var(--line); padding-top: 8px; margin-top: 8px; }
.wk-drv-label { font-size: var(--fs-meta); font-weight: 600; color: var(--text-3); margin: 8px 0 4px; }
.wk-caption { grid-area: 3 / 1; font-size: var(--fs-meta); padding: 3px 0 8px; text-align: center; color: var(--text-3); }
.wk-shortcuts { grid-area: 5 / 1; justify-content: start; flex-wrap: wrap; margin-top: 8px; }
.wk-shortcuts label { color: var(--accent); background: var(--accent-soft); padding: 6px 10px; }
.weekly-trends .ledger-expand { margin-top: 8px; border: none; background: transparent; padding: 0 2px; }
.weekly-trends .ledger-expand summary { padding: 6px 0; font-size: var(--fs-meta); color: var(--text-2); }
@media (max-width: 520px) {
  .wk-plot .svg-txt { font-size: 14px; }
}
@media (max-width: 374px) {
  .wk-tab { padding-inline: 8px; }
  .wk-price { gap: 4px; }
}
"""


SCRIPT = """
for (const view of document.querySelectorAll('.wk-window')) {
  const picks = Array.from(view.querySelectorAll('.wk-pick'));
  const plot = view.querySelector('.wk-plot');
  // The overlay and the SVG share one grid cell. Use the rendered width at
  // event time so hidden drawers, orientation changes and zoom need no reset.
  const selectWeek = event => {
    const rect = plot.getBoundingClientRect();
    if (!rect.width) return;
    const x = (event.clientX - rect.left) / rect.width;
    const t = (x - Number(view.dataset.start)) / Number(view.dataset.span);
    const index = Math.round(Math.max(0, Math.min(1, t)) * (picks.length - 1));
    if (!picks[index].checked) picks[index].checked = true;
  };
  for (const hit of view.querySelectorAll('.wk-hit')) {
    hit.addEventListener('pointerdown', event => {
      if (!event.isPrimary || event.button !== 0) return;
      hit.setPointerCapture(event.pointerId);
      selectWeek(event);
    });
    hit.addEventListener('pointermove', event => {
      if (event.isPrimary && (event.pointerType === 'mouse' || hit.hasPointerCapture(event.pointerId))) {
        selectWeek(event);
      }
    });
    // A captured drag may dispatch click on its *starting* label.
    hit.addEventListener('click', event => {
      if (event.detail) {
        event.preventDefault();
        selectWeek(event);
      }
    });
  }
}
"""


# Coordinates are shared by paths, CSS selections and pointer hit testing.
WIDTH, HEIGHT = 560, 188
LEFT, RIGHT = 16, 474
TOP, BOTTOM = 18, 150


def _axis(value, span):
    if abs(value) >= 10000 and span >= 100:
        return f"{value / 10000:,.{1 if span >= 10000 else 2}f}万"
    return f"{value:,.{2 if span < 10 else 0}f}"


def _x_tick_indices(n: int) -> list[int]:
    """Show every tick when points are sparse (<=8) so no recent node lacks a date."""
    if n <= 8:
        return list(range(n))
    if n <= 16:
        idx = list(range(0, n, 2))
        if idx[-1] != n - 1:
            if n - 1 - idx[-1] == 1:
                idx[-1] = n - 1
            else:
                idx.append(n - 1)
        return idx
    return sorted({0, n // 3, (2 * n) // 3, n - 1})


def _layer(pts, xs, series, cuts, *, drawer, mode, uid, provisional=None):
    prov = provisional or [False] * len(pts)
    data = [[p[key] for p in pts] for key, _, _ in series]
    known = [v for values in data for v in values if v is not None]
    lo, hi = min(known, default=0), max(known, default=0)
    if lo == hi:
        lo, hi = lo - 1, hi + 1
    span = hi - lo

    def y(value):
        return TOP + (hi - value) * (BOTTOM - TOP) / span

    parts = [f'<g class="wk-{mode}">']
    ticks = [hi, (hi + lo) / 2, lo]
    if drawer == 3 and lo <= 0 <= hi:
        ticks = [v for v in ticks if abs(y(v) - y(0)) > 14] + [0]
    for value in ticks:
        zero = drawer == 3 and value == 0
        stroke = 'stroke="var(--text-2)" stroke-dasharray="4 4"' if zero else 'stroke="var(--chart-grid)"'
        parts.append(f'<path d="M{LEFT} {y(value):.2f}H{RIGHT}" {stroke}/>'
                     f'<text x="554" y="{y(value)+4:.2f}" class="svg-txt" text-anchor="end">{_axis(value, span)}</text>')

    markers = [[] for _ in pts]
    for j, ((key, _, color), values) in enumerate(zip(series, data)):
        ys = [y(v) if v is not None else None for v in values]
        for i, cy in enumerate(ys):
            if cy is not None:
                markers[i].append(f'<i style="top:{cy/HEIGHT:.4%};color:{color}"></i>')
        if not j:
            grad = f'{uid}-{mode}'
            parts.append(f'<defs><linearGradient id="{grad}" x2="0" y2="1">'
                         f'<stop stop-color="var(--chart-area)"/>'
                         f'<stop offset="1" stop-color="{color}" stop-opacity=".01"/></linearGradient></defs>')
            run = []
            for i, cy in enumerate(ys):
                if cy is not None:
                    run.append((xs[i], cy))
                if (cy is None or i == len(ys) - 1) and len(run) >= 2:
                    area_path = "M" + " L".join(f"{px:.2f},{py:.2f}" for px, py in run)
                    parts.append(f'<path d="{area_path} V{BOTTOM+4} H{run[0][0]:.2f}Z" fill="url(#{grad})"/>')
                if cy is None:
                    run = []
        solid_run = []
        dash_sec = ' stroke-dasharray="4 4"' if j and key in {"stocksCny", "stocksPnlCny"} else ""

        def _flush_solid():
            if len(solid_run) >= 2:
                path = "M" + " L".join(f"{px:.2f},{py:.2f}" for px, py in solid_run)
                parts.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-linejoin="round" '
                             f'stroke-width="{1.8 if j else 2.4}"{dash_sec}/>')
            solid_run.clear()

        for i in range(len(pts)):
            if ys[i] is None:
                _flush_solid()
                continue
            if i == 0 or ys[i - 1] is None:
                solid_run.append((xs[i], ys[i]))
                continue
            if cuts[i]:
                _flush_solid()
                t_stroke = "var(--warn)" if not j else color
                t_opacity = ".88" if not j else ".5"
                parts.append(
                    f'<line x1="{xs[i-1]:.2f}" y1="{ys[i-1]:.2f}" x2="{xs[i]:.2f}" y2="{ys[i]:.2f}" '
                    f'stroke="{t_stroke}" stroke-dasharray="4 3" stroke-width="{1.5 if j else 2.0}" opacity="{t_opacity}"/>'
                )
                solid_run.append((xs[i], ys[i]))
            elif prov[i] and not j:
                _flush_solid()
                parts.append(
                    f'<line x1="{xs[i-1]:.2f}" y1="{ys[i-1]:.2f}" x2="{xs[i]:.2f}" y2="{ys[i]:.2f}" '
                    f'stroke="{color}" stroke-dasharray="5 4" stroke-width="2.2" opacity=".76"/>'
                )
                solid_run.append((xs[i], ys[i]))
            else:
                solid_run.append((xs[i], ys[i]))
        _flush_solid()

        for i, (x, cy) in enumerate(zip(xs, ys)):
            if cy is None:
                continue
            anomaly = drawer == 1 and pts[i].get("anomaly") and (mode == "solo" or key == "financialCny")
            is_cut = bool(i and cuts[i])
            if anomaly:
                parts.append(f'<circle cx="{x:.2f}" cy="{cy:.2f}" r="7.5" fill="none" class="wk-anomaly" stroke="#B93829" stroke-width="1.5"/>')
            if is_cut and not j:
                parts.append(f'<circle cx="{x:.2f}" cy="{cy:.2f}" r="4.2" fill="var(--surface)" stroke="var(--warn)" stroke-width="2"/>')
            elif prov[i] and not j:
                parts.append(f'<circle cx="{x:.2f}" cy="{cy:.2f}" r="3.8" fill="var(--surface)" stroke="{color}" stroke-width="2.1"/>')
            elif len(pts) <= 16 or anomaly:
                parts.append(f'<circle cx="{x:.2f}" cy="{cy:.2f}" r="3.2" fill="{color}" stroke="var(--surface)" stroke-width="1.4"/>')
    return "".join(parts) + "</g>", markers


def _window(pts, series, cuts, drawer, uid, render_reading, provisional=None):
    prov = provisional or [False] * len(pts)
    n = len(pts)
    step = (RIGHT - LEFT) / max(n - 1, 1)
    xs = [LEFT + step * i for i in range(n)] if n > 1 else [(LEFT + RIGHT) / 2]
    parts = [f'<div class="wk-window" data-start="{LEFT/WIDTH}" data-span="{(RIGHT-LEFT)/WIDTH}">',
             f'<svg class="perf-svg wk-plot" viewBox="0 0 {WIDTH} {HEIGHT}" aria-hidden="true">']
    markers = {}
    for mode, lines in (("solo", series[:1]), ("multi", series)):
        if mode == "multi" and len(series) == 1:
            continue
        layer, markers[mode] = _layer(pts, xs, lines, cuts, drawer=drawer, mode=mode, uid=uid, provisional=prov)
        parts.append(layer)
    for i in _x_tick_indices(n):
        anchor = "middle" if n == 1 else "start" if i == 0 else "end" if i == n - 1 else "middle"
        day = pts[i]["date"]
        tick = day[:7] if n > 52 else day[5:]
        parts.append(f'<text x="{xs[i]:.2f}" y="176" class="svg-txt" text-anchor="{anchor}">'
                     f'{escape(tick.replace("-", "/"))}</text>')
    parts.append('</svg>')
    for i, (point, x) in enumerate(zip(pts, xs)):
        left = (x - step / 2) / WIDTH if i else 0
        right = 1 - (x + step / 2) / WIDTH if i < n - 1 else 0
        checked = " checked" if i == n - 1 else ""
        day = escape(point["date"])
        value = point[series[0][0]]
        amount = "数据不足" if value is None else f"{value:,.2f} 元"
        parts.append(f'<input class="state-radio wk-pick" type="radio" name="{uid}" id="{uid}-{i}" '
                     f'aria-label="{day} {series[0][1]} {amount}"{checked}>'
                     f'<label class="wk-hit" for="{uid}-{i}" style="margin-left:{left:.5%};margin-right:{right:.5%}"></label>'
                     '<div class="wk-reading">'
                     f'<div class="wk-guide" style="--x:{x/WIDTH:.5%}">')
        for mode in markers:
            parts.append(f'<span class="wk-{mode}">{"".join(markers[mode][i])}</span>')
        head, info = render_reading(point)
        parts.append('</div><div class="wk-head">'
                     f'{head}</div><div class="wk-info">{info}</div></div>')
    hints = ["纵轴随区间缩放"]
    if any(cuts[1:]):
        hints.append("橙虚线标记口径变化")
    elif cuts[0]:
        hints.append(f'{escape(pts[0]["date"][5:])} 起按新口径统计')
    if any(prov):
        hints.append("蓝虚线含待核对旧快照")
    if drawer == 1 and any(p.get("anomaly") for p in pts):
        hints.append("红圈标记金融异动")
    parts.append(f'<div class="wk-caption">{" · ".join(hints)}</div>')
    change = ("wowNetWorthCny", "wowInvestCny", "wowPnlCny")[drawer - 1]
    if n > 5:
        links = []
        for sign, label in ((-1, "最大下降"), (1, "最大上升")):
            i = max(range(n), key=lambda j: sign * (pts[j].get(change) or 0))
            if sign * (pts[i].get(change) or 0) > 0:
                day = pts[i]["date"]
                links.append(f'<label for="{uid}-{i}">{label} {escape(day[2:] if n > 52 else day[5:])}</label>')
        if links:
            parts.append('<div class="wk-shortcuts">定位' + "".join(links) + '</div>')
    return "".join(parts) + "</div>"


def chart(pts, series, title, drawer, cuts, render_reading, *, history=False, provisional=None):
    """Focus on the latest comparable run, keeping all recorded values accessible."""
    prov = provisional or [False] * len(pts)
    last_break = max((i for i, cut in enumerate(cuts) if cut), default=0)
    start = max(last_break, len(pts) - 12)
    ranges = {}
    if len(pts) - start >= 2 and start > 0:
        ranges[start] = f"近期 {len(pts)-start} 周"
    if len(pts) > 12:
        ranges.setdefault(len(pts) - 12, "近 12 周")
    ranges.setdefault(0, f"全部 {len(pts)} 周")
    if history:
        ranges = {0: f"全部 {len(pts)} 周"}
        for weeks in (52, 12):
            if len(pts) > weeks:
                ranges[len(pts) - weeks] = f"近 {weeks} 周"
    name = "wk-stocks" if history else f"wk-d{drawer}"
    right_hint = (
        '<span class="wk-line-legend"><span><i></i>常规</span><span><i class="is-dash"></i>含待核对</span></span>'
        if any(prov) else '<small>点按<span class="wk-drag">或横滑</span>查看</small>'
    )
    parts = [f'<article class="wk-card"><div class="wk-title"><strong>{title}</strong>{right_hint}</div>'
             '<div class="wk-tools">']
    if len(series) > 1:
        parts.append(f'<input type="checkbox" class="state-radio wk-compare" id="{name}-compare">'
                     f'<label class="wk-toggle" for="{name}-compare">对比</label>')
    for j, (offset, label) in enumerate(ranges.items()):
        uid = f"{name}-r{j}"
        checked = "" if j else " checked"
        parts.append(f'<input class="state-radio wk-range" type="radio" name="{name}" id="{uid}"{checked}>'
                     f'<label class="wk-tab" for="{uid}">{label}</label>'
                     + _window(pts[offset:], series, cuts[offset:], drawer, uid, render_reading, provisional=prov[offset:]))
    return "".join(parts) + "</div></article>"
