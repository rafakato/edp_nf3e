import logging
import voluptuous as vol
import homeassistant.helpers.config_validation as cv
import defusedxml.ElementTree as ET

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResult

from .const import (
    DOMAIN,
    CONF_IMAP_SERVER,
    CONF_EMAIL,
    CONF_PASSWORD,
    CONF_FOLDER,
    CONF_REMETENTE,
    CONF_ASSUNTO,
    CONF_UCS,
    CONF_EXTRA_UC,
    DEFAULT_FOLDER,
    DEFAULT_REMETENTE,
    DEFAULT_DAYS,
)
from .util import (
    connect_imap,
    list_imap_folders,
    search_recent_emails,
    extract_xml_from_email,
)

_LOGGER = logging.getLogger(__name__)

# Campos apenas do formulário (não são gravados na entry): seleção de pasta
# vinda da lista IMAP e entrada manual alternativa. A pasta final fica em
# CONF_FOLDER, como no fluxo de configuração atual.
CONF_FOLDER_SELECT = "folder_select"
CONF_FOLDER_CUSTOM = "folder_custom"


class EdpNf3eConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Fluxo de configuração da integração EDP NF3e."""

    VERSION = 2

    def __init__(self):
        self.imap_server = None
        self.email = None
        self.password = None
        self.folder = None
        self.remetente = None
        self.assunto = None
        self.detected_ucs = []
        self.folder_options = [DEFAULT_FOLDER]

    # ---------------------------------------------------------
    # PASSO 1 — Credenciais IMAP (valida a conexão antes de continuar)
    # ---------------------------------------------------------
    async def async_step_user(self, user_input=None) -> FlowResult:
        errors = {}

        if user_input is not None:
            self.imap_server = user_input[CONF_IMAP_SERVER]
            self.email = user_input[CONF_EMAIL]
            self.password = user_input[CONF_PASSWORD]

            # Validação da conexão: falha aqui → volta para este passo com
            # erro, sem pedir filtros/UCs.
            try:
                mail = await self.hass.async_add_executor_job(
                    connect_imap,
                    self.imap_server,
                    self.email,
                    self.password,
                    DEFAULT_FOLDER,
                )
                mail.logout()
            except Exception as e:
                _LOGGER.error("Falha ao validar credenciais IMAP: %s", e)
                errors["base"] = "imap_error"
            else:
                return await self.async_step_filters()

        schema = vol.Schema(
            {
                vol.Required(CONF_IMAP_SERVER): str,
                vol.Required(CONF_EMAIL): str,
                vol.Required(CONF_PASSWORD): str,
            }
        )

        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    # ---------------------------------------------------------
    # PASSO 2 (intermediário) — Pasta, remetente e assunto
    # A pasta é carregada do servidor IMAP; a entrada manual continua
    # opcional (custom tem prioridade sobre a seleção).
    # ---------------------------------------------------------
    async def async_step_filters(self, user_input=None) -> FlowResult:
        errors = {}

        if user_input is not None:
            custom = (user_input.get(CONF_FOLDER_CUSTOM) or "").strip()
            selected = user_input.get(CONF_FOLDER_SELECT) or []

            self.folder = custom or (selected[0] if selected else DEFAULT_FOLDER)
            self.remetente = (user_input.get(CONF_REMETENTE) or "").strip()
            self.assunto = (user_input.get(CONF_ASSUNTO) or "").strip() or None

            _LOGGER.info(
                "Filtros definidos — pasta: %s | remetente: %s | assunto: %s",
                self.folder,
                self.remetente or "(sem filtro)",
                self.assunto or "(sem filtro)",
            )

            ok = await self._async_detect_ucs()

            if not ok:
                errors["base"] = "imap_error"
                return self.async_show_form(
                    step_id="filters",
                    data_schema=self._build_filters_schema(self.folder_options),
                    errors=errors,
                )

            _LOGGER.info("UCs detectadas com os filtros atuais: %d", len(self.detected_ucs))
            return await self.async_step_select_ucs()

        folders = await self._async_list_folders()
        return self.async_show_form(
            step_id="filters",
            data_schema=self._build_filters_schema(folders),
            errors=errors,
        )

    async def _async_list_folders(self):
        """Carrega as pastas reais do servidor IMAP (com fallback seguro)."""
        try:
            mail = await self.hass.async_add_executor_job(
                connect_imap,
                self.imap_server,
                self.email,
                self.password,
                DEFAULT_FOLDER,
            )
            folders = await self.hass.async_add_executor_job(list_imap_folders, mail)
            mail.logout()
        except Exception as e:
            _LOGGER.error("Erro ao listar pastas IMAP: %s", e)
            folders = []

        if DEFAULT_FOLDER not in folders:
            folders.append(DEFAULT_FOLDER)

        self.folder_options = folders
        return folders

    def _build_filters_schema(self, folders):
        """Schema do formulário de filtros; seleção de pasta + entrada manual."""
        return vol.Schema(
            {
                vol.Optional(CONF_FOLDER_SELECT, default=[]): cv.multi_select(folders),
                vol.Optional(CONF_FOLDER_CUSTOM): str,
                vol.Optional(CONF_REMETENTE, default=DEFAULT_REMETENTE): str,
                vol.Optional(CONF_ASSUNTO, default=""): str,
            }
        )

    # ---------------------------------------------------------
    # Detecta automaticamente as UCs (CORRIGIDO)
    # ---------------------------------------------------------
    async def _async_detect_ucs(self) -> bool:
        _LOGGER.info("Testando IMAP e detectando UCs…")

        try:
            mail = await self.hass.async_add_executor_job(
                connect_imap,
                self.imap_server,
                self.email,
                self.password,
                self.folder,
            )
        except Exception as e:
            _LOGGER.error("Erro IMAP: %s", e)
            return False

        try:
            email_ids = await self.hass.async_add_executor_job(
                search_recent_emails,
                mail,
                self.remetente,
                DEFAULT_DAYS,
                self.assunto,
            )

            ucs = set()

            for email_id in reversed(email_ids):
                xml_text = await self.hass.async_add_executor_job(
                    extract_xml_from_email, mail, email_id
                )
                if not xml_text:
                    continue

                # -------------------------------
                # CORREÇÃO: leitura com namespace
                # -------------------------------
                try:
                    root = ET.fromstring(xml_text)
                    ns = {"n": "http://www.portalfiscal.inf.br/nf3e"}

                    id_acesso = root.find(".//n:idAcesso", ns)

                    if id_acesso is not None and id_acesso.text:
                        uc = id_acesso.text.strip()
                        if uc.isdigit():
                            ucs.add(uc)
                            _LOGGER.info("UC detectada automaticamente: %s", uc)

                except Exception as e:
                    _LOGGER.error("Erro ao processar XML para detectar UC: %s", e)

            self.detected_ucs = sorted(list(ucs))
            _LOGGER.info("UCs detectadas: %s", self.detected_ucs)
            return True

        finally:
            try:
                mail.logout()
            except:
                pass

    # ---------------------------------------------------------
    # PASSO 2 — Seleção das UCs
    # ---------------------------------------------------------
    async def async_step_select_ucs(self, user_input=None) -> FlowResult:
        errors = {}

        if user_input is not None:
            selected = user_input.get(CONF_UCS, [])
            extra = user_input.get(CONF_EXTRA_UC)

            if extra:
                if extra.isdigit():
                    selected.append(extra)
                else:
                    errors["base"] = "invalid_uc"

            selected = sorted(list(set(selected)))

            if not selected:
                errors["base"] = "no_uc_selected"
            else:
                await self.async_set_unique_id(self.email)
                self._abort_if_unique_id_configured()

                return self.async_create_entry(
                    title=f"EDP NF3e ({self.email})",
                    data={
                        CONF_IMAP_SERVER: self.imap_server,
                        CONF_EMAIL: self.email,
                        CONF_PASSWORD: self.password,
                        CONF_FOLDER: self.folder,
                        CONF_REMETENTE: self.remetente,
                        CONF_ASSUNTO: self.assunto or "",
                        CONF_UCS: selected,
                    },
                )

        schema = vol.Schema(
            {
                vol.Optional(CONF_UCS, default=self.detected_ucs): cv.multi_select(self.detected_ucs),
                vol.Optional(CONF_EXTRA_UC): str,
            }
        )

        return self.async_show_form(
            step_id="select_ucs",
            data_schema=schema,
            errors=errors,
        )

    # -----------------------------------------------------
    # Fluxo de opções — precisa ser um método da classe:
    # o core do HA só chama async_get_options_flow quando
    # ele está sobrescrito em ConfigFlow (não no módulo).
    # Tem que ser SÍNCRONO: o OptionsFlowManager chama
    # handler.async_get_options_flow(entry) sem await — se for
    # `async def`, devolve uma coroutine em vez do fluxo e a
    # UI responde 500 "Config flow could not be loaded".
    # -----------------------------------------------------
    @staticmethod
    def async_get_options_flow(config_entry):
        return EdpNf3eOptionsFlow(config_entry)


# ---------------------------------------------------------
# FLUXO DE OPÇÕES
# ---------------------------------------------------------
class EdpNf3eOptionsFlow(config_entries.OptionsFlow):
    """Fluxo de opções da integração."""

    def __init__(self, entry):
        self.entry = entry
        # Visão mesclada: options sobrescrevem data. O formulário precisa ler
        # daqui — caso contrário, ao reabrir ele mostra os valores originais
        # de data em vez do que o usuário salvou (bug "sempre restaura").
        self._merged = {**entry.data, **entry.options}

    async def _async_folder_options(self):
        """Opções do dropdown de pasta: lista IMAP ao vivo ∪ pasta atual.

        A pasta atual é sempre incluída (mesmo se sumiu do servidor), para o
        default do select ser válido. Falha no IMAP → só a pasta atual.
        """
        current = self._merged.get(CONF_FOLDER) or DEFAULT_FOLDER
        folders = []

        try:
            mail = await self.hass.async_add_executor_job(
                connect_imap,
                self.entry.data["imap_server"],
                self.entry.data["email"],
                self.entry.data["password"],
                DEFAULT_FOLDER,
            )
            folders = await self.hass.async_add_executor_job(list_imap_folders, mail)
            mail.logout()
        except Exception as e:
            _LOGGER.warning("Não foi possível listar pastas no fluxo de opções: %s", e)

        if current not in folders:
            folders.append(current)

        return sorted(set(folders))

    async def async_step_init(self, user_input=None) -> FlowResult:
        errors = {}

        if user_input is not None:
            ucs = user_input.get(CONF_UCS, [])
            extra = user_input.get(CONF_EXTRA_UC)

            if extra:
                if extra.isdigit():
                    ucs.append(extra)
                else:
                    errors["base"] = "invalid_uc"

            ucs = sorted(list(set(ucs)))

            if not ucs:
                errors["base"] = "no_uc_selected"
            else:
                # Entrada manual (custom) tem prioridade sobre o dropdown;
                # ambos vazios → DEFAULT_FOLDER.
                custom = (user_input.get(CONF_FOLDER) or "").strip()
                selected = user_input.get(CONF_FOLDER_SELECT) or ""
                folder = custom or selected or DEFAULT_FOLDER

                remetente = (user_input.get(CONF_REMETENTE) or "").strip()
                assunto = (user_input.get(CONF_ASSUNTO) or "").strip() or ""

                return self.async_create_entry(
                    title="",
                    data={
                        CONF_FOLDER: folder,
                        CONF_REMETENTE: remetente,
                        CONF_ASSUNTO: assunto,
                        CONF_UCS: ucs,
                    },
                )

        current = self._merged.get(CONF_FOLDER) or DEFAULT_FOLDER
        folder_options = await self._async_folder_options()

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_FOLDER_SELECT, default=current if current in folder_options else None
                ): cv.select(folder_options),
                vol.Optional(CONF_FOLDER, default=""): str,
                vol.Optional(CONF_REMETENTE, default=self._merged.get(CONF_REMETENTE)): str,
                vol.Optional(CONF_ASSUNTO, default=self._merged.get(CONF_ASSUNTO, "")): str,
                vol.Optional(CONF_UCS, default=self._merged.get(CONF_UCS)): cv.multi_select(
                    self._merged.get(CONF_UCS)
                ),
                vol.Optional(CONF_EXTRA_UC): str,
            }
        )

        return self.async_show_form(step_id="init", data_schema=schema, errors=errors)