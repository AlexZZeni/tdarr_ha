"""The Tdarr integration."""
from __future__ import annotations

import logging
import time
from datetime import timedelta

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .const import (
    APIKEY,
    COORDINATOR,
    DOMAIN,
    LIBRARY_SCAN_INTERVAL,
    LIBRARY_SCAN_INTERVAL_DEFAULT,
    MANUFACTURER,
    NODE_REMOVE_AFTER,
    NODE_REMOVE_AFTER_DEFAULT,
    SERVERIP,
    SERVERPORT,
    UPDATE_INTERVAL,
    UPDATE_INTERVAL_DEFAULT,
    VERIFY_SSL,
)
from .tdarr import Server, TdarrAuthError, TdarrError

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS = [Platform.SENSOR, Platform.SWITCH]

SERVICE_REFRESH_LIBRARY = "refresh_library"
SERVICE_REFRESH_LIBRARY_SCHEMA = vol.Schema(
    {
        vol.Required("library"): cv.string,
        vol.Optional("folderpath", default=""): cv.string,
        vol.Optional("mode", default="scanFindNew"): vol.In(
            ["scanFindNew", "scanFresh"]
        ),
    }
)

SERVICE_CANCEL_WORKERS = "cancel_workers_by_node_name"
SERVICE_CANCEL_WORKERS_SCHEMA = vol.Schema(
    {
        vol.Required("node_name"): cv.string,
        vol.Optional("cause", default="user"): cv.string,
    }
)

