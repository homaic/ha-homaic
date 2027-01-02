"""Signals: which readings Homaic hears about, what it is told, and when."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from homeassistant.const import CONF_URL, EVENT_HOMEASSISTANT_STARTED, EntityCategory
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.homaic.const import CONF_PUBLIC_URL, DOMAIN, MCP_URL
from custom_components.homaic.signals import reading_of

from .conftest import USER
from .kit import MockConfigEntry, async_fire_time_changed

OK = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": json.dumps({"kept": 1})}]}}
BATTERY = {"device_class": "battery", "unit_of_measurement": "%"}


def a_device(hass: HomeAssistant, name: str = "Hallway smoke alarm") -> str:
    hub = MockConfigEntry(domain="zha")
    hub.add_to_hass(hass)
    return dr.async_get(hass).async_get_or_create(config_entry_id=hub.entry_id, identifiers={("zha", name)}, name=name).id


def an_entity(hass: HomeAssistant, device_id: str | None, domain: str, uid: str, **kw) -> str:
    return er.async_get(hass).async_get_or_create(domain, "zha", uid, device_id=device_id, **kw).entity_id


def sent(aioclient_mock) -> list[list[dict]]:
    """The signals in each signal_offer call, in order."""
    out = []
    for _, url, body, _ in aioclient_mock.mock_calls:
        if str(url) != MCP_URL:
            continue
        call = json.loads(body)
        if call["params"]["name"] == "signal_offer":
            out.append(call["params"]["arguments"]["signals"])
    return out


async def settle(hass: HomeAssistant, after: timedelta = timedelta(seconds=11)) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + after)
    await hass.async_block_till_done()


async def set_up(hass: HomeAssistant, entry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    ("domain", "attrs", "state", "kw", "want"),
    [
        ("sensor", BATTERY, "9", {}, ("battery", True, 9)),
        ("sensor", BATTERY, "15", {}, ("battery", True, 15)),
        ("sensor", BATTERY, "30", {}, None),
        ("sensor", BATTERY, "98", {}, ("battery", False, 98)),
        ("sensor", BATTERY, "unavailable", {}, None),
        ("sensor", {"device_class": "battery", "unit_of_measurement": "V"}, "2.1", {}, None),
        ("sensor", {"unit_of_measurement": "%"}, "8", {"translation_key": "filter_life"}, ("filter", True, 8)),
        ("sensor", {"unit_of_measurement": "%"}, "8", {"translation_key": "humidity"}, None),
        # real filters whose key does not say filter, whatever the device is called: DROP's cartridge, Ecovacs' dust bin filter (0.3.3)
        ("sensor", {"unit_of_measurement": "%"}, "8", {"translation_key": "cart1", "original_name": "Cartridge 1 life remaining", "has_entity_name": True}, ("filter", True, 8)),
        ("sensor", {"unit_of_measurement": "%"}, "8", {"translation_key": "lifespan_dust_case_heap", "original_name": "Dust bin filter lifespan", "has_entity_name": True}, ("filter", True, 8)),
        # HomeKit gives no key
        ("sensor", {"unit_of_measurement": "%"}, "8", {"original_name": "Filter lifetime", "has_entity_name": True}, ("filter", True, 8)),
        # SmartThings counts use up to 100: due at 90 used, back at 50, and the level sent is life left (0.3.2)
        ("sensor", {"unit_of_measurement": "%"}, "90", {"translation_key": "water_filter_usage"}, ("filter", True, 10)),
        ("sensor", {"unit_of_measurement": "%"}, "89", {"translation_key": "water_filter_usage"}, None),
        ("sensor", {"unit_of_measurement": "%"}, "51", {"translation_key": "water_filter_usage"}, None),
        ("sensor", {"unit_of_measurement": "%"}, "50", {"translation_key": "water_filter_usage"}, ("filter", False, 50)),
        ("sensor", {"unit_of_measurement": "%"}, "100", {"translation_key": "hood_filter_usage"}, ("filter", True, 0)),
        ("sensor", {"unit_of_measurement": "%"}, "3", {"translation_key": "hood_filter_usage"}, ("filter", False, 97)),
        ("binary_sensor", {"device_class": "battery"}, "on", {}, ("battery", True, None)),
        ("binary_sensor", {"device_class": "problem"}, "on", {"translation_key": "replace_filter"}, ("filter", True, None)),
        # never a job: the alarm and Home Assistant own these
        ("binary_sensor", {"device_class": "moisture"}, "on", {}, None),
        ("binary_sensor", {"device_class": "moisture"}, "off", {}, None),
        ("binary_sensor", {"device_class": "smoke"}, "on", {}, None),
        ("binary_sensor", {"device_class": "carbon_monoxide"}, "on", {}, None),
        ("binary_sensor", {"device_class": "gas"}, "on", {}, None),
        ("binary_sensor", {"device_class": "safety"}, "on", {}, None),
        ("binary_sensor", {"device_class": "door"}, "on", {}, None),
        ("binary_sensor", {"device_class": "motion"}, "on", {}, None),
        ("binary_sensor", {"device_class": "smoke"}, "on", {"translation_key": "filter_smoke"}, None),
        ("lock", {}, "unlocked", {}, None),
    ],
)
async def test_reading_of(hass: HomeAssistant, domain, attrs, state, kw, want) -> None:
    dev = a_device(hass)
    eid = an_entity(hass, dev, domain, "x", **kw)
    hass.states.async_set(eid, state, attrs)
    assert reading_of(hass, er.async_get(hass).async_get(eid), hass.states.get(eid)) == want


async def test_no_device_or_disabled_is_not_watched(hass: HomeAssistant) -> None:
    loose = an_entity(hass, None, "sensor", "loose")
    hass.states.async_set(loose, "5", BATTERY)
    assert reading_of(hass, er.async_get(hass).async_get(loose), hass.states.get(loose)) is None
    off = an_entity(hass, a_device(hass), "sensor", "off", disabled_by=er.RegistryEntryDisabler.USER)
    hass.states.async_set(off, "5", BATTERY)
    assert reading_of(hass, er.async_get(hass).async_get(off), hass.states.get(off)) is None


async def test_battery_low_then_back(hass: HomeAssistant, config_entry, aioclient_mock, no_first_send) -> None:
    dev = a_device(hass)
    # a battery sensor is often a diagnostic entity: it still counts
    eid = an_entity(hass, dev, "sensor", "batt", entity_category=EntityCategory.DIAGNOSTIC, original_name="Hallway smoke alarm Battery")
    hass.states.async_set(eid, "60", BATTERY)
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    await settle(hass)
    assert sent(aioclient_mock) == []  # fine, and Homaic was never told otherwise

    hass.states.async_set(eid, "9", BATTERY)
    await settle(hass)
    (first,) = sent(aioclient_mock)
    assert first == [{"device_id": dev, "kind": "battery", "level": 9, "at": hass.states.get(eid).last_changed.isoformat(), "cleared": False}]

    # only the device's number, the kind, the level and when
    body = aioclient_mock.mock_calls[-1][2].decode()
    for never in (eid, "Hallway smoke alarm", "zha", config_entry.data["token"]["refresh_token"]):
        assert never not in body

    hass.states.async_set(eid, "7", BATTERY)
    await settle(hass)
    assert sent(aioclient_mock)[-1][0]["level"] == 7

    # between the lines: nothing
    hass.states.async_set(eid, "40", BATTERY)
    await settle(hass)
    assert len(sent(aioclient_mock)) == 2

    hass.states.async_set(eid, "100", BATTERY)
    await settle(hass)
    assert sent(aioclient_mock)[-1] == [{"device_id": dev, "kind": "battery", "level": 100, "at": hass.states.get(eid).last_changed.isoformat(), "cleared": True}]

    # back and told: a later change says nothing
    hass.states.async_set(eid, "99", BATTERY)
    await settle(hass)
    assert len(sent(aioclient_mock)) == 3


async def test_a_leak_is_never_sent(hass: HomeAssistant, config_entry, aioclient_mock, no_first_send) -> None:
    """Home Assistant stays the leak alarm: a leak makes no job (0.3.0)."""
    dev = a_device(hass, "Water heater leak sensor")
    eid = an_entity(hass, dev, "binary_sensor", "leak")
    hass.states.async_set(eid, "off", {"device_class": "moisture"})
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    hass.states.async_set(eid, "on", {"device_class": "moisture"})
    await settle(hass)
    hass.states.async_set(eid, "off", {"device_class": "moisture"})
    await settle(hass)
    assert aioclient_mock.call_count == 0


async def test_smoke_is_never_sent(hass: HomeAssistant, config_entry, aioclient_mock, no_first_send) -> None:
    dev = a_device(hass)
    eid = an_entity(hass, dev, "binary_sensor", "smoke")
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    hass.states.async_set(eid, "on", {"device_class": "smoke"})
    await settle(hass)
    assert aioclient_mock.call_count == 0


@pytest.mark.parametrize(
    ("alarm_class", "owner_did"),
    [
        ("smoke", {}),
        ("carbon_monoxide", {}),
        ("gas", {}),
        ("heat", {}),
        ("smoke", {"disabled_by": er.RegistryEntryDisabler.USER}),
        ("smoke", {"device_class": "safety"}),
        (None, {"device_class": "smoke"}),
    ],
)
async def test_an_alarm_named_filter_sends_no_filter_reading(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send, alarm_class, owner_did
) -> None:
    """An alarm's fault is never a filter due, whatever the owner calls the alarm (0.3.1)."""
    dev = a_device(hass, "Furnace filter closet alarm")
    alarm = an_entity(hass, dev, "binary_sensor", "alarm", original_device_class=alarm_class)
    er.async_get(hass).async_update_entity(alarm, **owner_did)
    # on an alarm built with ESPHome the owner types the names too, and an untyped percent counts by its name
    level = an_entity(hass, dev, "sensor", "level", original_name="Filter status", has_entity_name=True)
    battery = an_entity(hass, dev, "sensor", "batt", original_name="Battery")
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    hass.states.async_set(level, "4", {"unit_of_measurement": "%"})
    hass.states.async_set(battery, "9", BATTERY)
    await settle(hass)
    # the alarm's low battery is still a job
    assert [(s["device_id"], s["kind"]) for call in sent(aioclient_mock) for s in call] == [(dev, "battery")]


