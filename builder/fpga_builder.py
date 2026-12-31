"""
FPGA Builder Helper Functions

Provides SCons-compatible functions for building Gowin FPGA bitstreams.
"""

PLATFORM_VERSION = "1.3.2"

Import("env")
import os
import sys
import json
import subprocess
import shutil
from fnmatch import fnmatch
from pathlib import Path
import xml.etree.ElementTree as ET
from platformio.package.manager.library import LibraryPackageManager

# Values Gowin EDA accepts for `set_option -verilog_std`
VERILOG_STANDARDS = ("v2001", "sysv2017")

_OSS_FLOW = None

def load_oss_flow(env=None):
    """Load builder/oss_flow.py (open-source toolchain support), once."""
    global _OSS_FLOW
    if _OSS_FLOW is not None:
        return _OSS_FLOW
    import importlib.util
    candidates = []
    if "__file__" in globals():
        candidates.append(Path(__file__).resolve().parent)
    try:
        candidates.append(Path(env.PioPlatform().get_dir()) / "builder")
    except Exception:
        pass
    for directory in candidates:
        module_path = directory / "oss_flow.py"
        if module_path.is_file():
            spec = importlib.util.spec_from_file_location("papilio_oss_flow", module_path)
            module = importlib.util.module_from_spec(spec)
            sys.modules["papilio_oss_flow"] = module
            spec.loader.exec_module(module)
            _OSS_FLOW = module
            return module
    raise RuntimeError("builder/oss_flow.py not found")

def get_fpga_toolchain(env):
    """Return 'gowin' (default) or 'oss' from board_build.fpga_toolchain."""
    oss_flow = load_oss_flow(env)
    return oss_flow.get_toolchain(env.BoardConfig().get("build.fpga_toolchain", "gowin"))

def find_gowin_toolchain(env):
    """Locate Gowin toolchain installation."""
    # Check environment variable first
    gowin_home = os.environ.get("GOWIN_HOME")
    if gowin_home and os.path.exists(gowin_home):
        gw_sh = find_gw_sh(Path(gowin_home))
        if gw_sh:
            return Path(gowin_home)
    
    # Check board config (may not exist)
    try:
        gowin_path = env.BoardConfig().get("build.gowin_path")
        if gowin_path and os.path.exists(gowin_path):
            gw_sh = find_gw_sh(Path(gowin_path))
            if gw_sh:
                return Path(gowin_path)
    except KeyError:
        pass
    
    # Check common installation paths and their subdirectories
    common_paths = [
        Path("C:/Gowin"),
        Path("/opt/gowin"),
        Path("/usr/local/gowin"),
        Path.home() / "Gowin",
    ]
    
    for base_path in common_paths:
        if not base_path.exists():
            continue
            
        # First check if gw_sh is directly in this path
        gw_sh = find_gw_sh(base_path)
        if gw_sh:
            return base_path
        
        # Search for versioned subdirectories (e.g., Gowin_V1.9.11.03_Education_x64)
        try:
            for subdir in base_path.iterdir():
                if subdir.is_dir() and subdir.name.startswith("Gowin"):
                    gw_sh = find_gw_sh(subdir)
                    if gw_sh:
                        return subdir
        except (PermissionError, OSError):
            continue
    
    return None

def find_gw_sh(gowin_home):
    """Find gw_sh executable in Gowin installation."""
    if not gowin_home:
        return None
    
    # Windows
    gw_sh_win = gowin_home / "IDE" / "bin" / "gw_sh.exe"
    if gw_sh_win.exists():
        return gw_sh_win
    
    # Linux/Mac
    gw_sh_unix = gowin_home / "IDE" / "bin" / "gw_sh"
    if gw_sh_unix.exists():
        return gw_sh_unix
    
    return None

