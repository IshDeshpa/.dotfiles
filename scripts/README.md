# Dotfiles health check

Run `~/.dotfiles/scripts/health-check.sh` from any directory. New interactive
Bash and Fish shells also provide the `dotfiles-check` alias.

```sh
dotfiles-check
dotfiles-check --repo-only
dotfiles-check --packages full --strict
```

The command checks Bash/POSIX shell and Fish syntax, validates the Niri config,
compares installed links against `config.sh`, finds broken systemd links, and
reports failed user services. It does not source configs, install packages,
change links, start services, or require sudo. Service queries time out after
10 seconds. Vendored tmux plugins are excluded from syntax checks.

Use `--repo-only` for syntax checks on an uninstalled checkout. Missing optional
validators produce warnings. The normal check uses `~/.config`, matching the
installer, and warns when `XDG_CONFIG_HOME` differs. Missing links and existing
non-symlink configs are warnings; broken or misdirected links are failures.

Package checks are opt-in: `--packages server|minimal|base|full` compares the
chosen list against the local pacman database and warns about missing packages.
An inaccessible user service manager also produces a warning.

Exit status is **0** when there are no failures, **1** for failed checks, and
**2** for invalid arguments. `--strict` makes warnings return **1** too, useful
for automation. `--repo-only` and `--packages` cannot be combined.
