# Procedimentos de análise do Radar

Dois níveis:

1. **Relatório automático** (`analysis/analyze.py`, sem IA): roda toda semana pelo workflow `analyze` e grava `analysis/out/<data>.md/.json`. Ninguém precisa pedir.
2. **Reanálise estatística completa** (feita pelo Claude): lê o relatório, refaz as contas críticas, checa se os sinais são persistentes, procura bugs no coletor e escreve um relatório interpretado. **Só roda quando o usuário pede explicitamente naquela conversa** (gasta tokens). Nunca agende.

## Reanálise completa, passo a passo

### 0. Preparação
- `git pull` (os dados chegam por commit a cada hora). `pip install -r analysis/requirements.txt`.
- Cobertura: quantos snapshots horários (`ls data/hourly/*/ | wc -l`), dias de coorte (`data/cohort/`), jogos com série, lançamentos reais. Escreva isso no topo do relatório: com menos de 14 dias, qualquer "tendência" de tema é ruído provável.
- Calendário: férias e feriados sobem tudo (seção 0). Tudo é lido **relativo ao mercado**.
- Rode `python analysis/analyze.py --days 28` (ou o período desejado) e leia o `.md` gerado.

### 1. Crescimento por tema (seção 2)
- Para cada jogo dos charts: inclinação de log(jogadores) por hora, removendo efeito de hora do dia e (com 14+ dias) dia da semana.
- Mercado = média das inclinações **winsorizadas** (um jogo explodindo não define o tema; média e não mediana, para o mesmo estimador dos dois lados).
- Tema = média winsorizada − mercado, com erro-padrão, q-valor FDR (Benjamini-Hochberg) e encolhimento empírico-bayesiano (τ² DerSimonian-Laird; "outros" fora da média a priori).
- **Checagem obrigatória de persistência:** divida o período em duas metades e calcule o Spearman do ranking de temas entre elas. Se ρ < 0,3 ou p ≥ 0,05, diga claramente que o crescimento por tema **não é persistente** e não recomende tema com base nele. Compare também com a sensibilidade a fim de semana (se o ranking acompanha o fim de semana, é ciclo, não tendência).
- IC por bootstrap reamostrando **jogos** dentro do tema quando o erro-padrão analítico parecer frágil (poucos jogos, caudas pesadas).

### 2. Jogos com crescimento persistente (seção 5b)
- Acima do mercado nas duas metades, erro-padrão corrigido por autocorrelação, FDR. Liste candidatos sem significância à parte. Reporte o ρ entre metades no nível de jogo (costuma ser mais estável que tema).

### 3. Sobrevivência de jogos novos (seção 3)
- Só a **coorte aleatória** (sem viés de sobrevivência) e só "lançamentos reais": nome e descrição próprios, 20+ visitas nos 3 primeiros dias.
- Sucesso = 2.000 visitas/dia (grande = 20.000), visitas/dia como diferença entre snapshots.
- Taxa global com IC (Wilson ou bootstrap). Kaplan-Meier com entrada atrasada em 7/14/30 dias. P(sucesso em 14 dias) por tema com encolhimento beta-binomial, usando **só jogos acompanhados 14 dias completos** (tema com poucos maduros fica perto da média geral). Só entram jogos criados há 3,5+ dias. Cox com confundidores: jogo de grupo, tamanho do grupo, criador com jogo anterior, updates na 1ª semana.

### 4. Oferta e monetização (seção 4)
- Lançamentos/dia por tema = contagem na amostra ÷ fração sorteada (100+ lançamentos reais; antes disso, jogos com 1K+ jogadores).
- Eficiência de monetização = posição no Top Earning vs. o que o tamanho do jogo prevê, por tema, últimos 14 dias; as últimas 48 h só como coluna de tendência. Cheque a **estabilidade semana a semana** (Spearman entre semanas): monetização tem sido o sinal mais estável.
- Preços de game passes por tema.

### 5. Sinais antecedentes (seção 5)
- YouTube/TikTok (mediana das views do topo) e Google Trends vs. jogadores do tema, em variações diárias, sem ciclo semanal (14+ dias).
- Correlação com defasagem (lag máx. = 1/3 da série) com p-valor por **permutação em blocos de 7 dias** (21+ dias); Granger com teste ADF a partir de 20 dias, nas duas direções; FDR entre pares. Trends horário (7 dias) também entra num VAR.
- Pergunta a responder: "o sinal externo **antecede** o Roblox ou só acompanha/segue?"

### 6. Dinâmica dos charts (ad hoc)
- No Top Trending: idade do jogo ao entrar (dias desde a criação) e permanência mediana (horas). Ajuda a saber "quão tarde é tarde demais".

### 7. Índice de oportunidade e backtest (seções 6 e 7)
- Só temas com 10+ jogos. Índice = 1,5×P(sucesso) (só se as taxas dos temas diferirem além do ruído) + crescimento (só se a persistência do passo 1 passar) + 0,5×sinais externos + demanda por unidade de oferta + 0,5×monetização, em z-scores. Os pesos são **hipótese** até o backtest (Spearman do índice vs. sucesso real dos 14 dias seguintes) ter dados.
- Desconfie de líderes com poucos jogos.

### 8. Quebras estruturais (seção 8)
- Segmentação binária por tema em painel fixo, relativa ao mercado. Cruze com updates e eventos.

