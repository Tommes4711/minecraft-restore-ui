# Minecraft Restore UI

[Deutsche Version](README.de.md)

A small web UI to **restore your Minecraft server from [itzg/mc-backup](https://github.com/itzg/docker-mc-backup) archives** with a few clicks,
instead of stopping containers and unpacking tarballs by hand over SSH.

It is made for setups that run [itzg/minecraft-server](https://github.com/itzg/docker-minecraft-server) together with itzg/mc-backup in Docker
(Docker Compose, Unraid, Synology, a plain server …).

![Overview](docs/screenshot-overview.png)

## Features

- **Restore** any backup: the archive is checked first, the containers are stopped in the right order, the current world is **kept** as
  `data.alt-<timestamp>`, the backup is extracted, and the containers start again. If extraction fails, the old state is rolled back automatically.
- **Back up now** button (runs `backup now` in the mc-backup container).
- Backups grouped by day, with time, size and Minecraft version (when `NAME_WITH_VERSION=true` is used in mc-backup).
- **Clean up** previous states with one click, individually or all at once. Only `data.alt-<timestamp>` folders can be deleted.
- Progress bar and live log while a job runs. Only one job can run at a time.
- English and German UI (follows the browser language).
- Small: one Python file (Flask), no database, no external requests (the pixel font is bundled).
- Multi-arch image (amd64 and arm64). Version and build are shown in the footer.

![Restore in progress](docs/screenshot-restore.png)

## Requirements

- itzg/minecraft-server and itzg/mc-backup, running as Docker containers on the same host.
- Backups as `*.tar.gz` archives in a folder, for example `world-20261204-163229.tar.gz` or, with `NAME_WITH_VERSION=true`, `world-26.4-20261204-163229.tar.gz`.
- Server data and backups as **bind mounts** and as sibling folders: `<base>/data` and `<base>/backups`. The UI mounts `<base>` as `/mc`.
  Named Docker volumes do not work, because the data folder is renamed during a restore.
- Enough free disk space: about twice the archive size while restoring. The previous state is kept until you delete it.

## Quick start

1. Add the service to your compose file. See [`docker-compose.example.yml`](docker-compose.example.yml):

   ```yaml
   restore-ui:
     image: ghcr.io/tommes4711/minecraft-restore-ui:latest
     pull_policy: always
     container_name: minecraft-restore-ui
     restart: unless-stopped
     ports:
       - "8085:8080"
     environment:
       APP_PASSWORD: "change-me-to-a-long-password"
       TZ: "Europe/Berlin"
     volumes:
       - ./mc:/mc                                    # contains data/ and backups/
       - /var/run/docker.sock:/var/run/docker.sock
   ```

2. Start it: `docker compose up -d restore-ui`
3. Open `http://<your-host>:8085` and log in with the password.

The container names are assumed to be `minecraft`, `minecraft-backup` and, optionally, a tunnel such as `playit`.
If yours are named differently, set `STOP_ORDER`, `START_ORDER`, `MC_CONTAINER` and `BACKUP_CONTAINER` (see below).

## Settings

All settings are environment variables.

| Variable | Default | Meaning |
|---|---|---|
| `APP_PASSWORD` | – (required) | Password for the web UI. The app refuses to start without it. |
| `UI_LANG` | browser language | `en` or `de`. Forces a language. |
| `TZ` | `UTC` | Time zone, so shown times match your backups. |
| `SECRET_KEY` | random per start | Session signing key. Set it to stay logged in after a container restart. |
| `MC_DIR` | `/mc` | Where the folder containing `data/` and `backups/` is mounted inside the container. |
| `STOP_ORDER` | `minecraft-backup,playit,minecraft` | Containers to stop before a restore, in order. Missing containers are skipped. |
| `START_ORDER` | `minecraft,playit,minecraft-backup` | Containers to start afterwards, in order. They are also started after an error. |
| `MC_CONTAINER` | `minecraft` | The Minecraft container. It gets `MC_STOP_TIMEOUT`, all others 30 s. |
| `MC_STOP_TIMEOUT` | `120` | Seconds the Minecraft container gets to save the world and stop. |
| `BACKUP_CONTAINER` | `minecraft-backup` | Container used by the "Back up now" button. |
| `KEEP_OLD` | `2` | Number of `data.alt-*` previous states kept automatically after a restore. |
| `DATA_UID`, `DATA_GID` | `1000` | Owner of the restored files. The itzg image runs as 1000:1000 by default. |

## How a restore works

1. The archive is listed with `tar -t` and the free disk space is checked. Nothing is changed if this fails.
2. The containers in `STOP_ORDER` are stopped (backup first, so no backup runs on a half-restored world).
3. `data/` is renamed to `data.alt-<date>-<time>/`. This is your safety net.
4. The archive is extracted into a new `data/` and the owner is set to `DATA_UID:DATA_GID`.
5. On any error, the new `data/` is removed and the previous one is put back.
6. The containers in `START_ORDER` are started again, also after an error.
7. Previous states beyond `KEEP_OLD` are deleted, oldest first. A folder called plain `data.alt` is never touched.

The server needs one to two minutes to start. The UI stays usable meanwhile; the status box shows what happened.

## Security

**The Docker socket is root-equivalent access to the host.** Whoever can log in to this UI can stop and start your containers and replace your world.
Please read [SECURITY.md](SECURITY.md) and keep these rules:

- Use it **in your LAN only**. Do not forward the port on your router and do not publish it through a tunnel (playit.gg, Cloudflare Tunnel, …).
- Behind a reverse proxy, restrict the host to your local network (for example an access list in Nginx Proxy Manager).
- Choose a long password. The UI has CSRF protection, a lockout (5 wrong passwords block that address for 5 minutes) and strict file-name checks,
  but it speaks plain HTTP unless you put a proxy with HTTPS in front.
- Behind a proxy all visitors share the proxy's address, so the lockout counts them together.

You can also mount the Docker socket read-only (`:ro`), but this does not reduce the risk: the Docker API remains fully usable through it.

## Updating

```bash
docker compose pull restore-ui && docker compose up -d restore-ui
```

The page footer shows the running version, for example `Restore UI v1.2.0 · Build 8f4d0ac · 2026-12-11`.
Every release is also available as a fixed tag, for example `ghcr.io/tommes4711/minecraft-restore-ui:1.2.0`. See the [changelog](CHANGELOG.md).

## Unraid

With the Compose Manager plugin, add the service to the stack and use "Compose Up". The labels `net.unraid.docker.icon` and
`net.unraid.docker.webui` (see the example file) set the icon and the WebUI link. Before the first start you may need to make the package public
on GitHub ("Package settings", "Change visibility") if you fork this project.

## Build and test

```bash
docker build -t minecraft-restore-ui .
pip install flask && python -I tests/test_app.py
```

The tests run the real app against a fake `docker` command and temporary folders. They cover login, CSRF, path tricks, corrupt archives,
the order of stop and start, rollback, clean-up and the languages.

## Not affiliated

This is an unofficial community project. It is not affiliated with Mojang, Microsoft, or the itzg projects.
"Minecraft" is a trademark of Mojang Synergies AB. The look is original pixel styling and uses no game assets.

## License

[MIT](LICENSE). The bundled font VT323 is licensed under the [SIL Open Font License](static/VT323-OFL-LICENSE.txt).
