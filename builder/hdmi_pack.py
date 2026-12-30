"""
Run gowin_pack with the HDMI output fix (see hdmi_lvds.py).

Usage: <python of the toolchain> hdmi_pack.py <the arguments gowin_pack would get>

The installed gowin_pack is not changed: its source is read, patched in memory and run.
If the source no longer has the expected place for the hook, gowin_pack runs unpatched
and says so.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hdmi_lvds  # noqa: E402


def main(argv):
    import apycula.gowin_pack as gowin_pack
    source = Path(gowin_pack.__file__).read_text(encoding="utf-8")
    patched = hdmi_lvds.patch_source(source)
    sys.argv = ["gowin_pack"] + list(argv)
    if patched is None:
        print("Warning: this gowin_pack is not the version the HDMI output fix was made for; "
              "packing without it. HDMI may show no picture on the Retrocade.")
        return gowin_pack.main()
    namespace = {"__name__": "gowin_pack_hdmi", "__file__": gowin_pack.__file__}
    exec(compile(patched, gowin_pack.__file__, "exec"), namespace)
    return namespace["main"]()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
