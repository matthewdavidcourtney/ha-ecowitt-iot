"""Home Assistant fixtures for the custom integration."""

import asyncio
import copy
import logging

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from wittiot import API

from custom_components.ha_ecowitt_iot.const import (
    CONF_FIRMWARE_CHECK,
    CONF_MAC,
    CONF_SENSOR_ID_MAP,
    DOMAIN,
)

UID = "GW1100C-WIFI9546"
MAC = "AA:BB:CC:DD:95:46"
HOST = "192.0.2.10"
BASE = {"ver": "GW1100C_V2.4.3", "mac": MAC, "devname": UID, "tempinf": 20.0}


@pytest.fixture(autouse=True)
def custom_integrations(enable_custom_integrations):
    """Allow Home Assistant to load the local custom integration."""


def soil(ch, sid, val):
    """Live-data keys of one WH51 soil sensor on channel `ch`."""
    k = f"Soilmoisture_ch{ch}"
    return {
        k: val,
        f"{k}_batt": 80,
        f"{k}_rssi": -103,
        f"{k}_signal": 1,
        f"{k}_id": sid,
    }


def leak(ch, val):
    """Live-data keys of one WH55 leak sensor on channel `ch` (a binary_sensor)."""
    return {f"leak_ch{ch}": val, f"leak_ch{ch}_batt": 4, f"leak_ch{ch}_signal": 3}


class FakeGateway:
    """Live data a fake gateway returns, plus helpers to drive the integration."""

    def __init__(self, hass, caplog):
        self.hass = hass
        self.caplog = caplog
        self.data = dict(BASE)
        self.delay = 0.0  # a real GW1100 takes ~2 s per poll
        self.error = None  # exception to raise instead of answering
        self.after_fetch = None  # optional callback run after each answer

    def set(self, *parts):
        self.data = dict(BASE)
        for part in parts:
            self.data.update(part)

    async def fetch(self):
        if self.error is not None:
            raise self.error
        if self.delay:
            await asyncio.sleep(self.delay)
        data = copy.deepcopy(self.data)
        if self.after_fetch is not None:
            self.after_fetch()
        return data

    def entry(self, id_map=None, **data):
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id=UID,
            title=UID,
            data={
                "host": HOST,
                CONF_MAC: MAC,
                CONF_FIRMWARE_CHECK: False,
                CONF_SENSOR_ID_MAP: id_map or {},
                "update_interval": 3600,
                **data,
            },
        )
        entry.add_to_hass(self.hass)
        return entry

    async def setup(self, id_map=None):
        entry = self.entry(id_map)
        assert await self.hass.config_entries.async_setup(entry.entry_id)
        await self.hass.async_block_till_done()
        return entry

    def coordinator(self, entry):
        return self.hass.data[DOMAIN][entry.entry_id]

    async def poll(self, entry):
        await self.coordinator(entry).async_refresh()
        await self.hass.async_block_till_done()
        # let a possible reload (with its own first refresh) finish
        await self.hass.async_block_till_done()

    def entity_id(self, key, domain="sensor"):
        return er.async_get(self.hass).async_get_entity_id(
            domain, DOMAIN, f"{UID}_{key}"
        )

    def state(self, key):
        """(entity_id, state) for a sensor key, (None, None) if not registered."""
        eid = self.entity_id(key)
        st = self.hass.states.get(eid) if eid else None
        return eid, (st.state if st else None)

    def attr(self, key, name):
        st = self.hass.states.get(self.entity_id(key))
        return st.attributes.get(name) if st else None

    def dupes(self):
        return [
            r.getMessage()
            for r in self.caplog.records
            if "does not generate unique IDs" in r.getMessage()
        ]


@pytest.fixture
def gateway(hass, caplog, monkeypatch):
    """A fake gateway in place of the wittiot client, for one test."""
    caplog.set_level(logging.ERROR)
    gw = FakeGateway(hass, caplog)

    class FakeAPI(API):
        async def request_loc_allinfo(self):
            return await gw.fetch()

        async def request_firmware_update_info(self):
            return {}

    monkeypatch.setattr("custom_components.ha_ecowitt_iot.coordinator.API", FakeAPI)
    return gw
