# Dotfiles health check

Waybar's battery module runs `scripts/battery.sh` once per update (every 10
seconds, plus battery events). The script checks the first system battery. While
discharging without external power, it warns at 15% or below and requests
hibernation immediately below 5% (integer readings 0–4%). Failed requests are
logged and retried after 60 seconds. Hibernation must already work on the host.
Cooldowns and a lock in `$XDG_RUNTIME_DIR/waybar-battery` prevent duplicate actions
across bar outputs. The old `battery.service` is disabled; protection runs only
while Waybar is running. Reload Waybar after changing its configuration.

Run `~/.dotfiles/scripts/health-check.sh` from any directory. New interactive
Bash and Fish shells also provide the `dotfiles-check` alias.

```sh
dotfiles-check
dotfiles-check --repo-only
dotfiles-check --packages full --strict
```

The command checks Bash/POSIX shell and Fish syntax, validates the Niri config,
compares installed links against `config.sh`, finds broken systemd links, and
reports failed user services. It also checks hardware: battery presence and
wear, temperatures against their critical limits, fan stalls, NVMe controller
state and SMART health, PCI devices missing a driver, PCI error counters,
read-only disks, radio blocks, Bluetooth power, audio outputs, and kernel log
hardware errors for the current boot. It does not source configs, install
packages, change links, or start services. The two root-only checks (NVMe
SMART and the kernel log) run through `sudo -n`, so they never prompt. Run
`sudo -v` first to cache credentials; without cached credentials they warn
instead of failing. Service
queries time out after 10 seconds. Vendored tmux plugins are excluded from
syntax checks.

Use `--repo-only` for syntax checks on an uninstalled checkout. Missing optional
validators produce warnings. The normal check uses `~/.config`, matching the
installer, and warns when `XDG_CONFIG_HOME` differs. Missing links and existing
non-symlink configs are warnings; broken or misdirected links are failures.
Directories that are not linked whole into `~/.config` (`ly`, `ollama`,
`packages`, `scripts`, `waterfox`, `fish`, `kitty`, `nirinit`, `systemd`) are
exempt from the missing and non-symlink warnings; their links are still checked
when present.

Package checks are opt-in: `--packages server|full` compares the
chosen list against the local pacman database and warns about missing packages.
An inaccessible user service manager also produces a warning.

Exit status is **0** when there are no failures, **1** for failed checks, and
**2** for invalid arguments. `--strict` makes warnings return **1** too, useful
for automation. `--repo-only` and `--packages` cannot be combined.
