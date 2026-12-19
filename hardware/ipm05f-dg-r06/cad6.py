"""Write editable KiCad 9 source and local libraries for ISO06."""

from iso6 import *


def effect(sz=1):
    return f"(effects (font (size {sz} {sz})))"


def netname(ref, i, n, name):
    return n or "unconnected-(" + ref + "-Pad" + str(i) + ")"


def pos(ref):
    n = int(ref[1:])
    if ref[0] == "J":
        return ((50 if n < 20 else 534), 61 if n % 10 == 1 else 185)
    if ref[0] == "U":
        return (286, 46 + 47 * (n - 1))
    if ref[0] == "R":
        return (
            518 if n < 7 or n == 8 else 64,
            253 + 14 * (n - 1 if n < 7 else (6 if n == 8 else n - 7)),
        )
    if n <= 8:
        return (146 if n % 2 else 424, 35 + 16 * ((n - 1) // 2))
    return (
        146 if n % 4 in [0, 3] else 424,
        181 + 47 * ((n - 11) // 4) + 18 * ((n - 11) % 2),
    )


def schematic():
    syms = []
    items = []
    for ref, (v, k, pins) in parts.items():
        x, y = (round(round(u / 1.27) * 1.27, 4) for u in pos(ref))
        h = len(pins) // 2
        wid = 17.78 if ref.startswith("U") else 7.62
        tall = h * 1.27 + 1.27
        props = f'(property "Reference" "{ref}" (at {x} {y - tall - 5} 0) {effect(1.6)}) (property "Value" "{v}" (at {x} {y - tall - 2} 0) {effect(1.4)}) (property "Footprint" "ISO06:{k}" (at 0 0 0) (effects (font (size 1 1)) (hide yes)))'
        body = f"(rectangle (start -{wid} {tall}) (end {wid} -{tall}) (stroke (width 0.254) (type default)) (fill (type background)))"
        pi = ""
        for j, (_, _, _, _, n, name) in enumerate(pins):
            i = j + 1
            left = j < h
            xx = (-1 if left else 1) * (wid + 5.08)
            yy = (h - 1 - 2 * (j % h)) * 1.27
            if k == "M38":
                xx = (-1 if i % 2 else 1) * (wid + 5.08)
                yy = (h - 1 - 2 * (j // 2)) * 1.27
            elif j >= h:
                yy = -yy
            if ref in ["U1", "U3"]:
                xx, yy = -xx, -yy
            if not n or k == "M38" or k in ["0603", "1206"]:
                name = "~"
            body += f'(pin passive line (at {xx} {yy} {0 if xx < 0 else 180}) (length 5.08) (name "{name}" {effect(1.1)}) (number "{i}" {effect()}))'
            tx = round(x + xx, 4)
            ty = round(y - yy, 4)
            code = ref + "." + str(i)
            if n:
                items.append(
                    f'(global_label "{n}" (shape passive) (at {tx} {ty} {180 if xx < 0 else 0}) (effects (font (size 1.15 1.15)) (justify {"right" if xx < 0 else "left"})) {uid("label" + code)})'
                )
            else:
                items.append(f"(no_connect (at {tx} {ty}) {uid('nc' + code)})")
            pi += f'(pin "{i}" {uid("pin" + code)})'
        syms.append(
            f'(symbol "ISO06:{ref}" (pin_names (offset 0.95)) (in_bom yes) (on_board yes) (property "Reference" "{ref[0]}" (at 0 {tall + 5} 0) {effect()}) (property "Value" "{ref}" (at 0 {tall + 2} 0) {effect()}) (symbol "{ref}_1_1" {body}))'
        )
        items.append(
            f'(symbol (lib_id "ISO06:{ref}") (at {x} {y} 0) (unit 1) (in_bom yes) (on_board yes) (dnp no) {props}{pi} (instances (project "ISO06" (path "/{id("root")}" (reference "{ref}") (unit 1)))) {uid(ref)})'
        )
    for x, y, title, size in [
        (
            290,
            16,
            "MIC    /    ISO06      •      ISOLATION INTERFACE      /      ENGINEERING REVIEW ONLY",
            3.3,
        ),
        (
            290,
            22,
            "H = LIVE PRIMARY     |     C = CONTROLLER     •     NO MAINS     •     NO DIRECT MORPHO STACKING",
            1.8,
        ),
        (60, 364, "H_GND = RECTIFIER NEGATIVE", 1.75),
        (508, 364, "C_SD = PA6   /   ACTIVE LOW", 1.75),
        (
            290,
            391,
            "Pin types passive for connectivity only. Check direction, startup and timing separately.",
            1.8,
        ),
    ]:
        items.append(
            f'(text "{title}" (exclude_from_sim no) (at {x} {y} 0) {effect(size)} {uid(title)})'
        )
    lib = "\n".join(syms)
    write(
        "ISO06.kicad_sym",
        '(kicad_symbol_lib (version 20241209) (generator "kicad_symbol_editor")\n'
        + lib.replace('symbol "ISO06:', 'symbol "')
        + ")\n",
    )
    write(
        "ISO06.kicad_sch",
        f'(kicad_sch (version 20250114) (generator "eeschema") {uid("root")} (paper "A2") (title_block (title "MIC  |  ISO06  |  DO NOT ENERGIZE") (rev "06")) (lib_symbols '
        + lib
        + ")\n"
        + "\n".join(items)
        + '\n(sheet_instances (path "/" (page "1"))))\n',
    )
    write(
        "sym-lib-table",
        '(sym_lib_table (version 7) (lib (name "ISO06")(type "KiCad")(uri "${KIPRJMOD}/ISO06.kicad_sym")(options "")(descr "")))\n',
    )
    write(
        "fp-lib-table",
        '(fp_lib_table (version 7) (lib (name "ISO06")(type "KiCad")(uri "${KIPRJMOD}/ISO06.pretty")(options "")(descr "")))\n',
    )


def board():
    (dst / "ISO06.pretty").mkdir(exist_ok=True)
    tracks, vias = json.loads((dst / "routing.json").read_text())
    s = '(kicad_pcb (version 20241229) (generator "pcbnew") (general (thickness 1.6)) (paper "A4") (layers (0 "F.Cu" signal)(4 "In1.Cu" power)(6 "In2.Cu" power)(2 "B.Cu" signal)(13 "F.Paste" user)(5 "F.SilkS" user)(7 "B.SilkS" user)(1 "F.Mask" user)(3 "B.Mask" user)(25 "Edge.Cuts" user)(35 "F.Fab" user)(33 "B.Fab" user)) (setup (pad_to_mask_clearance 0))\n'
    nn = {}
    footprints = {}

    def num(n):
        if n not in nn:
            nn[n] = len(nn) + 1
        return nn[n]

    for ref, (v, k, pins) in parts.items():
        x = round(sum(p[0] for p in pins) / len(pins), 5)
        y = round(sum(p[1] for p in pins) / len(pins), 5)
        reverse = ref in ["U1", "U3"]
        sign = -1 if reverse else 1
        ty = {"M38": -25.6, "DWV8": -3.1, "DVE16": -5.8, "DW16": -5.8}.get(k, -1.7)
        props = f'(property "Reference" "{ref}" (at 0 {ty * sign} 0) (layer "F.Fab") {effect(0.65)}) (property "Value" "{v}" (at 0 0 0) (layer "F.Fab") (hide yes) {effect(0.6)})'
        pts = ""
        clean = ""
        for i, (px, py, w, h, n, name) in enumerate(pins, 1):
            n = netname(ref, i, n, name)
            padtype = (
                ("thru_hole " + ("rect" if i == 1 else "circle"))
                if k == "M38"
                else "smd rect"
            )
            layer = (
                '(drill 1) (layers "*.Cu" "*.Mask")'
                if k == "M38"
                else '(layers "F.Cu" "F.Paste" "F.Mask")'
            )
            a = f'(pad "{i}" {padtype} (at {round((px - x) * sign, 5)} {round((py - y) * sign, 5)} {180 if reverse else 0}) (size {w} {h}) {layer}'
            pts += a + f'(net {num(n)} "{n}") {uid(ref + "p" + str(i))})\n'
            clean += a.replace(" 180) (size", " 0) (size") + ")\n"
        if ref.startswith("U") or ref.startswith("J"):
            u = -2.7 if ref.startswith("J") else -3.2
            g = f'(fp_circle (center {u} {-24.9 if ref.startswith("J") else (-1.9 if k == "DWV8" else -4.45)}) (end {u + 0.24} {-24.9 if ref.startswith("J") else (-1.9 if k == "DWV8" else -4.45)}) (stroke (width 0.15) (type default)) (fill solid) (layer "F.SilkS"))'
            clean += g
            pts += g
        attr = "(attr " + ("through_hole" if k == "M38" else "smd") + ")"
        footprints[k] = (
            f'(footprint "{k}" (version 20241229) (generator "pcbnew") (layer "F.Cu") {attr} {clean})\n'
        )
        s += f'(footprint "ISO06:{k}" (layer "F.Cu") {uid("fp" + ref)} (at {x + 50} {y + 55} {180 if reverse else 0}) {props} (path "/{id("root")}/{id(ref)}") {attr} {pts})\n'
    for k, content in footprints.items():
        write("ISO06.pretty/" + k + ".kicad_mod", content)
    s = s.replace(
        "(setup (pad_to_mask_clearance 0))",
        "(setup (pad_to_mask_clearance 0))\n"
        + "".join(f'(net {i} "{n}")\n' for n, i in nn.items()),
    )
    s += '(gr_rect (start 50 55) (end 230 141) (stroke (width 0.05) (type default)) (fill no) (layer "Edge.Cuts"))\n'
    for x, y, t in [
        (38, 6, "HOT   /   RECTIFIER GND"),
        (142, 6, "CONTROLLER   /   NUCLEO"),
        (41, 81, "MIC   /   ISO06     -     NO MAINS"),
        (141, 81, "ENGINEERING REVIEW ONLY"),
        (8, 20, "J11"),
        (69, 20, "J12"),
        (109, 20, "J21"),
        (170, 20, "J22"),
    ]:
        s += f'(gr_text "{t}" (at {x + 50} {y + 55} 0) (layer "F.SilkS") (effects (font (size 1.15 1.15) (thickness 0.2))))\n'
    for n, z, (x, y), (a, b) in tracks:
        s += f'(segment (start {x + 50} {y + 55}) (end {a + 50} {b + 55}) (width 0.20) (layer "{"B" if z else "F"}.Cu") (net {num(n)}))\n'
    for n, x, y in vias:
        s += f'(via (at {x + 50} {y + 55}) (size 0.65) (drill 0.3) (layers "F.Cu" "B.Cu") (net {num(n)}))\n'
    for n, l in [(G, 1), (D, 1), (H, 2), (C, 2)]:
        a, b = (50.6, 135.6) if n.startswith("H") else (144.4, 229.4)
        s += f'(zone (net {num(n)}) (net_name "{n}") (layer "In{l}.Cu") (hatch edge 0.5) (connect_pads yes (clearance 0.3)) (min_thickness 0.2) (fill yes (thermal_gap 0.3) (thermal_bridge_width 0.35)) (polygon (pts (xy {a} 55.6)(xy {b} 55.6)(xy {b} 140.4)(xy {a} 140.4))))\n'
    for layer in ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]:
        s += f'(zone (net 0) (net_name "") (layer "{layer}") (name "H_C_BARRIER") (hatch edge 0.5) (connect_pads (clearance 0)) (min_thickness 0.2) (keepout (tracks not_allowed)(vias not_allowed)(pads not_allowed)(copperpour not_allowed)(footprints allowed)) (fill (thermal_gap 0.3)(thermal_bridge_width 0.3)) (polygon (pts (xy 136 55)(xy 144 55)(xy 144 141)(xy 136 141))))\n'
    for x in [137.75, 142.25]:
        s += f'(gr_line (start {x} 55.8) (end {x} 140.2) (stroke (width 0.16)(type dash)) (layer "F.SilkS"))\n'
    write("ISO06.kicad_pcb", s + ")\n")
    write(
        "ISO06.kicad_pro",
        json.dumps(
            {
                "meta": {"filename": "ISO06.kicad_pro", "version": 1},
                "net_settings": {
                    "classes": [
                        {
                            "name": "Default",
                            "clearance": 0.2,
                            "track_width": 0.2,
                            "via_diameter": 0.65,
                            "via_drill": 0.3,
                        }
                    ],
                    "meta": {"version": 3},
                },
            }
        )
        + "\n",
    )


if __name__ == "__main__":
    schematic()
    board()
