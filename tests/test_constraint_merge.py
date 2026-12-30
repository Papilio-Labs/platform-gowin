import importlib.util
import runpy
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

BUILDER_DIR = Path(__file__).resolve().parents[1] / "builder"
spec = importlib.util.spec_from_file_location("oss_flow_merge", BUILDER_DIR / "oss_flow.py")
oss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oss)

fpga_builder = runpy.run_path(str(BUILDER_DIR / "fpga_builder.py"),
                              init_globals={"Import": lambda _: None, "env": {}})
update_gprj_file = fpga_builder["update_gprj_file"]
ConstraintError = fpga_builder["ConstraintError"]

EMPTY_LIBS = {"verilog": [], "vhdl": [], "headers": []}


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def make_project(root, cst_files, gprj_files=()):
    fpga = root / "fpga"
    csts = [write(fpga / "constraints" / name, text) for name, text in cst_files.items()]
    entries = "".join(f'<File path="{p}" type="file.cst" enable="1"/>' for p in gprj_files)
    gprj = write(fpga / "project.gprj",
                 f'<?xml version="1.0"?><Project><FileList>{entries}</FileList></Project>')
    return fpga, gprj, {"verilog": [], "vhdl": [], "headers": [], "constraints": sorted(csts)}


def gprj_csts(gprj):
    return [f.get("path") for f in ET.parse(gprj).getroot().find("FileList") if f.get("type") == "file.cst"]


class ClashTests(unittest.TestCase):
    def check(self, files):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [write(Path(tmp) / name, text) for name, text in files.items()]
            return oss.check_constraint_clashes(paths)

    def test_clean_files_pass(self):
        self.assertEqual(self.check({"a.cst": 'IO_LOC "x" P6;\n', "b.cst": 'IO_LOC "y" P8;\n'}), [])

    def test_same_port_on_two_pins_names_both_files_and_lines(self):
        with self.assertRaises(oss.OssFlowError) as caught:
            self.check({"a.cst": '// c\nIO_LOC "x" P6;\n', "b.cst": '\n\nio_loc "x" P8;\n'})
        message = str(caught.exception)
        self.assertIn("a.cst:2", message)
        self.assertIn("b.cst:3", message)

    def test_two_ports_on_one_pin_is_an_error(self):
        with self.assertRaisesRegex(oss.OssFlowError, "pin P6"):
            self.check({"a.cst": 'IO_LOC "x" P6;\n', "b.cst": 'IO_LOC "y" p6;\n'})

    def test_same_port_same_pin_is_only_a_warning(self):
        warnings = self.check({"a.cst": 'IO_LOC "x" P6;\n', "b.cst": 'IO_LOC "x" P6;\n'})
        self.assertEqual(len(warnings), 1)
        self.assertIn("a.cst:1", warnings[0])

    def test_comments_are_skipped(self):
        self.assertEqual(self.check({"a.cst": '// IO_LOC "x" P6;\n', "b.cst": 'IO_LOC "x" P8;\n/* IO_LOC "z" P8; */\n'}), [])


class GprjTests(unittest.TestCase):
    def test_merged_file_is_the_only_cst_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpga, gprj, sources = make_project(Path(tmp), {"a.cst": 'IO_LOC "x" P6;\n', "b.cst": 'IO_LOC "y" P8;\n'})
            merged = oss.merge_constraints(sources["constraints"], fpga / "impl" / "constraints_merged.cst",
                                           header=fpga_builder["MERGED_CST_HEADER"])
            self.assertTrue(update_gprj_file(gprj, sources, fpga, EMPTY_LIBS, Path(tmp) / "libdeps", merged))
            self.assertEqual(gprj_csts(gprj), ["impl/constraints_merged.cst"])
            text = merged.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("// Generated file"))
            self.assertLess(text.index("// a.cst"), text.index("// b.cst"))
            self.assertIn('IO_LOC "y" P8;', text)

    def test_single_file_is_listed_as_before(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpga, gprj, sources = make_project(Path(tmp), {"pins.cst": 'IO_LOC "x" P6;\n'})
            update_gprj_file(gprj, sources, fpga, EMPTY_LIBS, Path(tmp) / "libdeps")
            self.assertEqual(gprj_csts(gprj), ["constraints/pins.cst"])
            self.assertFalse((fpga / "impl").exists())

    def test_stale_merged_entry_is_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpga, gprj, sources = make_project(Path(tmp), {"pins.cst": 'IO_LOC "x" P6;\n'},
                                               gprj_files=["impl/constraints_merged.cst"])
            update_gprj_file(gprj, sources, fpga, EMPTY_LIBS, Path(tmp) / "libdeps")
            self.assertEqual(gprj_csts(gprj), ["constraints/pins.cst"])

    def test_hand_added_cst_outside_constraints_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpga, gprj, sources = make_project(Path(tmp), {"pins.cst": 'IO_LOC "x" P6;\n'},
                                               gprj_files=["extra/old.cst"])
            with self.assertRaisesRegex(ConstraintError, "outside fpga/constraints"):
                update_gprj_file(gprj, sources, fpga, EMPTY_LIBS, Path(tmp) / "libdeps")


class GprjOutsideTests(unittest.TestCase):
    def test_cst_in_another_impl_folder_is_not_taken_for_the_generated_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpga, gprj, sources = make_project(Path(tmp), {"pins.cst": 'IO_LOC "x" P6;\n'},
                                               gprj_files=["impl/vendor/constraints_merged.cst"])
            with self.assertRaisesRegex(ConstraintError, "outside fpga/constraints"):
                update_gprj_file(gprj, sources, fpga, EMPTY_LIBS, Path(tmp) / "libdeps")

    def test_two_outside_cst_files_are_an_error_even_without_a_constraints_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpga, gprj, sources = make_project(Path(tmp), {}, gprj_files=["a.cst", "b.cst"])
            with self.assertRaisesRegex(ConstraintError, "outside fpga/constraints"):
                update_gprj_file(gprj, sources, fpga, EMPTY_LIBS, Path(tmp) / "libdeps")

    def test_one_outside_cst_alone_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpga, gprj, sources = make_project(Path(tmp), {}, gprj_files=["a.cst"])
            update_gprj_file(gprj, sources, fpga, EMPTY_LIBS, Path(tmp) / "libdeps")
            self.assertEqual(gprj_csts(gprj), ["a.cst"])


class CommentTests(unittest.TestCase):
    def test_block_delimiters_inside_line_comments_do_not_hide_pins(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = write(Path(tmp) / "a.cst", '// old block began with /*\nIO_LOC "x" P6;\n// ended with */\n')
            b = write(Path(tmp) / "b.cst", 'IO_LOC "x" P8;\n')
            with self.assertRaisesRegex(oss.OssFlowError, "a.cst:2"):
                oss.check_constraint_clashes([a, b])


if __name__ == "__main__":
    unittest.main()