@pytest.mark.parametrize(
    ("name", "device_class"),
    [
        ("Furnace filter door", None),
        ("Filter closet motion", None),
        ("Filter closet smoke", None),
        ("Filter closet CO", None),
        ("Water heater filter gas", "problem"),
        ("Water filter flood", "problem"),
        # a due word does not excuse the rest of the name
        ("Filter change door", None),
        ("Replace filter closet smoke", "problem"),
        ("Filter change 门", None),
        # no due word: any sensor could carry this name
        ("Water filter", "problem"),
        ("Filter", None),
    ],
)
async def test_an_untyped_sensor_its_owner_named_filter_sends_nothing(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send, name, device_class
) -> None:
    """The README's never-sent line holds for a name typed in ESPHome or MQTT, which give no key (0.3.4)."""
    dev = a_device(hass, "Utility room node")
    eid = an_entity(hass, dev, "binary_sensor", "x", original_name=name, original_device_class=device_class, has_entity_name=True)
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    for state in ("on", "off"):
        hass.states.async_set(eid, state, {"device_class": device_class})
        await settle(hass)
    assert sent(aioclient_mock) == []


@pytest.mark.parametrize(
    ("device", "own", "device_class"),
    [
        # IKEA's Starkvind through Zigbee2MQTT
        ("Bedroom purifier", {"original_name": "Replace filter", "has_entity_name": True}, None),
        # Advantage Air
        ("Living room", {"original_name": "Filter", "has_entity_name": True}, "problem"),
        # community integrations: Bestway, Mill, Ramses, and Easy Controls, which puts the device's name in front
        ("Spa", {"original_name": "Pool Filter Change Required", "has_entity_name": True}, None),
        ("Kitchen food recycler", {"original_name": "Replace Charcoal Filter", "has_entity_name": True}, "problem"),
        ("Ventilation unit", {"original_name": "Filter dirty", "has_entity_name": True}, "problem"),
        ("Attic ventilation", {"original_name": "Attic ventilation filter change"}, "problem"),
    ],
)
async def test_a_real_filter_alert_with_no_key_still_sends(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send, device, own, device_class
) -> None:
    """Keeping owner-named sensors silent does not silence real filters (0.3.4)."""
    dev = a_device(hass, device)
    eid = an_entity(hass, dev, "binary_sensor", "x", original_device_class=device_class, **own)
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    for state in ("on", "off"):
        hass.states.async_set(eid, state, {"device_class": device_class})
        await settle(hass)
    assert [(s["device_id"], s["kind"], s["cleared"]) for call in sent(aioclient_mock) for s in call] == [(dev, "filter", False), (dev, "filter", True)]


