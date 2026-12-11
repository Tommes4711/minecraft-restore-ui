# Security

This tool controls Docker containers through the Docker socket. Anyone who can use the web UI can stop and start
containers and replace the Minecraft world. Treat access to it like root access to the host.

**Please do not expose it to the internet.** Keep it on your home or server LAN, or put it behind a VPN or an
authenticating reverse proxy with HTTPS. Do not publish the port through a router, a tunnel such as playit.gg, or Cloudflare.

## Reporting a vulnerability

Please report security problems privately through GitHub: *Security* tab of the repository, *Report a vulnerability*.
If that is not available, open an issue without exploit details and ask for a private channel.
