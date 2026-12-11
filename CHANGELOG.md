# Changelog

Versions follow `APP_VERSION` in `app.py`. Every version is also published as an image tag,
for example `ghcr.io/tommes4711/minecraft-restore-ui:1.2.0`.

## 1.2.0
- UI in English and German; follows the browser language, or set `UI_LANG`.
- `MC_CONTAINER` setting: the Minecraft container name that gets the long stop timeout is no longer hard-coded.
- Multi-architecture image (amd64 and arm64).
- Documentation, license (MIT), example compose file, automatic tests on GitHub.

## 1.1.0
- Blocky Minecraft-style look with a bundled pixel font (no external requests).
- Backups grouped by day, Minecraft version shown per backup.
- XP-bar progress display for restore, backup and clean-up.
- Version and build shown in the footer.

## 1.0.0
- Restore a backup from the browser: archive check, stop containers, keep the current state as `data.alt-<timestamp>`,
  extract, automatic rollback on failure, start containers.
- "Back up now" button, clean-up of old previous states, login with CSRF protection and lockout.
