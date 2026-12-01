"""Per-sensor devices: linked to the gateway with via_device_id.

Seen live 2026-12-02 (HA 2026.11, fork.3): devices linked with the deprecated
via_device=(domain, identifier) logged a warning on every add, and when an
entity was renamed in the UI the re-add came from a core frame, where the
deprecation is an error: the renamed entities failed to add.
"""

import homeassistant.helpers.device_registry as dr_module
import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component

from custom_components.ha_ecowitt_iot.const import DOMAIN
from tests.conftest import UID, leak, soil


@pytest.fixture
def usage_reports(monkeypatch):
    """Record device-registry deprecation reports.

    With `.raise_via = True` a via_device report raises, as HA does when the
    call comes from a core frame (the entity-registry websocket path).
    """

    class Reports(list):
        raise_via = False

    reports = Reports()
    orig = dr_module.report_usage

    def report_usage(what, *args, **kwargs):
        reports.append(what)
        if reports.raise_via and "via_device" in what:
            raise RuntimeError(f"Detected that integration 'config' {what}")
        return orig(what, *args, **kwargs)

    monkeypatch.setattr(dr_module, "report_usage", report_usage)
    return reports


def via_reports(reports):
    return [r for r in reports if "via_device" in r]


def gateway_device(hass):
    return _device(hass, UID)


def _device(hass, identifier):
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    return dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, identifier), entry.entry_id
    )


def sensor_device(hass, sensor_type):
    return _device(hass, f"{UID}_{sensor_type}")


async def test_setup_links_sensor_devices_without_deprecation(
    hass, gateway, usage_reports
):
    gateway.set(soil(1, "CF71", 30), soil(2, "CFFA", 45), leak(1, "Normal"))
    await gateway.setup()
    gw = gateway_device(hass)
    assert gw is not None
    assert gw.via_device_id is None
    for sensor_type, name in (
        ("CH1 Soil", "Soil CH1"),
        ("CH2 Soil", "Soil CH2"),
        ("CH1 LEAK", "LEAK CH1"),
    ):
        dev = sensor_device(hass, sensor_type)
        assert dev is not None, sensor_type
        assert dev.name == name
        assert dev.via_device_id == gw.id
    assert via_reports(usage_reports) == []


async def test_rename_entity_from_ui_readds_it(
    hass, gateway, usage_reports, hass_ws_client
):
    """The live failure: renaming an entity re-adds it from the config frame."""
    assert await async_setup_component(hass, "config", {})
    gateway.set(soil(1, "CF71", 30), soil(2, "CFFA", 45))
    entry = await gateway.setup()
    old_id = gateway.entity_id("Soilmoisture_ch2")
    new_id = "sensor.front_yard_soil_ch2_soil_moisture_cffa"
    usage_reports.raise_via = True

    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {
            "type": "config/entity_registry/update",
            "entity_id": old_id,
            "new_entity_id": new_id,
        }
    )
    msg = await client.receive_json()
    assert msg["success"], msg
    await hass.async_block_till_done()

    assert "Error adding entity" not in gateway.caplog.text
    assert via_reports(usage_reports) == []
    assert hass.states.get(old_id) is None
    assert hass.states.get(new_id).state == "45"
    gateway.set(soil(1, "CF71", 31), soil(2, "CFFA", 47))
    await gateway.poll(entry)
    assert hass.states.get(new_id).state == "47"
    assert sensor_device(hass, "CH2 Soil").via_device_id == gateway_device(hass).id


async def test_device_ids_and_user_names_kept_across_reload(hass, gateway):
    gateway.set(soil(1, "CF71", 30), soil(2, "CFFA", 45))
    entry = await gateway.setup()
    reg = dr.async_get(hass)
    soil2 = sensor_device(hass, "CH2 Soil")
    reg.async_update_device(soil2.id, name_by_user="Front yard soil")
    gw_id = gateway_device(hass).id

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert gateway_device(hass).id == gw_id
    soil2 = sensor_device(hass, "CH2 Soil")
    assert soil2.name_by_user == "Front yard soil"
    assert soil2.via_device_id == gw_id
    assert gateway.state("Soilmoisture_ch2")[1] == "45"


async def test_no_gateway_device_means_no_link(hass, gateway):
    from custom_components.ha_ecowitt_iot.devices import via_gateway

    gateway.set(soil(1, "CF71", 30))
    entry = await gateway.setup()
    assert via_gateway(gateway.coordinator(entry), "GW-NOT-REGISTERED") == {}


async def test_devices_cannot_be_deleted_in_the_ui(hass, gateway):
    """No Delete button on any of this integration's devices."""
    gateway.set(soil(1, "CF71", 30))
    entry = await gateway.setup()
    assert entry.supports_remove_device is False
