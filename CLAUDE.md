# CLAUDE.md: guia do projeto para o Claude

Responda em **português**. Este arquivo serve tanto para o dono do repositório original quanto para quem clonou um **fork** (veja a regra 0). Se o usuário pedir "me fale o que você faz hoje" (ou algo parecido), explique o projeto com base neste arquivo e em `README.md` e mostre o estado dos dados (`ls data/hourly | tail`, último `analysis/out/*.md`). Se for um fork, diga também o que ele precisa configurar (veja `docs/fork.md`).

**Em um fork:** você pode alterar o fork livremente (código, temas, workflows), mas só nele. Antes de qualquer push ou PR, confira `git remote -v`: `origin` deve ser o fork. Se usar PR, crie no próprio fork (base = fork, não o upstream: o GitHub sugere o upstream por padrão em forks). Commitar direto na `main` do fork também vale, se o usuário preferir.

## O que é

**Radar** (repo `lighthouse`): coletor de tendências do Roblox, com sinais da Steam, YouTube, Google Trends e TikTok, para achar **fórmulas de jogo em ascensão e ainda não saturadas** antes de começar um jogo. É **100% estatística, sem IA** rodando sozinha. Tudo roda em GitHub Actions; cada coleta vira um commit em `data/`.

## Regras do projeto

0. **Quem é o usuário (veja `git remote get-url origin`):**
   - `origin` = `gabrielsponda/lighthouse`: é o dono no repo original. Trabalhe normalmente com branch + PR nele.
   - `origin` = qualquer outro (um fork): nunca faça push, PR, issue ou comentário em `gabrielsponda/lighthouse`; todo trabalho fica no fork.
1. **Nunca rode análise com IA automaticamente** (nem agendada, nem como passo de workflow). Isso inclui interpretar relatórios, rotular jogos, classificar ícones. Só faça quando o usuário pedir explicitamente naquela conversa. Pode sugerir, nunca agendar.
2. **O repositório é público.** Nunca grave token, PAT, chave de API, e-mail ou dado de conta em arquivo, commit, issue ou PR. Segredos ficam em *Settings → Secrets and variables → Actions*.
3. Coletores devem ser robustos: cada passo tem `continue-on-error`, salva o parcial antes de etapas lentas e respeita limites de taxa (a API de jogos da Roblox responde 429 sob carga).
4. Ao mudar estatística, explique o porquê no PR e no docstring; o relatório deve continuar dizendo "sem dados suficientes" em vez de inventar números.

## Arquitetura

| Arquivo | Papel |
| --- | --- |
| `collect.py` | Coletor principal. Modos: `hourly`, `daily`, `steam`, `youtube`, `cohort`, `signals`, `extra` (= cohort + signals). Escreve em `data/`. |
| `market.py` | Jogos de fora do Roblox. Modos: `steam_new` (todo lançamento da Steam, 60 dias), `play` (instalações na Play Store), `clones` (busca no Roblox pelo nome). Só coleta; ainda não entra em `analyze.py`. |
| `themes.py` | Classificador de temas por palavras-chave com pesos (nome 3, descrição 1, gênero 1, subgênero oficial 1–2), mínimo 2. Também tem as consultas de YouTube/Trends por tema e `TIKTOK_TAGS`. |
| `trends.py` | Google Trends via `pytrends` (não oficial, pode ser bloqueado). Uma consulta por tema. |
| `tiktok.py` | TikTok por hashtag via ator pago da Apify (precisa `APIFY_TOKEN`; sem ele, pula). |
| `terms.json` | Termos de busca no Roblox para medir saturação. |
| `analysis/analyze.py` | Relatório estatístico semanal → `analysis/out/<data>.md/.json` e `analysis/history/index_<data>.csv`. |
| `analysis/formulas.py` | Moldes de título emergentes (n-gramas com lift) e clusters TF-IDF + KMeans. |
| `analysis/stats_utils.py` | FDR Benjamini-Hochberg, empírico-bayes normal (τ² DerSimonian-Laird) e beta-binomial, Kaplan-Meier com entrada atrasada, correlação com defasagem por permutação em blocos. |
| `analysis/misclass.py` | Precisão/sensibilidade do classificador contra a amostra rotulada, com bootstrap, e correção de médias/contagens. |
| `analysis/label_sample.py` | Sorteia 200 jogos estratificados por tema em `analysis/labels/sample.csv` (rótulo vazio; nunca sobrescreve). |

