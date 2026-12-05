"""Culligan Sensor Entities."""
from __future__ import annotations

from .const import (
    CONF_UNIT_SYSTEM,
    DOMAIN,
    LOGGER,
    PROPERTY_VALUE_MAP,
    UNIT_SYSTEM_IMPERIAL,
    UNIT_SYSTEM_METRIC,
)
from .entity import CulliganBaseEntity
from .update_coordinator import CulliganUpdateCoordinator

from ayla_iot_unofficial.device import Device
from collections.abc import Iterable
from culligan.culliganiot_device import CulliganIoTDevice, CulliganIoTRO, CulliganIoTSoftener
import hashlib
import re

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfMass,
    UnitOfTime,
    UnitOfVolume,
    UnitOfVolumeFlowRate,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.entity import generate_entity_id
from homeassistant.util import dt as dt_util


def _parse_device_datetime(value):
    """Parse a device-reported datetime string into an aware datetime (device reports local time)."""
    if not value:
        return None
    parsed = dt_util.parse_datetime(str(value))
    if parsed is not None and parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.get_default_time_zone())
    return parsed


def _slugify_datapoint_id(datapoint_id: str) -> str:
    """Normalize a cloud datapoint name for HA unique IDs/entity IDs."""
    return re.sub(r"_+", "_", re.sub(r"[^a-zA-Z0-9_]+", "_", datapoint_id)).strip("_").lower()


def _describe_datapoint(datapoint_id: str) -> str:
    """Turn a raw cloud datapoint name into a readable sensor name."""
    return datapoint_id.replace("_", " ")


def _coerce_datapoint_state(value):
    """Return a Home Assistant-compatible scalar state for a raw datapoint value."""
    if value is None:
        return value
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str) and len(value) <= 255:
        return value
    return None


def _get_datapoint_properties(device: CulliganIoTDevice) -> dict:
    """Return a generic CulliganIoT device's datapoint dictionary if available."""
    properties = getattr(device, "properties", {})
    return properties if isinstance(properties, dict) else {}


def _datapoint_unique_suffix(datapoint_id: str) -> str:
    """Return a stable suffix that avoids collisions from slug normalization."""
    slug = _slugify_datapoint_id(datapoint_id) or "datapoint"
    digest = hashlib.sha1(datapoint_id.encode("utf-8")).hexdigest()[:8]
    return f"{slug}_{digest}"


