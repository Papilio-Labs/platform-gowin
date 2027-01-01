# Gowin FPGA Platform for PlatformIO

PlatformIO platform for Gowin FPGA development. Supports pure FPGA projects (Verilog/SystemVerilog/VHDL) and dual-target projects (MCU + FPGA) using the Gowin Educational IDE toolchain.

## Supported Devices

- **GW1N Series** (Nano)
- **GW2A Series** (Arora)
- **GW5A Series** (Arora V) - including GW5A-25A
- **GW5AST Series** (Arora V with transceivers)

## Supported Boards

- **Papilio RetroCade** (ESP32-S3 + GW5A-25A) - Dual-target
- Tang Nano 9K
- Tang Nano 20K
- Sipeed boards (coming soon)
- Generic Gowin development boards

## Features

✅ Automatic HDL source file discovery (Verilog, SystemVerilog, VHDL)
✅ Mixed-language projects (Verilog + VHDL)
✅ Preserves user-added IP cores in Gowin projects
✅ Direct resident-loader USB serial and HTTP uploads, plus legacy programmers
✅ Pure FPGA projects with `framework = hdl` (or `framework = verilog`)
✅ Dual-target projects (MCU + FPGA) with `framework = arduino`
✅ Integrated with PlatformIO ecosystem

## Installation

### Install Platform

```bash
# Install from GitHub
pio pkg install --global --platform https://github.com/Papilio-Labs/platform-gowin.git

# Or use platform_packages in platformio.ini
[env:myenv]
platform = https://github.com/Papilio-Labs/platform-gowin.git
board = papilio_retrocade
```

### Install Gowin EDA Toolchain

