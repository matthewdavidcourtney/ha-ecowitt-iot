"""Adding new sensors while polling: no duplicate or frozen entities.

Seen on live HA 2026-12-01 (upstream v1.0.42): soil CH2 (weak signal) was first
heard after start-up. Saving its ID reloaded the integration, the same poll added
CH2's entities to the platform being torn down, they froze at 0, and the new
setup's copies were rejected ("does not generate unique IDs").
"""

import asyncio
import logging

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from wittiot.errors import WittiotError

import custom_components.ha_ecowitt_iot as integ
from custom_components.ha_ecowitt_iot.const import (
    CONF_FIRMWARE_CHECK,
    CONF_MAC,
    CONF_SENSOR_ID_MAP,
)
from tests.conftest import MAC, leak, soil

# --- The race that froze CH2 -------------------------------------------------


@pytest.mark.parametrize("delay", [0, 0.2])
async def test_sensor_first_heard_after_start(hass, gateway, delay):
    """CH2 missing at start, first heard later (the live case), then a reload."""
    gateway.set(soil(1, "CF71", 30))
    entry = await gateway.setup({"Soilmoisture_ch1": "CF71"})
    assert gateway.state("Soilmoisture_ch2") == (None, None)

    gateway.delay = delay  # with a slow gateway the old code froze CH2 at 0
    gateway.set(soil(1, "CF71", 31), soil(2, "CFFA", 0))
    await gateway.poll(entry)
    gateway.set(soil(1, "CF71", 32), soil(2, "CFFA", 47))
    await gateway.poll(entry)
    assert entry.state is ConfigEntryState.LOADED
    assert gateway.state("Soilmoisture_ch1")[1] == "32"
    assert gateway.state("Soilmoisture_ch2")[1] == "47"
    assert gateway.dupes() == []

    # A later reload (UI, options) must not hit leftovers (the 2nd burst at 15:21).
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    gateway.set(soil(1, "CF71", 33), soil(2, "CFFA", 48))
    await gateway.poll(entry)
    assert gateway.state("Soilmoisture_ch2")[1] == "48"
    assert gateway.dupes() == []


async def test_setting_saved_in_same_poll_as_new_sensor(hass, gateway):
    """A real setting change (so a real reload) in the poll a sensor is first heard."""
    gateway.set(soil(1, "CF71", 30))
    entry = await gateway.setup({"Soilmoisture_ch1": "CF71"})

    def save_setting():
        gateway.after_fetch = None
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, "update_interval": 1800}
        )

    gateway.after_fetch = save_setting
    gateway.delay = 0.2
    gateway.set(soil(1, "CF71", 31), soil(2, "CFFA", 0))
    await gateway.poll(entry)
    gateway.set(soil(1, "CF71", 32), soil(2, "CFFA", 47))
    await gateway.poll(entry)
    assert entry.state is ConfigEntryState.LOADED
    assert gateway.state("Soilmoisture_ch2")[1] == "47"
    assert gateway.dupes() == []


async def test_user_reload_coincides_with_new_sensor(hass, gateway):
    """A reload starts just before a poll's listeners run."""
    gateway.set(soil(1, "CF71", 30))
    entry = await gateway.setup({"Soilmoisture_ch1": "CF71"})
    coord = gateway.coordinator(entry)
    gateway.set(soil(1, "CF71", 31), soil(2, "CFFA", 5))
    hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
    coord.async_set_updated_data(dict(gateway.data))  # listeners fire now
    await hass.async_block_till_done()
    gateway.set(soil(1, "CF71", 32), soil(2, "CFFA", 47))
    await gateway.poll(entry)
    assert gateway.state("Soilmoisture_ch2")[1] == "47"
    assert gateway.dupes() == []


async def test_poll_lands_after_platforms_unloaded(hass, gateway, monkeypatch):
    """Listeners fire after the platforms were reset, still inside the unload.

    On current HA both the unload remover and the LOADED check cover this;
    see the next two tests for each one alone.
    """
    gateway.set(soil(1, "CF71", 30))
    entry = await gateway.setup({"Soilmoisture_ch1": "CF71"})
    coord = gateway.coordinator(entry)
    orig_unload = integ.async_unload_entry

    async def unload(hass_, entry_):
        ok = await orig_unload(hass_, entry_)
        gateway.set(soil(1, "CF71", 31), soil(2, "CFFA", 5))
        coord.async_set_updated_data(dict(gateway.data))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return ok

    monkeypatch.setattr(integ, "async_unload_entry", unload)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    gateway.set(soil(1, "CF71", 32), soil(2, "CFFA", 47))
    await gateway.poll(entry)
    assert gateway.state("Soilmoisture_ch2")[1] == "47"
    assert gateway.dupes() == []