def _error_flags_state(value):
    """Return a short count for a list of historical error flags."""
    if isinstance(value, (list, tuple, set)):
        return len(value)
    return value


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_devices: AddEntitiesCallback,
) -> None:
    """Set up the Culligan sensor."""
    LOGGER.debug("Sensor async_setup_entry")

    # coordinator: CulliganUpdateCoordinator = hass.data[DOMAIN][config_entry.entry_id]
    coordinator: CulliganUpdateCoordinator = hass.data[DOMAIN][config_entry.entry_id]["coordinator"]

    user_input = config_entry.data.get("user_input", {})
    unit_system = config_entry.options.get(
        CONF_UNIT_SYSTEM, user_input.get(CONF_UNIT_SYSTEM, UNIT_SYSTEM_IMPERIAL)
    )
    # Native units stay imperial (what the API reports); HA converts for display.
    metric_unit_map = {
        UnitOfVolume.GALLONS: UnitOfVolume.LITERS,
        UnitOfMass.POUNDS: UnitOfMass.KILOGRAMS,
        UnitOfVolumeFlowRate.GALLONS_PER_MINUTE: UnitOfVolumeFlowRate.LITERS_PER_MINUTE,
    }
    suggested_unit_map = metric_unit_map if unit_system == UNIT_SYSTEM_METRIC else {}

    devices: Iterable[Device] | Iterable[CulliganIoTDevice] = coordinator.culligan_devices.values()
    device_names = [d.name for d in devices]
    LOGGER.debug(
        "Found %d Culligan device(s): %s",
        len(device_names),
        ", ".join([d.name for d in devices]),
    )

    softener_sensors = [
        (
            # generic softener status
            "status",
            "status",
            None,
            "mdi:water",
            None,
            None,
        ),
        (
            # total gallons today
            "total_gallons_today",
            "total water usage today",
            UnitOfVolume.GALLONS,
            "mdi:water-circle",
            SensorDeviceClass.WATER,
            SensorStateClass.TOTAL_INCREASING,
        ),
        (
            # average daily usage sensor
            # doesn't match app and not sure why ... longer period?
            "average_daily_usage",
            "average daily water usage",
            UnitOfVolume.GALLONS,
            "mdi:cup-water",
            SensorDeviceClass.VOLUME_STORAGE,
            SensorStateClass.MEASUREMENT,
        ),
        (
            # remaining capacity before regen in gallons
            "capacity_remaining_gallons",
            "capacity remaining before regeneration",
            UnitOfVolume.GALLONS,
            "mdi:water-minus",
            SensorDeviceClass.VOLUME_STORAGE,
            SensorStateClass.MEASUREMENT,
        ),
        (
            # current flow rate
            "current_flow_rate",
            "current flow rate",
            UnitOfVolumeFlowRate.GALLONS_PER_MINUTE,
            "mdi:waves",
            SensorDeviceClass.VOLUME_FLOW_RATE,
            SensorStateClass.MEASUREMENT,
        ),
        (
            # requested by user
            "days_salt_remaining",
            "salt remaining",
            UnitOfTime.DAYS,
            "mdi:calendar-clock",
            None,
            SensorStateClass.MEASUREMENT,
        ),
        (
            # manual salt level as displayed in the app
            "manual_salt_level_rem_calc",
            "salt remaining",
            PERCENTAGE,
            "mdi:calendar-clock",
            None,
            SensorStateClass.MEASUREMENT,
        ),
        (
            # Salt dosage in lbs (storage size)
            "salt_dosage_in_lbs",
            "total salt capacity",
            UnitOfMass.POUNDS,
            "mdi:shaker-outline",
            SensorDeviceClass.WEIGHT,
            SensorStateClass.TOTAL,
        ),
        (
            # days since last regeneration
            "days_since_last_regen",
            "days since last regeneration",
            UnitOfTime.DAYS,
            "mdi:calendar-refresh",
            None,
            SensorStateClass.MEASUREMENT,
        ),
        (
            # exact date of last regeneration
            "last_regen_date_time",
            "last regeneration date",
            None,
            "mdi:calendar-check",
            SensorDeviceClass.TIMESTAMP,
            None,
        ),
        (
            # date of next regen
            "next_regen_on_date",
            "next regeneration date",
            None,  # FORMAT_DATETIME,
            "mdi:calendar-arrow-right",
            SensorDeviceClass.DATE,
            None,
        ),
        (
            # days between regenerations
            # not applicable if smart sensing
            "regen_interval_days_setting",
            "programmed days between regenerations",
            UnitOfTime.DAYS,
            "mdi:calendar-refresh",
            None,  # SensorDeviceClass.TIMESTAMP,
            SensorStateClass.MEASUREMENT,
        ),
        (
            # smart 'aqua sensor' Zmin
            "aqua_sensor_Zmin",
            "aqua sensor threshold",
            "μS/cm",  # micro? Siemens per meter (conductivity)
            "mdi:water-alert",
            None,
            SensorStateClass.TOTAL,
        ),
        (
            # smart 'aqua sensor' Zcurrent
            "aqua_sensor_Zratio_current",
            "aqua sensor",
            "μS/cm",  # micro? Siemens per meter (conductivity)
            "mdi:water-opacity",
            None,
            SensorStateClass.MEASUREMENT,
        ),
        (
            # average number of days between regens
            "avg_no_of_days_btwn_reg",
            "average days between regenerations",
            UnitOfTime.DAYS,
            "mdi:calendar",
            None,  # SensorDeviceClass.TIMESTAMP,
            SensorStateClass.MEASUREMENT,
        ),
        (
            # hardness programmed in grains
            "hardness_in_grains_per_gal",
            "programmed water hardness",
            "gpg",
            "mdi:water-percent",
            None,
            SensorStateClass.TOTAL,
        ),
        (
            # Wifi strength
            "rssi",
            "WiFi strength",
            SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
            "mdi:wifi-arrow-up-down",
            SensorDeviceClass.SIGNAL_STRENGTH,
            SensorStateClass.MEASUREMENT,
        ),
        (
            # time remaining in valve position
            "time_rem_in_position",
            "valve position time remaining",
            UnitOfTime.MINUTES,
            "mdi:clock-end",
            None,
            SensorStateClass.MEASUREMENT,
        ),
        (
            # Total gallons softened since install
            "total_gallons_since_install",
            "total water softened since install",
            UnitOfVolume.GALLONS,
            "mdi:cup-water",
            SensorDeviceClass.WATER,
            SensorStateClass.TOTAL_INCREASING,
        ),
        (
            # Total regenerations since install
            "total_regens_since_install",
            "total regenerations since install",
            None,
            "mdi:refresh-circle",
            None,
            SensorStateClass.TOTAL_INCREASING,
        ),
        (
            # Error codes
            "error_flags",
            "error codes",
            None,
            "mdi:alert-circle",
            None,
            None,
        )
        # (
        #     # id
        #     # description
        #     # unit (of measurement)
        #     # icon
        #     # device_class
        #     # state_class
        # ),
    ]

    # add daily / hourly usages
    for key in PROPERTY_VALUE_MAP.keys():
        if key[:-1] == "daily_usage_day_":
            day = key[-1]
            softener_sensors += [(
                key,
                f"daily usage today - {day}d",
                UnitOfVolume.GALLONS,
                "mdi:cup-water",
                SensorDeviceClass.VOLUME_STORAGE,
                SensorStateClass.MEASUREMENT,
            )]
        elif key[:3] == "avg" and key[-3:] in ["sun","mon","tue","wed","thr","fri","sat"]:
            day = key[-3:]
            softener_sensors += [(
                key,
                f"average usage {day}",
                UnitOfVolume.GALLONS,
                "mdi:cup-water",
                SensorDeviceClass.VOLUME_STORAGE,
                SensorStateClass.MEASUREMENT,
            )]
        elif key[:17] == "hourly_usage_hour":
            hour = key.split("_")[3]
            softener_sensors += [(
                key,
                f"hourly usage now - {hour}h",
                UnitOfVolume.GALLONS,
                "mdi:cup-water",
                SensorDeviceClass.VOLUME_STORAGE,
                SensorStateClass.MEASUREMENT,
            )]
        else:
            pass

    # Method two ... create individual sensors from a map of defined sensor attributes
    for device in devices:
        LOGGER.debug("Working on adding sensors device: %s", device._device_serial_number)
        sensors = []

        # Smart RO devices do not have a Home Assistant property map yet.
        # Expose their returned datapoints read-only so users can discover what the API provides.
        if isinstance(device, CulliganIoTRO):
            for datapoint_id in sorted(_get_datapoint_properties(device).keys()):
                LOGGER.debug("Smart RO datapoint sensor calling async_add: %s", datapoint_id)
                sensors += [
                    CulliganIoTROSensor(
                        coordinator,
                        device,
                        datapoint_id,
                    )
                ]

            if len(sensors) > 0:
                async_add_devices(sensors)

            LOGGER.debug("Finished Smart RO datapoint sensor async_add_devices")
            continue

        for sensor in softener_sensors:
            LOGGER.debug("sensor calling async_add: %s", sensor[0])
            sensors += [
                SoftenerSensor(
                    coordinator,
                    # config_entry,
                    device,
                    sensor[0],  # id
                    sensor[1],  # description
                    sensor[2],  # unit of measurement
                    sensor[3],  # icon
                    sensor[4],  # device class
                    sensor[5],  # state class
                    suggested_unit_map.get(sensor[2]),  # display unit (None = native)
                )
            ]

        # add devices will add a new device (with area selection)
        if len(sensors) > 0:
            async_add_devices(sensors)

        LOGGER.debug("Finished sensor async_add_devices")