@pytest.mark.parametrize(
    ("key", "name", "device_class"),
    [
        ("coarse_dust_filter_grobstaubfilter_vorhanden", "Coarse dust filter installed", None),
        ("fine_dust_filter_feinstaubfilter_vorhanden", "Fine dust filter installed", None),
        ("hood_filter_charcoal_enabled", "Charcoal filter", None),
        # LG's kimchi refrigerator: its fresh air filter is running
        ("one_touch_filter", "Fresh air filter", None),
        # Dyson's vacuum: a problem when the filter is missing
        ("ble_vacuum_filter_present", "Filter", "problem"),
        # an owner can show any of these as a problem; no integration is known to use the last key
        ("fine_dust_filter_feinstaubfilter_vorhanden", "Fine dust filter installed", "problem"),
        ("hood_filter_charcoal_enabled", "Charcoal filter", "problem"),
        ("filter_installed", "Filter installed", "problem"),
    ],
)
async def test_a_filter_that_is_installed_or_switched_on_sends_nothing(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send, key, name, device_class
) -> None:
    """Only a worn filter is due, not one that is there or running (0.3.5)."""
    dev = a_device(hass, "Ventilation unit")
    eid = an_entity(hass, dev, "binary_sensor", "x", translation_key=key, original_name=name, has_entity_name=True)
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    for state in ("on", "off"):
        hass.states.async_set(eid, state, {"device_class": device_class})
        await settle(hass)
    assert sent(aioclient_mock) == []


