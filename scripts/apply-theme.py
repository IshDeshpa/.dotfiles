#!/usr/bin/env python3
"""Render the palette in themes/ into the config files that use it.

Usage: apply-theme.py THEME [--no-reload | --wallpaper-only]

THEME is a palette in themes/, such as mocha, macchiato, or mocha-red.

After the files are written, running apps that read them are asked to reload.
Apps that read their config only at startup (fuzzel, swaylock, starship) need
nothing. Nvim and the browser pieces can't be reloaded from here and are listed
at the end.

Targets are listed in themes/targets.toml. Each target changes only the part
of its file that the palette owns, so edits you make elsewhere in the file
survive a theme change:

  whole   the file is generated from one template
  blocks  only the text between BEGIN_THEME and END_THEME markers is replaced
  json    like blocks, applied to one string value inside a JSON file
  line    one line matching a regex is replaced

Templates use {{name}} for a color as #rrggbb, {{name.rgb}} for "r, g, b",
{{name.hex}} for the digits without #, {{theme}} for the palette name,
{{flavor}} for the Catppuccin flavor (mocha or macchiato) and {{flavor.name}}
for it capitalized. Templates live in themes/templates/.
Nothing is written unless every target renders.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

ROLES = [
    # Accents
    "rosewater", "flamingo", "pink", "mauve", "red", "maroon", "peach",
    "yellow", "green", "teal", "sky", "sapphire", "blue", "lavender",
    # Neutrals
    "text", "subtext1", "subtext0", "overlay2", "overlay1", "overlay0",
    "surface2", "surface1", "surface0", "base", "mantle", "crust",
]
HEX = re.compile(r"^#[0-9a-f]{6}$")
PLACEHOLDER = re.compile(r"\{\{\s*([a-z0-9]+)(?:\.(hex|rgb|name))?\s*\}\}")

REPO = Path(__file__).resolve().parent.parent

# app -> (how to tell it is running, command that makes it reload its config)
RELOADS = {
    "waybar": (["pgrep", "-x", "waybar"], ["pkill", "-SIGUSR2", "-x", "waybar"]),
    "niri": (["pgrep", "-x", "niri"], ["niri", "msg", "action", "load-config-file"]),
    "mako": (["pgrep", "-x", "mako"], ["makoctl", "reload"]),
    "tmux": (["tmux", "has-session"], ["tmux", "source-file", str(Path.home() / ".tmux.conf")]),
}
NOT_RELOADED = [
    "Waterfox: restart it to load userChrome, userContent, and the tab clusterer",
    "Dark Reader: import dark-reader.json in its settings; it is not read from disk",
    "Obsidian: snippet edits usually apply on their own; restart Obsidian if they don't",
]
WATERFOX = Path.home() / ".waterfox"


def sync_waterfox(changed: list[Path]) -> None:
    """Link the Waterfox chrome CSS into each profile and refresh the tab clusterer."""
    profiles = [p for p in WATERFOX.glob("*") if (p / "chrome" / "userChrome.css").is_symlink()]
    css = {
        "userChrome.css": REPO / "waterfox/chrome/userChrome.css",
        "userContent.css": REPO / "userContent.css",
    }
    for profile in profiles:
        for name, target in css.items():
            link = profile / "chrome" / name
            if link.is_symlink() and link.resolve() == target.resolve():
                continue
            if link.exists():
                print(f"Not linking {link}: a real file is in the way", file=sys.stderr)
                continue
            link.symlink_to(target)
            print(f"Linked {link} -> {target}")

    xpi = REPO / "waterfox/tab-clusterer.xpi"
    if REPO / "waterfox/tab-clusterer/background.js" in changed:
        result = subprocess.run([str(REPO / "waterfox/build.sh")], capture_output=True, text=True)
        if result.returncode != 0:
            print(f"Could not build tab clusterer: {result.stderr.strip()}", file=sys.stderr)
            return
        print("Rebuilt waterfox/tab-clusterer.xpi")
    for profile in profiles:
        installed = profile / "extensions" / "tab-clusterer@local.xpi"
        if installed.exists() and installed.read_bytes() != xpi.read_bytes():
            shutil.copyfile(xpi, installed)
            print(f"Updated {installed} (restart Waterfox to load it)")


def reload_kitty() -> None:
    """kitty reloads through its remote-control socket; see listen_on in kitty.conf."""
    sockets = sorted(Path(f"/run/user/{os.getuid()}").glob("kitty-*"))
    if not sockets:
        print("Not running: kitty (or started before remote control was enabled)")
        return
    for socket in sockets:
        result = subprocess.run(
            ["kitten", "@", "--to", f"unix:{socket}", "load-config"],
            capture_output=True, text=True,
        )
        if result.returncode == 0:
            print(f"Reloaded kitty window {socket.name}")
        else:
            print(f"Could not reload kitty {socket.name}: {result.stderr.strip()}", file=sys.stderr)


def set_wallpaper(theme: str) -> None:
    """Restart swaybg with the wallpaper for this theme's accent (base uses the original)."""
    accent = theme
    image = REPO / f"dark-cat-{accent}.png"
    if not image.is_file():
        print(f"No {accent} wallpaper; using the original", file=sys.stderr)
        image = REPO / "dark-cat-rosewater.png"
    subprocess.run(["pkill", "-x", "swaybg"], capture_output=True)
    subprocess.Popen(["swaybg", "-i", str(image)], start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"Set wallpaper {image.name}")


