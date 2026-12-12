import hashlib
import json
import logging
import os
import re
import time
import defusedxml.ElementTree as ET

from datetime import datetime, timedelta
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DEFAULT_DAYS, DEFAULT_FOLDER, DOMAIN
from .util import connect_imap, search_recent_emails, extract_email_payloads

_LOGGER = logging.getLogger(__name__)

# Namespace da NF3e (repetido em vários pontos do parser e do backfill).
_NF3E_NS = {"n": "http://www.portalfiscal.inf.br/nf3e"}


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

        # Índice das faturas arquivadas em disco (edp_nf3e/<uc>/_index.json):
        # {"count": N, "consumo_kwh": X, "injetada_kwh": Y} por UC. Alimenta os
        # sensores derivados (Faturas Sincronizadas + acumulados de energia).
        self.invoice_index = {}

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

        # Carrega o índice local ANTES da conexão: se o IMAP falhar, os
        # sensores derivados ainda mostram o histórico já arquivado.
        try:
            self.invoice_index = await self.hass.async_add_executor_job(
                self._load_invoice_indexes
            )
        except Exception as e:
            _LOGGER.error("Erro ao carregar índice de faturas locais: %s", e)
            self.invoice_index = {}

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
            # Janela de sincronização igual à da detecção (DEFAULT_DAYS): o
            # objetivo é arquivar TODAS as faturas dos últimos 12 meses, não
            # só a mais recente por UC. Faturas já vistas são deduplicadas em
            # disco (nome = data de leitura), então varrer tudo é barato.
            email_ids = await self.hass.async_add_executor_job(
                search_recent_emails,
                mail,
                self.remetente,
                DEFAULT_DAYS,
                self.assunto,
            )
            self.last_scan["emails_found"] = len(email_ids)

            for uc in self.ucs:
                dados, novas = await self._async_process_uc(mail, email_ids, uc)
                data[uc] = dados

                if dados:
                    self.last_scan["ucs"][uc] = "ok"
                    _LOGGER.info(
                        "UC %s: fatura mais recente atualizada; %d nova(s) arquivada(s)",
                        uc,
                        novas,
                    )
                else:
                    self.last_scan["ucs"][uc] = "sem_fatura"
                    _LOGGER.info("UC %s: nenhuma fatura no período", uc)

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
        """Processa todos os e-mails de uma UC.

        Varre a lista inteira (mais recentes primeiro), arquiva cada fatura
        nova em disco e acumula o índice cumulativo. Retorna (dados da fatura
        MAIS RECENTE, nº de faturas novas arquivadas nesta varredura) — os
        sensores de corrente usam a mais recente; os acumulados vêm do índice.
        """
        latest = None
        archived_count = 0

        for email_id in reversed(email_ids):
            xml_text, pdf_bytes_list = await self.hass.async_add_executor_job(
                extract_email_payloads, mail, email_id
            )

            if not xml_text:
                continue

            try:
                root = ET.fromstring(xml_text)
                ns = _NF3E_NS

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

                # Arquivo local: grava XML (+ primeiro PDF, se houver) uma vez
                # por fatura e atualiza o índice cumulativo. A fatura é
                # identificada pela data de leitura (idAcesso == UC, então não
                # serve como nome único); arquivo já existente → não conta de
                # novo.
                stem = self._invoice_stem(dados.get("ultima_leitura"), xml_text)
                archived = await self.hass.async_add_executor_job(
                    self._archive_invoice, uc, stem, xml_text, pdf_bytes_list
                )

                if archived:
                    index = self.invoice_index.setdefault(
                        uc, {"count": 0, "consumo_kwh": 0.0, "injetada_kwh": 0.0}
                    )
                    index["count"] += 1
                    archived_count += 1
                    index["consumo_kwh"] = round(
                        index["consumo_kwh"] + (dados.get("energia_consumida") or 0), 2
                    )
                    index["injetada_kwh"] = round(
                        index["injetada_kwh"] + (dados.get("energia_injetada") or 0), 2
                    )
                    await self.hass.async_add_executor_job(
                        self._write_index, uc, index
                    )
                    _LOGGER.info(
                        "UC %s: fatura arquivada (%s.xml) — total arquivado: %d",
                        uc,
                        stem,
                        index["count"],
                    )

                # A varredura é da mais nova para a mais antiga; o primeiro
                # parse válido é a fatura corrente. As demais seguem para o
                # arquivo/índice sem substituir "latest".
                if latest is None:
                    latest = dados

            except Exception as e:
                _LOGGER.error("Erro ao processar XML: %s", e)

        return latest, archived_count

    # ---------------------------------------------------------
    # Arquivo local das faturas (edp_nf3e/<uc>/)
    # ---------------------------------------------------------
    def _invoice_stem(self, leitura_raw, xml_text):
        """Nome base do arquivo da fatura: data de leitura normalizada.

        Fallback para hash curto do XML quando a data não é reconhecível —
        garante nome único mesmo sem data legível.
        """
        raw = (leitura_raw or "").strip()
        for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
            except ValueError:
                pass

        digits = re.sub(r"\D", "", raw)[:8]
        if len(digits) == 8:
            return f"{digits[:4]}-{digits[4:6]}-{digits[6:]}"

        return hashlib.sha256(xml_text.encode("utf-8", errors="ignore")).hexdigest()[:12]

    def _archive_invoice(self, uc, stem, xml_text, pdf_bytes_list):
        """Grava <stem>.xml e o primeiro PDF. Retorna True se o XML era novo."""
        base = self.hass.config.path("edp_nf3e", uc)
        os.makedirs(base, exist_ok=True)

        xml_path = os.path.join(base, f"{stem}.xml")
        if os.path.exists(xml_path):
            _LOGGER.debug("Fatura já arquivada para a UC %s: %s", uc, stem)
            return False

        with open(xml_path, "w", encoding="utf-8") as fh:
            fh.write(xml_text)

        if pdf_bytes_list:
            pdf_path = os.path.join(base, f"{stem}.pdf")
            with open(pdf_path, "wb") as fh:
                fh.write(pdf_bytes_list[0])
            if len(pdf_bytes_list) > 1:
                _LOGGER.info(
                    "UC %s: %d PDF(s) no e-mail; arquivando apenas o primeiro.",
                    uc,
                    len(pdf_bytes_list),
                )

        return True

    def _write_index(self, uc, index):
        """Persiste o índice cumulativo da UC em _index.json."""
        path = os.path.join(self.hass.config.path("edp_nf3e", uc), "_index.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(index, fh)

    def _load_invoice_indexes(self):
        """Carrega o índice de todas as UCs; faz backfill varrendo os XMLs.

        Backfill acontece quando _index.json não existe ou está corrompido —
        é também o caminho de reset manual (apagar o arquivo e sincronizar).
        """
        indexes = {}
        base = self.hass.config.path("edp_nf3e")

        for uc in self.ucs:
            uc_dir = os.path.join(base, uc)
            index = None

            idx_path = os.path.join(uc_dir, "_index.json")
            if os.path.exists(idx_path):
                try:
                    with open(idx_path, encoding="utf-8") as fh:
                        loaded = json.load(fh)
                    if isinstance(loaded, dict) and "count" in loaded:
                        index = {
                            "count": int(loaded.get("count", 0)),
                            "consumo_kwh": float(loaded.get("consumo_kwh", 0.0)),
                            "injetada_kwh": float(loaded.get("injetada_kwh", 0.0)),
                        }
                except Exception as e:
                    _LOGGER.warning(
                        "_index.json ilegível para a UC %s (%s); refazendo backfill.",
                        uc,
                        e,
                    )

            if index is None and os.path.isdir(uc_dir):
                count = 0
                consumo = 0.0
                injetada = 0.0
                for fn in sorted(os.listdir(uc_dir)):
                    if not fn.endswith(".xml"):
                        continue
                    try:
                        root = ET.parse(os.path.join(uc_dir, fn)).getroot()
                        dados = self._parse_nf3e(root, _NF3E_NS)
                        if dados is None:
                            continue
                        count += 1
                        consumo += float(dados.get("energia_consumida") or 0)
                        injetada += float(dados.get("energia_injetada") or 0)
                    except Exception as e:
                        _LOGGER.warning(
                            "Falha ao reler %s no backfill da UC %s: %s", fn, uc, e
                        )

                index = {
                    "count": count,
                    "consumo_kwh": round(consumo, 2),
                    "injetada_kwh": round(injetada, 2),
                }
                _LOGGER.info(
                    "Backfill do índice da UC %s: %d fatura(s) arquivadas.", uc, count
                )

            if index is not None:
                indexes[uc] = index

        return indexes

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