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
# Extrai o XML do e-mail (anexo ou inline)
# ---------------------------------------------------------
def extract_xml_from_email(mail, email_id):
    try:
        result, data = mail.fetch(str(email_id), "(RFC822)")
        if result != "OK":
            _LOGGER.error("Erro ao fazer FETCH do e-mail %s", email_id)
            return None

        raw_email = data[0][1]
        msg = email.message_from_bytes(raw_email)

        # 1) Procura anexos XML
        for part in msg.walk():
            content_type = part.get_content_type()
            filename = part.get_filename()

            if filename:
                decoded = decode_header(filename)[0][0]
                if isinstance(decoded, bytes):
                    decoded = decoded.decode()

                if decoded.lower().endswith(".xml"):
                    _LOGGER.info("XML encontrado como anexo: %s", decoded)
                    return part.get_payload(decode=True).decode("utf-8", errors="ignore")

        # 2) Procura XML inline no corpo
        for part in msg.walk():
            if part.get_content_type() in ["text/xml", "application/xml"]:
                _LOGGER.info("XML encontrado inline no corpo do e-mail")
                return part.get_payload(decode=True).decode("utf-8", errors="ignore")

        # 3) Procura XML embedado em HTML (caso raro)
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                html = part.get_payload(decode=True).decode("utf-8", errors="ignore")
                if "<nf3eProc" in html:
                    _LOGGER.info("XML encontrado embedado em HTML")
                    start = html.find("<nf3eProc")
                    end = html.find("</nf3eProc>") + len("</nf3eProc>")
                    return html[start:end]

        _LOGGER.warning("Nenhum XML encontrado no e-mail %s", email_id)
        return None

    except Exception as e:
        _LOGGER.error("Erro ao extrair XML do e-mail %s: %s", email_id, e)
        return None