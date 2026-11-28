#!/usr/bin/env python3
"""Build the Rev E record and its hardware test list.

Reads record/template.html, viewer/parts.json, report.json and screen/today-half-1bit.png, and
writes index.html and hardware-tests.md beside them in rev-e/. Standard library only. The same
inputs always give the same bytes: nothing here reads the clock, the environment or the locale.

    python3 record/build_record.py                        # the record as published
    python3 record/build_record.py --allow-missing-screen # keeps Rev D's drawn sample screen

The § IV finish rows and the viewer's WAYS pills come from FINISHES, and § VII and
hardware-tests.md come from TESTS, so neither pair can drift apart.
"""
import argparse
import base64
import html
import json
import os
import re
import struct
import sys
from decimal import ROUND_HALF_UP, Decimal

HERE = os.path.dirname(os.path.abspath(__file__))
REV_E = os.path.dirname(HERE)
TEMPLATE = os.path.join(HERE, "template.html")
PARTS = os.path.join(REV_E, "viewer", "parts.json")
REPORT = os.path.join(REV_E, "report.json")
SCREEN = os.path.join(REV_E, "screen", "today-half-1bit.png")
OUT_HTML = os.path.join(REV_E, "index.html")
OUT_MD = os.path.join(REV_E, "hardware-tests.md")

PETG = 1.27          # g/cm³, as cad/params.py
BED = 180.0          # the A1 mini's bed, mm
# The stability estimate (spec:549) was 527 g with 189 g of PETG; the rest is bars, boards and panel.
NON_PETG_G = 527 - 189

# § I and § III names, in the report's order
PART_NAMES = {
    "shell": "P1 Shell", "rear_plate": "P2 Rear plate", "backer": "P3 Backer", "key_carrier": "P4 Key carrier",
    "fit_gauge": "P5 Fit gauge", "fit_gauge_choc": "P5b Choc coupon", "fit_gauge_usbc": "P5c USB-C coupon",
    "fit_gauge_vent": "P5d Vent coupon", "key_shoe": "P6 Key shoe (print 4)",
}
UNIT = {"shell": 1, "rear_plate": 1, "backer": 1, "key_carrier": 1, "key_shoe": 2}
WITH_GAUGE = {"shell": 1, "rear_plate": 1, "backer": 1, "key_carrier": 1, "key_shoe": 4,
              "fit_gauge": 1, "fit_gauge_choc": 1, "fit_gauge_usbc": 1, "fit_gauge_vent": 1}
GAUGE_SET = ["fit_gauge", "fit_gauge_choc", "fit_gauge_usbc", "fit_gauge_vent"]

# Notes for the fastener rows, keyed by report.json's "where"
FASTENER_NOTES = {
    "P2 to P1": "Rear plate to shell. The heads sit 0.15 mm inside the plate's face in Ø6 × 1.8 counterbores, "
                "with 1.7 mm of plate under each, and take 4.3 mm of thread in the inserts.",
    "P1 bosses": "In the shell's four rear bosses, from the boss face at z 3.5.",
    "Pi to standoffs": "Pi to the standoffs, into Ø2.2 pilots.",
    "key tab clamps (P6 shoes)": "Key clamps, through the P6 shoes into P4's Ø1.7 pilots, with 2.7 mm of engagement.",
    "USB-A socket": "USB-A socket to P2. Provisional, like the cutout.",
}