def scan_fpga_sources(fpga_dir):
    """Recursively scan FPGA directory for source files."""
    sources = {
        'verilog': [],
        'vhdl': [],
        'headers': [],
        'constraints': []
    }
    
    fpga_path = Path(fpga_dir)
    if not fpga_path.exists():
        return sources
    
    # Scan for HDL source files
    src_dir = fpga_path / "src"
    if src_dir.exists():
        # Verilog/SystemVerilog files
        for ext in ['.v', '.sv']:
            sources['verilog'].extend(src_dir.rglob(f"*{ext}"))
        for ext in ['.vh', '.svh']:
            sources['headers'].extend(src_dir.rglob(f"*{ext}"))
        # VHDL files
        for ext in ['.vhd', '.vhdl']:
            sources['vhdl'].extend(src_dir.rglob(f"*{ext}"))
    
    # Scan for constraint files
    constraints_dir = fpga_path / "constraints"
    if constraints_dir.exists():
        sources['constraints'].extend(constraints_dir.rglob("*.cst"))
    
    return sources

def scan_library_sources(env):
    """Scan gateware in the current environment's resolved library dependencies."""
    sources = {'verilog': [], 'vhdl': [], 'headers': []}
    specs = list(env.GetProjectOption("lib_deps", []))
    if not specs:
        return sources

    libdeps_dir = Path(env.subst("$PROJECT_LIBDEPS_DIR")) / env.subst("$PIOENV")
    manager = LibraryPackageManager(str(libdeps_dir))
    exclusions = env.BoardConfig().get("build.fpga_exclude_sources", [])
    if isinstance(exclusions, str):
        exclusions = exclusions.split()
    seen = set()
    transitive = set()
    while specs:
        spec = specs.pop(0)
        package = manager.get_package(spec)
        if not package:
            if str(spec) in transitive:
                # A dependency of a library, not listed in this project's lib_deps. Libraries list
                # software-only dependencies (for example papilio_os for their Arduino code) that
                # have no gateware, so an FPGA build does not need them installed.
                print(f"Note: skipping library dependency that is not installed (no gateware needed unless a module is missing): {spec}")
                continue
            raise RuntimeError(f"FPGA library dependency not installed: {spec}")
        package_path = Path(os.path.abspath(package.path))
        canonical_path = package_path.resolve()
        if canonical_path in seen:
            continue
        seen.add(canonical_path)
        gateware = package_path / "gateware"
        if gateware.is_dir():
            for path in gateware.rglob("*"):
                # gateware/archive/ holds retired sources kept for reference (papilio-library-standards);
                # they often redefine live modules, so they never go into a build.
                if "archive" in path.relative_to(gateware).parts[:-1]:
                    continue
                relative_path = f"{package_path.name}/{path.relative_to(package_path).as_posix()}"
                if not path.is_file() or any(fnmatch(relative_path, pattern) for pattern in exclusions):
                    continue
                if path.suffix.lower() in ('.v', '.sv'):
                    sources['verilog'].append(path)
                elif path.suffix.lower() in ('.vh', '.svh'):
                    sources['headers'].append(path)
                elif path.suffix.lower() in ('.vhd', '.vhdl'):
                    sources['vhdl'].append(path)
        for dependency in manager.get_pkg_dependencies(package) or []:
            dependency_spec = manager.dependency_to_spec(dependency)
            if dependency.get('optional') and not manager.get_package(dependency_spec):
                continue
            transitive.add(str(dependency_spec))
            specs.append(dependency_spec)
    return sources

def is_within(path, directory):
    try:
        Path(os.path.abspath(path)).relative_to(Path(os.path.abspath(directory)))
        return True
    except ValueError:
        return False

MERGED_CST_NAME = "constraints_merged.cst"
MERGED_CST_HEADER = (
    "// Generated file, rebuilt on every build. Edit the files in fpga/constraints/ instead.\n"
    "// Gowin EDA reads only one .cst file per project, so they are merged here."
)

class ConstraintError(RuntimeError):
    pass

