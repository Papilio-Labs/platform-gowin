"""
HDMI outputs on true-LVDS pins in the open-source flow.

Gowin EDA drives the HDMI pairs as 3.3 V emulated differential outputs
(ELVDS_OBUF, IO_TYPE=LVCMOS33D) even on true-LVDS pins. gowin_pack refuses
ELVDS_OBUF there, so the open-source flow uses TLVDS_OBUF, and gowin_pack encodes
that as LVDS25 with a 1.2 V bank. The Retrocade then shows no picture
(measured on the board: 0 of 5 loads, against 5 of 5 with Gowin's bits).

This module applies Gowin EDA's encoding of those pins and their banks. It only acts
on TLVDS_OBUF cells that the constraints declare IO_TYPE=LVCMOS33D; every other
design is packed by the unchanged gowin_pack. The bits come from a template made from
a Gowin EDA bitstream by tools/make_hdmi_lvds_template.py.
"""
import json
import re
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent / "data" / "hdmi_lvds_gw2a18.json"
FAMILY = "GW2A-18"
# gowin_pack's main() builds the bitmap from the tile map with this statement. The hook goes just before it.
ANCHOR = "    main_map = chipdb.fuse_bitmap(db, tilemap)\n"
HOOK = ("    import sys as _sys; _sys.path.insert(0, {dir!r}); import hdmi_lvds as _hdmi_lvds\n"
        "    _hdmi_lvds.apply(db, tilemap, pnr, device)\n")

_BEL = re.compile(r"^X(\d+)Y(\d+)/IOB([AB])$")


def hdmi_cells(pnr):
    """(row, col) of every TLVDS_OBUF positive pin that the constraints declare LVCMOS33D."""
    found = []
    for cell in pnr["modules"]["top"]["cells"].values():
        if cell.get("parameters", {}).get("DIFF_TYPE") != "TLVDS_OBUF" or cell["parameters"].get("DIFF") != "P":
            continue
        if "&IO_TYPE=LVCMOS33D" not in cell.get("attributes", {}):
            continue
        match = _BEL.match(cell["attributes"].get("NEXTPNR_BEL", ""))
        if match:
            found.append((int(match.group(2)), int(match.group(1))))
    return found


def needs_fix(pnr_json_path):
    """True if the routed design has HDMI-style outputs that gowin_pack encodes wrongly."""
    path = Path(pnr_json_path)
    if not path.is_file():
        return False  # nothing routed; gowin_pack reports the missing file itself
    return bool(hdmi_cells(json.loads(path.read_text(encoding="utf-8"))))


def _set(tilemap, pos, bits):
    changed = 0
    tile = tilemap[pos]
    for row, col, value in bits:
        if tile[row][col] != value:
            tile[row][col] = value
            changed += 1
    return changed


def apply(db, tilemap, pnr, device, template_path=TEMPLATE):
    """Called by the patched gowin_pack: put Gowin's bits into the HDMI pin and bank tiles."""
    from apycula import chipdb
    cells = hdmi_cells(pnr)
    if not cells:
        return 0
    if device != FAMILY:
        print(f"HDMI output fix: no template for {device}, packed as gowin_pack would")
        return 0
    template = json.loads(Path(template_path).read_text(encoding="utf-8"))
    changed = 0
    banks = set()
    for row, col in cells:
        io = template["io"].get(str(db.grid[row][col].ttyp))
        if io is None:
            print(f"HDMI output fix: no template for tile type {db.grid[row][col].ttyp} at {(row, col)}")
            continue
        for table in ("IOBA", "IOBB"):
            changed += _set(tilemap, (row, col), io[table])
        banks.add(chipdb.loc2bank(db, row, col))
    for bank in sorted(banks):
        pos = db.bank_tiles[bank]
        bits = template["bank"].get(str(db.grid[pos[0]][pos[1]].ttyp))
        if bits is None:
            print(f"HDMI output fix: no bank template for bank {bank}")
            continue
        changed += _set(tilemap, pos, bits)
    print(f"HDMI output fix: {len(cells)} pairs, {changed} bits set to Gowin EDA's values")
    return changed


def patch_source(source):
    """gowin_pack source with the hook added, or None if its main() has changed."""
    if source.count(ANCHOR) != 1:
        return None
    hook = HOOK.format(dir=str(Path(__file__).resolve().parent))
    return source.replace(ANCHOR, hook + ANCHOR)
