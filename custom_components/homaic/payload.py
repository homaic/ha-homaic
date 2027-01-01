"""What Home Assistant sends Homaic: only the fields Homaic reads.

Homaic keeps these as the list's file and reads them with the same code that
reads a pasted-token read. A field Homaic does not read never leaves Home
Assistant: no connections (MAC addresses), no identifiers, no configuration
URLs, no entity ids or names, no config entry titles.
"""

from __future__ import annotations

from typing import Any

from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
)

from .const import KIND_DOMAINS


def _value(v: Any) -> Any:
    """An enum as its string value; anything else as is."""
    return getattr(v, "value", v)


def _devices(hass: HomeAssistant) -> list[dr.DeviceEntry]:
    """Every device, by id.

    Iterated, the registry gives device entries from Home Assistant 2026.9 and
    ids before it; its mapping methods, such as values(), stop working in 2027.9.
    """
    registry = dr.async_get(hass)
    return sorted((registry.async_get(d) if isinstance(d, str) else d for d in registry.devices), key=lambda d: d.id)


def _entries(d: dr.DeviceEntry) -> tuple[str | None, list[str]]:
    """The device's primary config entry, and all of them.

    A device belongs to one config entry from Home Assistant 2026.8, and to
    any number before it. Reading the older fields stops working in 2027.10.
    """
    if hasattr(d, "config_entry_id"):
        return d.config_entry_id, [d.config_entry_id]
    return d.primary_config_entry, sorted(d.config_entries)


def _device(d: dr.DeviceEntry) -> dict[str, Any]:
    primary, entries = _entries(d)
    return {
        "id": d.id,
        "name": d.name,
        "name_by_user": d.name_by_user,
        "manufacturer": d.manufacturer,
        "model": d.model,
        "model_id": d.model_id,
        "serial_number": d.serial_number,
        "sw_version": d.sw_version,
        "hw_version": d.hw_version,
        "area_id": d.area_id,
        "via_device_id": d.via_device_id,
        "entry_type": _value(d.entry_type),
        "disabled_by": _value(d.disabled_by),
        "primary_config_entry": primary,
        "config_entries": entries,
    }


def build_payload(hass: HomeAssistant) -> dict[str, Any]:
    """The devices_offer arguments for this Home Assistant."""
    devices = _devices(hass)
    offered = {d.id for d in devices}

    used_entries: set[str] = set()
    for d in devices:
        used_entries.update(_entries(d)[1])
    entries = [
        {"entry_id": e.entry_id, "domain": e.domain}
        for e in hass.config_entries.async_entries()
        if e.entry_id in used_entries
    ]

    # A device's kind: the domains of its primary entities, as Home
    # Assistant's own list_for_display gives them (an enabled entity, no
    # entity category). A hidden entity still counts.
    kinds: dict[str, set[str]] = {}
    for e in er.async_get(hass).entities.values():
        if e.disabled_by is not None or e.entity_category is not None:
            continue
        if e.device_id not in offered or e.domain not in KIND_DOMAINS:
            continue
        kinds.setdefault(e.device_id, set()).add(e.domain)

    return {
        "ha_version": HA_VERSION,
        "devices": [_device(d) for d in devices],
        "areas": [
            {"area_id": a.id, "name": a.name, "floor_id": a.floor_id}
            for a in ar.async_get(hass).async_list_areas()
        ],
        "floors": [
            {"floor_id": f.floor_id, "name": f.name, "level": f.level}
            for f in fr.async_get(hass).async_list_floors()
        ],
        "entries": entries,
        "kinds": {k: sorted(v) for k, v in sorted(kinds.items())},
    }
