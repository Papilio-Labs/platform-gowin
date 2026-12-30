"""
Make builder/data/hdmi_lvds_gw2a18.json from a bitstream that Gowin EDA built for a design
with HDMI outputs on true-LVDS pins (ELVDS_OBUF, IO_TYPE=LVCMOS33D).

Usage (with the Python of an OSS CAD Suite that has apycula):
    python make_hdmi_lvds_template.py <gowin_eda.fs> <pin tiles as row,col ...> > hdmi_lvds_gw2a18.json
Example (Retrocade):  ... project.fs 16,55 23,55 41,55 52,55
The pin tiles must all have identical bits; the banks are those of the tiles.
"""
import gzip
import json
import os
import pickle
import sys
import warnings

warnings.filterwarnings("ignore")
import apycula  # noqa: E402
from apycula import bslib, chipdb  # noqa: E402

FAMILY = "GW2A-18"


def table_bits(db, pos, table):
    ttyp = db.grid[pos[0]][pos[1]].ttyp
    bits = set()
    for values in (db.longval, db.shortval):
        for fuses in values.get(ttyp, {}).get(table, {}).values():
            bits |= set(fuses)
    return sorted(bits)


def main(fs_path, tiles):
    db = pickle.load(gzip.open(os.path.join(os.path.dirname(apycula.__file__), f"{FAMILY}.pickle"), "rb"))
    ref = chipdb.tile_bitmap(db, bslib.read_bitstream(fs_path)[0], empty=True)

    def values(pos, table):
        return [[r, c, ref[pos][r][c]] for r, c in table_bits(db, pos, table)]

    io, bank = {}, {}
    for pos in tiles:
        ttyp = str(db.grid[pos[0]][pos[1]].ttyp)
        entry = {t: values(pos, t) for t in ("IOBA", "IOBB")}
        if io.setdefault(ttyp, entry) != entry:
            sys.exit(f"tile {pos} differs from another tile of type {ttyp}")
        bank_pos = db.bank_tiles[chipdb.loc2bank(db, *pos)]
        bank[str(db.grid[bank_pos[0]][bank_pos[1]].ttyp)] = values(bank_pos, "BANK")
    json.dump({"family": FAMILY, "source": "Gowin EDA bitstream, ELVDS_OBUF IO_TYPE=LVCMOS33D",
               "io": io, "bank": bank}, sys.stdout, separators=(",", ":"))


if __name__ == "__main__":
    main(sys.argv[1], [tuple(int(x) for x in t.split(",")) for t in sys.argv[2:]])