async def test_poll_mid_unload_on_ha_without_unload_in_progress(
    hass, gateway, monkeypatch
):
    """HA before 2025.3 keeps the entry LOADED while platforms unload.

    Simulated by forcing the state to LOADED. The platforms' LOADED check can't
    help there; this tests that async_unload_entry removes the add-new-entities
    listeners before unloading the platforms.
    """
    gateway.set(soil(1, "CF71", 30))
    entry = await gateway.setup({"Soilmoisture_ch1": "CF71"})
    coord = gateway.coordinator(entry)
    orig = hass.config_entries.async_unload_platforms

    async def unload_platforms(entry_, platforms):
        ok = await orig(entry_, platforms)  # platforms reset
        real_state = entry_.state
        object.__setattr__(entry_, "state", ConfigEntryState.LOADED)  # old HA
        try:
            gateway.set(soil(1, "CF71", 31), soil(2, "CFFA", 5))
            coord.async_set_updated_data(dict(gateway.data))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        finally:
            object.__setattr__(entry_, "state", real_state)
        return ok

    monkeypatch.setattr(hass.config_entries, "async_unload_platforms", unload_platforms)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    gateway.set(soil(1, "CF71", 32), soil(2, "CFFA", 47))
    await gateway.poll(entry)
    assert gateway.state("Soilmoisture_ch2")[1] == "47"
    assert gateway.dupes() == []


async def test_loaded_check_alone_stops_add_during_unload(hass, gateway, monkeypatch):
    """The platforms' LOADED check by itself (unload remover disabled)."""
    gateway.set(soil(1, "CF71", 30))
    entry = await gateway.setup({"Soilmoisture_ch1": "CF71"})
    coord = gateway.coordinator(entry)
    monkeypatch.setattr(coord, "async_remove_dynamic_listeners", lambda: None)
    orig = hass.config_entries.async_unload_platforms
    seen = {}

    async def unload_platforms(entry_, platforms):
        ok = await orig(entry_, platforms)  # platforms reset
        seen["state"] = entry_.state
        gateway.set(soil(1, "CF71", 31), soil(2, "CFFA", 5))
        coord.async_set_updated_data(dict(gateway.data))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return ok

    monkeypatch.setattr(hass.config_entries, "async_unload_platforms", unload_platforms)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert seen["state"] is ConfigEntryState.UNLOAD_IN_PROGRESS
    gateway.set(soil(1, "CF71", 32), soil(2, "CFFA", 47))
    await gateway.poll(entry)
    assert gateway.state("Soilmoisture_ch2")[1] == "47"
    assert gateway.dupes() == []


async def test_error_in_dynamic_add_does_not_freeze_others(hass, gateway, monkeypatch):
    """A bad new key (e.g. unknown data type) must not stop other listeners.

    On HA before 2026.5 the coordinator stops calling its listeners at the
    first exception, so every other entity would stop updating.
    """
    import custom_components.ha_ecowitt_iot.sensor as s

    gateway.set(soil(1, "CF71", 30), leak(1, "Normal"))
    entry = await gateway.setup({"Soilmoisture_ch1": "CF71"})
    coord = gateway.coordinator(entry)
    calls = []
    for lid, (cb, ctx) in list(coord._listeners.items()):

        def wrap(cb=cb, lid=lid):
            calls.append(lid)
            return cb()

        coord._listeners[lid] = (wrap, ctx)
    total = len(coord._listeners)
    soil_type = coord.api.sensor_info["Soilmoisture_ch2"]["data_type"]

    class Mapping(dict):
        def __getitem__(self, k):
            if k == soil_type:
                raise KeyError(k)
            return dict.__getitem__(self, k)

    monkeypatch.setattr(s, "ECOWITT_SENSORS_MAPPING", Mapping(s.ECOWITT_SENSORS_MAPPING))
    gateway.set(soil(1, "CF71", 31), soil(2, "CFFA", 9), leak(1, "Leak"))
    try:
        await coord.async_refresh()
    except KeyError:
        pass
    await hass.async_block_till_done()
    assert len(calls) == total, f"only {len(calls)}/{total} listeners ran"
    assert gateway.state("Soilmoisture_ch1")[1] == "31"
    assert hass.states.get(gateway.entity_id("leak_ch1", "binary_sensor")).state == "on"
    assert "Error adding new Ecowitt entities" in gateway.caplog.text


