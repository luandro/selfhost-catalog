---
name: service-advice
description: Recomendação de serviço self-hosted. Use quando o usuário pergunta qual serviço/self-hosted usar para X (mídia, fotos, arquivos, dashboard, monitoramento), ou pede recomendação.
---

# Recomendação de serviço (só aconselhar, não instalar)

Terse, PT-BR. Instalar é outro skill (`selfhost-install`); aqui você só recomenda.

## 1. Buscar a recomendação curada (um caso de uso por chamada)
```sh
selfhost-install --recommend photos     # ou: media, files, dashboard, monitoring, passwords
```
A primeira linha (`RECOMMENDED:`) é a escolha padrão — use ela. As linhas `alt:` são alternativas.
Sem caso de uso curado, liste os disponíveis: `selfhost-install --recommend`.

## 2. Fallback (sem recomendação curada)
```sh
selfhost-install --list --term <media|photos|files|dashboard|monitoring>
```
Sem bom resultado, use `--list` sem filtro. Se precisar da descrição das linhas, leia
`data/catalog.min.json` (campo `entries`) no repo `selfhost-catalog`.

## 3. Responder
Retorne UMA recomendação (a `RECOMMENDED`) + o motivo curto (coluna `why`) em PT-BR.
Não instale nada.