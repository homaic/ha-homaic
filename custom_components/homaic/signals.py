"""Tell Homaic when a battery runs low or a filter is due.

Home Assistant decides here, on the house. Homaic gets one small message when
a line is crossed and one when the reading is back: the device's own number,
which of the two it is, the percent, and when. Nothing else leaves: no
entity ids or names, no other state, no history. Water leaks, smoke, CO, gas,
doors, locks and motion are never sent; Home Assistant and the alarm own those
moments. One with no Home Assistant type is known only by its name, so an on/off
name must say that a filter needs replacing or cleaning, and a percent's name
that it is a filter's life, and nothing else.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_STATE_CHANGED, PERCENTAGE, STATE_ON
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store

from .const import DOMAIN, SIGNAL_TOOL
from .send import SendError, async_call, call_body

_LOGGER = logging.getLogger(__name__)

BATTERY_LOW = 15  # percent, at or under
FILTER_DUE = 10  # percent of life left, at or under
# back over this, the reading has come back (a new battery, a new filter);
# between the two lines nothing changes, so a reading near the line never flaps
BACK_OVER = 50
MAX_SIGNALS = 100  # in one call; more goes in the next
SETTLE_S = 10  # a burst of changes goes as one call
RETRY = timedelta(hours=1)

STORE_VERSION = 1

# binary_sensor classes a filter alert may carry; a smoke, gas or door class is never one
FILTER_BINARY_CLASSES = frozenset({None, "problem"})
# binary_sensor only: as a sensor, gas is a meter and carbon monoxide can be an
# air purifier's own reading, and those devices have real filters
ALARM_CLASSES = frozenset({"smoke", "carbon_monoxide", "gas", "heat"})
# SmartThings: percent used, so 100 is a worn-out filter
FILTER_USED_KEYS = frozenset({"water_filter_usage", "hood_filter_usage"})
# Tuya passes each maker's own count through as filter_utilization. Most count life left: a Proscenic A8 went 99, 96, 95
# over three months while its days left fell too (make-all/tuya-local issues 533, 776 and 803). These product numbers
# count use: a Qingfeng purifier read 24 with 2265 of 3000 hours left, and another 3 with 2908 left (home-assistant/core
# issue 70164).
TUYA_FILTER_USED_MODELS = frozenset({"kIdZEXFcyGngFpRF"})
# filters whose key does not say filter: DROP's reverse osmosis cartridges and Ecovacs' dust bin filter
FILTER_KEYS = frozenset({"cart1", "cart2", "cart3", "lifespan_dust_case_heap"})
# key words that say a filter is there or switched on, not that it is worn: aerosmart's German key, Electrolux's hood, and
# Dyson's vacuum, which is a problem when its filter is missing
FILTER_FITTED_WORDS = frozenset({"enabled", "installed", "present", "vorhanden"})
# A sensor with no key may carry a name its owner typed, such as "Filter closet smoke" or "Furnace filter door".
# It counts only when every word is listed here for its kind, and one says that the filter is due or that the percent is
# its life. Words are allowed, not blocked, so a place or an alarm nobody thought of stays silent. Never add a place, or
# a word a door, motion, smoke, gas or leak sensor's name would use.
FILTER_DUE_WORDS = frozenset(
    {"change", "clean", "cleaning", "clogged", "dirty", "due", "expired", "replace", "replacement", "worn"}
)
FILTER_TYPE_WORDS = frozenset(
    {"filter", "filters", "activated", "air", "carbon", "charcoal", "coarse", "dust", "fine", "grease", "hepa", "pool", "water"}
)
FILTER_ALERT_WORDS = FILTER_DUE_WORDS | FILTER_TYPE_WORDS | {
    "alert", "is", "needed", "needs", "now", "reminder", "required", "soon", "warning",
}  # fmt: skip
# no word for use, such as "used": the percent is read as life left
FILTER_LIFE_WORDS = frozenset({"condition", "health", "left", "life", "lifespan", "lifetime", "remaining", "status"})
FILTER_PERCENT_WORDS = FILTER_LIFE_WORDS | FILTER_TYPE_WORDS | {
    "level", "percent", "percentage",
    "active", "bottom", "fresh", "main", "middle", "pre", "prefilter", "top",
    "cto", "mfs", "pp", "ro", "udf",  # water purifier cartridges
}  # fmt: skip


def _level(state: State) -> float | None:
    try:
        return float(state.state)
    except ValueError:
        return None


def own_words(hass: HomeAssistant, entry: er.RegistryEntry) -> str:
    """The integration's key for the entity, or without one the entity's own name, less the device's.

    The entity id never counts: it follows the owner's name for the device, so
    a plug named Pool filter pump has "filter" in the id of its overheating fault.
    """
    if entry.translation_key is not None:
        return entry.translation_key
    own = (entry.original_name or "").lower()
    device = dr.async_get(hass).async_get(entry.device_id)
    # without has_entity_name, the original name holds the device's name, which can be the owner's;
    # only once, so "Filter Filter life" on a device named Filter still says filter
    if not entry.has_entity_name and device and device.name:
        own = own.replace(device.name.lower(), "", 1)
    return own


def is_own_filter(hass: HomeAssistant, entry: er.RegistryEntry) -> bool:
    """Whether the integration itself calls the entity a filter, whatever the owner named the device."""
    own = own_words(hass, entry)
    return own in FILTER_KEYS or ("filter" in own and "leak" not in own)


def _words(own: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]+", own.lower()))


def is_filter_alert(hass: HomeAssistant, entry: er.RegistryEntry, device_class: str | None) -> bool:
    """Whether an on/off entity says a filter is due."""
    if device_class not in FILTER_BINARY_CLASSES or not is_own_filter(hass, entry):
        return False
    words = _words(own_words(hass, entry))
    if entry.translation_key is not None:
        # with no class, on can mean running or fitted, as on LG's fresh air filter
        return words.isdisjoint(FILTER_FITTED_WORDS) and (device_class == "problem" or not words.isdisjoint(FILTER_DUE_WORDS))
    # Advantage Air's alert is a problem named only "Filter"
    if words == {"filter"}:
        return device_class == "problem"
    return words <= FILTER_ALERT_WORDS and not words.isdisjoint(FILTER_DUE_WORDS)


def is_filter_percent(hass: HomeAssistant, entry: er.RegistryEntry) -> bool:
    """Whether an untyped percent is a filter's life."""
    if not is_own_filter(hass, entry):
        return False
    if entry.translation_key is not None:
        return True
    own = own_words(hass, entry)
    words = _words(own)
    # some purifiers name the percent only for its cartridge, such as "RO filter"
    return words <= FILTER_PERCENT_WORDS and (own.strip().endswith("filter") or not words.isdisjoint(FILTER_LIFE_WORDS))


