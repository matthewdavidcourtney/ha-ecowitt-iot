"""Adding new sensors while polling: no duplicate or frozen entities.

Seen on live HA 2026-12-01 (upstream v1.0.42): soil CH2 (weak signal) was first
heard after start-up. Saving its ID reloaded the integration, the same poll added
CH2's entities to the platform being torn down, they froze at 0, and the new
setup's copies were rejected ("does not generate unique IDs").
"""

import asyncio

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
from tests.conftest import MAC, soil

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
    """Listeners fire after the platforms were reset, still inside the unload."""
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

    The platforms' LOADED check can't help there, so async_unload_entry must
    remove the add-new-entities listeners before unloading the platforms.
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
