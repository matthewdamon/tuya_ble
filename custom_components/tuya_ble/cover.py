"""The Tuya BLE integration."""
from __future__ import annotations

from dataclasses import dataclass

import logging
from typing import Any

from homeassistant.components.cover import (
    ATTR_POSITION,
    CoverDeviceClass,
    CoverEntity,
    CoverEntityDescription,
    CoverEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DOMAIN
from .devices import TuyaBLEData, TuyaBLEEntity, TuyaBLEProductInfo
from .tuya_ble import TuyaBLEDataPointType, TuyaBLEDevice

_LOGGER = logging.getLogger(__name__)


# DP1 "control" enum values. The standard Tuya curtain order is (open, stop,
# close). If open and close turn out reversed on your motors, just swap the 0
# and 2 below.
CURTAIN_CONTROL_OPEN = 0
CURTAIN_CONTROL_STOP = 1
CURTAIN_CONTROL_CLOSE = 2

# DP7 "work_state" enum values (moving direction). The standard Tuya order is
# (opening, closing). Adjust these if is_opening / is_closing report the wrong
# direction; they only affect the moving indicator, not the actual control.
CURTAIN_WORK_STATE_OPENING = 0
CURTAIN_WORK_STATE_CLOSING = 1

# These motors report position inverted vs Home Assistant: on the device
# 100 = fully closed and 0 = fully open, whereas HA uses 0 = closed and
# 100 = open. Everything crossing the device boundary is mirrored with
# (100 - value).
COVER_DEVICE_POSITION_CLOSED = 100


@dataclass
class TuyaBLECoverMapping:
    description: CoverEntityDescription
    control_dp_id: int = 0
    current_position_dp_id: int = 0
    set_position_dp_id: int = 0
    work_state_dp_id: int = 0
    force_add: bool = True
    dp_type: TuyaBLEDataPointType | None = None


@dataclass
class TuyaBLECategoryCoverMapping:
    products: dict[str, list[TuyaBLECoverMapping]] | None = None
    mapping: list[TuyaBLECoverMapping] | None = None


mapping: dict[str, TuyaBLECategoryCoverMapping] = {
    "cl": TuyaBLECategoryCoverMapping(
        products={
            "dmpnppa5": [  # Curtain / blind motor
                TuyaBLECoverMapping(
                    description=CoverEntityDescription(
                        key="curtain_motor",
                        device_class=CoverDeviceClass.SHADE,
                    ),
                    control_dp_id=1,
                    set_position_dp_id=2,
                    current_position_dp_id=3,
                    work_state_dp_id=7,
                ),
            ],
        },
    ),
}


def get_mapping_by_device(device: TuyaBLEDevice) -> list[TuyaBLECoverMapping]:
    category = mapping.get(device.category)
    if category is not None and category.products is not None:
        product_mapping = category.products.get(device.product_id)
        if product_mapping is not None:
            return product_mapping
        if category.mapping is not None:
            return category.mapping
        else:
            return []
    else:
        return []


class TuyaBLECover(TuyaBLEEntity, CoverEntity):
    """Representation of a Tuya BLE cover."""

    def __init__(
        self,
        hass: HomeAssistant,
        coordinator: DataUpdateCoordinator,
        device: TuyaBLEDevice,
        product: TuyaBLEProductInfo,
        mapping: TuyaBLECoverMapping,
    ) -> None:
        super().__init__(hass, coordinator, device, product, mapping.description)
        self._mapping = mapping
        self._attr_supported_features = (
            CoverEntityFeature.OPEN
            | CoverEntityFeature.CLOSE
            | CoverEntityFeature.STOP
            | CoverEntityFeature.SET_POSITION
        )

    @property
    def current_cover_position(self) -> int | None:
        """Return current position, 0 (closed) to 100 (open), inverted vs device."""
        datapoint = self._device.datapoints[self._mapping.current_position_dp_id]
        if datapoint is not None and datapoint.value is not None:
            return 100 - int(datapoint.value)
        return None

    @property
    def is_closed(self) -> bool | None:
        """Return if the cover is closed (device reports 100 when fully closed)."""
        datapoint = self._device.datapoints[self._mapping.current_position_dp_id]
        if datapoint is not None and datapoint.value is not None:
            return int(datapoint.value) == COVER_DEVICE_POSITION_CLOSED
        return None

    @property
    def is_opening(self) -> bool | None:
        """Return if the cover is currently opening (from work_state DP)."""
        if self._mapping.work_state_dp_id == 0:
            return None
        datapoint = self._device.datapoints[self._mapping.work_state_dp_id]
        if datapoint is not None and datapoint.type == TuyaBLEDataPointType.DT_ENUM:
            return datapoint.value == CURTAIN_WORK_STATE_OPENING
        return None

    @property
    def is_closing(self) -> bool | None:
        """Return if the cover is currently closing (from work_state DP)."""
        if self._mapping.work_state_dp_id == 0:
            return None
        datapoint = self._device.datapoints[self._mapping.work_state_dp_id]
        if datapoint is not None and datapoint.type == TuyaBLEDataPointType.DT_ENUM:
            return datapoint.value == CURTAIN_WORK_STATE_CLOSING
        return None

    def _send_control(self, value: int) -> None:
        """Write the control (DP1) enum value."""
        datapoint = self._device.datapoints.get_or_create(
            self._mapping.control_dp_id,
            TuyaBLEDataPointType.DT_ENUM,
            value,
        )
        if datapoint:
            self._hass.create_task(datapoint.set_value(value))

    def open_cover(self, **kwargs: Any) -> None:
        """Open the cover."""
        self._send_control(CURTAIN_CONTROL_OPEN)

    def close_cover(self, **kwargs: Any) -> None:
        """Close the cover."""
        self._send_control(CURTAIN_CONTROL_CLOSE)

    def stop_cover(self, **kwargs: Any) -> None:
        """Stop the cover."""
        self._send_control(CURTAIN_CONTROL_STOP)

    def set_cover_position(self, **kwargs: Any) -> None:
        """Set the cover to a specific position, inverted vs the device."""
        position = int(kwargs[ATTR_POSITION])
        device_value = 100 - position
        datapoint = self._device.datapoints.get_or_create(
            self._mapping.set_position_dp_id,
            TuyaBLEDataPointType.DT_VALUE,
            device_value,
        )
        if datapoint:
            self._hass.create_task(datapoint.set_value(device_value))


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Tuya BLE covers."""
    data: TuyaBLEData = hass.data[DOMAIN][entry.entry_id]
    mappings = get_mapping_by_device(data.device)
    entities: list[TuyaBLECover] = []
    for mapping in mappings:
        if mapping.force_add or data.device.datapoints.has_id(
            mapping.control_dp_id, mapping.dp_type
        ):
            entities.append(
                TuyaBLECover(
                    hass,
                    data.coordinator,
                    data.device,
                    data.product,
                    mapping,
                )
            )
    async_add_entities(entities)
