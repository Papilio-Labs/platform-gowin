import importlib.util
import runpy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

BUILDER_DIR = Path(__file__).resolve().parents[1] / "builder"
spec = importlib.util.spec_from_file_location("oss_flow", BUILDER_DIR / "oss_flow.py")
oss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oss)

fpga_builder = runpy.run_path(str(BUILDER_DIR / "fpga_builder.py"),
                              init_globals={"Import": lambda _: None, "env": {}})


def make_suite(root, tools=("yosys", "nextpnr-himbaechel", "gowin_pack", "ghdl")):
    (Path(root) / "bin").mkdir(parents=True)
    (Path(root) / "lib").mkdir()
    for name in tools:
        (Path(root) / "bin" / f"{name}.exe").touch()
    return Path(root)


class ToolchainSettingTests(unittest.TestCase):
    def test_default_is_gowin(self):
        self.assertEqual(oss.get_toolchain(None), "gowin")
        self.assertEqual(oss.get_toolchain(""), "gowin")

    def test_values_are_case_insensitive(self):
        self.assertEqual(oss.get_toolchain("OSS"), "oss")
        self.assertEqual(oss.get_toolchain(" gowin "), "gowin")

    def test_unknown_value_names_the_allowed_ones(self):
        with self.assertRaisesRegex(oss.OssFlowError, "gowin, oss"):
            oss.get_toolchain("vivado")

    def test_builder_reads_the_board_setting(self):
        class Env:
            def __init__(self, value):
                self.value = value

            def BoardConfig(self):
                return self

            def get(self, name, default=None):
                return self.value if name == "build.fpga_toolchain" and self.value else default

        get = fpga_builder["get_fpga_toolchain"]
        self.assertEqual(get(Env(None)), "gowin")
        self.assertEqual(get(Env("oss")), "oss")

    def test_default_build_never_enters_the_oss_path(self):
        action = fpga_builder["build_fpga_action"]
        calls = []

        class Env:
            def __init__(self, value, root):
                self.value, self.root = value, root

            def get(self, name):
                return str(self.root) if name == "PROJECT_DIR" else None

            def BoardConfig(self):
                return self

            # BoardConfig().get
            def __getattr__(self, name):
                raise AttributeError(name)

        class Board:
            def __init__(self, value):
                self.value = value

            def get(self, name, default=None):
                return self.value if name == "build.fpga_toolchain" and self.value else default

        with tempfile.TemporaryDirectory() as temporary:
            for value, expect_oss in (("", False), ("gowin", False), ("oss", True)):
                env = Env(value, temporary)
                env.BoardConfig = lambda board=Board(value): board
                with patch.dict(action.__globals__, {"build_fpga_oss": lambda *a: calls.append("oss") or 0}):
                    result = action(None, None, env)
                self.assertEqual("oss" in calls, expect_oss, value)
                self.assertEqual(result, 0)
                calls.clear()


class SourceTrackingTests(unittest.TestCase):
    def test_oss_sdc_is_a_source_dependency(self):
        get_sources = fpga_builder["get_fpga_sources"]

        class Board:
            def get(self, name, default=None):
                return {"build.fpga_toolchain": "oss", "build.oss_sdc": "timing.sdc"}.get(name, default)

        class Env:
            def get(self, name):
                return "C:/project" if name == "PROJECT_DIR" else None

            def BoardConfig(self):
                return Board()

            def GetProjectOption(self, name, default):
                return default

        sources = get_sources(Env())
        self.assertIn(str(Path("C:/project") / "timing.sdc"), sources)


