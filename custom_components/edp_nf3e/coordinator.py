import logging
import time
import defusedxml.ElementTree as ET

from datetime import datetime, timedelta
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DEFAULT_FOLDER, DOMAIN
from .util import connect_imap, search_recent_emails, extract_xml_from_email

_LOGGER = logging.getLogger(__name__)


class EdpNf3eCoordinator(DataUpdateCoordinator):
    """Coordinator responsável por buscar e processar NF3e."""

    def __init__(self, hass, entry):
        super().__init__(
            hass,
            _LOGGER,
            name="EDP NF3e Coordinator",
            update_interval=timedelta(hours=6),
        )

        self.entry = entry
        # Visão mesclada: options (editados pelo formulário de opções)
        # sobrescrevem data (gravado no setup). Credenciais só existem em
        # data — o formulário de opções não as edita.
        merged = {**entry.data, **entry.options}

        self.imap_server = entry.data["imap_server"]
        self.email = entry.data["email"]
        self.password = entry.data["password"]
        # Filtros opcionais: pasta vazia → INBOX; remetente vazio → sem
        # filtro de FROM (combinações livres com assunto).
        self.folder = merged.get("folder") or DEFAULT_FOLDER
        self.remetente = merged.get("remetente") or None
        self.assunto = merged.get("assunto") or None
        self.ucs = merged["ucs"]

        # Registro do último scan — exposto como atributos do botão de scan.
        self.last_scan = {
            "started_at": None,
            "emails_found": 0,
            "ucs": {},
            "error": None,
            "duration_s": None,
        }

    # ---------------------------------------------------------
    # Atualização principal
    # ---------------------------------------------------------
    async def _async_update_data(self):
        data = {}
        started_at = datetime.now()
        t0 = time.monotonic()

        self.last_scan = {
            "started_at": started_at.isoformat(),
            "emails_found": 0,
            "ucs": {},
            "error": None,
            "duration_s": None,
        }

        _LOGGER.info(
            "Iniciando sincronização — pasta: %s | remetente: %s | assunto: %s",
            self.folder,
            self.remetente or "(sem filtro)",
            self.assunto or "(sem filtro)",
        )

        try:
            mail = await self.hass.async_add_executor_job(
                connect_imap,
                self.imap_server,
                self.email,
                self.password,
                self.folder,
            )
        except Exception as e:
            _LOGGER.error("Erro ao conectar IMAP: %s", e)
            self.last_scan["error"] = str(e)
            self.last_scan["duration_s"] = round(time.monotonic() - t0, 2)
            return {uc: None for uc in self.ucs}

        try:
            email_ids = await self.hass.async_add_executor_job(
                search_recent_emails,
                mail,
                self.remetente,
                40,
                self.assunto,
            )
            self.last_scan["emails_found"] = len(email_ids)

            for uc in self.ucs:
                data[uc] = await self._async_process_uc(mail, email_ids, uc)

                if data[uc]:
                    self.last_scan["ucs"][uc] = "ok"
                    _LOGGER.info("UC %s: fatura atualizada", uc)
                else:
                    self.last_scan["ucs"][uc] = "sem_fatura"
                    _LOGGER.info("UC %s: nenhuma fatura nova no período", uc)

            return data

        except Exception as e:
            _LOGGER.error("Erro durante a sincronização IMAP: %s", e)
            self.last_scan["error"] = str(e)
            return {uc: None for uc in self.ucs}

        finally:
            try:
                mail.logout()
            except:
                pass

            duration_s = round(time.monotonic() - t0, 2)
            self.last_scan["duration_s"] = duration_s
            _LOGGER.info(
                "Sincronização concluída em %.2fs — e-mails encontrados: %d | UCs ok: %d/%d%s",
                duration_s,
                self.last_scan["emails_found"],
                sum(1 for v in self.last_scan["ucs"].values() if v == "ok"),
                len(self.ucs),
                f" | erro: {self.last_scan['error']}" if self.last_scan["error"] else "",
            )

    # ---------------------------------------------------------
    # Processa uma UC específica
    # ---------------------------------------------------------
    async def _async_process_uc(self, mail, email_ids, uc):
        for email_id in reversed(email_ids):
            xml_text = await self.hass.async_add_executor_job(
                extract_xml_from_email, mail, email_id
            )

            if not xml_text:
                continue

            try:
                root = ET.fromstring(xml_text)
                ns = {"n": "http://www.portalfiscal.inf.br/nf3e"}

                id_acesso = root.find(".//n:idAcesso", ns)
                if id_acesso is None or id_acesso.text.strip() != uc:
                    continue

                dados = self._parse_nf3e(root, ns)
                if dados is None:
                    continue

                # Validação de sanidade do valor total da fatura: descarta
                # XMLs corrompidos ou inesperados em vez de publicar valores
                # absurdos nos sensores.
                valor_total = dados.get("valor_total")
                if valor_total is not None and not (0 < valor_total < 100_000):
                    _LOGGER.warning(
                        "Valor total fora do intervalo esperado (%s) para a UC %s; ignorando o e-mail %s.",
                        valor_total,
                        uc,
                        email_id,
                    )
                    continue

                return dados

            except Exception as e:
                _LOGGER.error("Erro ao processar XML: %s", e)

        return None

    # ---------------------------------------------------------
    # Parser completo da NF3e
    # ---------------------------------------------------------
    def _parse_nf3e(self, root, ns):
        try:
            dados = {}

            # Datas
            dados["ultima_leitura"] = self._get(root, ".//n:dMedAnt", ns)
            dados["proxima_leitura"] = self._get(root, ".//n:dProxLeitura", ns)
            dados["data_vencimento"] = self._get(root, ".//n:dVencFat", ns)

            # Energia
            dados["energia_consumida"] = float(self._get(root, ".//n:qFaturada", ns, item="CONSUMO"))
            dados["energia_injetada"] = float(self._get(root, ".//n:qFaturada", ns, item="INJETADA"))

            # Tarifas reais (vItem)
            dados["consumo_tusd"] = float(self._get(root, ".//n:vItem", ns, item="CONSUMO TUSD"))
            dados["consumo_te"] = float(self._get(root, ".//n:vItem", ns, item="CONSUMO TE"))
            dados["injetada_tusd"] = float(self._get(root, ".//n:vItem", ns, item="INJETADA|TUSD"))
            dados["injetada_te"] = float(self._get(root, ".//n:vItem", ns, item="INJETADA|TE"))

            # Tarifas totais
            dados["tarifa_consumo"] = dados["consumo_tusd"] + dados["consumo_te"]
            dados["tarifa_geracao"] = dados["injetada_tusd"] + dados["injetada_te"]

            # Valores
            dados["valor_consumo"] = dados["energia_consumida"] * dados["tarifa_consumo"]
            dados["valor_geracao"] = dados["energia_injetada"] * dados["tarifa_geracao"]

            dados["te_tusd_total"] = dados["valor_consumo"] + dados["valor_geracao"]

            dados["iluminacao_publica"] = float(self._get(root, ".//n:vItem", ns, item="ILUMINAÇÃO"))
            dados["compensacoes"] = float(self._get(root, ".//n:vItem", ns, item="COMPENSAÇÕES"))

            dados["valor_total"] = float(self._get(root, ".//n:vNF", ns))

            # Créditos GD
            dados["saldo_credito_anterior"] = float(self._get(root, ".//n:vSaldAnt", ns))
            dados["credito_expirado"] = float(self._get(root, ".//n:vCredExpirado", ns))
            dados["saldo_credito_atual"] = float(self._get(root, ".//n:vSaldAtual", ns))

            return dados

        except Exception as e:
            _LOGGER.error("Erro no parser NF3e: %s", e)
            return None

    # ---------------------------------------------------------
    # Helper para extrair valores
    # ---------------------------------------------------------
    def _get(self, root, path, ns, item=None):
        if item:
            for det in root.findall(".//n:det", ns):
                xprod = det.find(".//n:xProd", ns)
                if xprod is None:
                    continue

                texto = xprod.text.upper()

                # Critérios múltiplos (robusto)
                ok = True
                for termo in item.upper().split("|"):
                    if termo.strip() not in texto:
                        ok = False
                        break

                if ok:
                    val = det.find(path, ns)
                    if val is not None:
                        return val.text

            return "0"

        node = root.find(path, ns)
        return node.text if node is not None else "0"