@pytest.mark.parametrize(
    ("key", "device_class"),
    [
        # aerosmart, beside its two installed sensors
        ("coarse_dust_filter_grobstaubfilter_wechseln", "problem"),
        ("fine_dust_filter_feinstaubfilter_wechseln", "problem"),
        # Dyson gives no class
        ("filter_replacement", None),
    ],
)
async def test_a_replace_filter_key_still_sends(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send, key, device_class
) -> None:
    """Keeping installed filters silent does not silence worn ones (0.3.5)."""
    dev = a_device(hass, "Ventilation unit")
    eid = an_entity(hass, dev, "binary_sensor", "x", translation_key=key, has_entity_name=True)
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    for state in ("on", "off"):
        hass.states.async_set(eid, state, {"device_class": device_class})
        await settle(hass)
    assert [(s["device_id"], s["kind"], s["cleared"]) for call in sent(aioclient_mock) for s in call] == [(dev, "filter", False), (dev, "filter", True)]


@pytest.mark.parametrize(
    "name",
    [
        "Filter closet gas",
        "Filter closet smoke level",
        "Furnace filter CO level",
        "Water filter humidity",
        # a life word does not excuse the rest of the name
        "Filter closet gas remaining",
        # no life word: a tank's level
        "Water filter level",
        # counts use, so a new filter would read as worn
        "Filter life used",
    ],
)
async def test_an_untyped_percent_its_owner_named_filter_sends_nothing(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send, name
) -> None:
    """A gas or smoke level named for the filter it sits by is not that filter's life (0.3.5)."""
    dev = a_device(hass, "Utility room node")
    eid = an_entity(hass, dev, "sensor", "x", original_name=name, has_entity_name=True)
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    for state in ("4", "90"):
        hass.states.async_set(eid, state, {"unit_of_measurement": "%"})
        await settle(hass)
    assert sent(aioclient_mock) == []