class ToolLookupTests(unittest.TestCase):
    def test_setting_beats_environment_beats_package_beats_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            setting = make_suite(root / "setting")
            env_suite = make_suite(root / "env")
            package = make_suite(root / "package")
            which = lambda name: f"/usr/bin/{name}"
            environ = {"OSS_CAD_SUITE": str(env_suite)}

            tools = oss.find_oss_tools(str(setting), environ, str(package), which)
            self.assertIn("board_build.oss_cad_suite_path", tools.source)
            tools = oss.find_oss_tools("", environ, str(package), which)
            self.assertIn("OSS_CAD_SUITE", tools.source)
            tools = oss.find_oss_tools("", {}, str(package), which)
            self.assertIn("tool-oss-cad-suite", tools.source)
            tools = oss.find_oss_tools("", {}, None, which)
            self.assertEqual(tools.source, "PATH")

    def test_relative_suite_path_becomes_absolute(self):
        with tempfile.TemporaryDirectory() as temporary:
            make_suite(Path(temporary) / "tools" / "suite")
            previous = oss.os.getcwd()
            oss.os.chdir(temporary)
            try:
                tools = oss.find_oss_tools("tools/suite", {}, None, lambda name: None)
            finally:
                oss.os.chdir(previous)
            for path in [tools.yosys, tools.nextpnr, tools.gowin_pack, *tools.path_dirs]:
                self.assertTrue(Path(path).is_absolute(), path)

    def test_bin_and_lib_both_go_on_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            suite = make_suite(Path(temporary) / "suite")
            tools = oss.find_oss_tools(str(suite), {}, None, lambda name: None)
            self.assertEqual(tools.path_dirs, [str(suite / "bin"), str(suite / "lib")])
            path = tools.environment({"PATH": "base"})["PATH"].split(oss.os.pathsep)
            self.assertEqual(path, [str(suite / "bin"), str(suite / "lib"), "base"])
            self.assertTrue(tools.yosys.endswith("yosys.exe"))

    def test_explicit_path_without_tools_fails_instead_of_falling_through(self):
        with tempfile.TemporaryDirectory() as temporary:
            with self.assertRaisesRegex(oss.OssFlowError, "oss_cad_suite_path"):
                oss.find_oss_tools(temporary, {}, None, lambda name: f"/usr/bin/{name}")

    def test_nothing_found_lists_where_it_looked(self):
        with self.assertRaises(oss.OssFlowError) as caught:
            oss.find_oss_tools("", {}, None, lambda name: None)
        message = str(caught.exception)
        for place in ("OSS_CAD_SUITE", "tool-oss-cad-suite", "PATH"):
            self.assertIn(place, message)

    def test_yowasp_fallback(self):
        found = {"yowasp-yosys", "yowasp-nextpnr-himbaechel-gowin", "gowin_pack"}
        which = lambda name: f"/venv/{name}" if name in found else None
        tools = oss.find_oss_tools(use_yowasp=True, which=which)
        self.assertTrue(tools.yowasp)
        self.assertEqual(tools.yosys, "/venv/yowasp-yosys")
        with self.assertRaisesRegex(oss.OssFlowError, "pip install"):
            oss.find_oss_tools(use_yowasp=True, which=lambda name: None)


class BitstreamTests(unittest.TestCase):
    def test_fs_to_bin_packs_rows_msb_first(self):
        with tempfile.TemporaryDirectory() as temporary:
            fs, binary = Path(temporary) / "a.fs", Path(temporary) / "a.bin"
            fs.write_text("1010010111000011\r\n00000001\r\n\r\n1111000011110000\r\n")
            size = oss.fs_to_bin(fs, binary)
            self.assertEqual(size, 5)
            self.assertEqual(binary.read_bytes(), bytes([0xA5, 0xC3, 0x01, 0xF0, 0xF0]))

    def test_rows_of_unequal_width_are_concatenated(self):
        with tempfile.TemporaryDirectory() as temporary:
            fs, binary = Path(temporary) / "a.fs", Path(temporary) / "a.bin"
            fs.write_text("1111\n1111\n" + "0" * 16 + "\n")
            self.assertEqual(oss.fs_to_bin(fs, binary), 3)
            self.assertEqual(binary.read_bytes(), b"\xff\x00\x00")

    def test_gowin_pack_metadata_comments_are_skipped(self):
        with tempfile.TemporaryDirectory() as temporary:
            fs, binary = Path(temporary) / "a.fs", Path(temporary) / "a.bin"
            fs.write_text("//CheckSum:0x1234\n//UserCode:0x0\n11110000\n")
            self.assertEqual(oss.fs_to_bin(fs, binary), 1)
            self.assertEqual(binary.read_bytes(), b"\xf0")

    def test_bad_lines_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            fs = Path(temporary) / "a.fs"
            fs.write_text("1010\nxyz\n")
            with self.assertRaisesRegex(oss.OssFlowError, "not a bitstream line"):
                oss.fs_to_bin(fs, Path(temporary) / "a.bin")
            fs.write_text("101\n")
            with self.assertRaisesRegex(oss.OssFlowError, "whole number of bytes"):
                oss.fs_to_bin(fs, Path(temporary) / "a.bin")


