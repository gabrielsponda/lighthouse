# lighthouse

Radar de tendências do Roblox (e sinais da Steam) para achar fórmulas de jogo em ascensão e ainda não saturadas.

## O que coleta
- **De hora em hora** (`python collect.py hourly`): charts oficiais da home do Roblox (Top Trending, Up-and-Coming, Top Playing Now) em global/BR/US × PC/celular, mais todos os charts (não só os principais), votos, e visitas/favoritos/jogando de **todos** os jogos dos charts em `stats` (`[visitas, favoritos, jogando]`), para medir visitas por hora. Saída: `data/hourly/AAAA-MM-DD/<hora>.json`.
- **Diariamente** (`python collect.py daily`): busca do Roblox para cada fórmula em `terms.json` (saturação, com votos e criador) e estatísticas de todos os jogos vistos (visitas, favoritos, votos, preço de acesso, máx. jogadores) → `data/daily/`; game passes (nome e preço) dos ~150 jogos mais importantes, começando pelo Top Earning → `data/passes/`; e sinais da Steam (mais jogados, mais vendidos, lançamentos, SteamSpy 2 semanas, tags e jogadores ao vivo, e os 100 próximos lançamentos mais desejados na wishlist) → `data/steam/`; e YouTube (vídeos de Roblox mais vistos publicados nas últimas 24h/7d/30d em PT e EN, e buzz dos 20 jogos em Top Trending; precisa do secret `YT_API_KEY`) → `data/youtube/` → `data/steam/`.

Roda via GitHub Actions (`.github/workflows/collect.yml`); cada coleta vira um commit. Disparo manual: aba Actions → collect → Run workflow.

## Fontes
APIs públicas da Roblox (explore-api, search-api, games API — não documentadas oficialmente, podem mudar), Steam Web API, Steam Store API e SteamSpy (estimativas). `data/manual/` tem a primeira coleta manual de 2026-11-29.

## Coorte de jogos novos (`data/cohort/`)
Todo dia o modo `extra` sorteia ~2.000 universe IDs recentes (os IDs são sequenciais) e guarda os jogos públicos criados nos últimos 3 dias, além dos jogos novos vistos nos charts e na busca. Cada jogo é acompanhado por 45 dias (visitas, jogando, favoritos), **inclusive os que fracassam**, para medir a chance real de sucesso por tema sem viés de sobrevivência. `registry.json` guarda quem entrou e quando.

## Sinais externos
- `data/youtube_themes/`: Shorts dos últimos 7 dias por tema (contagem e views), consultas em `themes.py`.
- `data/trends/`: Google Trends por tema, mundo e Brasil, 7 dias e 3 meses, uma consulta por tema (cada série vai de 0 a 100 em relação ao próprio pico: compare o tema com ele mesmo, não com outros). Antes de 2026-12-07 a âncora "roblox" ia junto e zerava os temas; esses arquivos são ignorados (pytrends, não oficial; pode falhar por limite do Google).
- `data/groups/`: membros dos grupos donos dos jogos do topo e da coorte.
- `data/icons/`: URLs dos ícones dos jogos prioritários, para classificar por imagem sob demanda na análise.
- `data/rotrends/`: visitas, pico e ranking de receita do Rotrends (site de terceiros; robots.txt permite agentes genéricos com uso de referência) para até 60 jogos prioritários por dia, 1 requisição a cada 6 s. Se o layout do site mudar, `_probe.html` guarda uma página crua para ajustar o parser.
- `data/tiktok/`: vídeos e views por tema via Apify (ator `igolaizola/tiktok-scraper`, US$0,30 por mil vídeos no plano grátis, ~US$3/mês no padrão de 15 vídeos por tema). Precisa do secret `APIFY_TOKEN`; sem ele, pula.
- Fora: Discord.

## Jogos de fora do Roblox (`market.py`)
Um job separado (`market`), uma vez por dia, em paralelo com a coleta diária. Só coleta: ainda não entra no relatório semanal. Cada arquivo diário tem `new` (fatos fixos, gravados uma vez quando o jogo aparece) e `stats` (números do dia).

