"""Silk text and clearance overlays shared by check and repair reports."""
from html import escape

from shapely.geometry import Point

from zhuomo.rules.manufacturing import pad_to_geometry, silk_box, silkscreen_to_geometry


def label(silk, color="white"):
    left, bottom, right, top = silk_box(silk)
    angle = silk.angle % 360
    return (f'<text data-silk="{escape(silk.id)}" data-side="{silk.layer_id}" '
            f'transform="rotate({-angle:g} {silk.x_mm} {-silk.y_mm})" '
            f'x="{left}" y="{-bottom - .12*(top-bottom)}" font-size="{top-bottom}" '
            f'textLength="{right-left}" lengthAdjust="spacingAndGlyphs" '
            f'fill="{color}" font-family="Arial,sans-serif">{escape(silk.text)}</text>')


def path(geom):
    if geom.is_empty or geom.area == 0:
        return ""
    if geom.geom_type != "Polygon":
        return " ".join(path(p) for p in geom.geoms)
    return "M" + " ".join(f"{x:.6f},{-y:.6f}" for x, y in geom.exterior.coords) + "Z"


def envelope(silk, color):
    return (f'<path d="{path(silkscreen_to_geometry(silk))}" stroke="{color}" '
            f'stroke-width=".035" stroke-dasharray=".12 .06" fill="{color}" fill-opacity=".11"/>')


def conflicts(board, findings):
    by_id = {s.id: s for s in board.silkscreens}
    pads = {p.id: p for p in board.pads}
    vias = {v.id: v for v in board.vias}
    result = []
    for f in findings:
        if f.rule_id != "MFG_SILKSCREEN_OVERLAP":
            continue
        silk = by_id.get(f.metadata.get("silkscreen_id"))
        if silk is None:
            continue
        shape = silkscreen_to_geometry(silk)
        clearance = f.metadata["required_mm"]
        side = "顶层" if silk.layer_id == 3 else "底层"
        kinds = []
        marks = [envelope(silk, "#ffe295")]
        for key in f.metadata["colliding_ids"]:
            if key in pads:
                obj = pad_to_geometry(pads[key])
                kinds.append("焊盘")
            elif key in vias:
                v = vias[key]
                obj = Point(v.x_mm, v.y_mm).buffer(v.diameter_mm / 2, quad_segs=64)
                kinds.append("过孔")
            else:
                continue
            halo = obj.buffer(clearance)
            marks.append(f'<path d="{path(halo)}" fill="none" stroke="#ffac87" '
                         'stroke-dasharray=".06 .04" stroke-width=".025"/>')
            for area, color in ((halo, "#ff8840"), (obj, "#ff3456")):
                marks.append(f'<path fill="{color}" fill-opacity=".82" d="{path(shape.intersection(area))}"/>')
        info = f'{side}丝印 · {"/".join(dict.fromkeys(kinds))} {len(kinds)} 处 · 要求 ≥ {clearance:g} mm'
        result.append(f'<g data-conflict="{escape(silk.id)}" data-info="{info}" '
                      f'display="none">{"".join(marks)}</g>')
    return "".join(result)


def comparison(silk, pos, caption, base, labels=(), *, gaps=(None, None)):
    """Both panels use the same viewport. Original and target never share a text layer."""
    from dataclasses import replace
    from math import dist

    target = replace(silk, x_mm=pos[0], y_mm=pos[1])
    a = silkscreen_to_geometry(silk)
    b = silkscreen_to_geometry(target)
    x, y, u, v = a.union(b).bounds
    w = max(5, u-x+1.8, (v-y+1.6)*1.6)
    h = w/1.6
    view = f"{(x+u-w)/2} {(-y-v-h)/2} {w} {h}"
    others = "".join(label(s, "#90aaa9") for s in labels if s.id != silk.id
                     and s.layer_id == silk.layer_id and abs(s.x_mm-(x+u)/2) < w+s.width_mm
                     and abs(s.y_mm-(v+y)/2) < h+s.width_mm)

    def panel(item, color, text, gap):
        extra = ""
        if gap is not None:
            value = "重叠或接触" if gap <= 1e-6 else f"估算净距 {gap:.3f} mm"
            extra = f'<div title="相对规划时的焊盘及过孔，按文字包络估算">{value}</div>'
        return (f'<div><strong>{text}</strong><svg viewBox="{view}" aria-label="{text}">'
                f'<use href="#{base}" opacity=".68"/>{others}{envelope(item, color)}'
                f'{label(item, color)}</svg>{extra}<small>X {item.x_mm:.3f}　Y {item.y_mm:.3f}</small></div>')

    offset = dist((silk.x_mm, silk.y_mm), pos)
    return (f'<div class="silkPair">{panel(silk, "#ffae90", "原始位置", gaps[0])}'
            f'{panel(target, "#6bf6ce", caption, gaps[1])}</div>'
            f'<div class="silkFoot">位移 {offset:.3f} mm · 虚框为估算文字边界</div>')


PAIR_STYLE = """
.silkPair{display:grid;grid-template-columns:1fr 1fr;gap:1px;background:#39605d;border-radius:9px;overflow:hidden;margin-top:10px}
.silkPair>div{min-width:0;background:#0c2b2e;color:#f0fffc;padding:8px 10px;text-align:center}
.silkPair svg{display:block;position:static;width:100%;height:auto;max-height:190px}
.silkPair strong{font-size:13px;color:#ffb397}
.silkPair>div>div{font-weight:600;margin:4px 0}
.silkPair>div+div strong{color:#6bf6ce}
.silkPair small,.silkFoot{font:12px/1.6 Consolas,monospace;color:#d4ede8}
.silkFoot{padding:5px 10px;background:#173e3f;text-align:center}
"""