async def test_add_entities_inside_listener_loop_is_safe(hass, gateway, caplog):
    """New entities (and their listeners) are added while the coordinator is
    still iterating its listeners."""
    caplog.set_level(logging.DEBUG)
    gateway.set(soil(1, "CF71", 30))
    entry = await gateway.setup({"Soilmoisture_ch1": "CF71"})
    coord = gateway.coordinator(entry)
    in_loop = {"flag": False, "added_during": 0}
    orig_update, orig_add = coord.async_update_listeners, coord.async_add_listener

    def update():
        in_loop["flag"] = True
        try:
            orig_update()
        finally:
            in_loop["flag"] = False

    def add(cb, context=None):
        if in_loop["flag"]:
            in_loop["added_during"] += 1
        return orig_add(cb, context)

    monkeypatch_attrs = (("async_update_listeners", update), ("async_add_listener", add))
    for name, fn in monkeypatch_attrs:
        setattr(coord, name, fn)
    gateway.set(soil(1, "CF71", 31), soil(2, "CFFA", 9), soil(3, "AB12", 8), leak(1, "Leak"))
    await gateway.poll(entry)
    msgs = [r.getMessage() for r in caplog.records]
    assert not [m for m in msgs if "Unexpected error updating listener" in m]
    assert not [m for m in msgs if "changed size during iteration" in m]
    assert gateway.state("Soilmoisture_ch2")[1] == "9"
    assert gateway.state("Soilmoisture_ch3")[1] == "8"
    assert gateway.entity_id("leak_ch1", "binary_sensor") is not None
    assert gateway.dupes() == []


# --- Sensors coming and going, entry lifecycle -------------------------------


async def test_sensor_drops_out_and_returns(hass, gateway):
    """CH2 present, missing, garbled (learning ID, 0), then present again."""
    gateway.set(soil(1, "CF71", 30), soil(2, "CFFA", 45))
    entry = await gateway.setup()
    eid = gateway.state("Soilmoisture_ch2")[0]
    assert gateway.state("Soilmoisture_ch2")[1] == "45"

    gateway.set(soil(1, "CF71", 31))  # the library drops "--" keys
    await gateway.poll(entry)
    assert gateway.state("Soilmoisture_ch2")[1] == "unavailable"

    gateway.set(soil(1, "CF71", 31), soil(2, "FFFFFFFF", 0))
    await gateway.poll(entry)

    gateway.set(soil(1, "CF71", 32), soil(2, "CFFA", 47))
    await gateway.poll(entry)
    assert gateway.state("Soilmoisture_ch2") == (eid, "47")
    assert gateway.dupes() == []


async def test_new_sensor_added_and_reload_keeps_entity_ids(hass, gateway):
    gateway.set(soil(1, "CF71", 30), soil(2, "CFFA", 45))
    entry = await gateway.setup()
    gateway.set(soil(1, "CF71", 30), soil(2, "CFFA", 45), soil(3, "AB12", 12))
    await gateway.poll(entry)
    assert gateway.state("Soilmoisture_ch3")[1] == "12"
    assert gateway.state("Soilmoisture_ch3_id")[1] == "AB12"

    keys = ("Soilmoisture_ch1", "Soilmoisture_ch2", "Soilmoisture_ch3")
    ids_before = {k: gateway.entity_id(k) for k in keys}
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    gateway.set(soil(1, "CF71", 1), soil(2, "CFFA", 2), soil(3, "AB12", 3))
    await gateway.poll(entry)
    for i, k in enumerate(keys, 1):
        assert gateway.state(k) == (ids_before[k], str(i))
    assert gateway.dupes() == []


async def test_leak_sensor_first_heard_then_reload(hass, gateway):
    """binary_sensor path: a new leak sensor is added, then survives a reload."""
    gateway.set(soil(1, "CF71", 30))
    entry = await gateway.setup({"Soilmoisture_ch1": "CF71"})
    gateway.set(soil(1, "CF71", 30), leak(2, "Normal"))
    await gateway.poll(entry)
    eid = gateway.entity_id("leak_ch2", "binary_sensor")
    assert eid is not None
    assert hass.states.get(eid).state == "off"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    gateway.set(soil(1, "CF71", 30), leak(2, "Leak"))
    await gateway.poll(entry)
    assert gateway.entity_id("leak_ch2", "binary_sensor") == eid
    assert hass.states.get(eid).state == "on"
    assert gateway.dupes() == []