def counts_use(hass: HomeAssistant, entry: er.RegistryEntry) -> bool:
    """Whether a filter percent counts up as the filter wears, so 100 is worn out."""
    if entry.translation_key != "filter_utilization":
        return entry.translation_key in FILTER_USED_KEYS
    device = dr.async_get(hass).async_get(entry.device_id)
    return device is not None and device.model_id in TUYA_FILTER_USED_MODELS


def reading_of(hass: HomeAssistant, entry: er.RegistryEntry, state: State | None) -> tuple[str, bool, int | None] | None:
    """(kind, crossed, level) for an entity Homaic watches; None for any other.

    crossed is True past the line, False back over it, and the entity is left
    out (None) between the two or while it reads unknown or unavailable. A
    filter's level is always life left, also when the device counts use.
    """
    if state is None or entry.device_id is None or entry.disabled_by is not None:
        return None
    dc = state.attributes.get("device_class")

    if entry.domain == "sensor":
        if state.attributes.get("unit_of_measurement") != PERCENTAGE:
            return None
        if dc == "battery":
            kind, line = "battery", BATTERY_LOW
        elif dc is None and is_filter_percent(hass, entry):
            kind, line = "filter", FILTER_DUE
        else:
            return None
        level = _level(state)
        if level is None or not 0 <= level <= 100:
            return None
        if kind == "filter" and counts_use(hass, entry):
            left = round(100 - level)
            if level >= 100 - FILTER_DUE:
                return kind, True, left
            return (kind, False, left) if level <= BACK_OVER else None
        if level <= line:
            return kind, True, round(level)
        if level > BACK_OVER:
            return kind, False, round(level)
        return None

    if entry.domain == "binary_sensor":
        if dc == "battery":
            kind = "battery"
        elif is_filter_alert(hass, entry, dc):
            kind = "filter"
        else:
            return None
        if state.state not in (STATE_ON, "off"):
            return None
        return kind, state.state == STATE_ON, None

    return None


