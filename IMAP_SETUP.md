# 📬 Guia de configuração do IMAP (caixa de encaminhamento)

Este guia cobre o cenário mais comum: as faturas **não** chegam diretamente da
distribuidora, mas sim por um **serviço de encaminhamento** para uma caixa de
e‑mail dedicada (neste exemplo, Gmail). O guia é propositalmente neutro em
quanto ao fornecedor — se o encaminhador mudar, o texto continua válido.

## 1. Crie uma caixa de e‑mail dedicada

- Uma conta nova (ex.: `faturas-casa@gmail.com`), **não** a sua conta pessoal.
- Motivo: se as credenciais vazarem, o dano fica limitado a faturas já
  encaminhadas para lá — nunca à sua caixa principal.

## 2. Configure o encaminhamento

- No painel do serviço de encaminhamento (ou no seu provedor), cadastre a
  conta da distribuidora e defina o destino como a caixa dedicada.
- Se possível, peça/verifique que as faturas tenham um **assunto estável**
  (ex.: sempre contém "NF3e" ou o nome da distribuidora). Isso será usado no
  filtro de assunto da integração.

## 3. Gere uma Senha de App (Gmail)

A senha normal da conta não funciona via IMAP quando a verificação em duas
etapas está ativa — e nem deveria ser usada aqui.

1. Conta Google → **Segurança** → **Verificação em duas etapas**: ative.
2. Conta Google → **Segurança** → **Senhas de app** → gere uma senha de app
   (ex.: "Home Assistant").
3. Use essa senha de 16 caracteres na integração — **nunca** a senha da conta.

Outros provedores têm mecanismos equivalentes (senhas de app, OAuth2, tokens);
use o mais restrito disponível.

## 4. Configure a integração no Home Assistant

Em **Configurações → Dispositivos e Serviços → Adicionar Integração → EDP NF3e**:

| Campo | Valor |
|---|---|
| Servidor IMAP | `imap.gmail.com` (ou o do seu provedor) |
| E‑mail | a caixa dedicada (`faturas-casa@gmail.com`) |
| Senha | a **senha de app** do passo 3 |
| Pasta | `INBOX` (ou um rótulo/etiqueta que isole as faturas — ver seção 6) |
| Remetente | opcional; o e‑mail que **entrega** na caixa (veja abaixo). Deixe vazio para não filtrar |
| Assunto | opcional; trecho estável do assunto das faturas (ex.: `NF3e`) |

### ⚠️ O campo "Remetente" é uma pegadinha comum

A busca IMAP filtra pelo **remetente visível** (`From:`), não por quem
encaminhou. Verifique no cabeçalho de uma fatura recebida:

- Se o encaminhador **preserva** o `From:` original → use o e‑mail da
  distribuidora (ex.: `edpcontaporeemail@edpbr.com.br`).
- Se o encaminhador **substitui** o `From:` pelo próprio → use o e‑mail do
  encaminhador.

Em dúvida, **deixe o campo Remetente vazio** (a busca então ignora esse filtro)
e olhe no log do Home Assistant a linha `Executando busca IMAP: ...` — ela mostra
a query exata; ajuste até os resultados aparecerem.

## 5. Valide

- A detecção automática de UCs deve listar as Unidades Consumidoras das faturas.
- No log, confirme que a busca inclui `SUBJECT "..."` quando o filtro está ativo.
- E‑mails não relacionados na caixa (newsletter etc.) devem ser simplesmente ignorados.

## 6. Combinando os filtros (pasta, remetente, assunto)

Os três filtros são **opcionais e combináveis** — a busca aplica todos os que
você preencher (AND) sobre a pasta selecionada:

- **Só a pasta**: crie um rótulo/etiqueta (ex.: `edpNF3e` no Gmail), aplique-o
  às faturas por uma regra de filtro do próprio provedor e use o rótulo como
  **Pasta**, deixando Remetente e Assunto vazios. Vantagem: cópias encaminhadas
  por terceiros não ganham o seu rótulo, então nunca entram na busca.
- **Só assunto**: útil quando o `From:` muda a cada encaminhamento.
- **Pasta + remetente + assunto**: máxima restrição; todos os três precisam
  bater no e‑mail.

No Gmail, lembre de marcar o rótulo em **Configurações → Rótulos → "Mostrar em
IMAP"** — rótulos ocultos não aparecem via IMAP.

## Solução de problemas

| Sintoma | Causa provável | Correção |
|---|---|---|
| “Erro ao conectar ao servidor IMAP” | senha de app errada / 2SV desativado | regere a senha de app; confirme o 2SV |
| Busca OK, mas nenhuma UC detectada | `Remetente` não bate com o `From:` real | confira o cabeçalho da fatura (seção 4) |
| Nenhuma fatura encontrada mesmo com XML na caixa | filtro de assunto muito específico | reduza o assunto a uma palavra que sempre aparece |