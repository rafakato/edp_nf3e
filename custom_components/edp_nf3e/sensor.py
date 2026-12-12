import logging

from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SENSOR_TYPES, STORED_INVOICE_SENSORS

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]

    entities = []

    # Visão mesclada: options (editados pelo formulário de opções)
    # sobrescrevem data. UCs podem mudar via opções — o update listener em
    # __init__.py recarrega a entry quando isso acontece.
    ucs = {**entry.data, **entry.options}.get("ucs") or entry.data["ucs"]

    for uc in ucs:
        for key, (name, unit, device_class, state_class) in SENSOR_TYPES.items():
            entities.append(
                EdpNf3eSensor(coordinator, uc, key, name, unit, device_class, state_class)
            )

    async_add_entities(entities)


class EdpNf3eSensor(CoordinatorEntity, SensorEntity):
    """Sensor individual da NF3e."""

    def __init__(self, coordinator, uc, key, name, unit, device_class=None, state_class=None):
        super().__init__(coordinator)
        self.uc = uc
        self.key = key
        self._attr_name = f"EDP NF3e {uc} {name}"
        self._attr_unique_id = f"edp_nf3e_{uc}_{key}"
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        self._attr_state_class = state_class

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, f"edp_nf3e_{self.uc}")},
            "name": f"EDP NF3e {self.uc}",
            "manufacturer": "EDP",
            "model": "NF3e",
        }

    @property
    def native_value(self):
        # Sensores derivados do arquivo local (índice por UC): o valor vem de
        # coordinator.invoice_index, não da última sincronização — persistem
        # entre reinícios e sobrevivem a falhas de IMAP.
        if self.key in STORED_INVOICE_SENSORS:
            index = (self.coordinator.invoice_index or {}).get(self.uc)
            if not index:
                return None
            return index.get(STORED_INVOICE_SENSORS[self.key])

        data = self.coordinator.data.get(self.uc)

        if not data:
            return None

        value = data.get(self.key)

        if isinstance(value, str):
            return value

        try:
            return round(float(value), 4)
        except:
            return value

    @property
    def extra_state_attributes(self):
        data = self.coordinator.data.get(self.uc)
        if not data:
            return {}

        return {
            "uc": self.uc,
            "ultima_atualizacao": self.coordinator.last_update_success,
        }