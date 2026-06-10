#!/bin/bash
# Pulls base model and builds the phi3-briefing custom model in Ollama.
# Run once after `docker compose up ollama` or on container restart.

set -e

OLLAMA_HOST="${OLLAMA_HOST:-http://localhost:11434}"
MODELFILE_PATH="${MODELFILE_PATH:-/modelfiles/phi3-briefing.Modelfile}"

echo "[init_models] Waiting for Ollama to be ready..."
until curl -sf "${OLLAMA_HOST}/api/tags" > /dev/null; do
  sleep 2
done
echo "[init_models] Ollama is up."

echo "[init_models] Pulling phi3:mini base model..."
curl -sf -X POST "${OLLAMA_HOST}/api/pull" \
  -H "Content-Type: application/json" \
  -d '{"name":"phi3:mini","stream":false}' | jq -r '.status // "done"'

echo "[init_models] Pulling gemma2:2b for sentiment..."
curl -sf -X POST "${OLLAMA_HOST}/api/pull" \
  -H "Content-Type: application/json" \
  -d '{"name":"gemma2:2b","stream":false}' | jq -r '.status // "done"'

echo "[init_models] Building phi3-briefing custom model..."
MODELFILE_CONTENT=$(cat "${MODELFILE_PATH}")
curl -sf -X POST "${OLLAMA_HOST}/api/create" \
  -H "Content-Type: application/json" \
  -d "{\"name\":\"phi3-briefing\",\"modelfile\":$(echo "${MODELFILE_CONTENT}" | jq -Rs .)}" \
  | jq -r '.status // "created"'

echo "[init_models] Done. Active models:"
curl -sf "${OLLAMA_HOST}/api/tags" | jq -r '.models[].name'
