#!/usr/bin/env bash
# Laço do garimpo: roda a cada 5 min por até ~5h40 dentro do mesmo job (o agendamento do GitHub é irregular)
# e, no fim, dispara a si mesmo de novo (workflow_dispatch é permitido com o GITHUB_TOKEN).
set -u
LIMITE=${LIMITE_SEG:-20400}   # 5h40
INICIO=$(date +%s)
publica() {
  ( cd dados && rm -rf .git && git init -q -b dados && git add -A &&
    git -c user.name="renews-garimpo" -c user.email="renews-garimpo@users.noreply.github.com" commit -qm "garimpo $(date -u +%FT%TZ)" &&
    git push -qf "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" dados ) || echo "falha ao publicar"
}
while :; do
  python garimpo.py dados || echo "rodada com erro"
  publica
  AGORA=$(date +%s)
  [ $((AGORA - INICIO + 300)) -ge "$LIMITE" ] && break
  sleep $((300 - AGORA % 300 + 5))
done
curl -s -X POST -H "Authorization: Bearer ${GH_TOKEN}" -H "Accept: application/vnd.github+json" \
  "https://api.github.com/repos/${GITHUB_REPOSITORY}/actions/workflows/garimpo.yml/dispatches" -d '{"ref":"main"}' \
  && echo "próximo turno disparado"
