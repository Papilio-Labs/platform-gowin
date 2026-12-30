import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

BUILDER_DIR = Path(__file__).resolve().parents[1] / "builder"


def load(name):
    spec = importlib.util.spec_from_file_location(name, BUILDER_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


oss = load("oss_flow")
hdmi = load("hdmi_lvds")


def cell(bel, diff="P", diff_type="TLVDS_OBUF", io_type="LVCMOS33D"):
    attributes = {"NEXTPNR_BEL": bel}
    if io_type:
        attributes[f"&IO_TYPE={io_type}"] = "1"
    return {"type": "OBUF", "parameters": {"DIFF": diff, "DIFF_TYPE": diff_type}, "attributes": attributes}


def pnr_with(**cells):
    return {"modules": {"top": {"cells": cells}}}


class FakeTile(list):
    pass


class FindCellsTests(unittest.TestCase):
    def test_finds_positive_tlvds_pins_declared_lvcmos33d(self):
        pnr = pnr_with(a=cell("X55Y16/IOBA"), b=cell("X55Y23/IOBA"))
        self.assertEqual(sorted(hdmi.hdmi_cells(pnr)), [(16, 55), (23, 55)])

    def test_ignores_negative_pins_other_types_and_other_io_types(self):
        pnr = pnr_with(neg=cell("X55Y16/IOBB", diff="N"),
                       lvds=cell("X55Y23/IOBA", io_type="LVDS25"),
                       none=cell("X55Y24/IOBA", io_type=None),
                       elvds=cell("X55Y41/IOBA", diff_type="ELVDS_OBUF"),
                       plain={"type": "OBUF", "parameters": {}, "attributes": {"NEXTPNR_BEL": "X1Y1/IOBA"}})
        self.assertEqual(hdmi.hdmi_cells(pnr), [])

    def test_needs_fix_reads_the_routed_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            hdmi_json, other_json = Path(tmp) / "h.json", Path(tmp) / "o.json"
            hdmi_json.write_text(json.dumps(pnr_with(a=cell("X55Y16/IOBA"))))
            other_json.write_text(json.dumps(pnr_with(a=cell("X55Y16/IOBA", io_type="LVDS25"))))
            self.assertTrue(hdmi.needs_fix(hdmi_json))
            self.assertFalse(hdmi.needs_fix(other_json))
            self.assertFalse(hdmi.needs_fix(Path(tmp) / "missing.json"))


class PatchSourceTests(unittest.TestCase):
    def test_hook_goes_in_front_of_the_bitmap_statement_once(self):
        source = "def main():\n    x = 1\n" + hdmi.ANCHOR + "    return x\n"
        patched = hdmi.patch_source(source)
        self.assertIn("_hdmi_lvds.apply(db, tilemap, pnr, device)", patched)
        self.assertLess(patched.index("_hdmi_lvds.apply"), patched.index("fuse_bitmap"))
        compile(patched, "gowin_pack", "exec")

    def test_unknown_source_is_left_alone(self):
        self.assertIsNone(hdmi.patch_source("def main():\n    pass\n"))
        self.assertIsNone(hdmi.patch_source(hdmi.ANCHOR * 2))


class ApplyTests(unittest.TestCase):
    """apply() with a small fake chip: tile type 7 holds the pin, bank tile type 9 the bank."""

    def setUp(self):
        self.template = {"io": {"7": {"IOBA": [[0, 0, 1], [0, 1, 0]], "IOBB": [[1, 0, 1]]}},
                         "bank": {"9": [[2, 2, 1]]}}
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "t.json"
        self.path.write_text(json.dumps(self.template))
        grid = [[SimpleNamespace(ttyp=0) for _ in range(4)] for _ in range(4)]
        grid[1][3] = SimpleNamespace(ttyp=7)
        grid[0][0] = SimpleNamespace(ttyp=9)
        self.db = SimpleNamespace(grid=grid, bank_tiles={"1": (0, 0)})
        self.tilemap = {(r, c): [[0, 1, 0], [0, 0, 0], [0, 0, 0]] for r in range(4) for c in range(4)}

    def tearDown(self):
        self.dir.cleanup()

    def run_apply(self, pnr, device="GW2A-18"):
        import sys
        import types
        fake = types.ModuleType("apycula")
        fake.chipdb = SimpleNamespace(loc2bank=lambda db, row, col: "1")
        saved = {k: sys.modules.get(k) for k in ("apycula", "apycula.chipdb")}
        sys.modules["apycula"], sys.modules["apycula.chipdb"] = fake, fake.chipdb
        fake.__dict__["chipdb"] = fake.chipdb
        try:
            return hdmi.apply(self.db, self.tilemap, pnr, device, template_path=self.path)
        finally:
            for k, v in saved.items():
                if v is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = v

    def test_sets_pin_and_bank_bits_to_the_template(self):
        changed = self.run_apply(pnr_with(a=cell("X3Y1/IOBA")))
        self.assertEqual(self.tilemap[(1, 3)][0][:2], [1, 0])
        self.assertEqual(self.tilemap[(1, 3)][1][0], 1)
        self.assertEqual(self.tilemap[(0, 0)][2][2], 1)
        self.assertEqual(changed, 4)

    def test_nothing_changes_without_hdmi_outputs(self):
        before = {k: [row[:] for row in v] for k, v in self.tilemap.items()}
        self.assertEqual(self.run_apply(pnr_with(a=cell("X3Y1/IOBA", io_type="LVDS25"))), 0)
        self.assertEqual(self.tilemap, before)

    def test_other_devices_are_left_alone(self):
        self.assertEqual(self.run_apply(pnr_with(a=cell("X3Y1/IOBA")), device="GW1N-9C"), 0)


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.hdmi = self.root / "hdmi.json"
        self.hdmi.write_text(json.dumps(pnr_with(a=cell("X55Y16/IOBA"))))
        self.other = self.root / "other.json"
        self.other.write_text(json.dumps(pnr_with()))

    def tearDown(self):
        self.dir.cleanup()

    def tools(self, python="py"):
        return oss.OssTools("test", [], "yosys", "nextpnr", "gowin_pack", python=python)

    def test_hdmi_designs_run_through_the_wrapper(self):
        command = oss.gowin_pack_command(self.tools(), "GW2A-18", self.hdmi, "o.fs", ["--sspi_as_gpio"])
        self.assertEqual(command[0], "py")
        self.assertTrue(command[1].endswith("hdmi_pack.py"))
        self.assertEqual(command[2:], ["-d", "GW2A-18", "-o", "o.fs", "--sspi_as_gpio", str(self.hdmi)])

    def test_other_designs_use_the_plain_gowin_pack(self):
        command = oss.gowin_pack_command(self.tools(), "GW2A-18", self.other, "o.fs", [])
        self.assertEqual(command, ["gowin_pack", "-d", "GW2A-18", "-o", "o.fs", str(self.other)])

    def test_hdmi_without_a_suite_python_warns_and_packs_plain(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            command = oss.gowin_pack_command(self.tools(python=None), "GW2A-18", self.hdmi, "o.fs", [])
        self.assertEqual(command[0], "gowin_pack")
        self.assertIn("HDMI outputs", out.getvalue())

    def test_suite_python_is_found(self):
        lib = self.root / "lib"
        lib.mkdir()
        (lib / "python3.11.exe").touch()
        (lib / "python3.11-config").touch()
        self.assertEqual(oss._suite_python(lib), str(lib / "python3.11.exe"))
        self.assertIsNone(oss._suite_python(self.root / "none"))


class TemplateTests(unittest.TestCase):
    def test_template_is_complete(self):
        data = json.loads(hdmi.TEMPLATE.read_text(encoding="utf-8"))
        self.assertEqual(data["family"], "GW2A-18")
        self.assertEqual(sorted(data["io"]["58"]), ["IOBA", "IOBB"])
        self.assertEqual(sorted(data["bank"]), ["49", "51"])
        for bits in [*data["io"]["58"].values(), *data["bank"].values()]:
            self.assertTrue(all(len(b) == 3 and b[2] in (0, 1) for b in bits))


if __name__ == "__main__":
    unittest.main()
