#!/usr/bin/env python3
"""Step through the accent themes, or restore the saved one.

Usage: cycle-theme.py color next|prev [--dry-run]
       cycle-theme.py restore

The current choice is kept in $XDG_STATE_HOME/dotfiles/theme.json. Each step
renders the palette with scripts/apply-theme.py, which also reloads running
apps and sets the wallpaper. restore only sets the wallpaper; it runs at login.
The output of the last step is kept in theme.log next to the state file.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COLORS = ["base", "red", "green", "blue", "purple", "mono",
          "monokai", "dracula", "tokyonight", "gruvbox"]
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "dotfiles"
STATE = STATE_DIR / "theme.json"
LOG = STATE_DIR / "theme.log"
APPLY = str(REPO / "scripts/apply-theme.py")


def load_color() -> str:
    try:
        color = json.loads(STATE.read_text()).get("color")
    except (OSError, ValueError, AttributeError):
        color = None
    return color if color in COLORS else COLORS[0]


def main() -> None:
    args = sys.argv[1:]
    dry_run = "--dry-run" in args
    args = [a for a in args if a != "--dry-run"]

    if args == ["restore"]:
        result = subprocess.run([sys.executable, APPLY, load_color(), "--wallpaper-only"],
                                capture_output=True, text=True)
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        sys.exit(result.returncode)

    if not (len(args) == 2 and args[0] == "color" and args[1] in ("next", "prev")):
        print(__doc__, file=sys.stderr)
        sys.exit(2)

    direction = 1 if args[1] == "next" else -1
    color = COLORS[(COLORS.index(load_color()) + direction) % len(COLORS)]
    if dry_run:
        print(color)
        return

    result = subprocess.run([sys.executable, APPLY, color], capture_output=True, text=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    LOG.write_text(result.stdout + result.stderr)
    if result.returncode != 0:
        print(f"Theme {color} failed; see {LOG}", file=sys.stderr)
        sys.exit(result.returncode)
    STATE.write_text(json.dumps({"color": color}) + "\n")
    subprocess.run(["pkill", "-RTMIN+10", "-x", "waybar"], capture_output=True)  # refresh the theme label
    print(f"Theme: {color}")


if __name__ == "__main__":
    main()
