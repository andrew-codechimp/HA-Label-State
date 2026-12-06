"""Binary sensor platform for label_state."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_NAME,
    CONF_UNIQUE_ID,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    label_registry as lr,
)
from homeassistant.helpers.entity_platform import (
    AddConfigEntryEntitiesCallback,
    AddEntitiesCallback,
)
from homeassistant.helpers.entity_registry import EVENT_ENTITY_REGISTRY_UPDATED
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.label_registry import EVENT_LABEL_REGISTRY_UPDATED
from homeassistant.helpers.typing import ConfigType, DiscoveryInfoType

from .const import (
    ATTR_ENTITIES,
    ATTR_ENTITY_NAMES,
    ATTR_LABEL_NAME,
    CONF_LABEL,
    CONF_STATE_LOWER_LIMIT,
    CONF_STATE_NOT,
    CONF_STATE_TO,
    CONF_STATE_TYPE,
    CONF_STATE_UPPER_LIMIT,
    LOGGER,
    StateTypes,
)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Initialize label state config entry."""

    name: str | None = config_entry.options.get(CONF_NAME)
    label: str = config_entry.options[CONF_LABEL]
    state_type: str = config_entry.options[CONF_STATE_TYPE]
    state_to: str | None = config_entry.options.get(CONF_STATE_TO)
    state_not: str | None = config_entry.options.get(CONF_STATE_NOT)
    state_lower_limit: float | None = config_entry.options.get(CONF_STATE_LOWER_LIMIT)
    state_upper_limit: float | None = config_entry.options.get(CONF_STATE_UPPER_LIMIT)
    unique_id = config_entry.entry_id

    async_add_entities(
        [
            LabelStateBinarySensor(
                hass,
                label,
                name,
                state_type,
                state_to,
                state_not,
                state_lower_limit,
                state_upper_limit,
                unique_id,
            )
        ]
    )


async def async_setup_platform(
    hass: HomeAssistant,
    config: ConfigType,
    async_add_entities: AddEntitiesCallback,
    discovery_info: DiscoveryInfoType | None = None,
) -> None:
    """Set up the label state sensor."""
    label: str = config[CONF_LABEL]
    name: str | None = config.get(CONF_NAME)
    state_type: str = config[CONF_STATE_TYPE]
    state_to: str | None = config.get(CONF_STATE_TO)
    state_not: str | None = config.get(CONF_STATE_NOT)
    state_lower_limit: float | None = config.get(CONF_STATE_LOWER_LIMIT)
    state_upper_limit: float | None = config.get(CONF_STATE_UPPER_LIMIT)
    unique_id = config.get(CONF_UNIQUE_ID)

    async_add_entities(
        [
            LabelStateBinarySensor(
                hass,
                label,
                name,
                state_type,
                state_to,
                state_not,
                state_lower_limit,
                state_upper_limit,
                unique_id,
            )
        ]
    )


