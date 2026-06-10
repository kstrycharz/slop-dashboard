#!/bin/bash
# First-time setup for Linux/macOS.
# Run from the project root: bash scripts/setup.sh
set -e

echo "=== Intelligence Dashboard — Setup ==="
echo ""

# ── 1. Dependency checks ───────────────────────────────────────────────────
command -v docker >/dev/null 2>&1 || {
  echo "ERROR: Docker not found. Install at https://docs.docker.com/engine/install/"
  exit 1
}
docker compose version >/dev/null 2>&1 || {
  echo "ERROR: Docker Compose v2 not found. Update Docker Desktop or install the plugin."
  exit 1
}
echo "[1/5] Docker OK"

# ── 2. Create .env from example if missing ────────────────────────────────
if [ ! -f .env ]; then
  cp .env.example .env
  echo "[2/5] Created .env from .env.example"
else
  echo "[2/5] .env already exists — skipping copy"
fi

# Generate Infisical keys if they're blank (required for vault to start)
if ! grep -q "^INFISICAL_ENCRYPTION_KEY=.\{8\}" .env; then
  KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))" 2>/dev/null || \
        openssl rand -hex 32)
  SECRET=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))" 2>/dev/null || \
           openssl rand -hex 32)
  # Replace the blank lines in .env
  sed -i "s|^INFISICAL_ENCRYPTION_KEY=.*|INFISICAL_ENCRYPTION_KEY=${KEY}|" .env
  sed -i "s|^INFISICAL_AUTH_SECRET=.*|INFISICAL_AUTH_SECRET=${SECRET}|" .env
  echo "    Generated INFISICAL_ENCRYPTION_KEY and INFISICAL_AUTH_SECRET"
fi

# ── 3. Build images ────────────────────────────────────────────────────────
echo "[3/5] Building Docker images..."
docker compose build --quiet
echo "    Images built"

# ── 4. Start stack ─────────────────────────────────────────────────────────
echo "[4/5] Starting services..."
docker compose up -d

# Wait for API to be healthy
echo "    Waiting for API to be ready..."
for i in $(seq 1 30); do
  if curl -sf http://localhost:8000/health >/dev/null 2>&1; then
    echo "    API is up"
    break
  fi
  if [ "$i" -eq 30 ]; then
    echo "    WARNING: API did not respond after 60s — check: docker compose logs api"
  fi
  sleep 2
done

# ── 5. Summary ─────────────────────────────────────────────────────────────
echo ""
echo "[5/5] Setup complete!"
echo ""
echo "  Dashboard:   http://localhost:8000"
echo "  Admin:       http://localhost:8000/admin"
echo "  Mobile:      http://localhost:8000/mobile"
echo "  Vault UI:    http://localhost:8080"
echo "  API Docs:    http://localhost:8000/docs"
echo ""
echo "Next steps:"
echo "  1. Open http://localhost:8000/admin to connect Robinhood and configure settings"
echo "  2. Ollama is pulling AI models in the background (~3-4 GB)"
echo "     Watch progress: docker compose logs -f ollama-init"
echo "  3. (Optional) Enable GPU: docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d"
echo "  4. (Optional) Restrict network egress: sudo bash scripts/firewall.sh"
echo ""
echo "View all logs: docker compose logs -f"