# § IV and the viewer's pills, one to one and in this order. Colours are sRGB hex.
FINISHES = [
    {"id": "warm", "name": "Warm dark and coral (recommended)",
     "shell": 0x272420, "rear": 0xE27B5B, "backer": 0x1B1C1D, "period": 0xE27B5B, "edge": 0xFFFFFF, "eo": 0.16,
     "note": "Warm dark shell, coral rear plate and period. From the seat it is the warm dark and one coral dot; "
             "the coral shows on the back.",
     "text": "Shell #272420, rear plate and the period in coral, #E27B5B. The app's dark ground and its coral. "
             "The coral shows on the back, in the wordmark's period, and as glints through the top vents when seen "
             "from well above (from about 42°; none from the seat).",
     "small": "Coral on the warm dark is 5.3:1; ember on graphite was 3.2:1. So the coral reads softer and quieter "
              "than the old orange, yet stands clearer against the shell."},
    {"id": "graphite", "name": "Graphite and coral",
     "shell": 0x2B2D2F, "rear": 0xE27B5B, "backer": 0x1B1C1D, "period": 0xE27B5B, "edge": 0xFFFFFF, "eo": 0.16,
     "note": "Graphite shell, coral rear plate and period. Rev D's Graphite and ember, with coral for the orange.",
     "text": "Replaces Graphite and ember: the same graphite shell, #2b2d2f, with coral in place of burnt orange on "
             "the rear plate and in the period.",
     "small": "Coral on graphite is 4.75:1."},
    {"id": "dark", "name": "Graphite",
     "shell": 0x2B2D2F, "rear": 0x1B1C1D, "backer": 0x1B1C1D, "period": None, "edge": 0xFFFFFF, "eo": 0.16,
     "note": "All parts dark. The hardest one to get wrong.",
     "text": "All parts dark, and the hardest to get wrong. Shell #2b2d2f, rear plate #1b1c1d.",
     "small": "It is also what dyed MJF nylon gives by default."},
    {"id": "green", "name": "Bottle green",
     "shell": 0x22382F, "rear": 0x1B1C1D, "backer": 0x1B1C1D, "period": None, "edge": 0xFFFFFF, "eo": 0.15,
     "note": "Deep green shell on a graphite rear plate. Low chroma, so the panel stays the brightest surface.",
     "text": "Deep green shell on a graphite rear plate. Deep and low in chroma, so the panel stays the brightest "
             "thing on the object.",
     "small": "Its own option here and in the viewer; Rev D listed it with oxblood in one row."},
    {"id": "oxblood", "name": "Oxblood",
     "shell": 0x4A1F1F, "rear": 0x1B1C1D, "backer": 0x1B1C1D, "period": None, "edge": 0xFFFFFF, "eo": 0.15,
     "note": "Dark red-brown shell on a graphite rear plate. Warm next to the panel's grey-white.",
     "text": "Dark red-brown shell on a graphite rear plate. Deep and low in chroma, and warm next to the panel's "
             "grey-white.",
     "small": "Its own option here and in the viewer; Rev D listed it with bottle green in one row."},
    {"id": "bone", "name": "Bone",
     "shell": 0xD8D2C4, "rear": 0x2B2D2F, "backer": 0x2B2D2F, "period": None, "edge": 0x000000, "eo": 0.2,
     "note": "Light shell, graphite rear plate. Shown for comparison. The frame is lighter than the panel's white, "
             "which makes the display look greyer.",
     "text": "Light shell, graphite rear plate. Photographs well, costs contrast.",
     "small": "The frame ends up lighter than the panel's white, so the display looks a shade greyer than it is."},
]