def update_gprj_file(gprj_path, sources, fpga_dir, library_sources, libdeps_dir, merged_cst=None):
    """Update .gprj XML file with discovered source files.

    With merged_cst, that single file is listed instead of the individual
    fpga/constraints/*.cst files (Gowin EDA reads only the last .cst).
    """
    if not os.path.exists(gprj_path):
        print(f"Warning: Project file not found: {gprj_path}")
        return False
    
    tree = ET.parse(gprj_path)
    root = tree.getroot()
    filelist = root.find('FileList')
    if filelist is None:
        filelist = ET.SubElement(root, 'FileList')

    gprj_parent = Path(gprj_path).parent
    hdl_extensions = {'.v', '.sv', '.vh', '.svh', '.vhd', '.vhdl'}
    merged_path = os.path.abspath(Path(fpga_dir) / "impl" / MERGED_CST_NAME)
    constraints_dir = Path(fpga_dir) / "constraints"

    def classify(file_elem):
        path = gprj_parent / file_elem.get('path', '')
        if path.suffix.lower() != '.cst':
            return path, None
        if os.path.abspath(path) == merged_path:
            return path, 'old_merged'
        if is_within(path, constraints_dir):
            return path, 'managed'
        return path, 'outside'

    # Gowin EDA reads only one .cst file, so an enabled .cst outside fpga/constraints/ would
    # replace the pins there (or compete with other outside files when the folder is empty).
    outside = [e for e in filelist.findall('File')
               if classify(e)[1] == 'outside' and e.get('enable') != '0']
    if outside and (sources['constraints'] or len(outside) > 1):
        raise ConstraintError(
            f"{gprj_path} lists {', '.join(e.get('path') for e in outside)}, a .cst file outside "
            "fpga/constraints/. Gowin EDA reads only one .cst file, so the pins of the others would be "
            "silently replaced. Remove it from the project or move it into fpga/constraints/.")

    for file_elem in list(filelist.findall('File')):
        path, kind = classify(file_elem)
        managed_hdl = path.suffix.lower() in hdl_extensions and (
            is_within(path, Path(fpga_dir) / "src") or is_within(path, libdeps_dir)
        )
        if managed_hdl or kind in ('managed', 'old_merged'):
            filelist.remove(file_elem)

    constraint_group = [merged_cst] if merged_cst else sources['constraints']

    for group, file_type in (
        (sources['verilog'], 'file.verilog'),
        (sources['vhdl'], 'file.vhdl'),
        (constraint_group, 'file.cst'),
        (library_sources['verilog'], 'file.verilog'),
        (library_sources['vhdl'], 'file.vhdl'),
    ):
        for path in sorted(group):
            try:
                project_path = os.path.relpath(path, gprj_parent)
            except ValueError:
                project_path = str(path)
            ET.SubElement(filelist, 'File', {
                'path': project_path.replace('\\', '/'),
                'type': file_type,
                'enable': '1',
            })

    tree.write(gprj_path, encoding='utf-8', xml_declaration=True)
    return True

def get_fpga_sources(env):
    """Get all FPGA source files for dependency tracking."""
    project_dir = Path(env.get("PROJECT_DIR"))
    fpga_dir = project_dir / "fpga"
    
    # Get project file
    gprj_file = env.BoardConfig().get("build.fpga_project", "fpga/project.gprj")
    gprj_path = project_dir / gprj_file
    
    all_sources = []

    try:
        use_oss = get_fpga_toolchain(env) == "oss"
    except Exception:
        use_oss = False  # reported when the build action runs

    if gprj_path.exists() or use_oss:
        if gprj_path.exists() and not use_oss:
            all_sources.append(str(gprj_path))
        if use_oss:
            sdc = env.BoardConfig().get("build.oss_sdc", "")
            if sdc:
                sdc = Path(sdc) if Path(sdc).is_absolute() else project_dir / sdc
                all_sources.append(str(sdc))  # editing only the timing file must rebuild
        
        # Scan for source files
        sources = scan_fpga_sources(fpga_dir)
        all_sources.extend([str(f) for f in sources['verilog']])
        all_sources.extend([str(f) for f in sources['vhdl']])
        all_sources.extend([str(f) for f in sources['headers']])
        all_sources.extend([str(f) for f in sources['constraints']])
        library_sources = scan_library_sources(env)
        all_sources.extend(str(f) for f in library_sources['verilog'])
        all_sources.extend(str(f) for f in library_sources['vhdl'])
        all_sources.extend(str(f) for f in library_sources['headers'])
    
    return all_sources