class CulliganIoTROSensor(CulliganBaseEntity, SensorEntity):
    """Read-only sensor for Smart RO CulliganIoT device datapoints."""

    has_entity_name = True
    use_device_name = False

    def __init__(
        self,
        coordinator: CulliganUpdateCoordinator,
        device: CulliganIoTRO,
        datapoint_id: str,
    ) -> None:
        """Initialize the Smart RO datapoint sensor."""
        super().__init__(coordinator, device)

        self._attr_sensor_id = datapoint_id
        self._attr_description = _describe_datapoint(datapoint_id)
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_icon = "mdi:water-circle"
        self._attr_unique_id = f"{device.device_serial_number}_{_datapoint_unique_suffix(datapoint_id)}"
        self.entity_id = generate_entity_id("sensor.{}", self._attr_unique_id, None, coordinator.hass)

    @property
    def native_value(self):
        """Return the raw datapoint value."""
        return _coerce_datapoint_state(_get_datapoint_properties(self.device).get(self._attr_sensor_id))

    @property
    def extra_state_attributes(self):
        """Expose metadata for raw Smart RO datapoints."""
        value = _get_datapoint_properties(self.device).get(self._attr_sensor_id)
        attributes = {
            "datapoint_id": self._attr_sensor_id,
            "datapoint_type": type(value).__name__,
        }
        if _coerce_datapoint_state(value) is None and value is not None:
            attributes["raw_value_preview"] = str(value)[:255]
        return attributes

    @property
    def name(self) -> str | None:
        """Define name as description. This shows in the Sensor Name column of entities."""
        return self._attr_description

    @property
    def unique_id(self) -> str | None:
        """Suggest the unique id of the entity. User never sees these."""
        return self._attr_unique_id

    @property
    def icon(self) -> str | None:
        """Define the icon."""
        return self._attr_icon