@pytest.mark.parametrize(
    "name",
    [
        # as community integrations name them: SmartThinQ, Midea, Dyson, hOn, RAMSES, and Tuya Local for the last three
        "Filter Remaining Life (Bottom)",
        "Filter1 Life Level",
        "Filter Life Percentage",
        "Main Filter Status",
        "Filter remaining (%)",
        "Active filter life",
        "Prefilter life",
        "RO filter",
    ],
)
async def test_a_filter_life_percent_with_no_key_still_sends(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send, name
) -> None:
    """Keeping owner-named percents silent does not silence real filters (0.3.5)."""
    dev = a_device(hass, "Bedroom purifier")
    eid = an_entity(hass, dev, "sensor", "x", original_name=name, has_entity_name=True)
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    hass.states.async_set(eid, "4", {"unit_of_measurement": "%"})
    await settle(hass)
    assert [(s["device_id"], s["kind"], s["level"]) for call in sent(aioclient_mock) for s in call] == [(dev, "filter", 4)]


@pytest.mark.parametrize(
    ("model_id", "state", "want"),
    [
        # Proscenic A8, 1,939 days left
        ("jiiagi6aamtgbffk", "96", ("filter", False, 96)),
        # the same count, worn out
        ("jiiagi6aamtgbffk", "4", ("filter", True, 4)),
        # Qingfeng, 2,908 of 3,000 hours left
        ("kIdZEXFcyGngFpRF", "3", ("filter", False, 97)),
        ("kIdZEXFcyGngFpRF", "96", ("filter", True, 4)),
    ],
)
async def test_a_tuya_filter_is_read_the_way_its_model_counts(hass: HomeAssistant, model_id, state, want) -> None:
    """Tuya gives one key to models that count life left and to one that counts use (0.3.5)."""
    hub = MockConfigEntry(domain="tuya")
    hub.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=hub.entry_id, identifiers={("tuya", "x")}, name="AirPurifier", model_id=model_id).id
    eid = an_entity(hass, dev, "sensor", "x", translation_key="filter_utilization", original_name="Filter utilization", has_entity_name=True)
    hass.states.async_set(eid, state, {"unit_of_measurement": "%"})
    assert reading_of(hass, er.async_get(hass).async_get(eid), hass.states.get(eid)) == want


async def test_a_purifier_that_measures_carbon_monoxide_still_sends_its_filter(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send
) -> None:
    """The alarm guard keeps real filters working: a gas reading in the air is not an alarm."""
    dev = a_device(hass, "Bedroom air purifier")
    an_entity(hass, dev, "sensor", "co", original_device_class="carbon_monoxide")
    # VeSync's filter
    life = an_entity(hass, dev, "sensor", "life", translation_key="filter_life", original_name="Filter lifetime", has_entity_name=True)
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    hass.states.async_set(life, "8", {"unit_of_measurement": "%"})
    await settle(hass)
    assert [(s["device_id"], s["kind"], s["level"]) for call in sent(aioclient_mock) for s in call] == [(dev, "filter", 8)]


@pytest.mark.parametrize(
    ("domain", "own", "state", "attrs"),
    [
        # Shelly's plug, and its relay with a channel name, where the name repeats the owner's word
        ("binary_sensor", {"translation_key": "overheating", "original_name": "Overheating", "has_entity_name": True}, "on", {"device_class": "problem"}),
        ("binary_sensor", {"translation_key": "overheating_with_channel_name", "original_name": "Pool filter pump overheating", "has_entity_name": True}, "on", {"device_class": "problem"}),
        # ESPHome gives no key
        ("sensor", {"original_name": "WiFi Signal Percent", "has_entity_name": True}, "4", {"unit_of_measurement": "%"}),
        # an older integration puts the device's name in front
        ("binary_sensor", {"original_name": "Pool filter pump Overload"}, "on", {"device_class": "problem"}),
    ],
)
async def test_a_plug_named_for_a_filter_pump_sends_no_filter_reading(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send, domain, own, state, attrs
) -> None:
    """The owner's name for a device never makes its fault or a stray percent a filter due (0.3.3)."""
    dev = a_device(hass, "Pool filter pump")
    eid = an_entity(hass, dev, domain, "x", suggested_object_id="pool_filter_pump_x", **own)
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    hass.states.async_set(eid, state, attrs)
    await settle(hass)
    assert sent(aioclient_mock) == []


