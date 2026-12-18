"""Synthetic `.eprj3` project builder, defect injector, and golden evaluator."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from zhuomo.eda.eprj3_parser import format_log_line, load_project_snapshot
from zhuomo.models import SemanticContext, mm_to_mil
from zhuomo.rules.base import RuleEngine
from zhuomo.rules.config import load_rules_config
from zhuomo.rules.supply_chain import LcscLookupClient


@dataclass
class GoldenSpec:
    name: str
    layer_count: int = 2
    component_count: int = 4
    defects: list[dict[str, Any]] = field(default_factory=list)
    expected_rules: list[str] = field(default_factory=list)


def create_synthetic_eprj3(target_dir: Path, spec: GoldenSpec) -> Path:
    """Create a valid `.eprj3` folder project on disk with controlled defects."""
    proj_dir = target_dir / spec.name
    sch_dir = proj_dir / "sch" / "Schematic1"
    pcb_dir = proj_dir / "pcb"
    sch_dir.mkdir(parents=True, exist_ok=True)
    pcb_dir.mkdir(parents=True, exist_ok=True)

    (proj_dir / f"{spec.name}.eprj3").write_text(
        json.dumps({"name": spec.name, "format": "EPRJ3", "layerCount": spec.layer_count}, indent=2),
        encoding="utf-8",
    )

    sch_lines = [
        format_log_line("DOCHEAD", "schdoc1", 1, {"docType": "SCH_PAGE", "uuid": "schdoc1"}),
        format_log_line("META", "META", 2, {"title": "P1"}),
    ]
    with (sch_dir / "P1.esch2").open("w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(sch_lines) + "\n")

    ticket = 1
    lines: list[str] = []

    def add(rtype: str, rid: str, body: Any) -> None:
        nonlocal ticket
        lines.append(format_log_line(rtype, rid, ticket, body))
        ticket += 1

    add("DOCHEAD", "pcbdoc0000000001", {"docType": "PCB", "uuid": "pcbdoc0000000001"})
    add("META", "META", {"title": "PCB1"})
    for lid in range(1, spec.layer_count + 1):
        add("LAYER_PHYS", f"layer{lid}", {"layerId": lid, "name": f"Layer{lid}"})

    for net in ("VCC", "GND", "USB_DP"):
        add("NET", json.dumps(["NET", net]), {"name": net})

    outline_defect = next((d for d in spec.defects if d["type"] == "board_outline_open"), None)
    if outline_defect:
        gap = float(outline_defect.get("gap_mm", 0.5))
        x_end = 50.0
        add(
            "LINE",
            "out0000000000001",
            {
                "layerId": 11,
                "startX": 0.0,
                "startY": 0.0,
                "endX": mm_to_mil(x_end - gap),
                "endY": 0.0,
                "width": 10,
            },
        )
        add("LINE", "out0000000000002", {"layerId": 11, "startX": mm_to_mil(x_end), "startY": 0.0, "endX": mm_to_mil(x_end), "endY": mm_to_mil(40.0), "width": 10})
        add("LINE", "out0000000000003", {"layerId": 11, "startX": mm_to_mil(x_end), "startY": mm_to_mil(40.0), "endX": 0.0, "endY": mm_to_mil(40.0), "width": 10})
        add("LINE", "out0000000000004", {"layerId": 11, "startX": 0.0, "startY": mm_to_mil(40.0), "endX": 0.0, "endY": 0.0, "width": 10})
    else:
        add(
            "POLY",
            "out0000000000001",
            {
                "layerId": 11,
                "width": 10,
                "polyType": "NORMAL",
                "path": [
                    0.0,
                    0.0,
                    "L",
                    mm_to_mil(50.0),
                    0.0,
                    mm_to_mil(50.0),
                    mm_to_mil(40.0),
                    0.0,
                    mm_to_mil(40.0),
                    0.0,
                    0.0,
                ],
            },
        )

    ref_defect = next((d for d in spec.defects if d["type"] == "critical_ref_gnd"), None)
    pour_x_max = 15.0 if ref_defect else 50.0
    add(
        "POUR",
        "gndpour000000001",
        {
            "layerId": 2,
            "netName": "GND",
            "path": [0.0, 0.0, mm_to_mil(pour_x_max), 0.0, mm_to_mil(pour_x_max), mm_to_mil(40.0), 0.0, mm_to_mil(40.0), 0.0, 0.0],
        },
    )

    missing_lcsc_defect = next((d for d in spec.defects if d["type"] == "missing_lcsc"), None)
    oos_defect = next((d for d in spec.defects if d["type"] == "out_of_stock"), None)
    eol_defect = next((d for d in spec.defects if d["type"] == "eol_part"), None)
    fp_defect = next((d for d in spec.defects if d["type"] == "footprint_mismatch"), None)
    silk_defect = next((d for d in spec.defects if d["type"] == "silkscreen_overlap"), None)
    decouple_defect = next((d for d in spec.defects if d["type"] == "decoupling_distance"), None)

    add("COMPONENT", "comp_u1", {"x": mm_to_mil(25.0), "y": mm_to_mil(20.0), "angle": 0, "layerId": 1})
    add("ATTR", "comp_u1e1", {"parentId": "comp_u1", "layerId": 3, "key": "Designator", "value": "U1", "x": mm_to_mil(25.0), "y": mm_to_mil(17.5)})
    add("ATTR", "comp_u1e2", {"parentId": "comp_u1", "layerId": 3, "key": "Footprint", "value": "LQFP-48"})
    add("ATTR", "comp_u1e3", {"parentId": "comp_u1", "layerId": 3, "key": "Supplier Part", "value": "C8734"})
    add("PAD", "pad_u1_vcc", {"componentId": "comp_u1", "padNumber": "1", "x": mm_to_mil(25.0), "y": mm_to_mil(20.0), "width": mm_to_mil(1.0), "height": mm_to_mil(1.0), "layerId": 1, "netName": "VCC"})
    add("PAD", "pad_u1_usb", {"componentId": "comp_u1", "padNumber": "2", "x": mm_to_mil(27.0), "y": mm_to_mil(20.0), "width": mm_to_mil(1.0), "height": mm_to_mil(1.0), "layerId": 1, "netName": "USB_DP"})

    c1_y = 26.0 if decouple_defect else 22.0
    add("COMPONENT", "comp_c1", {"x": mm_to_mil(25.0), "y": mm_to_mil(c1_y), "angle": 0, "layerId": 1})
    add("ATTR", "comp_c1e1", {"parentId": "comp_c1", "layerId": 3, "key": "Designator", "value": "C1", "x": mm_to_mil(25.0), "y": mm_to_mil(c1_y + 2.5)})
    add("ATTR", "comp_c1e2", {"parentId": "comp_c1", "layerId": 3, "key": "Footprint", "value": "C0603"})
    add("ATTR", "comp_c1e3", {"parentId": "comp_c1", "layerId": 3, "key": "Value", "value": "100nF"})
    add("ATTR", "comp_c1e4", {"parentId": "comp_c1", "layerId": 3, "key": "Supplier Part", "value": "C14663"})
    add("PAD", "pad_c1_1", {"componentId": "comp_c1", "padNumber": "1", "x": mm_to_mil(25.0), "y": mm_to_mil(c1_y), "width": mm_to_mil(0.8), "height": mm_to_mil(0.8), "layerId": 1, "netName": "VCC"})

    r1_lcsc = "" if missing_lcsc_defect else ("C999001" if oos_defect else ("C999002" if eol_defect else "C21190"))
    r1_fp = "R0805" if fp_defect else "R0603"
    r1_comp_body: dict[str, Any] = {"x": mm_to_mil(10.0), "y": mm_to_mil(10.0), "angle": 0, "layerId": 1}
    if fp_defect:
        r1_comp_body["expectedSizeMm"] = [3.2, 1.6]
        r1_comp_body["actualSizeMm"] = [1.6, 0.8]
    add("COMPONENT", "comp_r1", r1_comp_body)
    r1_silk_y = 10.0 if silk_defect else 12.5
    add("ATTR", "comp_r1e1", {"parentId": "comp_r1", "layerId": 3, "key": "Designator", "value": "R1", "x": mm_to_mil(10.0), "y": mm_to_mil(r1_silk_y)})
    add("ATTR", "comp_r1e2", {"parentId": "comp_r1", "layerId": 3, "key": "Footprint", "value": r1_fp})
    add("ATTR", "comp_r1e3", {"parentId": "comp_r1", "layerId": 3, "key": "Manufacturer Part", "value": "0603WAF1001T5E"})
    if r1_lcsc:
        add("ATTR", "comp_r1e4", {"parentId": "comp_r1", "layerId": 3, "key": "Supplier Part", "value": r1_lcsc})
    add("PAD", "pad_r1_1", {"componentId": "comp_r1", "padNumber": "1", "x": mm_to_mil(10.0), "y": mm_to_mil(10.0), "width": mm_to_mil(0.9), "height": mm_to_mil(0.9), "layerId": 1, "netName": "VCC"})

    for idx in range(4, spec.component_count + 1):
        rx = 10.0 + ((idx - 4) % 5) * 7.0
        ry = 30.0 + ((idx - 4) // 5) * 4.0
        cid = f"comp_x{idx}"
        add("COMPONENT", cid, {"x": mm_to_mil(rx), "y": mm_to_mil(ry), "angle": 0, "layerId": 1})
        add("ATTR", f"{cid}e1", {"parentId": cid, "layerId": 3, "key": "Designator", "value": f"R{idx}", "x": mm_to_mil(rx), "y": mm_to_mil(ry + 2.0)})
        add("ATTR", f"{cid}e2", {"parentId": cid, "layerId": 3, "key": "Footprint", "value": "R0603"})
        add("ATTR", f"{cid}e3", {"parentId": cid, "layerId": 3, "key": "Supplier Part", "value": "C21190"})

    pwr_defect = next((d for d in spec.defects if d["type"] == "power_trace_width"), None)
    pwr_w = float(pwr_defect.get("width_mm", 0.20)) if pwr_defect else 0.60
    add(
        "LINE",
        "trk_vcc_1",
        {
            "layerId": 1,
            "netName": "VCC",
            "startX": mm_to_mil(25.0),
            "startY": mm_to_mil(20.0),
            "endX": mm_to_mil(10.0),
            "endY": mm_to_mil(10.0),
            "width": mm_to_mil(pwr_w),
        },
    )

    add("PAD", "pad_usb_end", {"componentId": "", "designator": "J1", "padNumber": "1", "x": mm_to_mil(40.0), "y": mm_to_mil(20.0), "width": mm_to_mil(1.0), "height": mm_to_mil(1.0), "layerId": 1, "netName": "USB_DP"})
    add(
        "LINE",
        "trk_usb_1",
        {
            "layerId": 1,
            "netName": "USB_DP",
            "startX": mm_to_mil(27.0),
            "startY": mm_to_mil(20.0),
            "endX": mm_to_mil(40.0),
            "endY": mm_to_mil(20.0),
            "width": mm_to_mil(0.25),
        },
    )

    pad_defect = next((d for d in spec.defects if d["type"] == "pad_spacing"), None)
    if pad_defect:
        spacing = float(pad_defect["spacing_mm"])
        add("PAD", "pad_sp_a", {"componentId": "comp_sp_a", "designator": "J2", "padNumber": "1", "x": mm_to_mil(15.0), "y": mm_to_mil(34.0), "width": mm_to_mil(1.0), "height": mm_to_mil(1.0), "layerId": 1, "netName": "NET_A"})
        add("PAD", "pad_sp_b", {"componentId": "comp_sp_b", "designator": "J3", "padNumber": "1", "x": mm_to_mil(15.0 + 1.0 + spacing), "y": mm_to_mil(34.0), "width": mm_to_mil(1.0), "height": mm_to_mil(1.0), "layerId": 1, "netName": "NET_B"})

    via_defect = next((d for d in spec.defects if d["type"] == "via_to_edge"), None)
    if via_defect:
        clearance = float(via_defect["clearance_mm"])
        via_diam = 0.60
        vy = clearance + (via_diam / 2.0)
        vx = 35.0
        add("VIA", "via_edge_1", {"x": mm_to_mil(vx), "y": mm_to_mil(vy), "diameter": mm_to_mil(via_diam), "holeDiameter": mm_to_mil(0.30), "netName": "GND"})
        if via_defect.get("blocked_by_track"):
            add(
                "LINE",
                "trk_blocker",
                {
                    "layerId": 1,
                    "netName": "SIG_X",
                    "startX": mm_to_mil(30.0),
                    "startY": mm_to_mil(vy + 0.35),
                    "endX": mm_to_mil(40.0),
                    "endY": mm_to_mil(vy + 0.35),
                    "width": mm_to_mil(0.25),
                },
            )
            add("PAD", "pad_blk_1", {"componentId": "comp_blk", "designator": "J9", "padNumber": "1", "x": mm_to_mil(30.0), "y": mm_to_mil(vy + 0.35), "width": mm_to_mil(0.8), "height": mm_to_mil(0.8), "layerId": 1, "netName": "SIG_X"})
            add("PAD", "pad_blk_2", {"componentId": "comp_blk", "designator": "J9", "padNumber": "2", "x": mm_to_mil(40.0), "y": mm_to_mil(vy + 0.35), "width": mm_to_mil(0.8), "height": mm_to_mil(0.8), "layerId": 1, "netName": "SIG_X"})

    if any(d["type"] == "two_isolated" for d in spec.defects):
        for n, y in enumerate((12, 14)):
            add("LINE", f"isolated_{n}", dict(layerId=1, netName="FLOAT_SIG", width=10,
                startX=mm_to_mil(42), startY=mm_to_mil(y), endX=mm_to_mil(46), endY=mm_to_mil(y)))

    dangling_defect = next((d for d in spec.defects if d["type"] == "dangling_net"), None)
    if dangling_defect:
        add(
            "LINE",
            "trk_dangling_1",
            {
                "layerId": 1,
                "netName": "FLOAT_SIG",
                "startX": mm_to_mil(42.0),
                "startY": mm_to_mil(10.0),
                "endX": mm_to_mil(46.0),
                "endY": mm_to_mil(10.0),
                "width": mm_to_mil(0.25),
            },
        )

    with (pcb_dir / "PCB1.epcb2").open("w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")

    return proj_dir


def default_test_supply_client() -> LcscLookupClient:
    return LcscLookupClient(
        catalog_stub={
            "C8734": {"stock": 5000, "eol": False, "package": "LQFP-48", "manufacturer_part": "STM32F103C8T6", "basic_library": True},
            "C14663": {"stock": 20000, "eol": False, "package": "0603", "manufacturer_part": "CC0603KRX7R9BB104", "basic_library": True},
            "C21190": {"stock": 50000, "eol": False, "package": "0603", "manufacturer_part": "0603WAF1001T5E", "basic_library": True},
            "C999001": {"stock": 0, "eol": False, "package": "0603", "manufacturer_part": "DEAD_STOCK_RES"},
            "C999002": {"stock": 120, "eol": True, "package": "0603", "manufacturer_part": "EOL_RES"},
        }
    )


def evaluate_golden_suite(workspace: Path) -> dict[str, Any]:
    """Generate clean, boundary, scale, and mixed-defect boards and compute FP / recall."""
    specs = [
        GoldenSpec(name="clean_2layer", layer_count=2, component_count=4, defects=[], expected_rules=[]),
        GoldenSpec(name="clean_4layer_12parts", layer_count=4, component_count=12, defects=[], expected_rules=[]),
        GoldenSpec(name="boundary_via_029", defects=[{"type": "via_to_edge", "clearance_mm": 0.29}], expected_rules=["MFG_VIA_TO_EDGE"]),
        GoldenSpec(name="boundary_via_030", defects=[{"type": "via_to_edge", "clearance_mm": 0.30}], expected_rules=[]),
        GoldenSpec(name="boundary_via_031", defects=[{"type": "via_to_edge", "clearance_mm": 0.31}], expected_rules=[]),
        GoldenSpec(name="boundary_pad_029", defects=[{"type": "pad_spacing", "spacing_mm": 0.29}], expected_rules=["MFG_PAD_SPACING"]),
        GoldenSpec(name="boundary_pad_030", defects=[{"type": "pad_spacing", "spacing_mm": 0.30}], expected_rules=[]),
        GoldenSpec(name="boundary_pad_031", defects=[{"type": "pad_spacing", "spacing_mm": 0.31}], expected_rules=[]),
        GoldenSpec(
            name="mixed_defects_5",
            defects=[
                {"type": "silkscreen_overlap"},
                {"type": "via_to_edge", "clearance_mm": 0.20},
                {"type": "board_outline_open", "gap_mm": 0.5},
                {"type": "missing_lcsc"},
                {"type": "dangling_net"},
            ],
            expected_rules=[
                "MFG_SILKSCREEN_OVERLAP",
                "MFG_VIA_TO_EDGE",
                "MFG_BOARD_OUTLINE_OPEN",
                "SUP_MISSING_LCSC",
                "ELEC_DANGLING_NET",
            ],
        ),
        GoldenSpec(
            name="supply_and_elec_defects",
            defects=[
                {"type": "out_of_stock"},
                {"type": "power_trace_width", "width_mm": 0.20},
                {"type": "critical_ref_gnd"},
                {"type": "decoupling_distance"},
            ],
            expected_rules=[
                "SUP_OUT_OF_STOCK",
                "ELEC_POWER_TRACE_WIDTH",
                "ELEC_CRITICAL_REF_GND",
                "ELEC_DECOUPLING_DISTANCE",
            ],
        ),
        GoldenSpec("catalog", defects=[{"type": "eol_part"}, {"type": "footprint_mismatch"}],
                   expected_rules=["SUP_EOL_PART", "SUP_FOOTPRINT_MISMATCH"]),
        GoldenSpec("two_stubs", defects=[{"type": "two_isolated"}],
                   expected_rules=["ELEC_DANGLING_NET", "ELEC_DANGLING_NET"]),
    ]

    cfg = load_rules_config()
    client = default_test_supply_client()
    engine = RuleEngine(cfg, supply_client=client)

    clean_false_positives = 0
    tp = fp = fn = 0
    covered = set()
    labels = json.loads(Path(__file__).with_name("expected.json").read_text(encoding="utf8"))
    if {sp.name for sp in specs} != set(labels):
        raise ValueError("Golden 工程与标注不一致")

    def identity(rule, ids, points):
        coords = sorted((round(x, 3), round(y, 3)) for x, y in points)
        return rule, tuple(sorted(ids)), tuple(coords)

    details: list[dict[str, Any]] = []

    for sp in specs:
        proj_dir = create_synthetic_eprj3(workspace, sp)
        snap = load_project_snapshot(proj_dir)
        sem = SemanticContext(
            critical_nets=["USB_DP"],
            decoupling_pairs={"C1": "U1"},
            power_rail_min_width_mm={"VCC": 0.50},
            source="ai",
        )
        rep = engine.run(snap, semantic=sem)
        actual = Counter(identity(f.rule_id, f.element_ids, [(p.x_mm, p.y_mm) for p in f.coordinates_mm])
                         for f in rep.findings)
        expected = Counter(identity(*label) for label in labels[sp.name])
        if Counter(k[0] for k in expected.elements()) != Counter(sp.expected_rules):
            raise ValueError(f"{sp.name} 标注与缺陷清单不一致")
        covered.update(sp.expected_rules)
        if not expected:
            clean_false_positives += len(rep.findings)
        tp += (actual & expected).total()
        fp += (actual - expected).total()
        fn += (expected - actual).total()
        details.append({"name": sp.name, "pass": actual == expected,
                        "missing": list((expected - actual).elements()),
                        "unexpected": list((actual - expected).elements())})

    return {
        "cases": len(specs), "covered_rules": len(covered),
        "tp": tp, "fp": fp, "fn": fn,
        "clean_false_positives": clean_false_positives,
        "precision": tp / (tp + fp) if tp + fp else 0.0,
        "recall": tp / (tp + fn) if tp + fn else 0.0,
        "all_exact_match": not (fp or fn),
        "details": details,
    }
