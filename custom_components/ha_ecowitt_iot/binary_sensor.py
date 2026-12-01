from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
    BinarySensorDeviceClass,
)
import dataclasses
from typing import Any, Final
from wittiot import MultiSensorInfo, WittiotDataTypes
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import (
    CONF_HOST,
    EntityCategory,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from .const import DOMAIN
from .coordinator import EcowittDataUpdateCoordinator
from .devices import main_key_sensor_type, sub_device_info, via_gateway

BINARYSENSOR_DESCRIPTIONS = (
    BinarySensorEntityDescription(
        key="srain_piezo",
        translation_key="srain_piezo",
        icon="mdi:weather-rainy",
        device_class=BinarySensorDeviceClass.MOISTURE,  # 设备类别为湿度/漏水
    ),
)


LEAK_DETECTION_SENSOR: Final = {
    WittiotDataTypes.LEAK: BinarySensorEntityDescription(
        key="LEAK",
        icon="mdi:water-alert",
        device_class=BinarySensorDeviceClass.MOISTURE,  # 设备类别为湿度/漏水
    ),
    WittiotDataTypes.BATTERY_BINARY: BinarySensorEntityDescription(
        key="BATTERY_BINARY",
        icon="mdi:battery",
        device_class=BinarySensorDeviceClass.BATTERY,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
}

IOT_BINARYSENSOR_DESCRIPTIONS = (
    BinarySensorEntityDescription(
        key="rfnet_state",
        translation_key="rfnet_state",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    BinarySensorEntityDescription(
        key="iot_running",
        translation_key="iot_running",
        device_class=BinarySensorDeviceClass.RUNNING,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


# 在设备设置函数中创建实体
async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """设置二进制传感器平台."""
    coordinator = hass.data[DOMAIN][entry.entry_id]

    # 添加普通传感器
    registered_main: set[str] = set()
    async_add_entities(
        MainDevEcowittBinarySensor(coordinator, entry.unique_id, desc)
        for desc in BINARYSENSOR_DESCRIPTIONS
        if desc.key in coordinator.data
    )
    for desc in BINARYSENSOR_DESCRIPTIONS:
        if desc.key in coordinator.data:
            registered_main.add(desc.key)

    # Subdevice Data
    binary_sensors: list[SubDevEcowittBinarySensor] = []
    registered_sub: set[str] = set()
    for key in coordinator.data:
        if key in coordinator.api.sensor_info and coordinator.api.sensor_info[key][
            "data_type"
        ] in (WittiotDataTypes.LEAK, WittiotDataTypes.BATTERY_BINARY):
            mapping = LEAK_DETECTION_SENSOR[
                coordinator.api.sensor_info[key]["data_type"]
            ]
            description = dataclasses.replace(
                mapping,
                key=key,
                name=coordinator.api.sensor_info[key]["name"],
            )
            binary_sensors.append(
                SubDevEcowittBinarySensor(
                    coordinator,
                    entry.unique_id,
                    coordinator.api.sensor_info[key]["dev_type"],
                    description,
                )
            )
            registered_sub.add(key)
    async_add_entities(binary_sensors)

    if "iot_list" in coordinator.data:
        iot_sensors: list[IotDeviceBinarySensor] = []
        desc_map = {desc.key: desc for desc in IOT_BINARYSENSOR_DESCRIPTIONS}
        iot_data = coordinator.data["iot_list"]
        commands = iot_data["command"]
        registered_iot: set[str] = set()
        for i, item in enumerate(commands):
            nickname = item.get("nickname")
            if nickname is None:
                continue
            for key in list(item):
                if key in desc_map:
                    desc = desc_map[key]
                    device_desc = dataclasses.replace(
                        desc,
                        key=f"{nickname}_{desc.key}",
                        # name=f"{device_info.get('name', f'设备 {device_id}')} {desc.name}",
                    )
                    # 添加到实体列表
                    iot_sensors.append(
                        IotDeviceBinarySensor(
                            coordinator=coordinator,
                            device_id=nickname,
                            description=device_desc,
                            unique_id=entry.unique_id,
                        )
                    )
                    registered_iot.add(f"{nickname}_{desc.key}")
        async_add_entities(iot_sensors)
    else:
        registered_iot = set()
    @callback
    def _process_new_data() -> None:
        # Fork: add nothing unless the entry is fully loaded. Entities added
        # during a reload are orphaned on the old coordinator, freeze, and
        # block the new ones ("does not generate unique IDs").
        if entry.state is not ConfigEntryState.LOADED:
            return
        new_entities: list[BinarySensorEntity] = []
        for desc in BINARYSENSOR_DESCRIPTIONS:
            if desc.key in coordinator.data and desc.key not in registered_main:
                new_entities.append(MainDevEcowittBinarySensor(coordinator, entry.unique_id, desc))
                registered_main.add(desc.key)
        for key in coordinator.data:
            if key in coordinator.api.sensor_info:
                info = coordinator.api.sensor_info[key]
                if info["data_type"] in (WittiotDataTypes.LEAK, WittiotDataTypes.BATTERY_BINARY):
                    if key not in registered_sub:
                        mapping = LEAK_DETECTION_SENSOR[info["data_type"]]
                        description = dataclasses.replace(
                            mapping,
                            key=key,
                            name=info["name"],
                        )
                        new_entities.append(
                            SubDevEcowittBinarySensor(
                                coordinator,
                                entry.unique_id,
                                info["dev_type"],
                                description,
                            )
                        )
                        registered_sub.add(key)
        if "iot_list" in coordinator.data:
            desc_map = {desc.key: desc for desc in IOT_BINARYSENSOR_DESCRIPTIONS}
            iot_data = coordinator.data["iot_list"]
            commands = iot_data["command"]
            for i, item in enumerate(commands):
                nickname = item.get("nickname")
                if nickname is None:
                    continue
                for key in list(item):
                    if key in desc_map:
                        desc = desc_map[key]
                        composed_key = f"{nickname}_{desc.key}"
                        if composed_key not in registered_iot:
                            device_desc = dataclasses.replace(
                                desc,
                                key=composed_key,
                            )
                            new_entities.append(
                                IotDeviceBinarySensor(
                                    coordinator=coordinator,
                                    device_id=nickname,
                                    description=device_desc,
                                    unique_id=entry.unique_id,
                                )
                            )
                            registered_iot.add(composed_key)
        if new_entities:
            async_add_entities(new_entities)
    # Fork: run in the poll's own callback (it never awaits), and let
    # async_unload_entry remove it before the platforms unload.
    coordinator.async_add_dynamic_listener(_process_new_data)
    entry.async_on_unload(coordinator.async_remove_dynamic_listeners)


class MainDevEcowittBinarySensor(
    CoordinatorEntity[EcowittDataUpdateCoordinator],  # 继承 CoordinatorEntity
    BinarySensorEntity,  # 继承 BinarySensorEntity
):
    """Ecowitt 漏水检测二进制传感器."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: EcowittDataUpdateCoordinator,
        device_name: str,
        description: BinarySensorEntityDescription,
    ) -> None:
        """初始化漏水检测传感器."""
        super().__init__(coordinator)

        # 设置设备信息
        # Fork: put the reading on the sensor that measures it, when paired.
        sensor_type = main_key_sensor_type(coordinator, device_name, description.key)
        if sensor_type:
            self._attr_device_info = sub_device_info(
                coordinator, device_name, sensor_type
            )
        else:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, f"{device_name}")},
                manufacturer="Ecowitt",
                name=f"{device_name}",
                model=coordinator.data["ver"],
                configuration_url=f"http://{coordinator.config_entry.data[CONF_HOST]}",
            )

        # 设置唯一ID和实体描述
        self._attr_unique_id = f"{device_name}_{description.key}"
        self.entity_description = description
        self._sensor_key = description.key  # 存储用于数据访问的键
        self._my_tk = getattr(description, "translation_key", None)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if not self._my_tk:
            return
        from homeassistant.helpers.translation import async_get_translations
        lang = self.hass.config.language or "en"
        translations = await async_get_translations(self.hass, lang, "entity", [DOMAIN])
        key = f"component.{DOMAIN}.entity.binary_sensor.{self._my_tk}.name"
        name = translations.get(key)
        if name:
            self._attr_name = name

    @property
    def is_on(self) -> bool | None:
        """返回二进制传感器状态 (True 表示检测到漏水)."""
        # 从协调器获取当前数据
        value = self.coordinator.data.get(self.entity_description.key)
        if value is not None:
            return value != "No rain"
        return None  # 如果数据不可用返回None

    @property
    def available(self) -> bool:
        """实体是否可用"""
        return super().available and self._sensor_key in self.coordinator.data

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return entity specific state attributes."""
        last_seen = self.coordinator.data.get("_last_seen")
        if last_seen is not None:
            return {"last_seen": last_seen}
        return None


class SubDevEcowittBinarySensor(
    CoordinatorEntity[EcowittDataUpdateCoordinator],  # 继承 CoordinatorEntity
    BinarySensorEntity,  # 继承 BinarySensorEntity
):
    """Ecowitt 漏水检测二进制传感器."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: EcowittDataUpdateCoordinator,
        device_name: str,
        sensor_type: str,
        description: BinarySensorEntityDescription,
    ) -> None:
        """初始化漏水检测传感器."""
        super().__init__(coordinator)
        # Fork: one device per physical sensor (was: all on the gateway).
        self._attr_device_info = sub_device_info(coordinator, device_name, sensor_type)

        # 设置唯一ID和实体描述
        self._attr_unique_id = f"{device_name}_{description.key}"
        self.entity_description = description
        self._sensor_key = description.key  # 存储用于数据访问的键

    @property
    def is_on(self) -> bool | None:
        """返回二进制传感器状态 (True 表示检测到漏水)."""
        # 从协调器获取当前数据
        leak_value = self.coordinator.data.get(self.entity_description.key)
        if leak_value is not None:
            return leak_value != "Normal"  # 1=漏水(True)，0=正常(False)
        return None  # 如果数据不可用返回None

    @property
    def available(self) -> bool:
        """实体是否可用"""
        return super().available and self._sensor_key in self.coordinator.data

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return entity specific state attributes."""
        last_seen = self.coordinator.data.get("_last_seen")
        if last_seen is not None:
            return {"last_seen": last_seen}
        return None


class IotDeviceBinarySensor(CoordinatorEntity, BinarySensorEntity):
    """表示 IoT 设备的传感器实体"""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: EcowittDataUpdateCoordinator,
        device_id: str,
        description: BinarySensorEntityDescription,
        unique_id: str,
    ) -> None:
        """初始化 IoT 设备传感器"""
        super().__init__(coordinator)
        self.device_id = device_id
        self.entity_description = description
        self._attr_unique_id = f"{device_id}_{description.key}"

        # 设置设备信息
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{device_id}")},
            name=f"{device_id}",
            manufacturer="Ecowitt",
            model=coordinator.data["ver"],
            configuration_url=f"http://{coordinator.config_entry.data[CONF_HOST]}",
            **via_gateway(coordinator, unique_id),
        )

    @property
    def is_on(self) -> bool | None:
        """返回二进制传感器状态 (True 表示检测到漏水)."""
        """获取传感器值"""
        # # 从协调器获取设备数据
        if "iot_list" in self.coordinator.data:
            iot_data = self.coordinator.data["iot_list"]
            commands = iot_data["command"]
            for i, item in enumerate(commands):
                nickname = item.get("nickname")
                if nickname is None:
                    continue
                if nickname == self.device_id:
                    key = self.entity_description.key.split("_", 1)[1]
                    return item.get(key, None)
        return None  # 如果数据不可用返回None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return entity specific state attributes."""
        last_seen = self.coordinator.data.get("_last_seen")
        if last_seen is not None:
            return {"last_seen": last_seen}
        return None
