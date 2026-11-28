---
name: docker-cleanup
description: Limpeza de disco do Docker. Use quando o usuário pede para limpar/limpeza de imagens/containers/disco do Docker, ou pergunta "quanto espaço o docker usa/libera".
---

# Limpeza do Docker

Terse, PT-BR. Nunca finja sucesso: reporte o que realmente saiu.

## 1. Inspecionar
```sh
docker system df
```
Mostre o resumo (imagens/containers/volumes/cache e o `RECLAIMABLE`).

## 2. Limpar dangling images (só com escopo confirmado)
Rode `docker image prune -f` **apenas** quando o usuário pedir limpeza de imagens
dangling ou concordar com esse escopo:
```sh
docker image prune -f
```
O prune imprime `Total reclaimed space: <valor>` — reporte ESSE valor real.

> A coluna `RECLAIMABLE` do `docker system df` é uma estimativa separada, NÃO é o que
> foi liberado. Não confunda os dois.

## 3. Fechar
```sh
docker system df
```
Reporte o antes/depois e o `Total reclaimed space` real do prune.

## Regras
- Remover volumes ou dados do usuário exige confirmação explícita.
- Nunca invente número de espaço liberado; use só o que o comando imprimir.