class ConstraintTests(unittest.TestCase):
    def test_io_port_without_io_type_warns(self):
        with tempfile.TemporaryDirectory() as temporary:
            cst = Path(temporary) / "pins.cst"
            cst.write_text(
                'IO_LOC "clk" H11;\n'
                'IO_PORT "clk" IO_TYPE=LVCMOS33 PULL_MODE=NONE;\n'
                '// IO_PORT "ignored" PULL_MODE=UP;\n'
                'IO_LOC "led" P9;\n'
                'IO_PORT "led" PULL_MODE=NONE DRIVE=8;\n')
            warnings = oss.check_io_types([cst])
            self.assertEqual(len(warnings), 1)
            self.assertIn('"led"', warnings[0])
            self.assertIn("pins.cst:5", warnings[0])
            self.assertIn("LVCMOS18", warnings[0])

    def test_commented_out_ports_do_not_warn(self):
        with tempfile.TemporaryDirectory() as temporary:
            cst = Path(temporary) / "pins.cst"
            cst.write_text(
                '# IO_PORT "hash" PULL_MODE=UP;\n'
                '// IO_PORT "slash" PULL_MODE=UP;\n'
                '/* IO_PORT "block"\n   PULL_MODE=UP; */\n'
                'IO_PORT "real" PULL_MODE=UP;\n')
            warnings = oss.check_io_types([cst])
            self.assertEqual(len(warnings), 1)
            self.assertIn('"real"', warnings[0])
            self.assertIn("pins.cst:5", warnings[0])

    def test_complete_constraints_do_not_warn(self):
        with tempfile.TemporaryDirectory() as temporary:
            cst = Path(temporary) / "pins.cst"
            cst.write_text('IO_PORT "a" io_type=LVCMOS33;\nIO_PORT "b" IO_TYPE=LVCMOS18 DRIVE=4;\n')
            self.assertEqual(oss.check_io_types([cst]), [])

    def test_several_constraint_files_are_combined(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "a.cst").write_text('IO_LOC "a" A1;')
            (root / "b.cst").write_text('IO_LOC "b" B1;')
            self.assertEqual(oss.merge_constraints([root / "a.cst"], root / "x.cst"), root / "a.cst")
            merged = oss.merge_constraints([root / "a.cst", root / "b.cst"], root / "x.cst")
            self.assertIn('"a"', merged.read_text())
            self.assertIn('"b"', merged.read_text())


class VhdlTests(unittest.TestCase):
    def test_tops_come_from_verilog_use_or_the_setting(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "a.vhd").write_text("entity sid6581 is\nend;\nentity sid_voice is\nend;")
            (root / "top.v").write_text("sid6581 u(.clk(clk));")
            self.assertEqual(oss.find_vhdl_tops([root / "a.vhd"], [root / "top.v"]), ["sid6581"])
            self.assertEqual(oss.find_vhdl_tops([root / "a.vhd"], [root / "top.v"], ["x"]), ["x"])

    def test_missing_ghdl_stops_with_install_step(self):
        tools = oss.OssTools("test", [], "yosys", "nextpnr", "pack", ghdl=None)
        with tempfile.TemporaryDirectory() as temporary:
            vhdl = Path(temporary) / "a.vhd"
            vhdl.write_text("entity e is end;")
            with self.assertRaises(oss.OssFlowError) as caught:
                oss.convert_vhdl(tools, [vhdl], [], temporary)
        self.assertIn("GHDL was not found", str(caught.exception))
        self.assertIn("winget install ghdl", str(caught.exception))

    def test_ghdl_command_and_output(self):
        tools = oss.OssTools("test", [], "yosys", "nextpnr", "pack", ghdl="ghdl")
        seen = []

        def runner(command, **kwargs):
            seen.append(command)
            return SimpleNamespace(returncode=0, stdout="module m;\nendmodule\n", stderr="warn")

        with tempfile.TemporaryDirectory() as temporary:
            vhdl = Path(temporary) / "a.vhd"
            vhdl.write_text("entity e is end;")
            outputs = oss.convert_vhdl(tools, [vhdl], [], temporary, ["e"], runner)
            self.assertEqual(outputs[0].read_text(), "module m;\nendmodule\n")
        self.assertEqual(seen[0][:7], ["ghdl", "--synth", "--std=08", "--ieee=synopsys",
                                       "-frelaxed", "--out=verilog", str(vhdl)])
        self.assertEqual(seen[0][-2:], ["-e", "e"])