class LabelStateBinarySensor(BinarySensorEntity):
    """Representation of a Label State sensor."""

    _attr_icon = "mdi:label"
    _attr_should_poll = False

    _label_name: str = ""

    def __init__(
        self,
        hass: HomeAssistant,
        label: str,
        name: str | None,
        state_type: str,
        state_to: str | None,
        state_not: str | None,
        state_lower_limit: float | None,
        state_upper_limit: float | None,
        unique_id: str | None,
    ) -> None:
        """Initialize the label state sensor."""
        self._attr_unique_id = unique_id
        self._label_id = label
        self._state_type = state_type
        self._state_to = state_to
        self._state_not = state_not
        self._state_lower_limit = state_lower_limit
        self._state_upper_limit = state_upper_limit
        self._attr_name = name

        self._state_dict: dict[str, str] = {}
        self._source_listeners: dict[str, CALLBACK_TYPE] = {}
        self._unit_of_measurement_mismatch = False

        self._attr_is_on = False
        self._attr_extra_state_attributes = {
            ATTR_ENTITIES: [],
            ATTR_ENTITY_NAMES: [],
            ATTR_LABEL_NAME: self._label_name,
        }
        self._unrecorded_attributes = frozenset(
            {ATTR_ENTITIES, ATTR_ENTITY_NAMES, ATTR_LABEL_NAME}
        )

    async def async_added_to_hass(self) -> None:
        """Handle added to Hass."""

        await super().async_added_to_hass()

        label_reg = lr.async_get(self.hass)
        label_entry = label_reg.async_get_label(self._label_id)
        if label_entry is not None:
            self._label_name = label_entry.name

        entity_registry = er.async_get(self.hass)
        self.async_on_remove(self._async_clear_sources)
        for entry in er.async_entries_for_label(entity_registry, self._label_id):
            self._async_track_source(entry)

        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_LABEL_REGISTRY_UPDATED,
                self._async_label_registry_modified,
            )
        )

        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_ENTITY_REGISTRY_UPDATED,
                self._async_entity_registry_modified,
            )
        )

        self._calc_state()
        self.async_write_ha_state()

    @callback
    def async_entity_id_changed(self, old_entity_id: str) -> None:
        """Opt in to in-place entity ID changes."""
        super().async_entity_id_changed(old_entity_id)

    @callback
    def _async_track_source(self, entry: er.RegistryEntry) -> None:
        """Subscribe to a source and cache its current state."""
        entity_id = entry.entity_id
        if (
            entity_id in self._source_listeners
            or entity_id == self.entity_id
            or (self.registry_entry is not None and entry.id == self.registry_entry.id)
        ):
            return

        self._source_listeners[entity_id] = async_track_state_change_event(
            self.hass, entity_id, self._async_state_listener
        )
        state = self.hass.states.get(entity_id)
        self._state_dict[entity_id] = (
            state.state if state is not None else STATE_UNKNOWN
        )

    @callback
    def _async_untrack_source(self, entity_id: str) -> None:
        """Remove a source subscription and its cached state."""
        if unsubscribe := self._source_listeners.pop(entity_id, None):
            unsubscribe()
        self._state_dict.pop(entity_id, None)

    @callback
    def _async_clear_sources(self) -> None:
        """Remove all source subscriptions when the helper is unloaded."""
        for unsubscribe in self._source_listeners.values():
            unsubscribe()
        self._source_listeners.clear()
        self._state_dict.clear()

    @callback
    def _async_label_registry_modified(
        self, event: Event[lr.EventLabelRegistryUpdatedData]
    ) -> None:
        """Handle label registry update."""
        data = event.data
        if data["label_id"] != self._label_id:
            return

        if data["action"] == "remove":
            self._attr_available = False
            self.async_write_ha_state()
            return

        # create or update, get the label, update the name
        label_reg = lr.async_get(self.hass)
        label_entry = label_reg.async_get_label(self._label_id)
        if label_entry is not None:
            self._label_name = label_entry.name

        self._attr_available = True
        self._calc_state()
        self.async_write_ha_state()

    @callback
    def _async_entity_registry_modified(
        self, event: Event[er.EventEntityRegistryUpdatedData]
    ) -> None:
        """Handle entity registry update."""
        data = event.data
        entity_id = data["entity_id"]
        if data["action"] == "remove":
            if entity_id not in self._source_listeners:
                return
            self._async_untrack_source(entity_id)
        elif data["action"] == "update":
            old_entity_id = data.get("old_entity_id")
            if old_entity_id is None and "labels" not in data["changes"]:
                return
            if old_entity_id is not None:
                self._async_untrack_source(old_entity_id)

            entry = er.async_get(self.hass).async_get(entity_id)
            if entry is not None and self._label_id in entry.labels:
                self._async_track_source(entry)
            else:
                self._async_untrack_source(entity_id)
        else:
            return

        self._calc_state()
        self.async_write_ha_state()

    @callback
    def _async_state_listener(self, event: Event[EventStateChangedData]) -> None:
        """Handle the sensor state changes."""
        entity_id = event.data["entity_id"]
        new_state = event.data["new_state"]

        LOGGER.debug("State changed for %s", entity_id)

        # Store the state string in a dictionary keyed by the entity_id
        self._state_dict[entity_id] = (
            new_state.state if new_state is not None else STATE_UNKNOWN
        )

        self._calc_state()
        self.async_write_ha_state()

    @callback
    def _calc_state(self) -> None:
        """Calculate the state."""

        state_is_on: bool | None = False
        entities_on: list[str] = []
        entity_names: list[str] = []

        entity_registry = er.async_get(self.hass)

        if self._state_type == StateTypes.STATE:
            for entity_id in self._state_dict.keys():
                # Check if the state still has the label
                entity_entry = entity_registry.async_get(entity_id)
                if entity_entry and self._label_id in entity_entry.labels:
                    entity_state = self._state_dict[entity_id]

                    if (
                        entity_state
                        and self._state_to
                        and entity_state.casefold() == self._state_to.casefold()
                    ):
                        state_is_on = True
                        entities_on.append(entity_id)
                        name = self._get_device_or_entity_name(entity_id)
                        entity_names.append(name)

        if self._state_type == StateTypes.NOT_STATE:
            for entity_id in self._state_dict.keys():
                # Check if the state still has the label
                entity_entry = entity_registry.async_get(entity_id)
                if entity_entry and self._label_id in entity_entry.labels:
                    entity_state = self._state_dict[entity_id]

                    if (
                        entity_state
                        and self._state_not
                        and entity_state.casefold() != self._state_not.casefold()
                    ):
                        state_is_on = True
                        entities_on.append(entity_id)
                        name = self._get_device_or_entity_name(entity_id)
                        entity_names.append(name)

        if self._state_type == StateTypes.NUMERIC_STATE:
            for entity_id in self._state_dict.keys():
                # Check if the state still has the label
                entity_entry = entity_registry.async_get(entity_id)
                if entity_entry and self._label_id in entity_entry.labels:
                    entity_state = self._state_dict[entity_id]

                    try:
                        if (
                            entity_state
                            and entity_state != STATE_UNKNOWN
                            and entity_state != STATE_UNAVAILABLE
                        ):
                            if (
                                self._state_lower_limit is not None
                                and self._state_upper_limit is not None
                            ):
                                if (
                                    float(entity_state) < self._state_lower_limit
                                    or float(entity_state) > self._state_upper_limit
                                ):
                                    state_is_on = True
                                    entities_on.append(entity_id)
                                    name = self._get_device_or_entity_name(entity_id)
                                    entity_names.append(name)

                                    LOGGER.debug(
                                        "State %s is below lower limit %s and above upper limit %s for %s",
                                        entity_state,
                                        self._state_lower_limit,
                                        self._state_upper_limit,
                                        entity_id,
                                    )
                            else:
                                if (
                                    self._state_lower_limit
                                    and float(entity_state) < self._state_lower_limit
                                ):
                                    state_is_on = True
                                    entities_on.append(entity_id)
                                    name = self._get_device_or_entity_name(entity_id)
                                    entity_names.append(name)

                                    LOGGER.debug(
                                        "State %s is below lower limit %s for %s",
                                        entity_state,
                                        self._state_lower_limit,
                                        entity_id,
                                    )

                                if (
                                    self._state_upper_limit
                                    and float(entity_state) > self._state_upper_limit
                                ):
                                    state_is_on = True
                                    entities_on.append(entity_id)
                                    name = self._get_device_or_entity_name(entity_id)
                                    entity_names.append(name)

                                    LOGGER.debug(
                                        "State %s is above upper limit %s for %s",
                                        entity_state,
                                        self._state_upper_limit,
                                        entity_id,
                                    )

                    except ValueError:
                        LOGGER.error(
                            "Unable to determine state. Only numerical states are supported"
                        )
                        state_is_on = None

        LOGGER.debug(
            "State is %s for %s",
            state_is_on,
            self.entity_id,
        )

        self._attr_is_on = state_is_on
        self._attr_extra_state_attributes[ATTR_ENTITIES] = entities_on
        self._attr_extra_state_attributes[ATTR_ENTITY_NAMES] = entity_names
        self._attr_extra_state_attributes[ATTR_LABEL_NAME] = self._label_name

    def _get_device_or_entity_name(
        self,
        entity_id: str,
    ) -> str:
        """Get the device or entity name."""
        entity_registry = er.async_get(self.hass)
        entity_entry = entity_registry.async_get(entity_id)
        if not entity_entry:
            return entity_id
        if entity_entry.device_id:
            device_registry = dr.async_get(self.hass)
            device_entry = device_registry.async_get(device_id=entity_entry.device_id)
            if device_entry is not None:
                return f"{device_entry.name_by_user or device_entry.name} ({entity_entry.name or entity_entry.original_name or entity_id})"
        return entity_entry.name or entity_entry.original_name or entity_id
