#!/usr/bin/env python3
"""Back up and link Obsidian app/vault settings into this dotfiles repository."""
import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / 'obsidian'
STAMP = datetime.now().strftime('%Y%m%d-%H%M%S')


def relocate(source, target):
    if source.is_symlink() and source.resolve() == target.resolve():
        return
    if source.is_symlink():
        raise RuntimeError(f'Refusing to replace unrelated symlink: {source}')
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target, dirs_exist_ok=True, symlinks=True)
    backup = source.with_name(source.name + '.backup-' + STAMP)
    source.rename(backup)
    source.symlink_to(target, target_is_directory=True)
    print(f'{source} -> {target} (backup: {backup})')


def main():
    config = Path.home() / '.config/obsidian'
    registry = json.loads((config / 'obsidian.json').read_text())
    for vault_id, vault in registry['vaults'].items():
        path = Path(vault['path'])
        source = path / '.obsidian'
        if not source.is_dir():
            continue
        name = 'main' if path == Path.home() / 'mnt/vault' else vault_id
        relocate(source, DEST / 'vaults' / name)
    relocate(config, DEST)

    main_config = DEST / 'vaults/main'
    hotkeys_path = main_config / 'hotkeys.json'
    hotkeys = json.loads(hotkeys_path.read_text())
    hotkeys['daily-notes'] = []
    hotkeys['daily-note-carryover:open-and-carry'] = [
        {'modifiers': ['Mod', 'Shift'], 'key': 'D'}
    ]
    hotkeys_path.write_text(json.dumps(hotkeys, indent=2) + '\n')
    plugins_path = main_config / 'community-plugins.json'
    plugins = json.loads(plugins_path.read_text())
    if 'daily-note-carryover' not in plugins:
        plugins.append('daily-note-carryover')
    plugins_path.write_text(json.dumps(plugins, indent=2) + '\n')


if __name__ == '__main__':
    main()