1. Download **Gowin EDA Educational** from [Gowin Semiconductor](https://www.gowinsemi.com/)
2. Install to standard location (e.g., `C:\Gowin_V1.9.9`)
3. Set environment variable (optional):
   ```bash
   # Windows
   setx GOWIN_HOME "C:\Gowin_V1.9.9"
   
   # Linux/Mac
   export GOWIN_HOME="/opt/gowin"
   ```

### Install Upload Tools

#### Resident Papilio ESP bootloader (default for papilio_retrocade_fpga)

No desktop Loader, MCP server, Node.js, global pip installation, or pesptool
executable is required. PlatformIO installs its managed `tool-esptoolpy`;
the platform ships a Python uploader that uses PlatformIO's pyserial and
Python's HTTP library. The board must already have the resident Papilio
factory loader and the supported 4 MB factory/OTA partition layout.

```ini
[env:fpga]
platform = https://github.com/Papilio-Labs/platform-gowin.git
board = papilio_retrocade_fpga
framework = hdl
upload_protocol = papilio_serial
; Optional if board detection is unambiguous:
; upload_port = COM10
```

For HTTP uploads, select `papilio_ota` and set `custom_papilio_host` to the
board's IP/hostname. `custom_papilio_http_port` defaults to 3232. A running
factory loader requires no USB connection for this transport.

```ini
upload_protocol = papilio_ota
custom_papilio_host = 192.168.1.100
; For an app without a network /goto-loader handler, enter factory over USB:
; custom_papilio_enter_via_usb = yes
; custom_papilio_usb_port = COM10
```

USB recovery first verifies the partition checksum/layout and factory
application identity. It saves otadata under
`.pio/build/<environment>/papilio-backups/`, then clears only OTA
selection/rollback metadata and watchdog-resets into factory. Application
images, partition table, factory firmware, and loader NVS stay intact.
The loader's separate NVS last-slot record chooses update/resume slots.
Release serial monitors before uploading. If native-USB reset fails,
follow the explicit RESET/BOOT instructions; the uploader never falls back
to mass erase or full firmware replacement.

FPGA uploads write external FPGA flash at **0x0**, automatically loading
the embedded bridge on-board. They resume the existing ESP application
unless `custom_papilio_stay_in_loader = yes` is set. No host SPI pin
configuration is needed. USB transfer errors and missing completion
responses fail the upload; HTTP uploads check status and response bodies.
An HTTP application success response confirms image validation/selection,
not independent observation of the app's subsequent boot.

The same repository also has a `tool-papilio-upload` tool manifest, so an
ESP PlatformIO environment can install the same scripts through
`platform_packages`. See the
[project template](https://github.com/Papilio-Labs/papilio-project-template)
for its application-only custom-upload hook and partition configuration.
The `papilio_retrocade_fpga` board defaults to `papilio_serial` starting in
platform v1.2.0. Existing pesptool/openFPGALoader/Gowin protocols remain
explicitly selectable; other board defaults are unchanged.

Live Windows tests cover both transports with FPGA and ESP images;
Linux/macOS hardware validation and repeated reset/power-cycle testing
remain necessary. On Linux, grant the normal serial-device permissions.

### Versioned installs and upgrading existing projects

Platform **v1.5.0** includes uploader package **0.2.0**. Both are installed
from the same Git tag, not separate registry packages. Template **v0.1.0**
pins both references to this tag. PlatformIO registry publication is deferred.

For a stable FPGA installation:

```ini
[env:fpga]
platform = https://github.com/Papilio-Labs/platform-gowin.git#v1.5.0
board = papilio_retrocade_fpga
framework = hdl
; papilio_serial is the board default; no upload_protocol override is needed.
```

For existing projects:

1. Replace the FPGA platform URL with the tagged URL above. Remove any
   `upload_protocol = pesptool` override to adopt USB serial. Keep it explicitly
   set only for legacy hardware/provisioning; that path still uses the legacy
   bridge and flash offset and is not suitable for the current resident loader.
2. For ESP uploads, copy the upload hook and partition CSV from
   [template v0.1.0](https://github.com/Papilio-Labs/papilio-project-template/tree/v0.1.0),
   and merge its ESP custom-upload, partition, application size, and managed
   package settings into your configuration. Use the matching tool reference:

   ```ini
   platform_packages =
       tool-papilio-upload = https://github.com/Papilio-Labs/platform-gowin.git#v1.5.0
       platformio/tool-esptoolpy @ ~2.40900.0
   ```

3. Run `pio pkg install` in the project to resolve the new tagged dependencies,
   then rebuild before uploading. If intentionally following an unpinned Git
   URL instead, run `pio pkg update` to refresh its cached checkout. Pinned
   projects must change both Git references when adopting a later release.
4. Confirm the compatible resident loader/layout is already provisioned;
   these settings do not migrate an older board. Upload FPGA first, then ESP.
   Close serial monitors and allow for OTA metadata backup/clearing on recovery.

Windows USB/HTTP uploads were bench-tested before this release; a fresh
published-template end-to-end build/upload, extended reset stress, and
Linux/macOS hardware tests remain pending.

#### pesptool (for ESP32 + FPGA boards)

This is the legacy bridge/multiboot path, not the recommended resident-loader
uploader. It does not prepare the current on-board FPGA bridge by itself.

**Windows:** Automatically downloaded by PlatformIO when you set `upload_protocol = pesptool`

**Linux/Mac:** Manual installation required:
```bash
pip install git+https://github.com/Papilio-Labs/pesptool.git
```

#### openFPGALoader (universal FPGA programmer)

See [openFPGALoader installation](https://github.com/trabucayre/openFPGALoader#installation)

#### Gowin Programmer

Included with Gowin EDA installation.

## Quick Start

### FPGA-Only Project

```ini
[platformio]
default_envs = my_fpga

[env:my_fpga]
platform = gowin
board = papilio_retrocade
framework = hdl  ; Use 'hdl' for Verilog/VHDL (or 'verilog' for backwards compatibility)

; Upload via pesptool (ESP32 SPI bridge)
upload_protocol = pesptool
```

Project structure:
```
my_project/
├── platformio.ini
└── fpga/
    ├── project.gprj       # Gowin project file
    ├── src/
    │   ├── top.v          # Your Verilog code
    │   └── module.vhd     # Your VHDL code (optional)
    └── constraints/
        └── pins.cst       # Pin constraints
```

### Dual-Target Project (MCU + FPGA)

```ini
[platformio]
default_envs = my_dual_target

[env:my_dual_target]
platform = gowin
board = papilio_retrocade
framework = arduino

; FPGA builds automatically after ESP32 build
upload_protocol = esptool
```

Project structure:
```
my_project/
├── platformio.ini
├── src/
│   └── main.cpp          # ESP32 code
└── fpga/
    ├── project.gprj
    ├── src/
    │   └── top.v         # FPGA code
    └── constraints/
        └── pins.cst
```

## Examples

### [FPGA Blinky](examples/fpga-blinky/)

Pure FPGA project with rotating LED pattern.

```bash
cd examples/fpga-blinky
pio run
pio run -t upload
```

### [Papilio Blinky](examples/papilio-blinky/)

Dual-target project with ESP32-S3 and FPGA communication via SPI.

```bash
cd examples/papilio-blinky
pio run
pio run -t upload
```

## Configuration

### Uploader tests

```bash
python -m unittest discover -s tests -p "test_*.py"
```

### platformio.ini Options

```ini
[env:myenv]
platform = gowin
board = papilio_retrocade

; FPGA project file path
board_build.fpga_project = fpga/project.gprj

; Gowin toolchain path (auto-detected if not set)
board_build.gowin_path = C:/Gowin_V1.9.9

; FPGA top module name
board_build.fpga_top_module = top

; Upload protocol
upload_protocol = pesptool  ; or openfpgaloader, gowin, esptool
```

### Gowin EDA build options

These are set per environment as `board_build.<name>` and written into the Tcl script that drives Gowin EDA (`fpga/impl/build_script.tcl`).

| Option | Values | What it does |
|---|---|---|
| `board_build.use_sspi_as_gpio` | `1` | Use the SSPI pins as regular I/O (`set_option -use_sspi_as_gpio 1`) |
| `board_build.use_mspi_as_gpio` | `1` | Use the MSPI pins as regular I/O |
| `board_build.use_jtag_as_gpio` | `1` | Use the JTAG pins as regular I/O. Can make the board unprogrammable by JTAG |
| `board_build.use_ready_as_gpio` | `1` | Use the READY pin as regular I/O |
| `board_build.use_done_as_gpio` | `1` | Use the DONE pin as regular I/O |
| `board_build.verilog_std` | `v2001`, `sysv2017` | Verilog language standard for synthesis (`set_option -verilog_std`). Leave it unset to keep the project file's setting. Set `sysv2017` for libraries whose `.v` files use SystemVerilog constructs such as `typedef` or `type'(...)` casts, for example [papilio_wishbone_ddr3](https://github.com/Papilio-Labs/papilio_wishbone_ddr3). Any other value stops the build with an error |

```ini
[env:fpga]
platform = https://github.com/Papilio-Labs/platform-gowin.git
board = papilio_retrocade_fpga
framework = hdl
board_build.verilog_std = sysv2017
```

The open-source flow (`board_build.fpga_toolchain = oss`) ignores `verilog_std`: Yosys reads the sources with its own SystemVerilog front end.

## Open-source toolchain (optional)

By default FPGA gateware is built with Gowin EDA. Set `board_build.fpga_toolchain = oss`
to build with the open-source flow instead: Yosys (`synth_gowin`) -> nextpnr-himbaechel
-> `gowin_pack` (Apicula). The default is `gowin`, so existing projects build exactly as
before. Papilio library development uses the open-source flow; cores stay on Gowin EDA.

```ini
[env:fpga]
platform = https://github.com/Papilio-Labs/platform-gowin.git
board = papilio_retrocade_fpga
framework = hdl
board_build.fpga_toolchain = oss
board_build.oss_cad_suite_path = C:/oss-cad-suite   ; or set OSS_CAD_SUITE
```

The same sources are used as for the Gowin build (`fpga/src`, `fpga/constraints/*.cst` and
library `gateware/` folders). `fpga/project.gprj` is not needed or modified. The result is
`.pio/build/<env>/fpga_bitstream.bin` (converted from the `.fs` that `gowin_pack` writes), so
resident-loader uploads work unchanged. Logs and intermediate files are in
`.pio/build/<env>/oss/` (`synth.log`, `pnr.log`, `pnr.json`, `fpga_bitstream.fs`). A short
resource and Fmax summary is printed after the build.

| Setting | Purpose |
| --- | --- |
| `board_build.fpga_toolchain` | `gowin` (default) or `oss` |
| `board_build.oss_cad_suite_path` | OSS CAD Suite folder (contains `bin` and `lib`) |
| `board_build.oss_sdc` | SDC timing file, relative to the project (for example `create_clock -name pix -period 13.468 [get_nets pix]`) |
| `board_build.oss_nextpnr_args` | Extra nextpnr arguments, for example `--seed 3` |
| `board_build.oss_vhdl_top` | VHDL top entities for GHDL (default: entities named in the Verilog sources) |
| `board_build.oss_yowasp` | `1` to use the YoWASP wrappers on PATH instead (fallback) |

**Installing the tools.** Download the OSS CAD Suite yourself from
https://github.com/YosysHQ/oss-cad-suite-build/releases (Windows: the
`oss-cad-suite-windows-x64` archive; Linux and macOS have their own), extract it anywhere, and
point `board_build.oss_cad_suite_path` (or the `OSS_CAD_SUITE` environment variable) at the
folder that contains `bin` and `lib`. Papilio does not host or repackage the suite.

**Finding the tools**, in this order: `board_build.oss_cad_suite_path`, the `OSS_CAD_SUITE`
environment variable, a `tool-oss-cad-suite` PlatformIO package (only if you host a
PlatformIO-style package yourself and list it in `platform_packages`), then PATH. Both the
suite's `bin` and `lib` folders are put on PATH (`yosys.exe` exits without `lib`). The fallback
`board_build.oss_yowasp = 1` expects `yowasp-yosys`, `yowasp-nextpnr-himbaechel-gowin` and
`gowin_pack` on PATH (`pip install yowasp-yosys yowasp-nextpnr-himbaechel-gowin apycula`).

**Constraints.** Give every `IO_PORT` an `IO_TYPE`. Without one the open-source flow
assumes LVCMOS18, which clashes with LVCMOS33 pins in the same bank; the build warns about
each such line. Differential HDMI outputs need `IO_TYPE=LVCMOS33D` (use `TLVDS_OBUF` in the
design with the schematic pin pairs). The `use_*_as_gpio` options map to the matching
`gowin_pack` flags (and nextpnr's `sspi_as_gpio`).

**HDMI outputs.** Gowin EDA drives the HDMI pairs as 3.3 V differential outputs (`ELVDS_OBUF`,
`IO_TYPE=LVCMOS33D`) on the Retrocade's true-LVDS pins. `gowin_pack` refuses `ELVDS_OBUF` there
and packs `TLVDS_OBUF` as LVDS25 in a 1.2 V bank, and the picture is lost (0 of 5 loads in the board
test). From v1.4.0, a build whose `TLVDS_OBUF` outputs have `IO_TYPE=LVCMOS33D` is packed by
`builder/hdmi_pack.py`, which runs the installed `gowin_pack` with a hook that gives those pins and
their banks the bits Gowin EDA writes (GW2A-18 only; the data is in `builder/data/`). It needs the
Python of an OSS CAD Suite folder (`board_build.oss_cad_suite_path`); with YoWASP or tools on PATH
the build warns that HDMI will show no picture. Every other design is packed by plain `gowin_pack`,
and its bitstream is the same as before. The installed tools are not changed. **Check the picture
on the board** after every open-source HDMI build: a passing build and a good Fmax say nothing about
the output pins. To rebuild the data from a Gowin EDA bitstream, see `tools/make_hdmi_lvds_template.py`.

**VHDL.** When the sources include `.vhd`/`.vhdl` files, GHDL converts each top entity to
Verilog first (`ghdl --synth --std=08 --ieee=synopsys -frelaxed --out=verilog`) and the
result is given to Yosys. GHDL is found in the suite `bin` folder or on PATH; if it is
missing the build stops and names the install step (on Windows:
`winget install ghdl.ghdl.ucrt64.mcode`).

**Differences from Gowin EDA.** Timing is reported by nextpnr, not Gowin's timing
analyser. A design without an SDC is timed against nextpnr's default clock target, so add
an `.sdc` for real numbers. The `.bin` size depends on the design (907,418 bytes for the RGB LED template,
577,178 for the HDMI test pattern).

## Adding IP Cores

1. Open `fpga/project.gprj` in Gowin IDE
2. Use the IP Core Generator to add cores (PLL, RAM, FIFO, etc.)
3. Save the project file
4. Build with `pio run` - IP cores are automatically preserved

The build system manages HDL source files (`.v`, `.sv`, `.vhd`, `.vhdl`) and constraints (`.cst`). 
All IP cores and custom project settings are preserved.

### Library Gateware

The FPGA environment discovers HDL under the `gateware/` directory of its
resolved `lib_deps` libraries and their dependencies. Declare the libraries
in the FPGA environment as well as the firmware environment, for example:

```ini
[env:fpga]
platform = gowin
board = papilio_retrocade_fpga
framework = hdl
lib_deps = ${env:esp32.lib_deps}
```

PlatformIO installs these libraries when the FPGA environment is built.
Verilog headers are tracked as dependencies and their directories are added
to the Gowin include path; they are not compiled as standalone sources.
The build does not generate or modify FPGA or firmware source code. Wire
peripherals and add board pin constraints in the project yourself. Library
constraint files are not included automatically.

If installed libraries contain conflicting HDL modules, exclude the
unwanted files explicitly using paths relative to the library storage
directory. Shell-style wildcards are supported:

```ini
board_build.fpga_exclude_sources =
    papilio_spi_slave/gateware/spi_wb_bridge.v
```

Library `gateware/archive/` folders (retired sources kept for reference, see
papilio-library-standards) are never added to a build, so they do not need an
exclusion. The platform does not silently choose between conflicting live
implementations; exclude the ones you do not want as shown above.

### Mixed-Language Projects

The Gowin toolchain fully supports mixed Verilog and VHDL designs. Simply place your source files in the `fpga/src/` directory:

```
fpga/
├── src/
│   ├── top.v              # Verilog top module
│   ├── vhdl_module.vhd    # VHDL component
│   └── verilog_helper.sv  # SystemVerilog helper
└── constraints/
    └── pins.cst
```

The build system automatically detects and adds all HDL files to your `.gprj` project. You can instantiate VHDL components in Verilog modules and vice versa.

## Upload Protocols

### pesptool (legacy, explicitly selected)

Uploads FPGA bitstream via ESP32-S3 SPI bridge to flash address 0x100000.

```ini
upload_protocol = pesptool
upload_port = COM3  ; or /dev/ttyUSB0
```

**Requirements:**
- Tang Primer bootloader pre-programmed at address 0x0
- pesptool installed

### openFPGALoader

Direct JTAG/USB upload (requires JTAG adapter or USB-JTAG on board).

```ini
upload_protocol = openfpgaloader
board_build.fpga_board_type = tangnano9k
```

### Gowin Programmer

Uses proprietary Gowin Programmer tool.

```ini
upload_protocol = gowin
```

## Board Definitions

### Using Existing Boards

The platform includes board definitions with correct FPGA device settings and pin mappings.

### Pin Constraint Templates

Reference CST files for supported boards are available in `misc/cst/`:

```bash
# Copy complete pin template for your board
cp misc/cst/papilio_retrocade.cst fpga/constraints/pins.cst

# Or copy individual peripheral sections as needed
```

See [misc/cst/README.md](misc/cst/README.md) for complete documentation on:
- Available peripherals per board
- Signal naming conventions
- IO standards and electrical specifications
- PULL_MODE and DRIVE strength guidance

### Pin files

Put every pin file in `fpga/constraints/`. Gowin EDA reads only one `.cst`
file per project, so with more than one file the build merges them into
`fpga/impl/constraints_merged.cst` (generated, edit the originals) and lists
only that file in `project.gprj`. A port on two different pins, or two ports
on one pin, stops the build with both file names and line numbers. A `.cst`
listed in `project.gprj` from outside `fpga/constraints/` also stops it.
The open-source flow merges the same way.

### Creating Custom Board Definitions

Create custom board definitions in `boards/myboard.json`:

```json
{
  "build": {
    "device": "GW1NR-9",
    "fpga_family": "GW1N",
    "fpga_package": "QN88P",
    "fpga_project": "fpga/project.gprj"
  },
  "frameworks": ["hdl"],
  "name": "My Custom Board",
  "upload": {
    "protocol": "openfpgaloader"
  },
  "url": "https://example.com/myboard",
  "vendor": "MyCompany"
}
```

## Development

### Project Structure

```
platform-gowin/
├── platform.json          # Platform metadata
├── platform.py            # Platform class
├── boards/                # Board definitions
│   └── *.json
├── builder/
│   ├── main.py           # Main build script
│   ├── fpga_builder.py   # FPGA build functions
│   └── frameworks/
│       ├── verilog.py    # Verilog framework
│       └── arduino.py    # Arduino framework
└── examples/
    ├── fpga-blinky/
    └── papilio-blinky/
```

### Testing

```bash
# Run example builds
cd examples/fpga-blinky
pio run

cd examples/papilio-blinky
pio run
```

## Troubleshooting

### "gw_sh not found"

- Ensure Gowin EDA is installed
- Set `GOWIN_HOME` environment variable
- Or set `board_build.gowin_path` in platformio.ini

### "pesptool not found"

```bash
pip install git+https://github.com/Papilio-Labs/pesptool.git
```

### Pin constraint errors

- Verify pin assignments in `fpga/constraints/pins.cst`
- Check device package matches your hardware
- Consult FPGA datasheet for correct pin names

### FPGA build fails

- Check Gowin IDE can open and build `fpga/project.gprj` manually
- Verify top module name matches `board_build.fpga_top_module`
- Check build logs in `fpga/impl/pnr/` directory

## Resources

- [Gowin Semiconductor](https://www.gowinsemi.com/)
- [Gowin TCL API Reference](https://cdn.gowinsemi.com.cn/SUG1220E.pdf)
- [PlatformIO Documentation](https://docs.platformio.org/)
- [pesptool GitHub](https://github.com/Papilio-Labs/pesptool)
- [openFPGALoader](https://github.com/trabucayre/openFPGALoader)
- [Papilio Labs](https://papilio.cc/)

## Contributing

Contributions welcome! Please:

1. Fork the repository
2. Create a feature branch
3. Add board definitions or examples
4. Test your changes
5. Submit a pull request

## License

Apache-2.0 License - see LICENSE file for details.