- `data/steam_new/`: **todos** os jogos lançados na Steam nos últimos 60 dias, tenham dados ou não (~180 por dia), com nome, data, tags e preço. `stats` = `[análises, % positivas, jogando agora, preço em centavos]`; jogo com mais de 14 dias e nenhuma análise sai de `stats`. `desc` = descrição, gêneros e categorias, até 500 jogos por dia. `complete: false` avisa que a varredura não chegou ao fim. `tags.json` traduz os números das tags. A fonte é a busca da própria loja; o [SteamDB proíbe coleta automática](https://steamdb.info/faq).
- `data/play/`: jogos da Play Store. `stats` = `[instalações totais, nota, avaliações]`; a diferença entre dois dias dá os **downloads por dia**, usados para achar os mais baixados e os que estão crescendo (a Play Store não publica jogadores ativos). `lists` = listas das páginas de jogos (EUA e Brasil, 16 categorias, inclusive "Newly launched games"); `apple` = ranking oficial da App Store (EUA e Brasil), usado também para achar os jogos do topo na Play Store. O ranking "Top charts" do Google fica de fora: ele e a busca são bloqueados no `robots.txt`, e os termos do Google proíbem robô em página bloqueada.
- `data/clones/`: busca no Roblox pelo nome dos jogos mais fortes das duas fontes, refeita a cada 7 dias por jogo. `top` = 10 primeiros resultados `[id, nome, jogando, votos positivos, sim]`; `sim` é a fração das palavras do nome presente no título do Roblox. Só pega clone com nome parecido: mesma mecânica com outro nome precisa ser conferida na análise.

## Temas (`themes.py`)
Classificação por palavras-chave com peso no nome (3), descrição (1), gênero da Roblox (1) e subgênero oficial (`SUBGENRE_HINTS`, 1 ou 2). Sem IA. Edite `THEMES` para ajustar.

## Análise (`analysis/analyze.py`)
Estatística pura, sem IA. Roda toda segunda às 06h BRT (workflow `analyze`) e grava `analysis/out/<data>.md` e `.json`. Seções:

0. **Calendário**: avisa férias e feriados no período (os números absolutos sobem para todos).
1. **Fórmulas emergentes** (`formulas.py`): moldes de título (n-gramas) que aparecem bem mais em jogos criados nos últimos 30 dias do que antes, pesados pelos jogadores, e grupos de jogos novos por texto (TF-IDF + KMeans). Pega ondas que a lista de temas ainda não conhece.
2. **Crescimento por tema** relativo ao mercado, com erro-padrão, FDR de Benjamini-Hochberg e encolhimento empírico-bayesiano (τ² por DerSimonian-Laird; "outros" fica fora da média a priori).
3. **Sucesso de jogos novos** na coorte aleatória: só "lançamentos reais" (nome e descrição próprios, 20+ visitas nos 3 primeiros dias, criados há 3,5+ dias); visitas por dia como diferença entre snapshots; Kaplan-Meier com entrada atrasada, P(sucesso em 14 dias) encolhida (beta-binomial) só com lançamentos acompanhados 14 dias completos (tema com poucos maduros fica perto da média geral) e Cox com confundidores (grupo, tamanho do grupo, criador com jogo anterior, updates na 1ª semana).
4. **Oferta e monetização**: lançamentos por dia por tema estimados pela fração sorteada (precisa de 100+ lançamentos reais; antes disso usa jogos com 1K+ jogadores), jogadores por lançamento, eficiência de faturamento (Top Earning vs. tamanho, ajuste diário nos últimos 14 dias; as últimas 48 h ficam numa coluna à parte como tendência) e preços de game passes.
5. **Sinais antecedentes**: YouTube/TikTok (mediana das views do topo, TikTok só vídeos dos últimos 30 dias) e Google Trends vs. jogadores do tema; sem o ciclo semanal (14+ dias), lag máximo de 1/3 da série e p-valor por permutação em blocos de 7 dias (21+ dias); Granger com teste ADF a partir de 20 dias. Trends horário (7 dias) também entra num VAR com Granger nas duas direções.
5b. **Jogos com crescimento persistente**: acima do mercado nas duas metades do período (erro-padrão corrigido por autocorrelação, FDR); candidatos sem significância listados à parte. Também mede a correlação de ranking entre as metades, para temas e para jogos.
6. **Índice de oportunidade** (só temas com 10+ jogos) = 1,5×P(sucesso) (só quando as taxas dos temas diferem além do ruído) + crescimento (só quando o ranking de crescimento por tema se repete entre as metades: ρ ≥ 0,3 e p < 0,05) + 0,5×sinais externos + demanda por unidade de oferta (sem coorte suficiente: jogadores do jogo mediano com 1K+, não a soma, que premia monopólios) + 0,5×monetização (z-scores). Salvo em `analysis/history/index_<data>.csv`.
7. **Backtest**: cada índice salvo é comparado com a taxa de sucesso real dos lançamentos dos 14 dias seguintes (Spearman). Primeiro teste possível ~44 dias após o primeiro índice.
8. **Quebras estruturais** por tema em painel fixo, relativas ao mercado.
9. **Qualidade da classificação** (`misclass.py`): precisão (PPV) e sensibilidade por tema contra `analysis/labels/sample.csv`, com os pesos do sorteio estratificado e bootstrap. As seções 2 e 4 ganham colunas `*_corr` (estimativa corrigida pela matriz de confusão) como análise de sensibilidade; a validação metade/metade roda a cada análise e diz se a correção já compensa.

Rodar local: `pip install -r analysis/requirements.txt && python analysis/analyze.py`. `RADAR_DATA` e `RADAR_HIST` apontam para outras pastas (testes).

### Rotulagem (pendente, manual ou IA sob demanda)
`python analysis/label_sample.py` sorteia 200 jogos estratificados por tema (metade charts, metade coorte) em `analysis/labels/sample.csv` com a coluna `label` vazia. Preencha com os temas verdadeiros separados por `;` (nomes de `themes.py` ou `outros`). O workflow cria o arquivo uma vez e nunca sobrescreve rótulos.

## Ajustes (variáveis do repositório)
`STATS_EVERY_H` (padrão 1): visitas horárias a cada N horas. `COHORT_SAMPLE` (padrão 4000): IDs sorteados por dia; a API da Roblox responde 429 acima disso (10.000 estourou o tempo do passo em 2026-12-07). Antes de sortear, o coletor acha a fronteira real de IDs (sondas a +100 mil × 2^k e busca binária; o Roblox às vezes pula milhões de IDs) e sorteia nas últimas ~24 h de IDs; IDs sem jogo (criação no ano 0001) não contam como encontrados. O acompanhamento dos jogos já registrados roda primeiro, com 60% do tempo, e o sorteio usa o resto; se for cortado, a fração amostral usa os IDs realmente consultados. `COHORT_TRACK_CAP` (padrão 30000): máximo de jogos da coorte acompanhados por dia; cada jogo é acompanhado nos 4 primeiros dias e, depois, só se passou de 20 visitas (maior valor já visto). Os que passaram de 20 visitas são lidos primeiro, porque o tempo do passo dá para ~10 mil jogos. `ROTRENDS_CAP` (padrão 60): jogos consultados no Rotrends por dia. `STEAM_NEW_DAYS` (padrão 60): dias de acompanhamento de cada lançamento da Steam. `PLAY_CAP` (padrão 2000): páginas de jogo lidas na Play Store por dia (0 desliga). `CLONE_CAP` (padrão 150): buscas de clone no Roblox por dia.

## Para quem fez fork
Veja [`docs/fork.md`](docs/fork.md) (como ligar a coleta no seu fork), [`docs/analises.md`](docs/analises.md) (procedimentos de análise) e [`CLAUDE.md`](CLAUDE.md) (guia que o Claude Code lê ao abrir o repo).