@pytest.mark.parametrize(
    "own",
    [
        {"original_name": "Filter life", "has_entity_name": True},
        # an older integration puts the device's name in front
        {"original_name": "Filter Filter life"},
    ],
)
async def test_a_filter_on_a_device_named_filter_still_sends(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send, own
) -> None:
    """Setting the device's name aside leaves the entity's own words (0.3.3)."""
    dev = a_device(hass, "Filter")
    life = an_entity(hass, dev, "sensor", "life", **own)
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    hass.states.async_set(life, "8", {"unit_of_measurement": "%"})
    await settle(hass)
    assert [(s["device_id"], s["kind"], s["level"]) for call in sent(aioclient_mock) for s in call] == [(dev, "filter", 8)]


async def test_a_samsung_water_filter_is_due_when_worn_not_when_new(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send
) -> None:
    """SmartThings' fridge gives percent used beside a replace status: 100 is worn out (0.3.2)."""
    dev = a_device(hass, "Refrigerator")
    usage = an_entity(hass, dev, "sensor", "usage", translation_key="water_filter_usage", original_name="Water filter usage", has_entity_name=True)
    status = an_entity(hass, dev, "binary_sensor", "status", translation_key="filter_status", original_name="Filter status", has_entity_name=True)
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)

    hass.states.async_set(usage, "3", {"unit_of_measurement": "%"})
    hass.states.async_set(status, "off", {"device_class": "problem"})
    await settle(hass)
    assert sent(aioclient_mock) == []

    hass.states.async_set(usage, "100", {"unit_of_measurement": "%"})
    hass.states.async_set(status, "on", {"device_class": "problem"})
    await settle(hass)
    assert [(s["kind"], s["level"], s["cleared"]) for s in sent(aioclient_mock)[-1]] == [("filter", 0, False)]

    hass.states.async_set(usage, "0", {"unit_of_measurement": "%"})
    hass.states.async_set(status, "off", {"device_class": "problem"})
    await settle(hass)
    assert [(s["kind"], s["level"], s["cleared"]) for s in sent(aioclient_mock)[-1]] == [("filter", 100, True)]


@pytest.mark.parametrize(
    "leak",
    [
        # homee gives a leak as a problem, not as moisture
        {"translation_key": "leak_alarm", "original_name": "Leak", "original_device_class": "problem", "has_entity_name": True},
        # homee shows the name the owner gave the leak itself
        {"translation_key": "leak_alarm", "original_name": "Water filter", "original_device_class": "problem", "has_entity_name": True, "suggested_object_id": "under_sink_water_filter_water_filter"},
        # MQTT gives no key, and the name can say both
        {"original_name": "Water filter leak", "original_device_class": "problem", "has_entity_name": True},
        {"translation_key": "flood", "original_name": "Flood", "original_device_class": "moisture", "has_entity_name": True, "suggested_object_id": "under_sink_water_filter_flood"},
        # an older integration puts the device's name in front
        {"original_name": "Under-sink water filter Leak", "original_device_class": "problem"},
    ],
)
async def test_a_leak_sensor_named_filter_sends_no_filter_reading(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send, leak
) -> None:
    """Nothing on a leak sensor is a filter due because of the owner's name for it (0.3.2)."""
    dev = a_device(hass, "Under-sink water filter")
    wet = an_entity(hass, dev, "binary_sensor", "leak", **{"suggested_object_id": "under_sink_water_filter_leak", **leak})
    own = {"has_entity_name": True} if leak.get("has_entity_name") else {}
    prefix = "" if own else "Under-sink water filter "
    fault = an_entity(hass, dev, "binary_sensor", "fault", original_name=f"{prefix}Malfunction", suggested_object_id="under_sink_water_filter_malfunction", **own)
    signal = an_entity(hass, dev, "sensor", "signal", original_name=f"{prefix}Link quality", suggested_object_id="under_sink_water_filter_link_quality", **own)
    battery = an_entity(hass, dev, "sensor", "batt", original_name=f"{prefix}Battery", **own)
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    hass.states.async_set(wet, "on", {"device_class": leak["original_device_class"]})
    hass.states.async_set(fault, "on", {"device_class": "problem"})
    hass.states.async_set(signal, "4", {"unit_of_measurement": "%"})
    hass.states.async_set(battery, "9", BATTERY)
    await settle(hass)
    # its low battery is still a job
    assert [(s["device_id"], s["kind"]) for call in sent(aioclient_mock) for s in call] == [(dev, "battery")]