# § VII and hardware-tests.md. Text between backticks is code. {MASS_STAND} is filled from the data.
TESTS = [
    ("Print first", [
        {"name": "Fit gauge and coupons (G1)",
         "do": "Print P5 with P5b, P5c and P5d on one plate, face band down on textured PEI. Drop the panel in "
               "display down, push it against the left wall, and count 0.1 mm paper strips in the right-hand gap. "
               "Try the switch in P5b, the supply's plug in P5c, and look along the slot in P5d. Lay the real-size "
               "Today print-out in the frame to check the 9.78 mm border.",
         "pass": "Main wall 6 strips, the tight tab 4, the loose tab 8. Overall width 174.8 ± 0.3 mm. Top gap about "
                 "6 strips. An even border and a clean bevel. P5b: the switch enters from the flange side, both "
                 "clips catch, it does not rock, and the bridge is straight. P5c: the overmold passes with 0.5 mm or "
                 "more all round. P5d: the slot is open its full length with no sagging strands. If the main wall "
                 "reads 2 strips or fewer, or the panel will not seat, the print is undersize: set the XY shrinkage "
                 "and reprint. At 10 or more it is oversize: set it the other way. Too tight for the switch: open "
                 "the cutout 0.1 mm per side. Clips do not catch: deepen the counterbore 0.1 mm.",
         "record": "The strip counts, the shrinkage value set, photos, and the print time. The target is under "
                   "30 min; it has not been sliced."},
    ]),
    ("Gates, before any other part is printed", [
        {"name": "G0.1 Tail contact side",
         "do": "Fit the driver board on the Pi, top face up. Prop the panel display-down on a 12–14 mm stack so the "
               "tail lies level with the socket mouth. Slide the tail straight in, with no fold, twist or S-bend, "
               "close the latch and run Waveshare's 7.5\" V2 demo. It needs no printed part. The owner's 28 Nov "
               "test went through Rev D's adapter board and a white FFC, Fallback F's chain, so it does not count: "
               "plug the panel's own tail straight in.",
         "pass": "The image updates with the panel display-down: build as drawn. If it works only display-up, use "
                 "Fallback F, which changes the backer and moves P2's roof notch.",
         "record": "Which way up it worked, and a photo."},
        {"name": "G0.2 Driver board layout",
         "do": "Look at the driver board: which long edge carries the 2×20 header. Done on 28 Nov.",
         "pass": "The header is on the GH1.25 edge, opposite the FPC socket, as drawn. Passed on 28 Nov.",
         "record": "A photo of the board's header edge: the owner's of 28 Nov."},
        {"name": "G0.3 Switches",
         "do": "Set Display Config to B (0.47R) and Interface Config to 0 (4-line SPI). Neither switch can be read "
               "in the 28 Nov photos, so Display Config's position is unknown: look at the board itself.",
         "pass": "Both are set before the board goes on the backer. After that they face the backer.",
         "record": "Both settings."},
        {"name": "G0.4 J2",
         "do": "Lay two pins of the press-fit strip on the J2 pads and pass a 1.0 mm bit through the holes. Then "
               "press the two pins in on the bare Pi, with the board supported.",
         "pass": "The pins line up with the pads, the bit passes, and the pins start and seat. If they will not "
                 "start, J2 option B needs a holder on P2 that is not modelled, or two solder joints.",
         "record": "The pitch, the bit fit, and whether the pins started."},
        {"name": "G0.5 Bought parts",
         "do": "Measure, with a ruler: the adapter's socket axis below the Pi's USB-C mouth, the supply plug's "
               "overmold, the USB-A lead's cutout and ear pitch, the GH lead's length, the heatsink's height and the "
               "Dupont housing's length.",
         "pass": "The adapter's axis falls within the window's y 10.5–13.5. The heatsink is 12.5 mm or less. The "
                 "Dupont housing is 14.0 mm or less; 15.0 still clears. The GH lead is under 20 cm. The USB-A cutout "
                 "and ears match P2's provisional 30 mm pitch, or P2 is changed before it is printed.",
         "record": "Every measurement."},
    ]),
    ("The unit: fit, key, screen and heat", [
        {"name": "Key carrier and clamp",
         "do": "Before assembly. Print P4 and four P6 shoes. Set the hot-swap socket in P4 and offer it to a spare "
               "switch's pins. Then bench-proof the clamp on that switch: the wires clamped by the shoes, "
               "continuity, a 5 N tug on each wire, 50 presses.",
         "pass": "The socket's sleeves meet the pins; their handedness is unverified. Continuity holds through the "
                 "tug and the 50 presses. If the clamp fails, make two solder joints on the loose socket, off the Pi.",
         "record": "The sleeve fit and the clamp results."},
        {"name": "Key tap and hold",
         "do": "Run `sudo ~/smylte/deploy/panel-setup.sh --keytest`. With the case closed, make 50 taps; try presses "
               "held 0.6–1 s; hold 1 s, then tap; hold twice; press while the Pi is off.",
         "pass": "Each tap steps Today → Now → Calendar → Today. A 0.6–1 s press does nothing. A hold brings "
                 "“Shut down?” and a tap brings “Off”. A press while off boots the Pi. No missed or double steps, "
                 "and the switch does not rock in its cutout.",
         "record": "Missed or double steps, and anything that behaves otherwise."},
        {"name": "Hardware cut",
         "do": "Hold the key with a stopwatch until the Pi cuts power. Once, on purpose.",
         "pass": "The cut comes well after 1 s, so a hold for “Shut down?” never reaches it.",
         "record": "The time. Raspberry Pi gives no figure; about 5 s is reported elsewhere."},
        {"name": "Panel power when halted",
         "do": "After a key shutdown, with the Pi halted, measure the panel's 3V3 on the driver board, on the panel "
               "side of its switch. Do it with `POWER_OFF_ON_HALT=0` and with `=1`.",
         "pass": "Near 0 V both times.",
         "record": "Both voltages, and whether a press boots the Pi from each."},
        {"name": "Desktop check",
         "do": "On the Pi, run `systemctl get-default` and look for `/usr/bin/pwrkey`. Run `panel-setup.sh` and read "
               "its preflight.",
         "pass": "The image is Raspberry Pi OS Lite: there is no `/usr/bin/pwrkey`, the default target is "
                 "`multi-user.target`, and the preflight shows no ✗. A tap never opens a shutdown dialog.",
         "record": "The image and its date, the default target, and whether `pwrkey` is present."},
        {"name": "Stability on the key",
         "do": "Weigh the unit. On the wooden desk, press the key to the bottom 20 times. Measure the sideways pull "
               "at the key's height (a luggage scale is enough), and pushes at the top edge, backward and forward.",
         "pass": "No tip and no slide on the key. The sideways pull is well over 1 N.",
         "record": "The results against the estimates: about {MASS_STAND} g, tips at 11.7 N, slides at μ under 0.19 "
                   "at 1 N, top edge 1.02 N backward and 1.17 N forward."},
        {"name": "Greys",
         "do": "1-bit: on the glass, look at the highlighter's 25% screen and the drawing's hatches (37.6% ink). "
               "4-grey: the panel, bought from Waveshare in mid-Nov 2026, is of the batch sold after 24 Oct 2023 "
               "that supports it, but its four steps have not been seen yet; watch the 4-grey part of Waveshare's "
               "demo for them. Only if 4-grey is chosen, run `panel.py --greytest`, which is built after stop (b).",
         "pass": "The screen and the hatches read as tone, not noise. With 4-grey: four distinct steps.",
         "record": "Photos, whether the demo's 4-grey part shows four steps, L* per step if you have a meter, and "
                   "whether the grey refresh flashes and how long it takes (Waveshare quotes 2.1 s)."},
        {"name": "Ghosting",
         "do": "After a full refresh, make 5 strip partials and 5 fast pages, photographing each under raking "
               "light; then a full refresh. Repeat with the case closed and warm.",
         "pass": "The full refresh leaves no residue. Between full refreshes the ghosting is acceptable to the eye, "
                 "and rows outside the strip's window do not change.",
         "record": "Photos, and the count at which ghosting first shows. Keep N = 5 or change it."},
        {"name": "Type legibility",
         "do": "Print the real-size PDFs at 100%; the 100 mm bar must measure within 0.5 mm. Read them at 60 cm. "
               "Then paint the type sheet on the glass with `--paint`, after stop (b).",
         "pass": "Every role reads at 60 cm. Watch the 18 px Small role: its 2.65 mm cap subtends about 15.2′.",
         "record": "Any role and size that fails, the highlighter's halo, and the g at 48–52 px, a hairline break "
                   "already accepted."},
        {"name": "Partial-refresh speed",
         "do": "Film at 60 fps or more. Time from the key's release to the strip starting and to the strip "
               "finishing, with the windowed strip on and off. Time the full and fast refreshes too. Try a coalesce "
               "of 1.0, 1.5 and 2.0 s.",
         "pass": "The strip starts within about 0.5 s and finishes within about 0.9 s; both are estimates and lower "
                 "bounds. No partial goes over 1.0 s, or the batch guard turns the quick modes off.",
         "record": "All the times, `PT_SCAN` 0 against 1, and the coalesce you prefer."},
        {"name": "Strip orientation",
         "do": "Show Today on the glass and tap once.",
         "pass": "The strip and its underline land along the chin, and the page reads upright. If the strip lands at "
                 "the top, the panel's row 0 is at the tail's edge: set the rotation to 180 and look again.",
         "record": "The rotation, 0 or 180, that puts the strip at the chin."},
        {"name": "Midnight full refresh",
         "do": "After stop (b). Leave the unit on past local midnight on each view in turn: Today, Now and Calendar.",
         "pass": "Each view gets one full refresh at midnight, and Today's drawing changes.",
         "record": "The time of the refresh on each view, and the ghosting before and after."},
        {"name": "Temperature, case closed",
         "do": "Tape thermocouples to the panel's back at the SoC's height and at the top band. Read them after 1 h "
               "idle and after 1 h of `stress --cpu 4`, with `vcgencmd measure_temp`, `vcgencmd get_throttled` and "
               "the room temperature. Keep the foil on.",
         "pass": "The panel stays at or under 40 °C, and its rise is within the estimates: 2–5 K idle, 4–8 K "
                 "sustained. The SoC does not throttle at idle.",
         "record": "All the temperatures, the throttle flags, and the contrast and ghosting when warm."},
    ]),
]