async def test_failed_unload(hass, gateway, monkeypatch):
    """Platform unload fails: FAILED_UNLOAD, no new entities, old ones keep updating."""
    gateway.set(soil(1, "CF71", 30))
    entry = await gateway.setup({"Soilmoisture_ch1": "CF71"})
    coord = gateway.coordinator(entry)

    async def fail(entry_, platforms):
        return False

    monkeypatch.setattr(hass.config_entries, "async_unload_platforms", fail)
    assert not await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.FAILED_UNLOAD
    gateway.set(soil(1, "CF71", 31), soil(2, "CFFA", 9))
    await coord.async_refresh()
    await hass.async_block_till_done()
    assert gateway.state("Soilmoisture_ch1")[1] == "31"
    assert gateway.state("Soilmoisture_ch2") == (None, None)
    assert gateway.dupes() == []


async def test_first_setup_all_present_and_no_listener_leak(hass, gateway):
    gateway.set(soil(1, "CF71", 30), soil(2, "CFFA", 45))
    entry = await gateway.setup({"Soilmoisture_ch1": "CF71", "Soilmoisture_ch2": "CFFA"})
    reg = er.async_get(hass)
    n = len(er.async_entries_for_config_entry(reg, entry.entry_id))
    assert gateway.state("Soilmoisture_ch1")[1] == "30"
    assert gateway.state("Soilmoisture_ch2")[1] == "45"
    coord = gateway.coordinator(entry)
    listeners = len(coord._listeners)
    await gateway.poll(entry)
    assert len(er.async_entries_for_config_entry(reg, entry.entry_id)) == n

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(coord._listeners) == 0
    assert coord._dynamic_add_unsubs == []
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(gateway.coordinator(entry)._listeners) == listeners
    assert gateway.dupes() == []


async def test_setup_retry_then_new_sensor(hass, gateway):
    """First refresh fails (SETUP_RETRY), later succeeds; dynamic add still works."""
    gateway.error = WittiotError("down")
    gateway.set(soil(1, "CF71", 30))
    entry = gateway.entry()
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY

    gateway.error = None
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    coord = gateway.coordinator(entry)
    n = len(coord._listeners)
    gateway.set(soil(1, "CF71", 31), soil(2, "CFFA", 7))
    await gateway.poll(entry)
    assert gateway.state("Soilmoisture_ch2")[1] == "7"
    assert gateway.coordinator(entry) is coord  # map save: no reload
    assert len(coord._listeners) == n + 5  # the 5 new entities only
    assert gateway.dupes() == []


async def test_gateway_offline_then_back_with_new_sensor(hass, gateway):
    gateway.set(soil(1, "CF71", 30))
    entry = await gateway.setup({"Soilmoisture_ch1": "CF71"})
    gateway.error = WittiotError("offline")
    for _ in range(3):
        await gateway.poll(entry)
    assert gateway.state("Soilmoisture_ch1")[1] == "unavailable"

    gateway.error = None
    gateway.set(soil(1, "CF71", 33), soil(2, "CFFA", 40))
    await gateway.poll(entry)
    assert gateway.state("Soilmoisture_ch1")[1] == "33"
    assert gateway.state("Soilmoisture_ch2")[1] == "40"
    assert gateway.dupes() == []


async def test_remove_and_readd_keeps_entity_ids(hass, gateway):
    """What Matthew did on 2026-12-01: delete the integration and add it again."""
    gateway.set(soil(1, "CF71", 30), soil(2, "CFFA", 45))
    entry = await gateway.setup()
    eid = gateway.entity_id("Soilmoisture_ch2")
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert gateway.state("Soilmoisture_ch2") == (None, None)

    entry2 = await gateway.setup()
    assert entry2.state is ConfigEntryState.LOADED
    assert gateway.state("Soilmoisture_ch2") == (eid, "45")
    assert gateway.dupes() == []


# --- When the integration reloads ---------------------------------------------


async def test_sensor_id_map_save_does_not_reload(hass, gateway):
    gateway.set(soil(1, "CF71", 30))
    entry = await gateway.setup()
    coord = gateway.coordinator(entry)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_SENSOR_ID_MAP: {"Soilmoisture_ch1": "X"}}
    )
    await hass.async_block_till_done()
    assert gateway.coordinator(entry) is coord


