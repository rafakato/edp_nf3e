import email
import imaplib
import logging
import re
from email.header import decode_header

from .const import DEFAULT_FOLDER

_LOGGER = logging.getLogger(__name__)


# ---------------------------------------------------------
# Conecta ao servidor IMAP
# ---------------------------------------------------------
def connect_imap(server, username, password, folder):
    mail = imaplib.IMAP4_SSL(server)
    mail.login(username, password)
    # Pasta vazia/None → INBOX (padrão). Rótulos/etiquetas do Gmail também
    # são pastas IMAP e funcionam aqui.
    mail.select(folder or DEFAULT_FOLDER)
    return mail


# ---------------------------------------------------------
# Lista as pastas do servidor IMAP (para o fluxo de configuração)
# ---------------------------------------------------------
def list_imap_folders(mail):
    """Retorna a lista ordenada de pastas IMAP visíveis ao usuário."""
    try:
        result, data = mail.list()
        if result != "OK" or not data:
            _LOGGER.warning("Resposta inesperada do LIST: %s", result)
            return []

        folders = []
        for line in data:
            # Cada linha: (flags) "delimiter" "nome" — o nome é a última
            # string entre aspas e pode vir em bytes.
            if isinstance(line, bytes):
                line = line.decode("utf-8", errors="replace")
            match = re.search(r'"((?:[^"\\]|\\.)*)"\s*$', str(line))
            if not match:
                continue
            name = match.group(1).replace('\\"', '"').replace("\\\\", "\\")
            folders.append(name.strip())

        folders = sorted(set(folders))
        _LOGGER.info("Pastas IMAP encontradas: %d (%s)", len(folders), ", ".join(folders[:10]))
        return folders

    except Exception as e:
        _LOGGER.error("Erro ao listar pastas IMAP: %s", e)
        return []


# ---------------------------------------------------------
# Busca e-mails recentes do remetente
# ---------------------------------------------------------
def _imap_quote(value):
    """Escapa um valor para uso dentro de aspas na query IMAP SEARCH."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


def search_recent_emails(mail, remetente, days, subject=None):
    try:
        # Exemplo: SINCE "04-Apr-2025"
        from datetime import datetime, timedelta

        since_date = (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")

        # Filtros opcionais e combináveis (AND): a pasta já foi selecionada
        # no connect_imap; remetente e assunto entram na query só quando
        # preenchidos. Sem nenhum dos dois, a busca cobre toda a pasta no
        # período — útil quando um rótulo/etiqueta já isola as faturas.
        parts = [f'SINCE "{since_date}"']

        if remetente and remetente.strip():
            parts.append(f'FROM "{_imap_quote(remetente.strip())}"')

        # Filtro opcional por assunto: essencial quando os e-mails chegam
        # via um serviço de encaminhamento que também envia outros mails.
        if subject and subject.strip():
            parts.append(f'SUBJECT "{_imap_quote(subject.strip())}"')

        query = "(" + " ".join(parts) + ")"

        _LOGGER.info("Executando busca IMAP: %s", query)

        result, data = mail.search(None, query)

        if result != "OK":
            _LOGGER.error("Erro ao buscar e-mails: %s", result)
            return []

        ids = data[0].split()
        _LOGGER.info("E-mails encontrados: %d", len(ids))
        return [int(x) for x in ids]

    except Exception as e:
        _LOGGER.error("Erro no search_recent_emails: %s", e)
        return []


# ---------------------------------------------------------
# Extrai o XML (e os PDFs) do e-mail — anexo ou inline
# ---------------------------------------------------------
def _decoded_filename(part):
    filename = part.get_filename()
    if not filename:
        return ""
    decoded = decode_header(filename)[0][0]
    if isinstance(decoded, bytes):
        try:
            return decoded.decode("utf-8", errors="replace")
        except Exception:
            return decoded.decode(errors="replace")
    return str(decoded)


def extract_email_payloads(mail, email_id):
    """Extrai de um e-mail o XML da NF3e e os PDFs anexados.

    Retorna ``(xml_text, pdf_bytes_list)`` — qualquer um pode ser None/vazio.
    A prioridade do XML é a mesma da implementação original: anexo .xml →
    inline text/xml|application/xml → embutido em HTML (caso raro). Os PDFs
    são coletados de todas as partes com content-type application/pdf ou
    nome terminado em .pdf.
    """
    try:
        result, data = mail.fetch(str(email_id), "(RFC822)")
        if result != "OK":
            _LOGGER.error("Erro ao fazer FETCH do e-mail %s", email_id)
            return None, []

        raw_email = data[0][1]
        msg = email.message_from_bytes(raw_email)

        xml_text = None
        pdfs = []

        # 1) Anexos: XML por nome e PDFs por content-type/nome
        for part in msg.walk():
            name = _decoded_filename(part).lower()
            payload = part.get_payload(decode=True)
            if not payload:
                continue

            if name.endswith(".xml") and xml_text is None:
                xml_text = payload.decode("utf-8", errors="ignore")
                _LOGGER.info("XML encontrado como anexo: %s", name)
            elif part.get_content_type() == "application/pdf" or name.endswith(".pdf"):
                pdfs.append(payload)

        # 2) XML inline no corpo
        if xml_text is None:
            for part in msg.walk():
                if part.get_content_type() in ["text/xml", "application/xml"]:
                    payload = part.get_payload(decode=True)
                    if payload:
                        _LOGGER.info("XML encontrado inline no corpo do e-mail")
                        xml_text = payload.decode("utf-8", errors="ignore")
                        break

        # 3) XML embedado em HTML (caso raro)
        if xml_text is None:
            for part in msg.walk():
                if part.get_content_type() == "text/html":
                    payload = part.get_payload(decode=True)
                    html = payload.decode("utf-8", errors="ignore") if payload else ""
                    if "<nf3eProc" in html:
                        _LOGGER.info("XML encontrado embedado em HTML")
                        start = html.find("<nf3eProc")
                        end = html.find("</nf3eProc>") + len("</nf3eProc>")
                        xml_text = html[start:end]
                        break

        if pdfs:
            _LOGGER.info("PDF(s) encontrado(s) no e-mail %s: %d", email_id, len(pdfs))
        elif xml_text is None:
            _LOGGER.warning("Nenhum XML encontrado no e-mail %s", email_id)

        return xml_text, pdfs

    except Exception as e:
        _LOGGER.error("Erro ao extrair payloads do e-mail %s: %s", email_id, e)
        return None, []


def extract_xml_from_email(mail, email_id):
    """Compatibilidade: retorna apenas o texto XML (usado pela detecção de UCs)."""
    xml_text, _ = extract_email_payloads(mail, email_id)
    return xml_text