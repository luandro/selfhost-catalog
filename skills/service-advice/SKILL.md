---
name: service-advice
description: Recomendação de serviço self-hosted. Use quando o usuário pergunta qual serviço/self-hosted usar para X (mídia, fotos, arquivos, dashboard, monitoramento), ou pede recomendação.
---

# Recomendação de serviço (só aconselhar, não instalar)

Terse, PT-BR. Instalar é outro skill (`selfhost-install`); aqui você só recomenda.

## 1. Buscar no catálogo (um termo por chamada)
```sh
selfhost-install --list --term <media|photos|files|dashboard|monitoring>
```
Sem bom resultado, use `--list` sem filtro.

## 2. Detalhar
Se precisar da descrição das linhas que casam, leia `data/catalog.min.json`
(campo `entries`) no repo `selfhost-catalog`.

## 3. Responder
Retorne UMA recomendação + motivo curto + disponibilidade de receita:
- receita verificada (verified recipe), ou
- verify-guess (palpite não verificado).

Tudo em PT-BR. Não instale nada.