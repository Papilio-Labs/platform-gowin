"""
Open-source FPGA flow for platform-gowin.

Yosys (synth_gowin) -> nextpnr-himbaechel -> gowin_pack, with an optional GHDL
step for VHDL. This module has no SCons or PlatformIO dependencies so it can be
unit tested directly; fpga_builder.py wires it into the build.

Select it with ``board_build.fpga_toolchain = oss`` (the default is ``gowin``).
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # for hdmi_lvds, next to this file
import hdmi_lvds  # noqa: E402

TOOLCHAINS = ("gowin", "oss")
DEFAULT_TOOLCHAIN = "gowin"
PACKAGE_NAME = "tool-oss-cad-suite"

GHDL_INSTALL_HELP = (
    "GHDL is needed to convert VHDL sources to Verilog for Yosys.\n"
    "Install it, then make sure `ghdl` is on PATH or in the OSS CAD Suite bin folder:\n"
    "  Windows: winget install ghdl.ghdl.ucrt64.mcode\n"
    "  Linux/macOS: use the OSS CAD Suite (it ships GHDL) or your package manager."
)

TRUE_VALUES = ("1", "true", "yes", "on")


class OssFlowError(RuntimeError):
    """A problem the user can fix; the message says how."""


def is_true(value):
    return str(value).strip().lower() in TRUE_VALUES


def get_toolchain(value):
    """Validate board_build.fpga_toolchain. Empty means the default (gowin)."""
    name = str(value if value not in (None, "") else DEFAULT_TOOLCHAIN).strip().lower()
    if name not in TOOLCHAINS:
        raise OssFlowError(
            f"Unknown board_build.fpga_toolchain '{value}'. Allowed values: "
            + ", ".join(TOOLCHAINS)
        )
    return name


def split_list(value):
    """Split a platformio.ini value on whitespace or commas."""
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        value = " ".join(value)
    return [item for item in re.split(r"[\s,]+", str(value)) if item]


def split_args(value):
    """Split extra command line arguments from platformio.ini (quotes allowed)."""
    if not value:
        return []
    import shlex
    if isinstance(value, (list, tuple)):
        value = " ".join(value)
    windows = sys.platform.startswith("win")
    return [a.strip('"') if windows else a for a in shlex.split(str(value), posix=not windows)]


# ---------------------------------------------------------------------------
# Finding the tools
# ---------------------------------------------------------------------------

def _exe(directory, name):
    for candidate in (name + ".exe", name):
        path = Path(directory) / candidate
        if path.is_file():
            return str(path)
    return None


class OssTools:
    """Resolved tool locations plus the directories to put on PATH."""

    def __init__(self, source, path_dirs, yosys, nextpnr, gowin_pack, ghdl=None, yowasp=False, python=None):
        self.source = source
        self.python = python  # the interpreter that has apycula, used to run gowin_pack with the HDMI output fix
        self.path_dirs = [str(d) for d in path_dirs]
        self.yosys = yosys
        self.nextpnr = nextpnr
        self.gowin_pack = gowin_pack
        self.ghdl = ghdl
        self.yowasp = yowasp

    def environment(self, base=None):
        env = dict(os.environ if base is None else base)
        if self.path_dirs:
            env["PATH"] = os.pathsep.join(self.path_dirs + [env.get("PATH", "")])
        return env


def _suite_python(lib_dir):
    """The Python of an OSS CAD Suite (lib/python3.x.exe or lib/python3), which has apycula."""
    for pattern in ("python3.*.exe", "python3.*", "python3.exe", "python3"):
        for candidate in sorted(Path(lib_dir).glob(pattern)):
            if candidate.is_file() and candidate.suffix in ("", ".exe"):
                return str(candidate)
    return None


def _suite_tools(root, source):
    """Tools in an OSS CAD Suite folder. bin and lib both go on PATH (yosys.exe exits without lib)."""
    root = Path(os.path.abspath(root))  # steps run in another folder, so no relative paths
    bin_dir, lib_dir = root / "bin", root / "lib"
    yosys = _exe(bin_dir, "yosys")
    nextpnr = _exe(bin_dir, "nextpnr-himbaechel")
    gowin_pack = _exe(bin_dir, "gowin_pack")
    if not (yosys and nextpnr and gowin_pack):
        return None
    dirs = [d for d in (bin_dir, lib_dir) if d.is_dir()]
    return OssTools(source, dirs, yosys, nextpnr, gowin_pack, ghdl=_exe(bin_dir, "ghdl"),
                    python=_suite_python(lib_dir))


def find_oss_tools(suite_path=None, environ=None, package_dir=None, which=None, use_yowasp=False):
    """
    Find yosys, nextpnr-himbaechel and gowin_pack.

    Order: board_build.oss_cad_suite_path, OSS_CAD_SUITE, the tool-oss-cad-suite
    PlatformIO package, then PATH. With use_yowasp the YoWASP wrappers on PATH
    are used instead of all of that.
    """
    environ = os.environ if environ is None else environ
    which = which or shutil.which
    tried = []

    if use_yowasp:
        yosys = which("yowasp-yosys")
        nextpnr = which("yowasp-nextpnr-himbaechel-gowin")
        gowin_pack = which("gowin_pack")
        if not (yosys and nextpnr and gowin_pack):
            raise OssFlowError(
                "board_build.oss_yowasp is set but yowasp-yosys, "
                "yowasp-nextpnr-himbaechel-gowin and gowin_pack were not all found on PATH.\n"
                "Install with: pip install yowasp-yosys yowasp-nextpnr-himbaechel-gowin apycula"
            )
        return OssTools("YoWASP on PATH", [], yosys, nextpnr, gowin_pack,
                        ghdl=which("ghdl"), yowasp=True)

    explicit = (
        ("board_build.oss_cad_suite_path", suite_path),
        ("OSS_CAD_SUITE environment variable", environ.get("OSS_CAD_SUITE")),
    )
    for label, value in explicit:
        if not value:
            continue
        tools = _suite_tools(value, f"{label} ({value})")
        if tools:
            tools.ghdl = tools.ghdl or which("ghdl")
            return tools
        raise OssFlowError(
            f"{label} points to '{value}', but yosys, nextpnr-himbaechel and "
            "gowin_pack were not all found in its bin folder."
        )

    tried.append("board_build.oss_cad_suite_path / OSS_CAD_SUITE (not set)")
    if package_dir:
        tools = _suite_tools(package_dir, f"PlatformIO package {PACKAGE_NAME}")
        if tools:
            tools.ghdl = tools.ghdl or which("ghdl")
            return tools
        tried.append(f"PlatformIO package {PACKAGE_NAME} at {package_dir} (no tools in bin)")
    else:
        tried.append(f"PlatformIO package {PACKAGE_NAME} (not installed)")

    yosys = which("yosys")
    nextpnr = which("nextpnr-himbaechel")
    gowin_pack = which("gowin_pack")
    if yosys and nextpnr and gowin_pack:
        dirs = []
        for tool in (yosys,):
            root = Path(tool).resolve().parent.parent
            if (root / "lib").is_dir() and (root / "bin").is_dir():
                dirs = [root / "bin", root / "lib"]
        return OssTools("PATH", dirs, yosys, nextpnr, gowin_pack, ghdl=which("ghdl"))
    tried.append("PATH (yosys, nextpnr-himbaechel and gowin_pack not all found)")

    raise OssFlowError(
        "The open-source FPGA tools were not found. Looked in:\n  - "
        + "\n  - ".join(tried)
        + "\nSet board_build.oss_cad_suite_path (or the OSS_CAD_SUITE environment variable) "
        "to an OSS CAD Suite folder, add a tool-oss-cad-suite package to platform_packages, "
        "or put the tools on PATH."
    )


# ---------------------------------------------------------------------------
# Constraints
# ---------------------------------------------------------------------------

_IO_PORT = re.compile(r"IO_PORT\s+\"?([^\"\s;]+)\"?\s*([^;]*);", re.IGNORECASE)


def check_io_types(cst_paths):
    """
    Return warnings for IO_PORT constraints without IO_TYPE.

    Without IO_TYPE the open-source flow assumes LVCMOS18, which can clash with
    the bank voltage of LVCMOS33 pins in the same bank (seen in round 1).
    """
    warnings = []
    for path in cst_paths:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        text = _strip_comments(text)
        for match in _IO_PORT.finditer(text):
            if "IO_TYPE" not in match.group(2).upper():
                line = text.count("\n", 0, match.start()) + 1
                warnings.append(
                    f"{Path(path).name}:{line}: IO_PORT \"{match.group(1)}\" has no IO_TYPE; "
                    "the default LVCMOS18 can clash with other pins in the same bank. "
                    "Add IO_TYPE=LVCMOS33 (or the type you need)."
                )
    return warnings


_IO_LOC = re.compile(r"IO_LOC\s+\"?([^\"\s;]+)\"?\s+([^;]*);", re.IGNORECASE)


_COMMENT = re.compile(r"/\*.*?\*/|(?://|#)[^\n]*", re.DOTALL)


def _strip_comments(text):
    # One pass, so text inside a // comment cannot open a /* block. Newlines stay for line numbers.
    return _COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def check_constraint_clashes(cst_paths):
    """
    Check IO_LOC lines across all constraint files before they are merged.

    Raises OssFlowError (naming the files and line numbers) when one port is
    placed on different pins, or when two ports share a pin. Returns warnings
    for a port placed on the same pin more than once.
    """
    entries = []  # (port, pins, file name, line)
    for path in cst_paths:
        text = _strip_comments(Path(path).read_text(encoding="utf-8", errors="replace"))
        for match in _IO_LOC.finditer(text):
            pins = tuple(p.strip().upper() for p in match.group(2).split(",") if p.strip())
            line = text.count("\n", 0, match.start()) + 1
            entries.append((match.group(1), pins, Path(path).name, line))

    errors, warnings = [], []
    by_port, by_pin = {}, {}
    for port, pins, name, line in entries:
        where = f"{name}:{line}"
        if port in by_port:
            first_pins, first_where = by_port[port]
            if first_pins == pins:
                warnings.append(f"port \"{port}\" is placed on {','.join(pins)} twice ({first_where} and {where}).")
            else:
                errors.append(f"port \"{port}\" is on {','.join(first_pins)} in {first_where} "
                              f"but on {','.join(pins)} in {where}.")
        else:
            by_port[port] = (pins, where)
        for pin in pins:
            if pin in by_pin and by_pin[pin][0] != port:
                errors.append(f"pin {pin} is used by \"{by_pin[pin][0]}\" in {by_pin[pin][1]} "
                              f"and by \"{port}\" in {where}.")
            else:
                by_pin.setdefault(pin, (port, where))
    if errors:
        raise OssFlowError("Constraint files clash:\n  " + "\n  ".join(errors))
    return warnings


def merge_constraints(cst_paths, out_path, header=None):
    """One cst file for the whole project: the file itself, or a combined copy for several."""
    cst_paths = [Path(p) for p in cst_paths]
    if len(cst_paths) == 1:
        return cst_paths[0]
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as out:
        if header:
            out.write(header.rstrip("\n") + "\n")
        for path in cst_paths:
            out.write(f"// {path.name}\n")
            out.write(path.read_text(encoding="utf-8", errors="replace"))
            out.write("\n")
    return out_path


# ---------------------------------------------------------------------------
# Bitstream conversion
# ---------------------------------------------------------------------------

def fs_to_bin(fs_path, bin_path):
    """
    Convert a Gowin .fs text bitstream to a .bin.

    Each line is a row of '0'/'1' characters; rows are concatenated and packed
    MSB first. Returns the number of bytes written.
    """
    bits = []
    for number, line in enumerate(Path(fs_path).read_text(encoding="ascii").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("//"):
            continue  # blank lines and gowin_pack metadata (//CheckSum, //UserCode)
        if set(line) - {"0", "1"}:
            raise OssFlowError(f"{fs_path}:{number}: not a bitstream line: {line[:40]!r}")
        bits.append(line)
    bitstring = "".join(bits)
    if len(bitstring) % 8:
        raise OssFlowError(f"{fs_path}: {len(bitstring)} bits is not a whole number of bytes")
    data = int(bitstring, 2).to_bytes(len(bitstring) // 8, "big") if bitstring else b""
    Path(bin_path).write_bytes(data)
    return len(data)


# ---------------------------------------------------------------------------
# VHDL
# ---------------------------------------------------------------------------

_ENTITY = re.compile(r"^\s*entity\s+(\w+)\s+is\b", re.IGNORECASE | re.MULTILINE)


def find_vhdl_tops(vhdl_files, verilog_files, configured=()):
    """
    VHDL entities to hand to GHDL. A configured list wins; otherwise every
    entity whose name appears in the Verilog sources is a top.
    """
    if configured:
        return list(configured)
    entities = []
    for path in vhdl_files:
        entities.extend(_ENTITY.findall(Path(path).read_text(encoding="utf-8", errors="replace")))
    verilog_text = "\n".join(
        Path(p).read_text(encoding="utf-8", errors="replace") for p in verilog_files
    )
    tops = []
    for name in dict.fromkeys(entities):
        if re.search(r"\b%s\b" % re.escape(name), verilog_text):
            tops.append(name)
    return tops


def ghdl_command(ghdl, vhdl_files, top):
    return [
        ghdl, "--synth", "--std=08", "--ieee=synopsys", "-frelaxed", "--out=verilog",
        *[str(f) for f in vhdl_files], "-e", top,
    ]


def convert_vhdl(tools, vhdl_files, verilog_files, work_dir, configured_tops=(), runner=subprocess.run):
    """Run GHDL on the VHDL sources; return the generated Verilog files."""
    if not vhdl_files:
        return []
    if not tools.ghdl:
        raise OssFlowError("VHDL sources found but GHDL was not found.\n" + GHDL_INSTALL_HELP)
    tops = find_vhdl_tops(vhdl_files, verilog_files, configured_tops)
    if not tops:
        raise OssFlowError(
            "VHDL sources found, but no VHDL entity is used by the Verilog sources. "
            "Set board_build.oss_vhdl_top to the VHDL top entity name(s)."
        )
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    outputs = []
    for top in tops:
        command = ghdl_command(tools.ghdl, vhdl_files, top)
        print(f"Converting VHDL entity '{top}' to Verilog with GHDL...")
        result = runner(command, capture_output=True, text=True, env=tools.environment())
        (work_dir / f"ghdl_{top}.log").write_text(
            (result.stdout if not result.stdout.startswith("module") else "") + (result.stderr or ""),
            encoding="utf-8")
        if result.returncode != 0:
            raise OssFlowError(f"GHDL failed for entity '{top}':\n{(result.stderr or '')[-2000:]}")
        out_file = work_dir / f"{top}.v"
        out_file.write_text(result.stdout, encoding="utf-8")
        outputs.append(out_file)
    return outputs


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def stage_headers(headers, dest):
    """
    Copy header files into one folder and return its name for ``-I``.

    Yosys does not strip quotes from ``-I`` values, so an include directory
    with a space in its path (``C:/Users/Alice/My Project``) cannot be passed.
    A folder inside the build directory, used as a relative path, always works.
    Returns (copied names, warnings about same-named headers with different content).
    """
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    for old in dest.iterdir():
        if old.is_file():
            old.unlink()
    seen, warnings = {}, []
    for header in headers:
        header = Path(header)
        data = header.read_bytes()
        if header.name in seen:
            if seen[header.name] != data:
                warnings.append(f"Two different headers named {header.name}; using the first one.")
            continue
        seen[header.name] = data
        (dest / header.name).write_bytes(data)
    return sorted(seen), warnings


def yosys_script(verilog_files, include_dirs, top, family, json_out):
    for directory in include_dirs:
        if re.search(r"\s", str(directory)):
            raise OssFlowError(
                f"Include directory '{directory}' contains a space, which Yosys cannot take "
                "for -I. Use stage_headers() and pass the staged folder.")
    includes = " ".join(f"-I {Path(d).as_posix()}" for d in include_dirs)
    files = " ".join(f'"{Path(f).as_posix()}"' for f in verilog_files)
    return (
        f"read_verilog -sv {includes} {files}\n"
        f"hierarchy -top {top}\n"
        f"synth_gowin -top {top} -family {family} -json \"{Path(json_out).as_posix()}\"\n"
    )


def gpio_options(get):
    """Dual-purpose pin options -> (nextpnr --vopt names, gowin_pack flags)."""
    pnr, pack = [], []
    for name in ("sspi", "mspi", "jtag", "ready", "done"):
        if is_true(get(f"build.use_{name}_as_gpio", "0")):
            pack.append(f"--{name}_as_gpio")
            if name == "sspi":
                pnr.append("sspi_as_gpio")
    return pnr, pack


def nextpnr_command(tools, device, family, cst, json_in, json_out, sdc=None, extra=(), vopts=()):
    command = [
        tools.nextpnr, "--json", str(json_in), "--write", str(json_out),
        "--device", device, "--vopt", f"family={family}", "--vopt", f"cst={cst}",
    ]
    for vopt in vopts:
        command += ["--vopt", vopt]
    if sdc:
        command += ["--sdc", str(sdc)]
    command += list(extra)
    return command


def gowin_pack_command(tools, family, pnr_json, fs_out, flags=()):
    """
    The gowin_pack command. HDMI-style outputs (TLVDS_OBUF with IO_TYPE=LVCMOS33D) go through
    hdmi_pack.py, which gives them Gowin EDA's encoding; plain gowin_pack encodes them as
    LVDS25 in a 1.2 V bank and the picture is lost. Every other design uses gowin_pack as is.
    """
    plain = [tools.gowin_pack, "-d", family, "-o", str(fs_out), *flags, str(pnr_json)]
    if family == hdmi_lvds.FAMILY and hdmi_lvds.needs_fix(pnr_json):
        if tools.python:
            return [tools.python, str(Path(__file__).resolve().parent / "hdmi_pack.py"), *plain[1:]]
        print("Warning: this design has HDMI outputs, which the open-source flow packs wrongly "
              "(no picture on the Retrocade) unless an OSS CAD Suite folder with its own Python is used "
              "(board_build.oss_cad_suite_path). Use the Gowin toolchain for HDMI until then.")
    return plain


def yosys_command(tools, script, log):
    if tools.yowasp:
        return [tools.yosys, "-q", "-l", str(log), "-s", str(script)]
    return [tools.yosys, "-l", str(log), "-s", str(script)]


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

_UTIL = re.compile(r"Info:\s+(\w+):\s+(\d+)/\s*(\d+)\s+(\d+)%")
_FMAX = re.compile(r"Max frequency for clock '([^']+)':\s*([\d.]+) MHz \((PASS|FAIL) at ([\d.]+) MHz\)")
SUMMARY_CELLS = ("LUT4", "DFF", "ALU", "BSRAM", "IOB", "MULT18X18", "RAM16SDP4")


def summarize_pnr_log(text):
    """Return (resource lines, Fmax lines) from a nextpnr log. Last Fmax per clock wins."""
    resources = []
    for name, used, total, percent in _UTIL.findall(text):
        if name in SUMMARY_CELLS and int(used) > 0:
            resources.append(f"{name} {used}/{total} ({percent}%)")
    fmax = {}
    for clock, mhz, status, target in _FMAX.findall(text):
        fmax[clock] = f"{clock}: {mhz} MHz (target {target} MHz, {status})"
    return resources, list(fmax.values())


def print_summary(pnr_log_text, out=print):
    resources, fmax = summarize_pnr_log(pnr_log_text)
    if resources:
        out("Resources: " + ", ".join(resources))
    for line in fmax:
        out("Fmax " + line)
    if not fmax:
        out("Fmax: no clock timing reported (add an .sdc file or a clock constraint).")