async def test_options_flow_reloads_and_noop_save_does_not(hass, gateway):
    gateway.set(soil(1, "CF71", 30), soil(2, "CFFA", 45))
    entry = await gateway.setup()
    eid = gateway.entity_id("Soilmoisture_ch2")

    async def save(interval):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                "host": entry.data["host"],
                "update_interval": interval,
                CONF_FIRMWARE_CHECK: False,
                "auto_restart": False,
            },
        )
        await hass.async_block_till_done()

    await save(3600)  # unchanged values (adds auto_restart once)
    coord = gateway.coordinator(entry)
    await save(3600)  # truly unchanged now
    assert gateway.coordinator(entry) is coord
    await save(1800)  # real change
    assert gateway.coordinator(entry) is not coord
    assert entry.state is ConfigEntryState.LOADED
    assert gateway.coordinator(entry).update_interval.total_seconds() == 1800
    gateway.set(soil(1, "CF71", 31), soil(2, "CFFA", 46))
    await gateway.poll(entry)
    assert gateway.state("Soilmoisture_ch2") == (eid, "46")
    assert gateway.dupes() == []


async def test_mac_auto_bind_no_reload_loop(hass, gateway):
    """Old entry without a MAC: bound during the first refresh, no reload storm."""
    gateway.set(soil(1, "CF71", 30))
    entry = gateway.entry()
    hass.config_entries.async_update_entry(
        entry, data={k: v for k, v in entry.data.items() if k != CONF_MAC}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coord = gateway.coordinator(entry)
    assert entry.data[CONF_MAC] == MAC
    for _ in range(3):
        await gateway.poll(entry)
    assert gateway.coordinator(entry) is coord
    assert entry.state is ConfigEntryState.LOADED
    assert gateway.dupes() == []


# --- sensor_id attribute -------------------------------------------------------


async def test_sensor_swapped_on_same_channel(hass, gateway):
    gateway.set(soil(1, "CF71", 30), soil(2, "CFFA", 45))
    assert await async_setup_component(hass, "persistent_notification", {})
    entry = await gateway.setup()
    coord = gateway.coordinator(entry)
    eid = gateway.entity_id("Soilmoisture_ch2")
    assert gateway.attr("Soilmoisture_ch2", "sensor_id") == "CFFA"

    gateway.set(soil(1, "CF71", 30), soil(2, "ABCD", 12))
    await gateway.poll(entry)
    assert gateway.coordinator(entry) is coord
    assert gateway.state("Soilmoisture_ch2") == (eid, "12")
    assert gateway.attr("Soilmoisture_ch2", "sensor_id") == "ABCD"
    assert gateway.state("Soilmoisture_ch2_id")[1] == "ABCD"
    assert entry.data[CONF_SENSOR_ID_MAP]["Soilmoisture_ch2"] == "ABCD"
    assert gateway.dupes() == []


async def test_sensor_id_attribute_falls_back_to_learned_id(hass, gateway):
    """No valid live ID: use the coordinator's learned ID, not the one at creation."""
    gateway.set(soil(1, "CF71", 30), soil(2, "CFFA", 45))
    assert await async_setup_component(hass, "persistent_notification", {})
    entry = await gateway.setup()
    gateway.set(soil(1, "CF71", 30), soil(2, "ABCD", 45))  # sensor swapped
    await gateway.poll(entry)

    gateway.set(soil(1, "CF71", 30), soil(2, "FFFFFFFF", 45))  # learning
    await gateway.poll(entry)
    assert gateway.attr("Soilmoisture_ch2", "sensor_id") == "ABCD"

    no_id = soil(2, "", 45)
    del no_id["Soilmoisture_ch2_id"]  # the library dropped the key
    gateway.set(soil(1, "CF71", 30), no_id)
    await gateway.poll(entry)
    assert gateway.attr("Soilmoisture_ch2", "sensor_id") == "ABCD"


async def test_sensor_id_attribute_omitted_without_valid_id(hass, gateway):
    gateway.set(soil(1, "CF71", 30), soil(2, "FFFFFFFF", 45))
    await gateway.setup()
    assert gateway.state("Soilmoisture_ch2")[1] == "45"
    assert gateway.attr("Soilmoisture_ch2", "sensor_id") is None
    assert gateway.attr("Soilmoisture_ch1", "sensor_id") == "CF71"