def build_fpga_action(target, source, env):
    """SCons action for building FPGA bitstream."""
    try:
        toolchain = get_fpga_toolchain(env)
    except Exception as error:
        print(f"Error: {error}")
        return 1
    if toolchain == "oss":
        return build_fpga_oss(target, source, env)

    print("=" * 70)
    print(f"Building FPGA Gateware (Platform v{PLATFORM_VERSION})...")
    print("=" * 70)
    
    project_dir = Path(env.get("PROJECT_DIR"))
    fpga_dir = project_dir / "fpga"
    
    # Get project file
    gprj_file = env.BoardConfig().get("build.fpga_project", "fpga/project.gprj")
    gprj_path = project_dir / gprj_file
    
    if not gprj_path.exists():
        print(f"Warning: FPGA project file not found: {gprj_path}")
        print("Skipping FPGA build.")
        return 0
    
    # Find Gowin toolchain
    gowin_home = find_gowin_toolchain(env)
    if not gowin_home:
        print("Warning: Gowin toolchain not found!")
        print("Set GOWIN_HOME environment variable or board_build.gowin_path")
        print("Skipping FPGA build.")
        return 0
    
    gw_sh = find_gw_sh(gowin_home)
    if not gw_sh:
        print(f"Warning: gw_sh not found in {gowin_home}")
        print("Skipping FPGA build.")
        return 0
    
    # Scan and update sources
    print("Scanning for FPGA source files...")
    sources = scan_fpga_sources(fpga_dir)
    library_sources = scan_library_sources(env)
    print(f"  Found {len(sources['verilog'])} Verilog/SystemVerilog file(s)")
    print(f"  Found {len(sources['vhdl'])} VHDL file(s)")
    print(f"  Found {len(sources['constraints'])} constraint file(s)")
    print(f"  Found {len(library_sources['verilog']) + len(library_sources['vhdl'])} library HDL file(s)")
    
    print(f"Updating project file: {gprj_path}")
    libdeps_dir = Path(env.subst("$PROJECT_LIBDEPS_DIR")) / env.subst("$PIOENV")
    merged_cst = None
    try:
        csts = sorted(sources['constraints'])
        if len(csts) > 1:
            oss_flow = load_oss_flow(env)
            for warning in oss_flow.check_constraint_clashes(csts):
                print(f"Warning: {warning}")
            (fpga_dir / "impl").mkdir(exist_ok=True)
            merged_cst = oss_flow.merge_constraints(csts, fpga_dir / "impl" / MERGED_CST_NAME,
                                                    header=MERGED_CST_HEADER)
            print(f"Merged {len(csts)} constraint files into impl/{MERGED_CST_NAME}: "
                  + ", ".join(p.name for p in csts))
        if not update_gprj_file(gprj_path, sources, fpga_dir, library_sources, libdeps_dir, merged_cst):
            return 1
    except RuntimeError as error:
        print(f"Error: {error}")
        return 1
    
    # Register all source files as dependencies for this build
    all_sources = (sources['verilog'] + sources['vhdl'] + sources['constraints']
                   + sources['headers'] + library_sources['verilog'] + library_sources['vhdl']
                   + library_sources['headers'])
    all_sources.append(gprj_path)  # Also depend on the project file
    # Convert Path objects to strings for SCons
    all_sources_str = [str(s) for s in all_sources]
    env.Depends(target, all_sources_str)
    
    # Get top module name from board config
    top_module = env.BoardConfig().get("build.fpga_top_module", "top")
    
    # Get dual-purpose pin configuration options
    use_sspi_as_gpio = env.BoardConfig().get("build.use_sspi_as_gpio", "0")
    use_mspi_as_gpio = env.BoardConfig().get("build.use_mspi_as_gpio", "0")
    use_jtag_as_gpio = env.BoardConfig().get("build.use_jtag_as_gpio", "0")
    use_ready_as_gpio = env.BoardConfig().get("build.use_ready_as_gpio", "0")
    use_done_as_gpio = env.BoardConfig().get("build.use_done_as_gpio", "0")

    # Verilog language standard for Gowin synthesis (empty: leave the project file's setting alone)
    verilog_std = str(env.BoardConfig().get("build.verilog_std", "")).strip()
    if verilog_std and verilog_std not in VERILOG_STANDARDS:
        print(f"Error: board_build.verilog_std = {verilog_std!r} is not supported. "
              f"Use one of: {', '.join(VERILOG_STANDARDS)}")
        return 1
    
    # Get multi-boot configuration options
    multi_boot = env.BoardConfig().get("build.multi_boot", "0")
    spi_flash_address = env.BoardConfig().get("build.spi_flash_address", "")
    
    # Create impl directory if it doesn't exist
    impl_dir = fpga_dir / "impl"
    impl_dir.mkdir(exist_ok=True)
    
    # Create Tcl script for gw_sh in impl directory
    tcl_script = impl_dir / "build_script.tcl"
    config_path = impl_dir / "project_process_config.json"
    configured_include_paths = []
    if config_path.is_file():
        with config_path.open(encoding="utf-8") as config_file:
            configured_include_paths = json.load(config_file).get("IncludePath", [])
    preserved_include_paths = [
        path for path in configured_include_paths
        if not is_within(Path(path) if Path(path).is_absolute() else fpga_dir / path, libdeps_dir)
    ]
    with open(tcl_script, 'w') as f:
        f.write(f"""# Auto-generated Tcl script for gw_sh
# Open project
open_project ../{gprj_path.name}

# Set top module explicitly
set_option -top_module {top_module}
""")
        header_dirs = sorted({path.parent.resolve() for path in sources['headers'] + library_sources['headers']})
        include_paths = list(dict.fromkeys(preserved_include_paths + [path.as_posix() for path in header_dirs]))
        if configured_include_paths or include_paths:
            tcl_paths = ";".join(include_paths)
            f.write(f"\nset_option -include_path {{{tcl_paths}}}\n")
        
        if verilog_std:
            f.write("\n# Verilog language standard (board_build.verilog_std)\n")
            f.write(f"set_option -verilog_std {verilog_std}\n")

        # Add dual-purpose pin configuration options if enabled
        if use_sspi_as_gpio in ("1", "true", "True", "yes", "Yes"):
            f.write("\n# Use SSPI pins as regular I/O\n")
            f.write("set_option -use_sspi_as_gpio 1\n")
        
        if use_mspi_as_gpio in ("1", "true", "True", "yes", "Yes"):
            f.write("\n# Use MSPI pins as regular I/O\n")
            f.write("set_option -use_mspi_as_gpio 1\n")
        
        if use_jtag_as_gpio in ("1", "true", "True", "yes", "Yes"):
            f.write("\n# Use JTAG pins as regular I/O\n")
            f.write("set_option -use_jtag_as_gpio 1\n")
        
        if use_ready_as_gpio in ("1", "true", "True", "yes", "Yes"):
            f.write("\n# Use READY pin as regular I/O\n")
            f.write("set_option -use_ready_as_gpio 1\n")
        
        if use_done_as_gpio in ("1", "true", "True", "yes", "Yes"):
            f.write("\n# Use DONE pin as regular I/O\n")
            f.write("set_option -use_done_as_gpio 1\n")
        
        # Add multi-boot configuration if enabled
        if multi_boot in ("1", "true", "True", "yes", "Yes"):
            f.write("\n# Enable Multi Boot\n")
            f.write("set_option -multi_boot 1\n")
            
            # Set SPI flash address if provided
            if spi_flash_address:
                # Ensure address has 0x prefix if it's a hex value
                addr = spi_flash_address.strip()
                if not addr.startswith("0x") and not addr.startswith("0X"):
                    addr = "0x" + addr
                f.write(f"set_option -spi_flash_addr {addr}\n")
        
        f.write("""
# Run all (synthesis, place and route, bitstream generation)
run all

# Close project
exit
""")
    
    # Build FPGA bitstream using Tcl script
    print("Starting FPGA synthesis and place & route...")
    result = subprocess.run(
        [str(gw_sh), str(tcl_script)],
        cwd=str(impl_dir),
        capture_output=True,
        text=True,
        timeout=600
    )
    
    if result.stdout:
        print(result.stdout)
    if result.stderr:
        print(result.stderr, file=sys.stderr)
    
    if result.returncode != 0:
        print(f"FPGA build failed with exit code {result.returncode}")
        return result.returncode
    
    # Find generated bitstream
    impl_dir = fpga_dir / "impl" / "pnr"
    bitstream_candidates = list(impl_dir.glob("*.bin"))
    
    if not bitstream_candidates:
        print("Error: No .bin bitstream found after build")
        return 1
    
    bitstream = bitstream_candidates[0]
    print(f"FPGA bitstream generated: {bitstream}")
    
    # Copy to build directory
    build_dir = Path(env.subst("$BUILD_DIR"))
    dest = build_dir / "fpga_bitstream.bin"
    shutil.copy2(bitstream, dest)
    # Ensure the copied file is writable (remove read-only attribute)
    os.chmod(dest, 0o666)
    print(f"Bitstream copied to {dest}")
    
    print("=" * 70)
    print("FPGA Build Complete!")
    print("=" * 70)
    
    return 0

