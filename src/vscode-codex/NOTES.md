## Why this variant exists

Identical to `src/vscode` except for one line in `docker-compose.yaml`:
`security_opt: seccomp:unconfined`.

Recent Codex CLI releases (0.149 and later) run a bubblewrap sandbox even to
read `AGENTS.md` at startup, and `--sandbox danger-full-access` does not skip
it. Bubblewrap needs `pivot_root`, which Docker's default seccomp profile
blocks even when the container has `SYS_ADMIN`. The stock `vscode` app already
has `SYS_ADMIN` and `apparmor:unconfined`; this adds the seccomp half, matching
Codex's own secure devcontainer (openai/codex#17547).

Trade-off: the container's outer seccomp filter is off, so isolation relies on
the VM boundary plus Codex's own sandbox inside the container.
