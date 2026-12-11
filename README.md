# renews · garimpo

Robô que só garimpa notícia, sem IA. Roda de graça no GitHub Actions a cada 5 minutos, 24 horas por dia.
As rodadas do Claude (grade e breaking) leem a lista pronta e ficam só com o que vale IA: escolher, apurar e escrever.

## O que ele lê
- **RSS:** os veículos da seção 1 do roteiro que têm feed (Brazil Journal, NeoFeed, Startups, Bloomberg Línea, Forbes,
  Exame, InvestNews, BBC, CNBC, InfoMoney, Poder360, The Intercept, TechCrunch, The Verge, Engadget, G1,
  CNN, Metrópoles, Terra, Jornal da USP, Not Journal) e fontes primárias (Banco Central, Fed, Câmara, Senado, Planalto,
  SEC, Casa Branca, Truth Social do Trump). Pipeline entra só como pista (paywall).
- **Google Notícias:** 31 buscas pelas palavras-chave das editorias, janela de 2 h, mais IBGE, STF, CVM, Anvisa e Fazenda
  por `site:`; The Guardian também por `site:` (o RSS dele bloqueia o GitHub).
- **Daily Journal:** as 50 últimas (pista).
- **X:** @leiatheinvestor, @Polymarket e @Kalshi pelo Apify (mesmo robô do Make 7040573), a cada 15 min, com teto de
  US$ 15/mês. Sem o segredo `APIFY_TOKEN`, o X fica de fora e o resto segue.

## O que ele faz
1. Guarda o que já viu (72 h) e só trata o que é novo.
2. Joga fora esporte de placar, celebridade, polícia e notícia regional, serviço e cotação, opinião (`regras.yaml`).
3. Junta a mesma notícia de fontes diferentes num item só.
4. Classifica a editoria e dá nota: M&A, PE e VC no topo; +1 por fonte a mais no mesmo fato; +3 para pista do X;
   +1 se saiu em um dos 25 veículos; -1 se só veio de pista.
5. Marca como **urgente** Copom, Fed, Banco Central, fato relevante, circuit breaker, morte ou renúncia de figura central,
   apagão de app.

## Saída (branch `dados`)
| Arquivo | O que é |
|---|---|
| `fila.json` | tudo o que passou nas últimas 18 h, da maior nota para a menor |
| `lote.json` | a cada 30 min, as 10 melhores novas (só se alguma tiver nota ≥ 4) |
| `urgentes.json` | urgentes das últimas 24 h, o mais novo primeiro |
| `relatorio.json` | números da última rodada: lidas, novas, descartadas, erros por fonte, gasto do X |

Rotina: cada execução fica ~5h40 no ar rodando a cada 5 min (`rodar.sh`) e dispara a próxima no fim; o agendamento do GitHub é só reserva (ele falha muito).

Leitura: `https://raw.githubusercontent.com/<dono>/renews-garimpo/dados/fila.json` (cache de até 5 min).

Cada item: `titulo`, `resumo`, `editoria`, `nota`, `urgente`, `sinais`, `publicado` (UTC) e `fontes`
(`fonte`, `tipo` = veiculo | primaria | pista | pista_x, `url`, `publicado`, `engajamento` no X).
**O garimpo é pista, nunca fonte:** a pauta só vale com a matéria original aberta (regras do roteiro).

## Segredos (Settings → Secrets and variables → Actions)
- `APIFY_TOKEN` (opcional): token da Apify para o X.
- `AVISO_URL` (opcional): webhook que recebe os urgentes na hora (ex.: notificador do Make).

## Ajustar
Fontes e buscas em `fontes.yaml`; descarte, editorias, pontos e urgentes em `regras.yaml`. Rodar à mão: Actions →
garimpo → Run workflow. Local: `pip install -r requirements.txt && python garimpo.py /tmp/dados`.
