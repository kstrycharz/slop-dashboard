# training.md — phi3-briefing Model Training & Setup

## Goal

Train / configure a local `phi3:mini`-based model (`phi3-briefing`) inside the Ollama container to produce structured daily financial briefings covering:

- **News summarization** — top market-moving and cyber/DIB headlines
- **Stock outlook** — hold/watch/trim signals grounded in live portfolio data
- **Custom finance picks** — actionable ideas from sector trends in context
- **Overall summary** — one coherent morning briefing card

The model runs on **CUDA** (NVIDIA GPU) inside Docker for fast, low-latency inference.

---

## Architecture

```
docker-compose
 ├── ollama          ← Ollama server, GPU-enabled, phi3-briefing loaded
 ├── api             ← FastAPI, calls ollama via OLLAMA_BRIEFING_MODEL
 └── workers         ← Pollers (news, portfolio, weather) → Redis cache
```

Data flow: `workers → Redis → api → Ollama (phi3-briefing) → briefing JSON`

---

## Files Created

| File | Purpose |
|---|---|
| `modelfiles/phi3-briefing.Modelfile` | Custom Ollama Modelfile — extends phi3:mini |
| `scripts/ollama/init_models.sh` | One-shot script to pull base models + build custom model |
| `docker-compose.yml` | Updated — CUDA enabled for Ollama service |
| `api/services/ollama.py` | Updated — briefing calls use `OLLAMA_BRIEFING_MODEL` |

---

## Step 1 — Enable CUDA in Docker

Requires **NVIDIA Container Toolkit** on the host:

```bash
# Ubuntu host — install toolkit
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
  | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
  | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
sudo apt-get update && sudo apt-get install -y nvidia-container-toolkit
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker

# Verify
docker run --rm --gpus all nvidia/cuda:12.0-base-ubuntu22.04 nvidia-smi
```

The `docker-compose.yml` Ollama service now has GPU reservations enabled (no longer commented out).

---

## Step 2 — Custom Modelfile (`phi3-briefing`)

Location: `modelfiles/phi3-briefing.Modelfile`

### What it does

- **Base:** `phi3:mini` (Q4_K_M quantization, 2.3 GB VRAM)
- **Temperature:** 0.15 — deterministic, low hallucination risk
- **Context window:** 4096 tokens — fits full portfolio + 10 headlines
- **System prompt:** Defines 4 modes: BRIEFING, PORTFOLIO ANALYSIS, NEWS SENTIMENT, CYBER DIGEST
- **Hard rules baked in:** No invented prices or data, JSON format discipline, concise output

### Inference parameters tuned for finance

| Parameter | Value | Reason |
|---|---|---|
| `temperature` | 0.15 | Factual grounding over creativity |
| `top_p` | 0.9 | Keeps diversity in phrasing while staying grounded |
| `repeat_penalty` | 1.1 | Prevents looping/padding in briefings |
| `num_predict` | 1024 | Enough for full briefing, not wasteful |
| `num_ctx` | 4096 | Fits portfolio JSON + 10 news articles |

---

## Step 3 — Build the Custom Model

### Option A — Automated (recommended)

After starting the stack, run the init script from the host:

```bash
# Start Ollama first
docker compose up -d ollama

# Run model init (pulls phi3:mini + gemma2:2b + builds phi3-briefing)
docker exec dashboard-ollama bash /modelfiles/../scripts/ollama/init_models.sh
# OR from host directly:
bash scripts/ollama/init_models.sh
```

### Option B — Manual via Ollama CLI inside container

```bash
docker exec -it dashboard-ollama bash

# Pull base
ollama pull phi3:mini
ollama pull gemma2:2b

# Build custom model from Modelfile
ollama create phi3-briefing -f /modelfiles/phi3-briefing.Modelfile

# Verify
ollama list
ollama run phi3-briefing "Test: what is your role?"
```

### Option C — API create call

```bash
curl -X POST http://localhost:11434/api/create \
  -H "Content-Type: application/json" \
  -d "{\"name\":\"phi3-briefing\",\"modelfile\":\"$(cat modelfiles/phi3-briefing.Modelfile | jq -Rs .)\"}"
```

---

## Step 4 — Environment Variables

Add to `.env`:

```env
OLLAMA_MODEL=phi3:mini
OLLAMA_BRIEFING_MODEL=phi3-briefing
```

`OLLAMA_BRIEFING_MODEL` is picked up by `api/services/ollama.py` — `generate_briefing()` automatically routes to the custom model while all other agents continue using `phi3:mini`.

---

## Step 5 — Verify GPU Inference

```bash
# Check Ollama sees GPU
docker exec dashboard-ollama ollama ps

# Run a test briefing and time it
time curl -s -X POST http://localhost:11434/api/chat \
  -H "Content-Type: application/json" \
  -d '{
    "model": "phi3-briefing",
    "messages": [{"role":"user","content":"Generate my morning briefing from this context: {\"portfolio_summary\":{\"total_value\":50000,\"daily_pnl\":\"+1.2%\"},\"top_news\":[\"Fed holds rates\",\"AAPL beats earnings\"],\"weather\":{\"condition\":\"sunny\"}}"}],
    "stream": false
  }' | jq -r '.message.content'
```

GPU inference target: **< 3 seconds** for a full briefing on phi3:mini.

---

## Step 6 — Full Stack Startup Order

```bash
# First time
docker compose up -d ollama
docker exec dashboard-ollama bash /modelfiles/../scripts/ollama/init_models.sh   # build models

# Then bring up everything
docker compose up -d

# Check briefing endpoint
curl http://localhost:8000/ai/briefing
```

---

## Phase 2 — RAG Layer (Planned)

Add **ChromaDB** for vector retrieval to give the model historical context:

```yaml
# docker-compose addition (future)
chroma:
  image: chromadb/chroma:latest
  volumes:
    - chroma_data:/chroma/chroma
  networks:
    - internal
```

- Embed past news + price outcomes into Chroma
- Retriever pulls top-k similar events before each analysis call
- Improves signal accuracy without model retraining

---

## Phase 3 — LoRA Fine-tuning (Future)

Collect agent outputs + user feedback (agree/disagree signals) over 4-8 weeks, then fine-tune:

```bash
# Tools: axolotl + LoRA on CUDA
pip install axolotl
accelerate launch -m axolotl.cli.train configs/phi3-finance-lora.yml
# Export to GGUF → reload into Ollama
```

Dataset target: 500+ portfolio decisions with outcomes, news → price action pairs.

---

## Troubleshooting

| Issue | Fix |
|---|---|
| `phi3-briefing` not found | Run `init_models.sh` or Option B manual build |
| Ollama ignoring GPU | Verify `nvidia-ctk` installed, restart Docker daemon |
| `CUDA out of memory` | Reduce `OLLAMA_NUM_PARALLEL=1`, or switch base to `gemma2:2b` |
| JSON parse errors from model | Lower `temperature` to 0.1, increase `repeat_penalty` to 1.15 in Modelfile, rebuild |
| Briefing too slow (>10s) | Check `ollama ps` — if running on CPU, GPU passthrough failed |