class CommandTests(unittest.TestCase):
    tools = oss.OssTools("test", [], "yosys", "nextpnr-himbaechel", "gowin_pack")

    def test_nextpnr_command(self):
        command = oss.nextpnr_command(self.tools, "GW2A-LV18PG256C8/I7", "GW2A-18", "p.cst",
                                      "s.json", "p.json", sdc="t.sdc", extra=["--seed", "3"],
                                      vopts=["sspi_as_gpio"])
        self.assertEqual(command[:3], ["nextpnr-himbaechel", "--json", "s.json"])
        for pair in (["--device", "GW2A-LV18PG256C8/I7"], ["--vopt", "family=GW2A-18"],
                     ["--vopt", "cst=p.cst"], ["--vopt", "sspi_as_gpio"], ["--sdc", "t.sdc"]):
            self.assertIn(pair[1], command)
            self.assertEqual(command[command.index(pair[1]) - 1], pair[0])
        self.assertEqual(command[-2:], ["--seed", "3"])

    def test_pack_and_gpio_flags(self):
        options = {"build.use_sspi_as_gpio": "1", "build.use_jtag_as_gpio": "false"}
        vopts, flags = oss.gpio_options(lambda name, default="0": options.get(name, default))
        self.assertEqual((vopts, flags), (["sspi_as_gpio"], ["--sspi_as_gpio"]))
        command = oss.gowin_pack_command(self.tools, "GW2A-18", "p.json", "o.fs", flags)
        self.assertEqual(command, ["gowin_pack", "-d", "GW2A-18", "-o", "o.fs", "--sspi_as_gpio", "p.json"])

    def test_extra_arguments_are_split(self):
        self.assertEqual(oss.split_args("--seed 3 --placer-heap-alpha 0.1"),
                         ["--seed", "3", "--placer-heap-alpha", "0.1"])
        self.assertEqual(oss.split_list("a, b\nc"), ["a", "b", "c"])

    def test_yosys_script(self):
        script = oss.yosys_script(["a.v", "b.v"], ["inc"], "top", "gw2a", "out.json")
        self.assertIn("read_verilog -sv -I inc", script)
        self.assertIn('synth_gowin -top top -family gw2a -json "out.json"', script)

    def test_yosys_script_quotes_file_and_json_paths_with_spaces(self):
        script = oss.yosys_script(["C:/My Project/a.v"], ["include"], "top", "gw2a",
                                  "C:/My Project/out.json")
        self.assertIn('"C:/My Project/a.v"', script)
        self.assertIn('-json "C:/My Project/out.json"', script)

    def test_include_directory_with_a_space_is_refused(self):
        with self.assertRaisesRegex(oss.OssFlowError, "contains a space"):
            oss.yosys_script(["a.v"], ["C:/My Project/inc"], "top", "gw2a", "o.json")

    def test_headers_are_staged_without_spaces_in_the_include_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "My Lib").mkdir()
            (root / "My Lib" / "a.vh").write_text("`define A")
            (root / "b.vh").write_text("`define B")
            (root / "other").mkdir()
            (root / "other" / "b.vh").write_text("`define DIFFERENT")
            names, warnings = oss.stage_headers(
                [root / "My Lib" / "a.vh", root / "b.vh", root / "other" / "b.vh"], root / "include")
            self.assertEqual(names, ["a.vh", "b.vh"])
            self.assertEqual((root / "include" / "b.vh").read_text(), "`define B")
            self.assertEqual(len(warnings), 1)


class SummaryTests(unittest.TestCase):
    LOG = (
        "Info: Device utilisation:\n"
        "Info: \t                LUT4:    1122/  20736     5%\n"
        "Info: \t                 DFF:     591/  15552     3%\n"
        "Info: \t               BSRAM:       0/     46     0%\n"
        "Info: Max frequency for clock 'clk': 151.13 MHz (PASS at 27.00 MHz)\n"
        "Info: Max frequency for clock 'clk': 141.26 MHz (PASS at 27.00 MHz)\n"
    )

    def test_summary_uses_last_fmax_and_skips_unused_cells(self):
        resources, fmax = oss.summarize_pnr_log(self.LOG)
        self.assertEqual(resources, ["LUT4 1122/20736 (5%)", "DFF 591/15552 (3%)"])
        self.assertEqual(fmax, ["clk: 141.26 MHz (target 27.00 MHz, PASS)"])

    def test_print_summary(self):
        lines = []
        oss.print_summary(self.LOG, lines.append)
        self.assertTrue(lines[0].startswith("Resources: LUT4"))
        self.assertEqual(lines[1], "Fmax clk: 141.26 MHz (target 27.00 MHz, PASS)")


if __name__ == "__main__":
    unittest.main()
