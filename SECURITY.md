# 🔒 Segurança

## Armazenamento de credenciais — o que esta integração NÃO resolve

A senha do IMAP fica na **config entry** do Home Assistant, que o HA persiste
em texto puro em `.storage/core.config_entries` e copia em todos os backups.
Isso é como o HA armazena credenciais para **todas** as integrações
personalizadas; uma integração HACS não consegue opt‑out desse mecanismo, e
inventar um armazenamento cifrado próprio apenas criaria um novo problema de
gestão de chaves.

**Esta versão (`v2.1.0-imap-hardening`) não altera esse comportamento.** Ela
reduz o raio de impacto (blast radius) de um vazamento:

| Mitigação | O que garante |
|---|---|
| Senha de app do Gmail | Um vazamento não expõe a senha da conta Google; é revogável isoladamente |
| Caixa de e‑mail dedicada | Mesmo com acesso total à caixa, o atacante vê apenas faturas já encaminhadas |
| `defusedxml` | Um XML malicioso na caixa não explora o parser (XXE / entity expansion) |
| Filtro por assunto + validação de valores | Mail não‑fatura e registros corrompidos/implausíveis são rejeitados cedo |

## Caminho real para uma correção (fora de escopo desta release)

Um **processo sidecar** que:

1. mantém as credenciais em um keyring do sistema operacional ou arquivo de
   ambiente fora do HA;
2. faz a poll do IMAP **fora** do Home Assistant;
3. publica os dados já parseados via webhook ou MQTT para o HA consumir.

Isso substituiria a ingestão por IMAP em vez de corrigi‑la, e é a direção
recomendada se o requisito de segurança real for “credenciais nunca toquem o
Home Assistant”.

## Reportando vulnerabilidades

Abra uma issue no repositório com a descrição, ou contate diretamente o
mantenedor do fork. Evite colar credenciais reais em qualquer texto público.