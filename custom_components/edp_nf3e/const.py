DOMAIN = "edp_nf3e"

CONF_IMAP_SERVER = "imap_server"
CONF_EMAIL = "email"
CONF_PASSWORD = "password"
CONF_FOLDER = "folder"
CONF_REMETENTE = "remetente"
CONF_ASSUNTO = "assunto"
CONF_UCS = "ucs"
CONF_EXTRA_UC = "extra_uc"

DEFAULT_FOLDER = "INBOX"
DEFAULT_REMETENTE = "edpcontaporemail@edpbr.com.br"
# Janela de busca no setup inicial: 12 meses, para achar faturas
# mesmo quando o usuário ainda não recebeu e-mails recentes.
DEFAULT_DAYS = 365

# Sensores — cada entrada é [nome, unidade, device_class, state_class].
#
# device_class/state_class seguem a validação do core (sensor/entity.py):
# ENERGY só aceita TOTAL/TOTAL_INCREASING e MONETARY só TOTAL quando há
# state_class; sem state_class não há warning. Por isso os valores POR
# FATURA usam device_class (ícone/unidade corretos) mas state_class None —
# não são cumulativos de verdade. Os sensores ACUMULADOS (soma das faturas
# arquivadas em disco) usam energy + total_increasing e por isso aparecem
# no painel Energia do HA (Energy dashboard exige device_class=energy e
# state_class total/total_increasing).
SENSOR_TYPES = {
    "energia_consumida": ["Energia Consumida", "kWh", "energy", None],
    "energia_injetada": ["Energia Injetada", "kWh", "energy", None],

    "consumo_tusd": ["Tarifa TUSD Consumo", "R$/kWh", None, "measurement"],
    "consumo_te": ["Tarifa TE Consumo", "R$/kWh", None, "measurement"],
    "injetada_tusd": ["Tarifa TUSD Injetada", "R$/kWh", None, "measurement"],
    "injetada_te": ["Tarifa TE Injetada", "R$/kWh", None, "measurement"],

    "tarifa_consumo": ["Tarifa Total Consumo", "R$/kWh", None, "measurement"],
    "tarifa_geracao": ["Tarifa Total Geração", "R$/kWh", None, "measurement"],

    "valor_consumo": ["Valor Consumo", "R$", "monetary", None],
    "valor_geracao": ["Valor Geração", "R$", "monetary", None],
    "te_tusd_total": ["Total TE+TUSD", "R$", "monetary", None],
    "valor_total": ["Valor Total da Fatura", "R$", "monetary", None],

    "iluminacao_publica": ["Iluminação Pública", "R$", "monetary", None],
    "compensacoes": ["Compensações", "R$", "monetary", None],

    "saldo_credito_anterior": ["Crédito Anterior", "kWh", None, "measurement"],
    "credito_expirado": ["Crédito Expirado", "kWh", None, "measurement"],
    "saldo_credito_atual": ["Crédito Atual", "kWh", None, "measurement"],

    "data_vencimento": ["Data de Vencimento", None, None, None],
    "ultima_leitura": ["Última Leitura", None, None, None],
    "proxima_leitura": ["Próxima Leitura", None, None, None],

    # Derivados do arquivo local (ver coordinator.py): contagem de faturas
    # arquivadas por UC e somas acumuladas — estes dois últimos são os que
    # o painel Energia do HA consegue usar.
    "faturas_sincronizadas": ["Faturas Sincronizadas", None, None, "measurement"],
    "energia_consumida_acumulada": [
        "Energia Consumida Acumulada", "kWh", "energy", "total_increasing"
    ],
    "energia_injetada_acumulada": [
        "Energia Injetada Acumulada", "kWh", "energy", "total_increasing"
    ],

    "resumo": ["Resumo", None, None, None],
}

# Sensores cujo valor vem do índice local (edp_nf3e/<uc>/_index.json),
# mapeando chave do sensor → campo do índice.
STORED_INVOICE_SENSORS = {
    "faturas_sincronizadas": "count",
    "energia_consumida_acumulada": "consumo_kwh",
    "energia_injetada_acumulada": "injetada_kwh",
}