"""Load local presentation resources. Keep host layout rules isolated."""

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# Share base colours with the Streamlit host. Component-only roles live here.
with (ROOT.parent / ".streamlit/config.toml").open("rb") as config:
    host = tomllib.load(config)["theme"]

PALETTE = {
    "canvas": host["backgroundColor"],
    "panel": host["secondaryBackgroundColor"],
    "ink": host["textColor"],
    "green": host["primaryColor"],
    "control": "#2B2E2B",
    "action": "#34644F",
    "action-hover": "#3E705A",
    "muted": "#C3C7BE",
    "line": "#444A45",
    "edge": "#858F84",
    "copper": "#F0B37A",
    "warning": "#FF998C",
    "shadow": "#00000055",
    "flow": "#FFF4D4",
    "hover-near": "#EFAD5370",
    "hover-far": "#E6993726",
    "selected-near": "#FFC566AB",
    "selected-far": "#E99D3B52",
}
variables = "".join(f"--{name}:{value};" for name, value in PALETTE.items())
CSS = f".shell {{{variables}}}\n" + (ROOT / "shell.css").read_text(encoding="utf-8")
JS = "\n".join((ROOT / name).read_text(encoding="utf-8") for name in ("playback.js", "shell.js"))

# Streamlit reserves a toolbar gutter even with minimal toolbar mode.
HOST_STYLE = """
<style>
.stMainBlockContainer {padding: 0; max-width: none;}
.stAppHeader {display: none;}
</style>
"""
