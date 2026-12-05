# Tdarr Home Assistant Integration

> **Fork of [itchannel/tdarr_ha](https://github.com/itchannel/tdarr_ha).**
> Based on the unreleased upstream `1.19` branch (fixes for #39, #46 and #35),
> plus compatibility fixes for Tdarr 3.x:
> - `get-nodes` returns a list in Tdarr 3.x (`[]` with no nodes connected),
>   which crashed setup; nodes and their workers are now normalised to dicts.
> - Worker FPS values that are missing or not numeric no longer break the FPS sensors.
> - Entities of nodes disconnected for longer than a configurable time (option
>   *Remove entities of nodes disconnected for longer than*, in minutes, default
>   1440 = 24 h, 0 = never) are removed automatically, and recreated if the node
>   comes back.
>- Large and constantly changing node attributes (`schedule`, `config`,
>   `processes`, `resStats`, `lastSeenTime`, `workers`, ...) are excluded from the
>   recorder, so a node no longer writes ~4.5 KB to the database on every poll.
>
> Tested with Tdarr 3.11.00 and Home Assistant 2026.12. Install by adding this
> repository to HACS as a custom repository (category *Integration*). This fork is
> meant to be temporary, until upstream releases these fixes.

[![hacs_badge](https://img.shields.io/badge/HACS-Default-orange.svg?style=for-the-badge)](https://github.com/custom-components/hacs)

[!["Buy Me A Coffee"](https://www.buymeacoffee.com/assets/img/custom_images/orange_img.png)](https://www.buymeacoffee.com/itchannel)

## Install
Use HACS and add as a custom repo. Once the integration is installed go to your integrations and follow the configuration options below:
- Tdarr Server IP or full URL (e.g. `192.168.1.10` or `https://tdarr.example.com` for a reverse proxy)
- Tdarr Port (Prefilled to Tdarr default port 8265, leave blank when using a URL without a port)
- Tdarr API Key (only needed if authentication is enabled on the server)

Requires Home Assistant 2024.11 or newer.

## Currently Supported
- Server status
- Node information
- Node FPS
- Library information and Statistics
- Switches to pause/unpause a node
- Switches to pause all nodes and ignore schedules
- `tdarr.refresh_library` service to rescan a library
- `tdarr.cancel_workers_by_node_name` service to cancel all transcodes/workers on a node
- Re-authentication flow when the API key is changed/revoked
- Diagnostics download (API key redacted) for easier issue reports
- Long-term statistics on numeric sensors (FPS, file counts, space saved)
- HTTPS/reverse proxy support with optional SSL verification
- `current_files` attribute on node sensors showing what each node is processing (file, progress, ETA)
- Separate (slower) polling interval for library statistics as these queries are heavy on the Tdarr server

## Screenshots
![Paused Sensor](https://github.com/itchannel/screenshots/raw/main/tdarr_node_paused.jpg)

![Library Sensor](https://github.com/itchannel/screenshots/raw/main/tdarr_library_sensor.jpg)

## Additional Information

The integration will automatically add new nodes and libraries as they appear, without reloading the integration. Node sensors show "Offline" (and node pause switches become unavailable) when a node disconnects. Nodes that stay disconnected for longer than the *Remove entities of nodes disconnected for longer than* option (default 24 hours, `0` disables it) have their entities removed automatically; they are recreated if the node reconnects. The time only counts while the Tdarr server answers, so a server outage never removes nodes, and it restarts with Home Assistant.

All sensors display any available additional info in the sensor attributes section. This information can be used by you to create more verbose sensors using Home Assistant templates. 


This is a custom integration I have created to allow me to use HA to control my nodes such as pausing/unpausing transcoding depending on how much excess solar electricity I have. 