def fail(msg):
    sys.stderr.write("build_record: " + msg + "\n")
    sys.exit(1)


def r(x, places=1):
    """Round half up on the decimal text of x, so 0.15 gives 0.2 the way the data reads."""
    q = Decimal(1).scaleb(-places)
    return str(Decimal(repr(float(x))).quantize(q, rounding=ROUND_HALF_UP))


def esc(s):
    return html.escape(s, quote=False)


def inline_html(s):
    """Escape, then turn `code` into <code>code</code>."""
    parts = s.split("`")
    if len(parts) % 2 == 0:
        fail("unbalanced backticks in: " + s)
    return "".join(("<code>%s</code>" if i % 2 else "%s") % esc(p) for i, p in enumerate(parts))


def png_size(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        fail(SCREEN + " is not a PNG")
    return struct.unpack(">II", data[16:24])


def words(n):
    names = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
             "eleven", "twelve"]
    return names[n] if 0 <= n < len(names) else str(n)


def bed_text(bed):
    return "%s × %s × %s mm on the bed" % (r(bed[0]), r(bed[1]), r(bed[2]))


def values(report, meta):
    P = report["parts"]
    kn = report["key_numbers"]
    for k, p in P.items():
        if k not in PART_NAMES:
            fail("report.json part %r has no name in PART_NAMES" % k)
        if not p.get("fits_175"):
            fail("report.json says %s does not fit a 175 mm cube" % k)
    if sorted(meta["info"]) != sorted(P):
        fail("parts.json meta.info and report.json parts list different parts")

    def grams(k):
        return P[k]["volume_cm3"] * PETG

    unit_g = sum(grams(k) * n for k, n in UNIT.items())
    all_g = sum(grams(k) * n for k, n in WITH_GAUGE.items())
    gauge_g = sum(grams(k) for k in GAUGE_SET)

    screws = sum(f["qty"] for f in report["fasteners"]
                 if "insert" not in f["part"] and f.get("note") != "PROVISIONAL")
    ov = kn["overall"]
    wf, wp = kn["window_front_n0.002"], kn["window_panel_side_n1.6"]
    shell_bed = P["shell"]["bed_mm"]

    rows = []
    for k, p in P.items():
        b = p["bed_mm"]
        g = grams(k)
        if b[0] > 50 or b[1] > 50:
            spare = "%s / %s" % (r((BED - b[0]) / 2), r((BED - b[1]) / 2))
        else:
            spare = "—"
        name = '<a href="%s">%s</a>' % (esc(p["stl"]), esc(PART_NAMES[k]))
        rows.append('          <tr><td>%s</td><td class="m">%s × %s × %s</td><td class="m">%s</td>'
                    '<td class="m">%s</td><td class="m">%s</td></tr>'
                    % (name, r(b[0]), r(b[1]), r(b[2]), spare, r(p["volume_cm3"], 2), r(g) if g >= 0.1 else "&lt; 0.1"))

    fast = []
    for f in report["fasteners"]:
        where = f["where"]
        if where not in FASTENER_NOTES:
            fail("no note for the fastener at %r" % where)
        part = f["part"][0].upper() + f["part"][1:]
        fast.append('      <li><span class="key">%d ×</span><span class="val">%s<small>%s</small></span></li>'
                    % (f["qty"], esc(part), esc(FASTENER_NOTES[where])))

    fin = []
    for w in FINISHES:
        fin.append('      <li><span class="key name">%s</span><span class="val">%s<small>%s</small></span></li>'
                   % (esc(w["name"]), esc(w["text"]), esc(w["small"])))

    ways = []
    for w in FINISHES:
        period = "null" if w["period"] is None else "0x%06x" % w["period"]
        ways.append('    { id: %s, name: %s, shell: 0x%06x, rear: 0x%06x, backer: 0x%06x, period: %s, edge: 0x%06x, '
                    'eo: %s, note: %s }' % (json.dumps(w["id"]), json.dumps(w["name"], ensure_ascii=False),
                                            w["shell"], w["rear"], w["backer"], period, w["edge"], w["eo"],
                                            json.dumps(w["note"], ensure_ascii=False)))

    stand = int(Decimal(repr((NON_PETG_G + unit_g) / 10)).quantize(Decimal(1), rounding=ROUND_HALF_UP)) * 10
    wm = report["design_checks"]["wordmark_layer1"]
    foam = report["design_checks"]["foam_pads"]
    return {
        "BYLINE_DIMS": "%s × %s × %s" % (r(ov["W"], 0), r(ov["D"], 0), r(ov["H_from_desk"], 0)),
        "PRINTED_COUNT": str(len(meta["printed"])),
        "PRINTED_WORD": words(len(meta["printed"])),
        "SCREW_COUNT": str(screws),
        "SCREW_WORD": words(screws),
        "W": r(ov["W"]), "D": r(ov["D"]), "H": r(ov["H_from_desk"]), "W_KEY": r(ov["W_with_key"]),
        "COLD_GAP": r(kn["cold_gap"]["gap_after_2.0_underside"]),
        "BEZEL_SIDE": r(kn["bezels"]["side"]), "BEZEL_TOP": r(kn["bezels"]["top"]),
        "BEZEL_CHIN": r(kn["bezels"]["chin"]),
        "WIN_FRONT": "%s × %s" % (r(wf["width"]), r(wf["s_to"] - wf["s_from"])),
        "WIN_PANEL": "%s × %s" % (r(wp["width"]), r(wp["s_to"] - wp["s_from"])),
        "VENT_HOT": "%d" % report["vent_areas_mm2"]["hot_channel_effective"],
        "VENT_COLD": "%d" % report["vent_areas_mm2"]["cold_channel_effective"],
        "TOP_SLOTS": str(report["vent_areas_mm2"]["top_land"]["slots"]),
        "MASS_UNIT": r(unit_g, 0), "MASS_ALL": r(all_g, 0), "MASS_GAUGE": r(gauge_g, 0), "MASS_STAND": str(stand),
        "SHELL_BED_XY": "%s × %s" % (r(shell_bed[0]), r(shell_bed[1])), "SHELL_BED_Z": r(shell_bed[2]),
        "SHELL_SPARE": r((BED - shell_bed[0]) / 2),
        "KEY_UP": r(kn["key"]["centre_y"], 0), "KEY_REAR": r(kn["key"]["centre_z"], 0),
        "KEY_PROUD": r(kn["key"]["proud"]), "KEY_CUT": r(kn["key"]["cut_s"]),
        "SADDLE_J2": r(kn["saddle_to_j2_housing"], 2),
        "HAT_TO_PI": r(kn["hat_header_to_pi_underside_allowance"], 2),
        "MARK_NARROW": r(wm["narrowest_face_between_parts"]["mm"], 2),
        "MARK_COUNTER": r(wm["counters"][0]["area_mm2"], 2),
        "FOAM_TOP": r(foam["top_margin_to_window"]), "FOAM_BOTTOM": r(foam["bottom_margin_to_window"]),
        "P4_SKIN": r(P["key_carrier"]["min_wall"]["mm"]),
        "BED_SHELL": bed_text(P["shell"]["bed_mm"]), "BED_REAR": bed_text(P["rear_plate"]["bed_mm"]),
        "BED_BACKER": bed_text(P["backer"]["bed_mm"]), "BED_CARRIER": bed_text(P["key_carrier"]["bed_mm"]),
        "BED_GAUGE": bed_text(P["fit_gauge"]["bed_mm"]), "BED_SHOE": bed_text(P["key_shoe"]["bed_mm"]),
        "BED_TABLE": "\n".join(rows),
        "FASTENER_ROWS": "\n".join(fast),
        "FINISH_ROWS": "\n".join(fin),
        "WAYS_JS": ",\n".join(ways),
    }


