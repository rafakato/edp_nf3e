import logging
from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry

from .const import DOMAIN
from .coordinator import EdpNf3eCoordinator

_LOGGER = logging.getLogger(__name__)


async def _async_handle_options_update(hass, entry):
    """Recarrega a entry quando as opções mudam.

    Sem isto, o coordinator e os sensores continuariam usando os valores
    gravados no setup (entry.data) mesmo depois de o usuário salvar novas
    opções — folder/remetente/assunto/ucs só valem após um reload.
    """
    _LOGGER.info("Opções alteradas — recarregando %s", entry.entry_id)
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Configura a integração EDP NF3e."""

    # Aplica mudanças de opções imediatamente (ver _async_handle_options_update).
    entry.async_on_unload(entry.add_update_listener(_async_handle_options_update))

    coordinator = EdpNf3eCoordinator(hass, entry)

    # Primeira atualização obrigatória
    await coordinator.async_config_entry_first_refresh()

    # Salva o coordinator corretamente
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN][entry.entry_id] = coordinator

    # NOVO MÉTODO — compatível com HA 2023–2026
    await hass.config_entries.async_forward_entry_setups(entry, ["sensor", "button"])

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Desinstala a integração."""
    unload_ok = await hass.config_entries.async_unload_platforms(
        entry, ["sensor", "button"]
    )

    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id, None)

    return unload_ok