#class SoftenerSensor(CulliganWaterSoftenerEntity):
class SoftenerSensor(CulliganBaseEntity, SensorEntity):
    """Generic sensor template for water softener"""

    # in entity_platform, deciding entity_id:
    #   if entity_id is defined, make that the suggested_entity_id
    #   else if device and has_entity_name
    #       if use_device_name, then just use the devices name (e.g. all sensors named Softener)
    #       else, use device name + suggested_object_id
    #   else use suggested_object_id
    #   suggested_object_id is config_entry id or device default name ... generates numbers if name is the same

    # default ... sensor name is the property name alone (similar to specifying has_entity_name = True and use_device_name = False)
    has_entity_name = True  # sensor name is Softener property name ... because device exists by default
    use_device_name = False # sensor name is property name ... because device name is turned off by this flag

    # should_poll should be provided by the UpdateCoordinator

    def __init__(
        self,
        coordinator: CulliganUpdateCoordinator,
        # config_entry: ConfigEntry,
        device: Device | CulliganIoTDevice,
        sensor_id: str,
        description: str,
        unit_of_measurement: str | None,
        icon: str,
        device_class: SensorDeviceClass,
        state_class: SensorStateClass | None,
        suggested_unit_of_measurement: str | None = None,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, device)

        LOGGER.debug(f"Init for {description}")

        self._attr_description                      = description
        self._attr_device_class: SensorDeviceClass  = device_class
        self._attr_icon                             = icon
        self._attr_native_unit_of_measurement       = unit_of_measurement
        self._attr_state_class:  SensorStateClass   = state_class
        if suggested_unit_of_measurement is not None:
            self._attr_suggested_unit_of_measurement = suggested_unit_of_measurement

        self._attr_unique_id                        = device._device_serial_number + "_" + sensor_id
        self.entity_id                              = generate_entity_id("sensor.{}", self._attr_unique_id, None, coordinator.hass)

        if self.io_culligan:
            self._attr_sensor_id                    = PROPERTY_VALUE_MAP[sensor_id]   # this is the mapped Culligan sensor data value
        else:
            self._attr_sensor_id                    = sensor_id             # this is the ayla property map key to get sensor data value

    @property
    def sensor_id(self):
        """Return the property key needed to get values"""
        return self._attr_sensor_id

    @property
    def native_value(self) -> int | str | float | None:
        """Using devices stored property map, get the value from the dictionary"""
        SENSOR_ID             = self.sensor_id
        if self.io_culligan:
            #BYPASS_PROPERTY   = PROPERTY_VALUE_MAP["actual_state_dealer_bypass"]
            BYPASS_PROPERTY   = PROPERTY_VALUE_MAP["standard_bypass"]
            VAC_MODE_PROPERTY = PROPERTY_VALUE_MAP["vacation_mode"]
            LOGGER.debug(f"self is CULLIGAN")
        else:
            #BYPASS_PROPERTY   = "actual_state_dealer_bypass"
            BYPASS_PROPERTY   = "standard_bypass"
            VAC_MODE_PROPERTY = "vacation_mode"
            LOGGER.debug(f"self is AYLA")
        VALVE_BYPASS_TIME     = "time_rem_in_position"

        if SENSOR_ID in ["status","unit_status_1","unit_status_tank_1"]:
            vacation          = self.device.get_property_value(VAC_MODE_PROPERTY)
            bypass            = self.device.get_property_value(BYPASS_PROPERTY)
            bypass_time       = self.device.get_property_value(VALVE_BYPASS_TIME)
            LOGGER.debug(f"For {SENSOR_ID} got: vac: {vacation} and bypass: {bypass} else: softening")
            if vacation == 1 or vacation == 255:
                state = "Vacation"
                self._attr_icon = "mdi:airplane"
            elif bypass in (True,1,2,3,4,5,6) or bypass_time > 0:
                state = "Bypass"
                self._attr_icon = "mdi:water-off"
            else:
                state = "Softening"
                self._attr_icon = "mdi:water"
            return state
        elif SENSOR_ID == "current_flow_rate":
            # need to divide by 10 to get current flow rate
            LOGGER.debug(f"Attempting to get property value for: {SENSOR_ID} of len {len(SENSOR_ID)}")
            flow_rate = self.device.get_property_value(SENSOR_ID)
            LOGGER.debug(f"For {SENSOR_ID} Got {flow_rate}")
            if flow_rate:
                flow_rate = int(flow_rate)
                if flow_rate == 0:
                    return float(flow_rate)
                else:
                    return float(flow_rate / 10)
            else:
                # LOGGER.debug("UNABLE TO GET FLOW_RATE")
                return 0
        elif self._attr_device_class == SensorDeviceClass.TIMESTAMP:
            # device reports datetimes as local-time strings; HA requires aware datetime objects
            return _parse_device_datetime(self.device.get_property_value(SENSOR_ID))
        elif self._attr_device_class == SensorDeviceClass.DATE:
            parsed = _parse_device_datetime(self.device.get_property_value(SENSOR_ID))
            return parsed.date() if parsed else None
        else:
            value = self.device.get_property_value(SENSOR_ID)
            LOGGER.debug(f"For {SENSOR_ID} got: {value}")
            if SENSOR_ID in {PROPERTY_VALUE_MAP["error_flags"], "error_flags"}:
                return _error_flags_state(value)
            return value

    @property
    def extra_state_attributes(self) -> dict | None:
        """Expose the full historical error flags without putting them in the state."""
        if self.sensor_id not in {PROPERTY_VALUE_MAP["error_flags"], "error_flags"}:
            return None
        return {"error_flags": self.device.get_property_value(self.sensor_id)}

    @property
    def icon(self) -> str | None:
        """Define the icon"""
        return self._attr_icon

    @property
    def device_class(self) -> SensorDeviceClass | None:
        """Define the device class"""
        return self._attr_device_class
    
    @property
    def state_class(self) -> SensorStateClass | None:
        """Define the state class"""
        return self._attr_state_class

    @property
    def name(self) -> str | None:
        """Define name as description. This shows in the Sensor Name column of entities."""
        return f"{self._attr_description}"
    
    @property
    def unique_id(self) -> str | None:
        """Suggest the unique id of the entity. User never sees these."""
        return f"{self._attr_unique_id}"