def tests_html(v):
    out, n = [], 0
    for group, rows in TESTS:
        out.append('    <div class="cap">%s</div>' % esc(group))
        out.append('    <ol class="ledger">')
        for t in rows:
            n += 1
            out.append('      <li><span class="key"><b>%02d</b> · %s</span><span class="val">%s'
                       '<small>Pass: %s</small><small>Record: %s</small></span></li>'
                       % (n, esc(t["name"]), inline_html(t["do"]), inline_html(t["pass"].format(**v)),
                          inline_html(t["record"].format(**v))))
        out.append("    </ol>")
    return "\n".join(out)


def tests_md(v):
    out = ["# Smylte desk unit G2, Rev E: hardware tests", "",
           "Generated by `record/build_record.py` from the same list as § VII of `index.html`. Do not edit it by "
           "hand; edit `TESTS` in the script and rebuild.", "",
           "Run them in this order. Each test says what to do, what passes and what to record.", ""]
    n = 0
    for group, rows in TESTS:
        out += ["## " + group, ""]
        for t in rows:
            n += 1
            out += ["### %02d · %s" % (n, t["name"]), "",
                    "- **Do:** " + t["do"].format(**v),
                    "- **Pass:** " + t["pass"].format(**v),
                    "- **Record:** " + t["record"].format(**v), ""]
    return "\n".join(out)


