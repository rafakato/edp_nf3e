import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([EdpNf3eScanButton(coordinator)])


class EdpNf3eScanButton(CoordinatorEntity, ButtonEntity):
    """Botão que dispara uma sincronização IMAP imediata.

    O HA não tem barra de progresso nativa para botões: o progresso ao vivo
    vai para os logs (ver coordinator.py) e este botão expõe como atributos o
    resultado do último scan (quando rodou, quantos e-mails achou, desfecho
    por UC, erro e duração).
    """

    _attr_name = "EDP NF3e Scan Now"
    _attr_icon = "mdi:email-fast-outline"

    def __init__(self, coordinator):
        super().__init__(coordinator)
        self._attr_unique_id = f"edp_nf3e_{coordinator.entry.entry_id}_scan"

    @property
    def device_info(self):
        # Dispositivo próprio: sem isto o botão fica órfão e não aparece em
        # nenhum cartão de dispositivo na UI (só no painel "Entidades").
        return {
            "identifiers": {(DOMAIN, f"edp_nf3e_scan_{self.coordinator.entry.entry_id}")},
            "name": "EDP NF3e Scan",
            "manufacturer": "EDP",
            "model": "NF3e",
        }

    async def async_press(self) -> None:
        _LOGGER.info("Botão de scan acionado — solicitando atualização imediata")
        await self.coordinator.async_request_refresh()

    @property
    def extra_state_attributes(self):
        record = self.coordinator.last_scan or {}
        return {
            "last_scan_at": record.get("started_at"),
            "emails_found": record.get("emails_found"),
            "ucs": dict(record.get("ucs") or {}),
            "last_error": record.get("error"),
            "duration_s": record.get("duration_s"),
        }