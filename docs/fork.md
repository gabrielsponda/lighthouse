# Usar o Radar no seu fork: guia passo a passo

O fork traz o código **e todo o histórico de dados** (`data/`), então a análise já funciona no primeiro dia. As chaves e segredos do repositório original **não vêm junto** (o GitHub nunca copia secrets para forks). Para a coleta continuar no seu fork, você cria as suas, seguindo os passos abaixo. Nada disso vai em arquivo do repo: tudo fica nas configurações do GitHub ou do cron-job.org.

Nos exemplos, troque `SEU_USUARIO` pelo seu usuário do GitHub.

| Item | Obrigatório? | Custo |
| --- | --- | --- |
| 1. Ligar Actions + permissão de escrita | Sim | grátis (repo público) |
| 2. `ROTRENDS_CAP=0` | Recomendado | grátis |
| 3. `YT_API_KEY` (YouTube) | Recomendado | grátis (cota diária) |
| 4. `APIFY_TOKEN` (TikTok) | Opcional | ~US$2–3/mês, dentro do crédito grátis de US$5 |
| 5. PAT fine-grained | Sim, para o cron | grátis |
| 6. 3 jobs no cron-job.org | Sim | grátis |

## 1. Ligar o Actions no fork

1. No seu fork (`https://github.com/SEU_USUARIO/lighthouse`), abra a aba **Actions** e clique em **I understand my workflows, go ahead and enable them**.
2. Vá em **Settings → Actions → General**. Em *Workflow permissions*, marque **Read and write permissions** e clique em **Save**. Os workflows commitam os dados, então precisam escrever.
3. Teste: **Actions → collect → Run workflow**, escolha `mode: hourly` e clique em **Run workflow**. Em ~2–5 min deve aparecer um commit `data: ...` na `main`.

## 2. Desligar o Rotrends (recomendado)

Os Termos de Uso do Rotrends (seção 3) proíbem coleta automatizada.

**Settings → Secrets and variables → Actions → aba Variables → New repository variable**: Name `ROTRENDS_CAP`, Value `0`.

## 3. Chave do YouTube (`YT_API_KEY`)

Sem ela, os passos de YouTube só pulam. O coletor usa ~6 mil das 10 mil unidades grátis por dia.

1. Entre em https://console.cloud.google.com com sua conta Google.
2. No seletor de projeto (topo), clique em **New project**, dê um nome (ex.: `radar`) e crie.
3. Menu **APIs & Services → Library**, busque **YouTube Data API v3** e clique em **Enable**.
4. **APIs & Services → Credentials → Create credentials → API key**. Copie a chave.
5. Na chave criada, clique em **Edit API key** e, em *API restrictions*, escolha **Restrict key** e marque só **YouTube Data API v3**. Salve.
6. No fork: **Settings → Secrets and variables → Actions → aba Secrets → New repository secret**: Name `YT_API_KEY`, Secret = a chave.

Não precisa de cartão nem de faturamento para essa API.

## 4. Token da Apify para TikTok (`APIFY_TOKEN`, opcional)

Sem ele, o passo de TikTok só pula. Com os padrões (22 hashtags × 15 vídeos/dia) gasta ~US$0,06 por dia, dentro do crédito grátis mensal de US$5 do plano free.

1. Crie conta em https://apify.com (plano Free).
2. Abra a página do ator `igolaizola/tiktok-scraper` na Apify Store. Se ela pedir para aceitar os termos ou "Try for free", aceite uma vez.
3. **Settings → API & Integrations**: copie o **Personal API token**.
4. No fork: novo **secret** `APIFY_TOKEN` com esse token.

## 5. Token do GitHub para o cron (PAT fine-grained)

O cron externo usa esse token para mandar o GitHub rodar os workflows.

1. Abra https://github.com/settings/personal-access-tokens/new (Settings → Developer settings → Personal access tokens → **Fine-grained tokens** → Generate new token).
2. **Token name**: `radar-cron`. **Expiration**: escolha uma data (ex.: 1 ano) e anote no calendário para renovar.
3. **Resource owner**: seu usuário.
4. **Repository access**: **Only select repositories** → `SEU_USUARIO/lighthouse`.
5. **Permissions → Repository permissions → Actions: Read and write**. (Metadata: Read-only entra sozinho.) Não marque mais nada.
6. **Generate token** e copie (começa com `github_pat_`). Ele só aparece uma vez.

Não cole esse token em arquivo, issue, PR nem chat. Ele vai só no cron-job.org.

## 6. Jobs no cron-job.org

Por que: o agendamento do próprio GitHub (`schedule`) atrasa ou pula execuções; no repo original falhou várias vezes. O cron-job.org é grátis e confiável.

Crie conta em https://cron-job.org, depois **Cronjobs → Create cronjob** para cada um dos 3 jobs abaixo. Em todos:

- **URL**: indicada abaixo
- **Schedule**: *Custom* com o horário indicado; **Time zone**: `America/Sao_Paulo`
- Aba **Advanced**:
  - **Request method**: `POST`
  - **Headers** (3):
    - `Authorization` = `Bearer github_pat_SEU_TOKEN`
    - `Accept` = `application/vnd.github+json`
    - `X-GitHub-Api-Version` = `2022-11-28`
  - **Request body**: o JSON indicado
- Ative **Notify me when execution fails** para saber se o token expirar.

### Job A: coleta horária

- **Title**: `radar hourly`
- **URL**: `https://api.github.com/repos/SEU_USUARIO/lighthouse/actions/workflows/collect.yml/dispatches`
- **Schedule**: todo dia, toda hora, minuto **19**
- **Body**: `{"ref":"main","inputs":{"mode":"hourly"}}`

### Job B: coleta diária

Roda os passos longos: charts completos, busca, game passes, Steam, YouTube, coorte de jogos novos, sinais, Google Trends e TikTok (~3 h).

- **Title**: `radar daily`
- **URL**: a mesma do job A
- **Schedule**: todo dia às **03:41**
- **Body**: `{"ref":"main","inputs":{"mode":"daily"}}`

### Job C: análise semanal (estatística, sem IA)

- **Title**: `radar analyze`
- **URL**: `https://api.github.com/repos/SEU_USUARIO/lighthouse/actions/workflows/analyze.yml/dispatches`
- **Schedule**: toda **segunda** às **06:17**
- **Body**: `{"ref":"main"}`

### Testar cada job

1. No cron-job.org, abra o job e clique em **Test run**. A resposta esperada é **204 No Content** (sem corpo).
   - `401`: token errado ou expirado.
   - `403`: o token não tem *Actions: Read and write* ou não inclui o repositório.
   - `404`: URL errada (usuário, nome do repo ou do arquivo) ou o token não enxerga o repo.
   - `422`: body errado (ex.: `ref` diferente de `main`, ou `mode` inválido).
2. No GitHub, aba **Actions**: deve aparecer uma execução nova com o evento `workflow_dispatch`.
3. Quando ela termina: commit `data: AAAA-MM-DDTHHMMZ` (coleta) ou `analysis: AAAA-MM-DD` (análise) na `main`. O job B leva horas; os dados aparecem em `data/daily/`, `data/cohort/` etc.

Teste alternativo pelo terminal:

```bash
curl -i -X POST \
  -H "Authorization: Bearer github_pat_SEU_TOKEN" \
  -H "Accept: application/vnd.github+json" \
  -H "X-GitHub-Api-Version: 2022-11-28" \
  https://api.github.com/repos/SEU_USUARIO/lighthouse/actions/workflows/collect.yml/dispatches \
  -d '{"ref":"main","inputs":{"mode":"hourly"}}'
```

O `schedule` dos workflows também pode disparar de vez em quando. A coleta diária agendada é pulada quando a do dia já foi feita. Outras execuções duplicadas não quebram nada: o commit faz rebase, e em repo público os minutos são grátis.

## 7. Variáveis opcionais

Em **Settings → Secrets and variables → Actions → Variables**:

| Variável | Padrão | Para quê |
| --- | --- | --- |
| `STATS_EVERY_H` | 1 | visitas horárias a cada N horas (suba para economizar minutos) |
| `COHORT_SAMPLE` | 4000 | IDs de jogos novos sorteados por dia (acima disso a Roblox responde 429) |
| `COHORT_TRACK_CAP` | 30000 | máximo de jogos da coorte acompanhados por dia |
| `ROTRENDS_CAP` | 60 | use `0` (passo 2) |
| `STEAM_NEW_DAYS` | 60 | dias de acompanhamento de cada lançamento da Steam |
| `PLAY_CAP` | 2000 | páginas de jogo lidas na Play Store por dia (`0` desliga) |
| `CLONE_CAP` | 150 | buscas de clone no Roblox por dia |

## 8. Manutenção

- **Token expirou** (cron falha com 401): gere outro PAT (passo 5) e troque o header `Authorization` nos 3 jobs.
- **Público ou privado:** fork de repo público é público. Em repo privado os minutos de Actions contam na sua cota (a coleta diária leva ~3 h por dia).
- **Seu fork é independente:** trabalhe nele e não abra PR para o repositório original. Ao abrir um PR no GitHub, troque o *base repository* para o seu fork. Para só **puxar** melhorias do original (leitura): `git remote add upstream https://github.com/gabrielsponda/lighthouse.git`, depois `git fetch upstream && git merge upstream/main`. Conflitos em `data/` são normais (os dois lados commitam dados); prefira manter os seus. Nunca faça `git push upstream`.