### 9. Classificação de temas (seção 9)
- `analysis/labels/sample.csv`: 200 jogos estratificados (metade charts, metade coorte) com peso de desenho `w`. Rótulo = temas verdadeiros separados por `;` (nomes de `themes.py` ou `outros`), julgando nome + descrição + gênero.
- Rotular pode ser manual ou com IA **somente sob pedido explícito**.
- Com rótulos: precisão (PPV) e sensibilidade por tema com bootstrap; colunas `*_corr` como **análise de sensibilidade** (a correção pela matriz de confusão piorou o erro em validação metade/metade, então não substitui a estimativa principal).
- Para ajustar `themes.py`: separe treino/teste nos rótulos, mude palavras-chave e meça no teste. Modelo treinado só vale a pena com ~500+ rótulos.

### 10. Checagem de concorrentes (quando um tema parece bom)
- Para cada concorrente relevante: **data de lançamento e visitas totais** (API de jogos da Roblox / `data/daily`), jogadores atuais, posição no Top Earning. Tema com muitos clones grandes lançados há semanas já está tarde.

### 11. Auditoria do coletor
- Procure buracos e anomalias: dias sem coorte, queda no número de jogos acompanhados, Trends zerado, TikTok com 0 vídeos, horas faltando. Liste os bugs com causa provável e correção proposta e **peça aprovação** antes de abrir PR.

## Formato do relatório

1. Resumo em 5–8 frases no topo (o que é robusto, o que é ruído, o que mudou desde a última).
2. Cobertura dos dados e calendário.
3. Uma seção por passo acima, sempre com tamanho da amostra, IC/q-valor e o veredito "persistente / não persistente / dados insuficientes".
4. Conclusões práticas e o que reavaliar e quando.
5. Bugs encontrados (aguardando aprovação).

Números sem IC ou sem n não entram. Quando um resultado contradiz a análise anterior, diga isso explicitamente.

## Histórico de reanálises (resumo)

- **2026-12-04** (4,5 dias): temas kaiju/criaturas monetizavam acima do tamanho (vários no Top Earning); onda throw/+1/grow quente mas com ~4 semanas e muitos clones; TD, RNG e cooking/shop caindo. Dados ainda curtos demais.
- **2026-12-07** (7 dias, 1.084 jogos): crescimento por tema **não persistente** (ρ entre metades −0,49; ranking acompanhava fim de semana). Roleplay e ragdoll acima do mercado, obby abaixo. Kaiju com a melhor eficiência de monetização (q 0,045). YouTube não antecede o Roblox (p 0,41). Jogos entram no Top Trending com ~31 dias de idade.
- **2026-12-14** (14 dias, 1.406 jogos): temas ainda não persistentes (ρ 0,04), mas **jogos** sim (ρ 0,22). Monetização estável entre semanas (ρ 0,53): tower defense e RNG à frente; kaiju caiu. Coorte: 279 lançamentos reais, 4,7% de sucesso (IC 2,6–7,6%). YouTube ainda não antecede (p 0,13). Top Trending: permanência mediana 174 h, entrada com 33,5 dias. Cinco bugs do coletor corrigidos depois (janela de IDs da coorte, P14 com dados imaturos, lag-7 do Trends como artefato semanal, janela de 48 h da monetização, mínimo de jogos no índice).
- **2026-12-22** (21,8 dias, 2.139 jogos): temas ainda não persistentes (ρ entre metades 0,13; entre semanas 0,22, p 0,41), **jogos** sim (ρ 0,50 entre semanas, 301 jogos). Coorte: 7 de 173 maduros com sucesso (4,0%, IC 2,0–8,1%); publicados por grupo 13/132 contra 3/251 por conta pessoal (p 0,0001, associação). Monetização com ordem estável (ρ 0,90 entre as duas últimas semanas), mas tower defense e RNG sem significância em 15 dias; kaiju caindo. Nenhum sinal externo antecede. Cuidado de método: inclinação dentro de janelas de 7 dias cria persistência falsa por tema (fase do fim de semana); compare níveis de semanas inteiras. Quatro erros corrigidos depois: coorte perdendo jogos por falta de tempo, Kaplan-Meier com 2 jogos em observação (P = 1), z-score de taxas idênticas no índice e lançamentos com menos de 3,5 dias.
- **2026-12-28** (28,5 dias, 2.396 jogos; Natal no meio): cálculos conferidos com uma segunda implementação a partir dos arquivos brutos (coorte idêntica: 567 lançamentos, 29 sucessos, 12/295 maduros). Temas ainda não persistentes (ρ 0,28, p 0,28). **Persistência por jogo é curta**: ρ 0,49 e 0,26 entre semanas vizinhas, 0,12 com duas semanas de distância (a de 22/12 só via o 0,49). Coorte: 4,1% em 14 dias (IC 2,3–7,0%); grupo 23/187 contra pessoal 6/380, e o efeito se repetiu só nos lançamentos novos desde 18/12 (9/55 contra 2/124, p 0,0005). Monetização é o sinal estável (ρ 0,91 entre a 1ª e a 4ª semana). Nenhum sinal externo antecede. Corrigido: coleta diária rodando duas vezes (oferta contada em dobro, TikTok pago em dobro) e temas com Trends quase todo zerado ganhando pontos no índice.

Os relatórios automáticos de cada semana estão em `analysis/out/`.