Pastas de dados (`data/`): `hourly/` (charts + visitas por hora), `daily/` (charts completos, busca, detalhes), `passes/`, `steam/`, `steam_new/`, `play/`, `clones/`, `youtube/`, `youtube_themes/`, `trends/`, `tiktok/`, `cohort/` (amostra aleatória de jogos novos acompanhados 45 dias, `registry.json`), `groups/`, `icons/`, `rotrends/`, `games_meta.json`, `manual/` e `legacy/` (coletas antigas). Detalhes de cada uma no `README.md`.

## Workflows

- `.github/workflows/collect.yml`: `schedule` de hora em hora (:19) e diário (06:41 UTC), mais `workflow_dispatch` com `mode` (`both`, `hourly`, `daily`, `extra`, `tiktok`, `market`). Execuções horárias e longas ficam em grupos de concorrência separados (a diária leva ~3 h). Commit com rebase e 3 tentativas.
- `.github/workflows/analyze.yml`: semanal (segunda 09:00 UTC) + manual. Roda `label_sample.py` e `analyze.py --days 28` e commita o resultado.
- **Disparo externo:** o `schedule` do GitHub falhou várias vezes neste repo, então no repo original os dois workflows são disparados por um cron externo gratuito (cron-job.org) que chama a API `POST /repos/<dono>/lighthouse/actions/workflows/<arquivo>/dispatches` com um PAT fine-grained (permissão *Actions: read and write* só neste repo). Um fork **não herda** isso: veja `docs/fork.md`.
- Repo público = minutos de Actions grátis. Num fork privado os minutos contam na cota do usuário.

Variáveis de repositório opcionais: `STATS_EVERY_H` (1), `COHORT_SAMPLE` (4000), `COHORT_TRACK_CAP` (30000), `ROTRENDS_CAP` (60), `STEAM_NEW_DAYS` (60), `PLAY_CAP` (2000), `CLONE_CAP` (150). Secrets opcionais: `YT_API_KEY` (YouTube Data API v3), `APIFY_TOKEN` (TikTok).

## Análise

- Automática (sem IA): `analyze.py`, seções 0–9 descritas no `README.md`.
- Reanálise estatística completa (feita pelo Claude **só quando pedida**): procedimento passo a passo em `docs/analises.md`, junto com o histórico do que já se concluiu.
- Rodar local: `pip install -r analysis/requirements.txt && python analysis/analyze.py --days 28`.

## Limites conhecidos

- APIs da Roblox usadas (explore, search, games) não são documentadas; podem mudar sem aviso. IDs de universo pulam milhões às vezes (o coletor acha a fronteira por busca binária).
- Google Trends (`pytrends`) pode ser bloqueado em IPs do GitHub; séries vão de 0 a 100 relativas ao próprio pico (compare o tema com ele mesmo). Arquivos anteriores a 2026-12-07 tinham âncora errada e são ignorados.
- TikTok: só hashtags (busca dá 403); algumas hashtags voltam com 0 vídeos.
- **SteamDB** proíbe coleta automática; `steam_new` usa a loja da Steam. **Play Store:** `/_/` (Top charts) e `/store/search` são bloqueados no robots.txt e não devem ser usados; "crescendo" vem da diferença de instalações entre dias.
- **Rotrends:** os Termos de Uso do site (seção 3) proíbem coleta automatizada sem API documentada ou consentimento escrito. O passo ainda existe no código; num fork, recomenda-se desligar com a variável `ROTRENDS_CAP=0` ou remover a função.
- Indisponível por natureza: receita real em Robux, vendas de game pass, retenção D1/D7 de concorrentes, Discord.
- Classificação de temas por palavra-chave tem erro (~0,73 de precisão/sensibilidade em teste); modelo treinado só compensaria com ~500+ rótulos.
- Os números absolutos sobem em férias/feriados; leia tudo **relativo ao mercado**.
- O índice de oportunidade tem pesos hipotéticos até o backtest (seção 7) ter dados (~44 dias após o primeiro índice).
