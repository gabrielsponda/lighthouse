# lighthouse

Radar de tendências do Roblox (e sinais da Steam) para achar fórmulas de jogo em ascensão e ainda não saturadas.

## O que coleta
- **De hora em hora** (`python collect.py hourly`): charts oficiais da home do Roblox (Top Trending, Up-and-Coming, Top Playing Now) em global/BR/US × PC/celular, mais todos os charts (não só os principais), votos, e visitas/favoritos/jogando de **todos** os jogos dos charts em `stats` (`[visitas, favoritos, jogando]`), para medir visitas por hora. Saída: `data/hourly/AAAA-MM-DD/<hora>.json`.
- **Diariamente** (`python collect.py daily`): busca do Roblox para cada fórmula em `terms.json` (saturação, com votos e criador) e estatísticas de todos os jogos vistos (visitas, favoritos, votos, preço de acesso, máx. jogadores) → `data/daily/`; game passes (nome e preço) dos ~150 jogos mais importantes, começando pelo Top Earning → `data/passes/`; e sinais da Steam (mais jogados, mais vendidos, lançamentos, SteamSpy 2 semanas, tags e jogadores ao vivo, e os 100 próximos lançamentos mais desejados na wishlist) → `data/steam/`; e YouTube (vídeos de Roblox mais vistos publicados nas últimas 24h/7d/30d em PT e EN, e buzz dos 20 jogos em Top Trending; precisa do secret `YT_API_KEY`) → `data/youtube/` → `data/steam/`.

Roda via GitHub Actions (`.github/workflows/collect.yml`); cada coleta vira um commit. Disparo manual: aba Actions → collect → Run workflow.

## Fontes
APIs públicas da Roblox (explore-api, search-api, games API — não documentadas oficialmente, podem mudar), Steam Web API, Steam Store API e SteamSpy (estimativas). `data/manual/` tem a primeira coleta manual de 2026-11-29.