def reload_nvim() -> None:
    """Re-run the palette colorscheme in every running nvim (each listens on a socket)."""
    sockets = sorted(Path(f"/run/user/{os.getuid()}").glob("nvim.*.0"))
    if not sockets:
        print("Not running: nvim")
        return
    for socket in sockets:
        result = subprocess.run(
            ["nvim", "--server", str(socket), "--remote-expr", 'execute("colorscheme palette")'],
            capture_output=True, text=True,
        )
        if result.returncode == 0:
            print(f"Reloaded nvim {socket.name}")
        else:
            print(f"Could not reload nvim {socket.name}: {result.stderr.strip()}", file=sys.stderr)


def reload_apps(theme: str) -> None:
    set_wallpaper(theme)
    reload_kitty()
    reload_nvim()
    for app, (check, command) in RELOADS.items():
        if subprocess.run(check, capture_output=True).returncode != 0:
            print(f"Not running: {app}")
            continue
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode == 0:
            print(f"Reloaded {app}")
        else:
            print(f"Could not reload {app}: {result.stderr.strip() or result.returncode}", file=sys.stderr)
    print("Not reloaded automatically:")
    for note in NOT_RELOADED:
        print(f"  {note}")


def fail(message: str) -> None:
    print(message, file=sys.stderr)
    sys.exit(1)


def load_palette(path: Path) -> tuple[dict[str, str], str]:
    with path.open("rb") as f:
        data = tomllib.load(f)
    colors = data.get("colors", {})
    flavor = data.get("meta", {}).get("flavor", path.stem)
    errors = []
    for name in ROLES:
        value = colors.get(name)
        if value is None:
            errors.append(f"missing color: {name}")
        elif not HEX.match(value):
            errors.append(f"not #rrggbb: {name} = {value!r}")
    for name in sorted(set(colors) - set(ROLES)):
        errors.append(f"unknown color: {name}")
    if errors:
        for error in errors:
            print(f"{path}: {error}", file=sys.stderr)
        sys.exit(1)
    return {name: colors[name].lower() for name in ROLES}, flavor