@pytest.mark.parametrize(
    ("domain", "own", "state", "attrs", "level"),
    [
        # DROP's reverse osmosis filter
        ("sensor", {"translation_key": "cart1", "original_name": "Cartridge 1 life remaining", "has_entity_name": True}, "8", {"unit_of_measurement": "%"}, 8),
        # homee
        ("binary_sensor", {"translation_key": "replace_filter", "original_name": "Replace filter", "has_entity_name": True}, "on", {"device_class": "problem"}, None),
        # no key, and an older integration that puts the device's name in front
        ("sensor", {"original_name": "Filter life", "has_entity_name": True}, "8", {"unit_of_measurement": "%"}, 8),
        ("sensor", {"original_name": "Drinking water filter Filter life"}, "8", {"unit_of_measurement": "%"}, 8),
    ],
)
async def test_a_water_filter_with_its_own_leak_sensor_still_sends_its_filter(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send, domain, own, state, attrs, level
) -> None:
    """A water filter beside a leak sensor is still a filter (0.3.2)."""
    dev = a_device(hass, "Drinking water filter")
    wet = an_entity(hass, dev, "binary_sensor", "leak", translation_key="leak", original_name="Leak detected", original_device_class="moisture", has_entity_name=True)
    life = an_entity(hass, dev, domain, "life", suggested_object_id="drinking_water_filter_life", **own)
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    hass.states.async_set(wet, "on", {"device_class": "moisture"})
    hass.states.async_set(life, state, attrs)
    await settle(hass)
    assert [(s["device_id"], s["kind"], s["level"]) for call in sent(aioclient_mock) for s in call] == [(dev, "filter", level)]


async def test_a_burst_goes_as_one_call(hass: HomeAssistant, config_entry, aioclient_mock, no_first_send) -> None:
    devs = [a_device(hass, f"Sensor {i}") for i in range(3)]
    eids = [an_entity(hass, d, "sensor", f"b{i}") for i, d in enumerate(devs)]
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    for eid in eids:
        hass.states.async_set(eid, "5", BATTERY)
    await settle(hass)
    (call,) = sent(aioclient_mock)
    assert sorted(s["device_id"] for s in call) == sorted(devs)


async def test_lowest_entity_speaks_for_the_device(hass: HomeAssistant, config_entry, aioclient_mock, no_first_send) -> None:
    dev = a_device(hass, "Front lock")
    a = an_entity(hass, dev, "sensor", "b1")
    b = an_entity(hass, dev, "sensor", "b2")
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    hass.states.async_set(a, "12", BATTERY)
    hass.states.async_set(b, "80", BATTERY)
    await settle(hass)
    assert [(s["level"], s["cleared"]) for s in sent(aioclient_mock)[-1]] == [(12, False)]
    # one back is not the device back
    hass.states.async_set(a, "95", BATTERY)
    hass.states.async_set(b, "4", BATTERY)
    await settle(hass)
    assert [(s["level"], s["cleared"]) for s in sent(aioclient_mock)[-1]] == [(4, False)]


