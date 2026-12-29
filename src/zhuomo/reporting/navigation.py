"""Derive navigation from current findings without changing check or fix decisions."""
from collections import defaultdict

from zhuomo.eda.route import measure_path
from zhuomo.reporting.formatter import _width_groups

WIDTH = "ELEC_POWER_TRACE_WIDTH"
CAP = "ELEC_DECOUPLING_DISTANCE"


def _label(pad):
    return f"{pad.designator}.{pad.pad_number}"


def _measure(board, label, start, end):
    if len(start) != 1 or len(end) != 1:
        return dict(label=label, ok=False, ids=[], reason="缺少唯一、可确认的同网端点")
    a, b = start[0], end[0]
    result = measure_path(board, _label(a), _label(b))
    ids = [s["id"] for s in result.pop("segments")]
    if result["ok"] and result.get("direct_mm"):
        result["ratio"] = result["length_mm"] / result["direct_mm"]
    return dict(result, label=label, ids=ids, endpoints=[[a.x_mm, -a.y_mm], [b.x_mm, -b.y_mm]])


def navigation(board, report):
    by_component = defaultdict(list)
    connectors = defaultdict(lambda: defaultdict(list))
    for pad in board.pads:
        by_component[pad.component_id].append(pad)
        if pad.net_name and pad.designator.upper().startswith(("J", "CN")):
            connectors[pad.net_name][pad.designator].append(pad)

    routes = {}
    candidates = []
    for group in _width_groups(report):
        net = group["net"]
        ports = connectors.get(net, {})
        paths = []
        if len(ports) == 2:
            # Deterministic example between connectors, never infer current direction.
            a, b = [min(ports[ref], key=_label) for ref in sorted(ports)]
            paths.append(_measure(board, "端点示例", [a], [b]))
        ids = group["element_ids"]
        w, limit = group["min_width_mm"], group["required_mm"]
        candidates.append(((1, w / limit), dict(
            rule=WIDTH, title=f"{net} · 电源线宽", severity="warning", ids=ids, routes=paths,
            points=[], message=f"{len(ids)} 段低于阈值 · 最窄 {w:g} mm · 阈值 {limit:g} mm",
            suggestion=f"按实际负载、铜厚和温升复核。阈值来源 {group['eval_source']}。")))

    for f in report.findings:
        if f.rule_id == WIDTH:
            continue
        m = f.metadata
        data = dict(rule=f.rule_id, title=f.message, severity=f.severity, ids=f.element_ids, fixable=f.fixable,
                    routes=[], points=[[p.x_mm, -p.y_mm] for p in f.coordinates_mm],
                    message=f.message, suggestion=f.suggestion)
        rank = (3 if f.severity == "warning" else 4, 0)
        if f.rule_id == CAP and len(f.element_ids) == 2 and m.get("power_net"):
            cap, ic = (by_component[key] for key in f.element_ids)
            rail = m["power_net"]
            power = _measure(board, "供电路径", [p for p in cap if p.net_name == rail],
                             [p for p in ic if p.net_name == rail and p.pad_number == m.get("target_pin")])
            grounds = [p for p in cap if p.net_name.upper() in {"GND", "AGND", "DGND", "VSS"}]
            names = {p.net_name for p in grounds}
            # GND can also be connected to address/configuration pins.
            ground = _measure(board, "地线路径", grounds, [
                p for p in ic if p.net_name in names and
                set(p.pin_name.upper().split("/")) & {"GND", "AGND", "DGND", "VSS", "VSSA", "VSSD"}])
            data.update(title=f"{m.get('cap')} → {m.get('ic')}.{m.get('target_pin')} · 去耦候选",
                        routes=[power, ground])
            routes[id(f)] = data["routes"]
            rank = (2, -m.get("distance_mm", 0))
        elif f.rule_id.startswith("ELEC_") and f.severity == "warning":
            rank = (1, 0)
        if f.rule_id == "ELEC_PASSIVE_SAME_NET":
            rank = (0, 2)
        if f.rule_id == "ELEC_CAP_POLARITY":
            rank = (0, 1)
        if f.severity == "error":
            rank = (0, 0)
        candidates.append((rank, data))
    candidates.sort(key=lambda pair: pair[0])
    return [item for _, item in candidates[:3]], routes