def render(text: str, palette: dict[str, str], flavor: str, theme: str, source: str) -> str:
    def substitute(match: re.Match) -> str:
        name, form = match.group(1), match.group(2)
        if name == "flavor":
            return flavor.capitalize() if form == "name" else flavor
        if name == "theme":
            return theme
        if name not in palette:
            fail(f"{source}: unknown color {{{{{name}}}}}")
        hex_value = palette[name]
        if form == "hex":
            return hex_value[1:]
        if form == "rgb":
            r, g, b = (int(hex_value[i:i + 2], 16) for i in (1, 3, 5))
            return f"{r}, {g}, {b}"
        return hex_value

    return PLACEHOLDER.sub(substitute, text)


def replace_block(text: str, comment: list[str], name: str, body: str, where: str) -> str:
    opener, closer = comment
    begin = re.escape(f"{opener} BEGIN_THEME {name} {closer}".rstrip())
    end = re.escape(f"{opener} END_THEME {name} {closer}".rstrip())
    pattern = re.compile(rf"(^[ \t]*{begin}[ \t]*\n)(.*?)(^[ \t]*{end}[ \t]*$)", re.M | re.S)
    found = pattern.findall(text)
    if len(found) != 1:
        fail(f"{where}: expected one BEGIN_THEME {name} / END_THEME {name} pair, found {len(found)}")
    return pattern.sub(lambda m: m.group(1) + body + m.group(3), text, count=1)


def main() -> None:
    args = sys.argv[1:]
    no_reload = "--no-reload" in args
    wallpaper_only = "--wallpaper-only" in args
    args = [a for a in args if a not in ("--no-reload", "--wallpaper-only")]
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        sys.exit(2)

    theme = args[0]
    palette_path = REPO / "themes" / f"{theme}.toml"
    if not palette_path.is_file():
        fail(f"No palette for {theme!r}: {palette_path} not found")
    palette, flavor = load_palette(palette_path)
    if wallpaper_only:
        set_wallpaper(theme)
        return
    template_root = REPO / "themes" / "templates"

    def template(rel: str) -> str:
        path = template_root / rel
        if not path.is_file():
            fail(f"missing template: {path}")
        return render(path.read_text(), palette, flavor, theme, f"themes/templates/{rel}")

    with (REPO / "themes" / "targets.toml").open("rb") as f:
        targets = tomllib.load(f)

    def dest_path(dest: str) -> Path:
        return Path(dest) if Path(dest).is_absolute() else REPO / dest

    writes: list[tuple[Path, str]] = []

    for target in targets.get("whole", []):
        writes.append((dest_path(target["dest"]), template(target["template"])))

    for target in targets.get("blocks", []):
        path = dest_path(target["dest"])
        text = path.read_text()
        for block in target["block"]:
            text = replace_block(text, target["comment"], block["name"],
                                 template(block["template"]), target["dest"])
        writes.append((path, text))

    for target in targets.get("json", []):
        path = dest_path(target["dest"])
        keys = target["key"]
        data = json.loads(path.read_text())
        parent = data
        for key in keys[:-1]:
            parent = parent[key]
        value = parent[keys[-1]]
        for block in target["block"]:
            value = replace_block(value, target["comment"], block["name"],
                                  template(block["template"]), f"{target['dest']}:{'.'.join(keys)}")
        parent[keys[-1]] = value
        writes.append((path, json.dumps(data, indent=4, ensure_ascii=False) + "\n"))

    for target in targets.get("line", []):
        path = dest_path(target["dest"])
        rendered = template(target["template"]).rstrip("\n")
        text, count = re.subn(target["pattern"], lambda m: rendered, path.read_text(), flags=re.M)
        if count != 1:
            fail(f"{target['dest']}: pattern matched {count} lines, expected 1")
        writes.append((path, text))

    changed = []
    for path, text in writes:
        if not path.exists() or path.read_text() != text:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            changed.append(path)
            print(f"Wrote {path}")
        else:
            print(f"Unchanged {path}")
    sync_waterfox(changed)

    if no_reload:
        print("Skipped reloading apps (--no-reload)")
    else:
        reload_apps(theme)


if __name__ == "__main__":
    main()