def is_alarm(reg: er.EntityRegistry, device_id: str) -> bool:
    """Whether a device has a smoke, carbon monoxide, gas or heat alarm entity.

    An owner can turn that entity off or show it as another class, and the
    device is still an alarm: disabled entities and both classes count.
    """
    return any(
        e.domain == "binary_sensor" and not ALARM_CLASSES.isdisjoint((e.device_class, e.original_device_class))
        for e in er.async_entries_for_device(reg, device_id, include_disabled_entities=True)
    )


def readings(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    """What each watched device reads now, one per device and kind.

    Any entity past the line puts the device past it (at its lowest level);
    the device is back only when every entity that reads is back.
    """
    out: dict[str, dict[str, Any]] = {}
    reg = er.async_get(hass)
    for entry in reg.entities.values():
        state = hass.states.get(entry.entity_id)
        r = reading_of(hass, entry, state)
        if r is None:
            continue
        kind, crossed, level = r
        # the name rules do not cover this: on a hand-built alarm in ESPHome or MQTT the owner can name a percent
        # "Filter status"
        if kind == "filter" and is_alarm(reg, entry.device_id):
            continue
        key = f"{entry.device_id}|{kind}"
        at = state.last_changed
        cur = out.get(key)
        if cur is None:
            out[key] = {"device_id": entry.device_id, "kind": kind, "crossed": crossed, "level": level, "at": at}
            continue
        if crossed and not cur["crossed"]:
            out[key] = {**cur, "crossed": True, "level": level, "at": at}
        elif crossed == cur["crossed"]:
            if level is not None and (cur["level"] is None or (level < cur["level"] if crossed else level > cur["level"])):
                cur["level"] = level
            if at > cur["at"]:
                cur["at"] = at
    return out


def due(now: dict[str, dict[str, Any]], sent: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The signals Homaic has not heard yet: a new crossing, a lower level on
    one it has, or a reading back on one it was told about."""
    out = []
    for key, r in sorted(now.items()):
        before = sent.get(key)
        if r["crossed"]:
            if before is None or before.get("cleared") or before.get("level") != r["level"]:
                out.append({"key": key, "device_id": r["device_id"], "kind": r["kind"], "level": r["level"], "at": r["at"].isoformat(), "cleared": False})
        elif before is not None and not before.get("cleared"):
            out.append({"key": key, "device_id": r["device_id"], "kind": r["kind"], "level": r["level"], "at": r["at"].isoformat(), "cleared": True})
    return out


class SignalWatch:
    """Watches the readings and keeps what Homaic has been told across restarts."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.store: Store[dict[str, dict[str, Any]]] = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}.signals")
        self.sent: dict[str, dict[str, Any]] = {}
        self._later: Callable[[], None] | None = None
        self._unsubs: list[Callable[[], None]] = []

    async def async_start(self) -> None:
        self.sent = await self.store.async_load() or {}
        self._unsubs.append(self.hass.bus.async_listen(EVENT_STATE_CHANGED, self._changed))
        self._unsubs.append(async_track_time_interval(self.hass, self._tick, RETRY))
        self._unsubs.append(async_at_started(self.hass, self._started))

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._later:
            self._later()
            self._later = None

    @callback
    def _changed(self, event: Event) -> None:
        entry = er.async_get(self.hass).async_get(event.data["entity_id"])
        if entry is None:
            return
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if reading_of(self.hass, entry, new) is not None or reading_of(self.hass, entry, old) is not None:
            self._soon()

    @callback
    def _started(self, _hass: HomeAssistant) -> None:
        self._soon()

    @callback
    def _tick(self, _now: datetime) -> None:
        self._soon()

    @callback
    def _soon(self) -> None:
        if self._later is None:
            self._later = async_call_later(self.hass, SETTLE_S, self._fire)

    async def _fire(self, _now: datetime) -> None:
        self._later = None
        await self.async_sync()

    async def async_sync(self) -> int:
        """Send what Homaic has not heard; return how many went. Never raises:
        a send that does not go through is tried again within the hour."""
        todo = due(readings(self.hass), self.sent)
        went = 0
        for i in range(0, len(todo), MAX_SIGNALS):
            part = todo[i : i + MAX_SIGNALS]
            body = call_body(SIGNAL_TOOL, {"signals": [{k: v for k, v in s.items() if k != "key"} for s in part]})
            try:
                await async_call(self.hass, self.entry, body)
            except SendError as err:
                _LOGGER.debug("Homaic did not take %s signals: %s", len(part), err.translation_key)
                break
            for s in part:
                self.sent[s["key"]] = {"level": s["level"], "at": s["at"], "cleared": s["cleared"]}
            went += len(part)
        if went:
            self.store.async_delay_save(lambda: self.sent, 1)
        return went