_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the Tdarr component."""
    hass.data.setdefault(DOMAIN, {})

    async def async_refresh_library_service(service_call: ServiceCall) -> None:
        await hass.async_add_executor_job(refresh_library, hass, service_call)

    async def async_cancel_workers_service(service_call: ServiceCall) -> None:
        await hass.async_add_executor_job(cancel_workers, hass, service_call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_REFRESH_LIBRARY,
        async_refresh_library_service,
        schema=SERVICE_REFRESH_LIBRARY_SCHEMA,
    )

    hass.services.async_register(
        DOMAIN,
        SERVICE_CANCEL_WORKERS,
        async_cancel_workers_service,
        schema=SERVICE_CANCEL_WORKERS_SCHEMA,
    )

    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Tdarr Server from a config entry."""
    # Older versions stored the update interval in entry.data, so fall back to it
    update_interval = entry.options.get(
        UPDATE_INTERVAL, entry.data.get(UPDATE_INTERVAL, UPDATE_INTERVAL_DEFAULT)
    )

    coordinator = TdarrDataUpdateCoordinator(hass, entry, update_interval)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = {COORDINATOR: coordinator}

    entry.async_on_unload(entry.add_update_listener(options_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Remove entities of nodes that stay disconnected (see NODE_REMOVE_AFTER)
    coordinator.async_remove_stale_nodes()
    entry.async_on_unload(
        coordinator.async_add_listener(coordinator.async_remove_stale_nodes)
    )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)

    return unload_ok


def _get_coordinators(hass: HomeAssistant) -> list["TdarrDataUpdateCoordinator"]:
    """Return the coordinators for all configured Tdarr servers."""
    return [
        entry_data[COORDINATOR]
        for entry_data in hass.data.get(DOMAIN, {}).values()
        if isinstance(entry_data, dict) and COORDINATOR in entry_data
    ]


def refresh_library(hass: HomeAssistant, service: ServiceCall) -> None:
    """Handle the refresh_library service call against all configured servers."""
    library = service.data["library"]
    mode = service.data.get("mode", "scanFindNew")
    folderpath = service.data.get("folderpath", "")

    coordinators = _get_coordinators(hass)
    if not coordinators:
        raise HomeAssistantError("No Tdarr servers are configured")

    errors = []
    for coordinator in coordinators:
        try:
            coordinator.tdarr.refreshLibrary(library, mode, folderpath)
            return
        except TdarrError as ex:
            errors.append(str(ex))

    raise HomeAssistantError("; ".join(errors))


def cancel_workers(hass: HomeAssistant, service: ServiceCall) -> None:
    """Cancel all workers on nodes matching the given name."""
    node_name = service.data["node_name"]
    cause = service.data.get("cause", "user")

    coordinators = _get_coordinators(hass)
    if not coordinators:
        raise HomeAssistantError("No Tdarr servers are configured")

    errors = []
    for coordinator in coordinators:
        try:
            cancelled = coordinator.tdarr.cancelAllWorkersByNodeName(node_name, cause)
            _LOGGER.info(
                "Cancelled %s worker(s) on node '%s'", cancelled, node_name
            )
            return
        except TdarrError as ex:
            errors.append(str(ex))

    raise HomeAssistantError("; ".join(errors))


async def options_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the config entry when options change."""
    _LOGGER.debug("Options updated, reloading Tdarr entry")
    await hass.config_entries.async_reload(entry.entry_id)


class TdarrDataUpdateCoordinator(DataUpdateCoordinator):
    """DataUpdateCoordinator to handle fetching new data about the Tdarr server."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, update_interval: int):
        """Initialize the coordinator and set up the Server object."""
        self.serverip = entry.data[SERVERIP]
        self.serverport = entry.data[SERVERPORT]
        self.tdarr = Server(
            self.serverip,
            self.serverport,
            entry.data.get(APIKEY, ""),
            entry.data.get(VERIFY_SSL, True),
        )
        # Library statistics (get-pies) are expensive for the Tdarr server, so
        # they are polled on their own slower interval (issue #39)
        self._library_scan_interval = entry.options.get(
            LIBRARY_SCAN_INTERVAL, LIBRARY_SCAN_INTERVAL_DEFAULT
        )
        self._last_library_fetch = None
        # Node entity keys ("node_<name>") already added by each platform, so
        # they are re-added if a removed node reconnects
        self.known_nodes: dict[str, set[str]] = {"sensor": set(), "switch": set()}
        self._node_remove_after = (
            entry.options.get(NODE_REMOVE_AFTER, NODE_REMOVE_AFTER_DEFAULT) * 60
        )
        self._node_missing_since: dict[str, float] = {}

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=update_interval),
        )

    def _fetch_data(self) -> dict:
        """Fetch all data from the Tdarr server (runs in the executor)."""
        data = {
            "server": self.tdarr.getStatus(),
            "nodes": self.tdarr.getNodes(),
            "stats": self.tdarr.getStats(),
            "staged": self.tdarr.getStaged(),
            "globalsettings": self.tdarr.getSettings(),
        }

        now = time.monotonic()
        if (
            self._last_library_fetch is None
            or now - self._last_library_fetch >= self._library_scan_interval
        ):
            data["libraries"] = self.tdarr.getLibraries()
            self._last_library_fetch = now
        else:
            data["libraries"] = (self.data or {}).get("libraries", [])

        return data

    async def _async_update_data(self) -> dict:
        """Fetch data from Tdarr Server."""
        try:
            data = await self.hass.async_add_executor_job(self._fetch_data)
        except TdarrAuthError as ex:
            raise ConfigEntryAuthFailed(
                f"Tdarr server rejected the API key for {self.serverip}"
            ) from ex
        except TdarrError as ex:
            raise UpdateFailed(
                f"Error communicating with Tdarr for {self.serverip}: {ex}"
            ) from ex

        return data

    def _online_node_keys(self) -> set[str]:
        """Return the names and IDs of the nodes currently connected."""
        keys = set()
        for node_id, node in (self.data or {}).get("nodes", {}).items():
            keys.add(str(node_id))
            if isinstance(node, dict):
                if node.get("nodeName"):
                    keys.add(str(node["nodeName"]))
                if node.get("_id"):
                    keys.add(str(node["_id"]))
        return keys

    @callback
    def async_remove_stale_nodes(self) -> None:
        """Remove entities of nodes missing for longer than the configured time.

        Node entities have unique IDs ``<server>-tdarr_node_<name>``, with an
        ``_fps`` (sensor) or ``_paused`` (switch) suffix. Time only counts
        while the server answers, so a Tdarr outage never removes nodes. The
        clock restarts with Home Assistant.
        """
        if not self._node_remove_after or not self.last_update_success:
            return

        online = self._online_node_keys()
        prefix = f"{self.serverip}-tdarr_node_"
        ent_reg = er.async_get(self.hass)
        now = time.monotonic()

        for reg_entry in er.async_entries_for_config_entry(
            ent_reg, self.config_entry.entry_id
        ):
            unique_id = reg_entry.unique_id
            if not unique_id.startswith(prefix):
                continue
            rest = unique_id[len(prefix):]
            candidates = {rest}
            for suffix in ("_fps", "_paused"):
                if rest.endswith(suffix):
                    candidates.add(rest[: -len(suffix)])

            if candidates & online:
                self._node_missing_since.pop(unique_id, None)
                continue

            missing_since = self._node_missing_since.setdefault(unique_id, now)
            if now - missing_since < self._node_remove_after:
                continue

            _LOGGER.info(
                "Removing %s: Tdarr node missing for more than %s minutes",
                reg_entry.entity_id,
                self._node_remove_after // 60,
            )
            ent_reg.async_remove(reg_entry.entity_id)
            self._node_missing_since.pop(unique_id, None)
            for known in self.known_nodes.values():
                for name in candidates:
                    known.discard("node_" + name)


class TdarrEntity(CoordinatorEntity):
    """Base class for Tdarr entities."""

    def __init__(
        self, *, device_id: str, name: str, coordinator: TdarrDataUpdateCoordinator
    ):
        """Initialize the entity."""
        super().__init__(coordinator)
        self._device_id = device_id
        self._name = name

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        await super().async_added_to_hass()
        self._handle_coordinator_update()

    @property
    def name(self):
        """Return the name of the entity."""
        return self._name

    @property
    def unique_id(self):
        """Return the unique ID of the entity."""
        return f"{self.coordinator.serverip}-{self._device_id}"

    @property
    def device_info(self):
        """Return device information about this device."""
        if self._device_id is None:
            return None

        server = self.coordinator.data.get("server", {})
        sw_version = "Unknown"
        if isinstance(server, dict):
            sw_version = server.get("version", "Unknown")

        return {
            "identifiers": {(DOMAIN, self.coordinator.serverip)},
            "name": f"Tdarr Server ({self.coordinator.serverip})",
            "sw_version": sw_version,
            "manufacturer": MANUFACTURER,
        }