def select_screen(template, have_screen):
    """Keep the image block or Rev D's mock block between the @@screen markers."""
    lines = template.split("\n")
    marks = {}
    for i, line in enumerate(lines):
        m = re.match(r"\s*// @@screen-(image|mock|end)\s*$", line)
        if m:
            if m.group(1) in marks:
                fail("template has two @@screen-%s markers" % m.group(1))
            marks[m.group(1)] = i
    if sorted(marks) != ["end", "image", "mock"] or not marks["image"] < marks["mock"] < marks["end"]:
        fail("template needs @@screen-image, @@screen-mock and @@screen-end, in that order")
    a, b, c = marks["image"], marks["mock"], marks["end"]
    keep = lines[a + 1:b] if have_screen else lines[b + 1:c]
    return "\n".join(lines[:a] + keep + lines[c + 1:])


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--allow-missing-screen", action="store_true",
                    help="if screen/today-half-1bit.png is missing, keep Rev D's drawn sample screen instead of failing")
    args = ap.parse_args()

    with open(TEMPLATE, encoding="utf-8") as f:
        template = f.read()
    with open(PARTS, encoding="utf-8") as f:
        parts_text = f.read().strip()
    with open(REPORT, encoding="utf-8") as f:
        report = json.load(f)
    parts = json.loads(parts_text)
    if "</" in parts_text:
        fail("parts.json contains '</', which would end the script element")

    have_screen = os.path.exists(SCREEN)
    if not have_screen and not args.allow_missing_screen:
        fail("missing %s. Generate the screen previews first, or rebuild with --allow-missing-screen to keep "
             "Rev D's drawn sample screen for testing." % SCREEN)

    v = values(report, parts["meta"])
    v["TEST_ROWS"] = tests_html(v)
    v["PARTS_JSON"] = parts_text
    if have_screen:
        with open(SCREEN, "rb") as f:
            png = f.read()
        if png_size(png) != (800, 480):
            fail("%s is %d × %d; the panel is 800 × 480" % ((SCREEN,) + png_size(png)))
        v["SCREEN_SRC"] = '"data:image/png;base64,' + base64.b64encode(png).decode("ascii") + '"'

    page = select_screen(template, have_screen)
    unknown = sorted(set(re.findall(r"\{\{([A-Z0-9_]+)\}\}", page)) - set(v))
    if unknown:
        fail("template placeholders with no value: " + ", ".join(unknown))
    page = re.sub(r"\{\{([A-Z0-9_]+)\}\}", lambda m: v[m.group(1)], page)

    with open(OUT_HTML, "w", encoding="utf-8", newline="\n") as f:
        f.write(page)
    with open(OUT_MD, "w", encoding="utf-8", newline="\n") as f:
        f.write(tests_md(v))
    print("wrote %s (%d bytes, screen: %s)" % (OUT_HTML, os.path.getsize(OUT_HTML),
                                               "screen/today-half-1bit.png" if have_screen else "Rev D's mock"))
    print("wrote %s (%d bytes)" % (OUT_MD, os.path.getsize(OUT_MD)))


if __name__ == "__main__":
    main()