def _run_logged(oss_flow, tools, command, log_path, cwd, step):
    """Run one flow step, keeping its output in log_path. Returns the log text."""
    print(f"  {step}...")
    Path(log_path).unlink(missing_ok=True)
    result = subprocess.run(command, cwd=str(cwd), capture_output=True, text=True,
                            env=tools.environment(), timeout=1800)
    log_text = (result.stdout or "") + (result.stderr or "")
    if not Path(log_path).is_file():
        Path(log_path).write_text(log_text, encoding="utf-8")
    else:
        log_text = Path(log_path).read_text(encoding="utf-8", errors="replace") or log_text
    if result.returncode != 0:
        tail = "\n".join(log_text.strip().splitlines()[-25:])
        raise oss_flow.OssFlowError(f"{step} failed (exit {result.returncode}). See {log_path}\n{tail}")
    return log_text

def build_fpga_oss(target, source, env):
    """Build the FPGA bitstream with Yosys, nextpnr-himbaechel and gowin_pack."""
    oss_flow = load_oss_flow(env)
    board = env.BoardConfig()
    print("=" * 70)
    print(f"Building FPGA Gateware with the open-source toolchain (Platform v{PLATFORM_VERSION})...")
    print("=" * 70)

    project_dir = Path(env.get("PROJECT_DIR"))
    fpga_dir = project_dir / "fpga"
    build_dir = Path(env.subst("$BUILD_DIR"))
    work_dir = build_dir / "oss"
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        package_dir = None
        try:
            package_dir = env.PioPlatform().get_package_dir(oss_flow.PACKAGE_NAME)
        except Exception:
            pass
        tools = oss_flow.find_oss_tools(
            suite_path=board.get("build.oss_cad_suite_path", ""),
            package_dir=package_dir,
            use_yowasp=oss_flow.is_true(board.get("build.oss_yowasp", "0")),
        )
        print(f"Tools: {tools.source}")

        sources = scan_fpga_sources(fpga_dir)
        library_sources = scan_library_sources(env)
        verilog = sources['verilog'] + library_sources['verilog']
        vhdl = sources['vhdl'] + library_sources['vhdl']
        headers = sources['headers'] + library_sources['headers']
        print(f"  {len(verilog)} Verilog/SystemVerilog, {len(vhdl)} VHDL, "
              f"{len(sources['constraints'])} constraint file(s)")
        if not verilog and not vhdl:
            raise oss_flow.OssFlowError(f"No HDL sources found in {fpga_dir / 'src'} or the library dependencies.")
        if not sources['constraints']:
            raise oss_flow.OssFlowError(f"No .cst constraint file found in {fpga_dir / 'constraints'}.")

        env.Depends(target, [str(p) for p in verilog + vhdl + headers + sources['constraints']])

        for warning in oss_flow.check_io_types(sources['constraints']):
            print(f"Warning: {warning}")

        top = board.get("build.fpga_top_module", "top")
        family = board.get("build.device", "GW2A-18")
        device = board.get("build.fpga_device_full", "GW2A-LV18PG256C8/I7")
        synth_family = board.get("build.fpga_family", "GW2A").lower()

        # VHDL goes through GHDL to Verilog first.
        converted = oss_flow.convert_vhdl(
            tools, vhdl, verilog, work_dir,
            configured_tops=oss_flow.split_list(board.get("build.oss_vhdl_top", "")))
        yosys_inputs = [Path(p) for p in verilog] + converted
        # Headers are staged in build/oss/include and passed as a relative -I, because
        # Yosys cannot take an -I path containing spaces.
        _, header_warnings = oss_flow.stage_headers(headers, work_dir / "include")
        for warning in header_warnings:
            print(f"Warning: {warning}")
        include_dirs = ["include"]

        synth_json = work_dir / "synth.json"
        script = work_dir / "synth.ys"
        script.write_text(oss_flow.yosys_script(yosys_inputs, include_dirs, top, synth_family, synth_json))
        print("Synthesis and place & route...")
        _run_logged(oss_flow, tools, oss_flow.yosys_command(tools, script, work_dir / "synth.log"),
                    work_dir / "synth.log", work_dir, "Yosys synthesis")

        csts = sorted(sources['constraints'])
        if len(csts) > 1:
            for warning in oss_flow.check_constraint_clashes(csts):
                print(f"Warning: {warning}")
        cst = oss_flow.merge_constraints(csts, work_dir / "constraints.cst")
        vopts, pack_flags = oss_flow.gpio_options(board.get)
        sdc = board.get("build.oss_sdc", "")
        if sdc:
            sdc = Path(sdc) if Path(sdc).is_absolute() else project_dir / sdc
            if not sdc.is_file():
                raise oss_flow.OssFlowError(f"board_build.oss_sdc file not found: {sdc}")
            env.Depends(target, str(sdc))
        pnr_json = work_dir / "pnr.json"
        pnr_log = work_dir / "pnr.log"
        command = oss_flow.nextpnr_command(
            tools, device, family, cst, synth_json, pnr_json, sdc=sdc or None,
            extra=oss_flow.split_args(board.get("build.oss_nextpnr_args", "")), vopts=vopts)
        command += ["--log", str(pnr_log)]
        pnr_text = _run_logged(oss_flow, tools, command, pnr_log, work_dir, "nextpnr place & route")

        fs_path = work_dir / "fpga_bitstream.fs"
        _run_logged(oss_flow, tools,
                    oss_flow.gowin_pack_command(tools, family, pnr_json, fs_path, pack_flags),
                    work_dir / "pack.log", work_dir, "gowin_pack")

        dest = build_dir / "fpga_bitstream.bin"
        if dest.exists():
            os.chmod(dest, 0o666)
        size = oss_flow.fs_to_bin(fs_path, dest)
        os.chmod(dest, 0o666)
    except oss_flow.OssFlowError as error:
        print(f"Error: {error}")
        return 1

    oss_flow.print_summary(pnr_text)
    print(f"Bitstream: {dest} ({size:,} bytes)")
    print("=" * 70)
    print("FPGA Build Complete!")
    print("=" * 70)
    return 0

# Register the FPGA build action and source getter with the environment
env["FPGA_BUILD_ACTION"] = build_fpga_action
env["GET_FPGA_SOURCES"] = get_fpga_sources
