# Usar o Radar no seu fork

O fork traz o código **e todo o histórico de dados** (`data/`), então a análise já funciona no primeiro dia. Para continuar coletando no seu fork:

## 1. Ligar o Actions

GitHub desliga workflows em forks. No seu fork: aba **Actions** → *I understand my workflows, go ahead and enable them*. Os `schedule` de forks também ficam desligados até você habilitar cada workflow (`collect` e `analyze`) na lista à esquerda.

Em *Settings → Actions → General → Workflow permissions*, escolha **Read and write permissions** (os workflows commitam os dados).

## 2. Escolher como disparar

- **Simples:** confie no `schedule` do próprio GitHub (`collect.yml` e `analyze.yml`). Ele pode atrasar ou pular execuções em horários de pico; no repo original falhou o bastante para trocarmos pelo item seguinte.
- **Confiável (o que o repo original usa):** um cron externo gratuito (por exemplo cron-job.org) que faz `POST` na API do GitHub:

  ```
  POST https://api.github.com/repos/<seu-usuario>/lighthouse/actions/workflows/collect.yml/dispatches
  Headers: Authorization: Bearer <SEU_PAT>, Accept: application/vnd.github+json, X-GitHub-Api-Version: 2022-11-28
  Body: {"ref":"main","inputs":{"mode":"hourly"}}
  ```

  Agendas usadas no original: `hourly` a cada hora no minuto 19; `both` (ou `daily` + `extra`) uma vez por dia de madrugada; `analyze.yml` (body `{"ref":"main"}`) toda segunda de manhã. Resposta esperada: `204`.

  O PAT deve ser **fine-grained**, só no repositório `lighthouse` do seu usuário, com permissão **Actions: Read and write**, e com validade definida. Crie o seu: o do repo original não é compartilhado. **Nunca** coloque o PAT em arquivo do repo.

## 3. Secrets e variáveis (opcionais)

Em *Settings → Secrets and variables → Actions*:

| Nome | Tipo | Para quê | Sem ele |
| --- | --- | --- | --- |
| `YT_API_KEY` | secret | YouTube Data API v3 (Google Cloud, grátis) | passos de YouTube pulam |
| `APIFY_TOKEN` | secret | TikTok via Apify (~US$2–3/mês, cabe no crédito grátis) | passo de TikTok pula |
| `ROTRENDS_CAP` | variável | jogos consultados no Rotrends por dia | padrão 60; **recomendado `0`** (ToS do Rotrends proíbe robôs) |
| `STATS_EVERY_H`, `COHORT_SAMPLE`, `COHORT_TRACK_CAP` | variáveis | ritmo da coleta | padrões no `README.md` |

## 4. Público ou privado

Fork de repo público é público. Minutos de Actions são grátis em repo público; num repo privado contam na sua cota (a coleta diária leva ~3 h). Os dados são só de APIs públicas.

## 5. Manter-se atualizado

Seu fork é **independente**: trabalhe nele e não abra PR para o repositório original (ao abrir um PR no GitHub, troque o *base repository* para o seu fork). Para só **puxar** melhorias do original (leitura): `git remote add upstream https://github.com/gabrielsponda/lighthouse.git`, depois `git fetch upstream && git merge upstream/main`. Conflitos em `data/` são normais (os dois lados commitam dados); prefira manter os seus. Nunca faça `git push upstream`.