async def test_a_failed_send_is_tried_again(hass: HomeAssistant, config_entry, aioclient_mock, no_first_send) -> None:
    dev = a_device(hass)
    eid = an_entity(hass, dev, "sensor", "batt")
    aioclient_mock.post(MCP_URL, status=500, text="down")
    await set_up(hass, config_entry)
    hass.states.async_set(eid, "9", BATTERY)
    await settle(hass)
    assert len(sent(aioclient_mock)) == 1

    aioclient_mock.clear_requests()
    aioclient_mock.post(MCP_URL, json=OK)
    await settle(hass, timedelta(hours=1, seconds=11))
    await settle(hass, timedelta(hours=1, seconds=22))
    assert [s["level"] for s in sent(aioclient_mock)[-1]] == [9]
    # heard: the next hour sends nothing
    n = len(sent(aioclient_mock))
    await settle(hass, timedelta(hours=2, seconds=33))
    await settle(hass, timedelta(hours=2, seconds=44))
    assert len(sent(aioclient_mock)) == n


async def test_what_was_told_survives_a_restart(hass: HomeAssistant, config_entry, aioclient_mock, no_first_send) -> None:
    dev = a_device(hass)
    eid = an_entity(hass, dev, "sensor", "batt")
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    hass.states.async_set(eid, "9", BATTERY)
    await settle(hass)
    assert len(sent(aioclient_mock)) == 1
    await settle(hass, timedelta(seconds=30))  # the store's save

    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    await settle(hass, timedelta(seconds=60))
    assert len(sent(aioclient_mock)) == 1


async def test_reload_after_home_assistant_started_logs_no_error(
    hass: HomeAssistant, config_entry, aioclient_mock, no_first_send, caplog
) -> None:
    eid = an_entity(hass, a_device(hass), "sensor", "batt")
    hass.states.async_set(eid, "9", BATTERY)
    aioclient_mock.post(MCP_URL, json=OK)
    hass.set_state(CoreState.starting)
    await set_up(hass, config_entry)
    await settle(hass)
    assert sent(aioclient_mock) == []  # still starting: it waits

    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    await settle(hass, timedelta(seconds=22))
    assert len(sent(aioclient_mock)) == 1

    await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert "Unable to remove unknown job listener" not in caplog.text


async def test_signed_out_asks_for_sign_in(hass: HomeAssistant, config_entry, aioclient_mock, no_first_send) -> None:
    dev = a_device(hass)
    eid = an_entity(hass, dev, "sensor", "batt")
    aioclient_mock.post(MCP_URL, status=401, json={})
    await set_up(hass, config_entry)
    hass.states.async_set(eid, "9", BATTERY)
    await settle(hass)
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN)


async def test_unload_stops_watching(hass: HomeAssistant, config_entry, aioclient_mock, no_first_send) -> None:
    dev = a_device(hass)
    eid = an_entity(hass, dev, "sensor", "batt")
    aioclient_mock.post(MCP_URL, json=OK)
    await set_up(hass, config_entry)
    await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set(eid, "9", BATTERY)
    await settle(hass)
    assert aioclient_mock.call_count == 0


async def test_signals_go_to_homaic_local(hass: HomeAssistant, entry_data, aioclient_mock, no_first_send) -> None:
    local_url = "http://192.168.1.50:3000"
    local_mcp = f"{local_url}/mcp/v1/mcp"
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=USER,
        data={**entry_data, CONF_URL: local_url, CONF_PUBLIC_URL: "http://homeassistant.local:3000"},
        title="Homaic Local",
    )
    entry.add_to_hass(hass)
    batt_dev = a_device(hass, "Hallway smoke alarm")
    filt_dev = a_device(hass, "Bedroom purifier")
    batt = an_entity(hass, batt_dev, "sensor", "batt")
    filt = an_entity(hass, filt_dev, "sensor", "filt", translation_key="filter_life")
    aioclient_mock.post(local_mcp, json=OK)
    await set_up(hass, entry)

    hass.states.async_set(batt, "9", BATTERY)
    hass.states.async_set(filt, "5", {"unit_of_measurement": "%"})
    await settle(hass)

    assert [str(c[1]) for c in aioclient_mock.mock_calls] == [local_mcp]
    signals = json.loads(aioclient_mock.mock_calls[0][2])["params"]["arguments"]["signals"]
    assert {(s["device_id"], s["kind"], s["level"]) for s in signals} == {
        (batt_dev, "battery", 9),
        (filt_dev, "filter", 5),
    }
