"""Small server-drawn SVG charts: no chart library, same type and colors as the page."""

from html import escape

PALETTE = ["#2e6b4f", "#c98a2b", "#8a9a5b", "#b5543c", "#5b7a8c", "#7d5a86"]


def daily_bars(frame, height=200, single=None):
    """Stacked daily bars from rows of date (datetime), dish and portions.

    Returns (svg markup, legend entries). Every bar carries a <title> for hover and
    screen readers; the chart as a whole is described by its aria-label.
    """
    if frame.empty:
        return "", []
    days = sorted(frame["date"].dt.date.unique())
    dishes = [single] if single else list(frame.groupby("dish")["portions"].sum()
                                          .sort_values(ascending=False).index)
    colors = {dish: PALETTE[index % len(PALETTE)] for index, dish in enumerate(dishes)}
    table = frame.pivot_table(index=frame["date"].dt.date, columns="dish", values="portions",
                              aggfunc="sum", fill_value=0)
    peak = max(float(table.sum(axis=1).max()), 1.0)
    step = _nice_step(peak)
    top = step * -(-peak // step)
    width, left, bottom = 720, 34, 22
    plot_h = height - bottom - 6
    slot = (width - left) / len(days)
    bar = max(2.0, slot * 0.68)
    parts = []
    tick = 0.0
    while tick <= top + 1e-9:
        y = 6 + plot_h - plot_h * tick / top
        parts.append(f'<line class="grid" x1="{left}" x2="{width}" y1="{y:.1f}" y2="{y:.1f}"/>'
                     f'<text class="tick" x="{left - 6}" y="{y + 4:.1f}" text-anchor="end">{tick:g}</text>')
        tick += step
    label_every = max(1, round(len(days) / 7))
    for index, day in enumerate(days):
        x = left + index * slot + (slot - bar) / 2
        base = 6 + plot_h
        total = 0
        for dish in dishes:
            value = float(table.loc[day, dish]) if dish in table.columns else 0.0
            if value <= 0:
                continue
            h = plot_h * value / top
            base -= h
            total += value
            parts.append(f'<rect x="{x:.1f}" y="{base:.1f}" width="{bar:.1f}" height="{h:.1f}" '
                         f'fill="{colors[dish]}"><title>{day:%d/%m} · {escape(dish)}: {value:g} '
                         f'porciones</title></rect>')
        if index % label_every == 0 or index == len(days) - 1:
            parts.append(f'<text class="tick" x="{x + bar / 2:.1f}" y="{height - 6}" '
                         f'text-anchor="middle">{day:%d/%m}</text>')
    label = f"Porciones vendidas por día del {days[0]:%d/%m} al {days[-1]:%d/%m}"
    svg = (f'<svg class="chart" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(label)}">{"".join(parts)}</svg>')
    return svg, [(dish, colors[dish]) for dish in dishes]


def _nice_step(peak):
    for step in (5, 10, 20, 25, 50, 100, 200, 250, 500, 1000):
        if peak / step <= 5:
            return step
    return 2000
