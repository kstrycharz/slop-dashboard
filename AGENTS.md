# AGENTS.md — AI Agent Layer

## Overview

This document tracks all AI agents running in the Ollama layer, their purposes, model choices, training plans, and prompt strategies.

The AI layer runs locally via **Ollama** and is optimized for low-resource hardware (see Hardware Constraints below).

---

## Hardware Constraints

Target hardware: low-spec (exact specs TBD — likely LattePanda or similar SBC).

**Model selection criteria:**
- Prefer quantized models (Q4_K_M sweet spot for quality/speed)
- Max ~7B parameters for inference speed
- GGUF format via Ollama

**Recommended base models (ranked by efficiency):**
| Model | Size | Use Case |
|---|---|---|
| `phi3:mini` | 2.3GB | Fast general reasoning, good for analysis |
| `gemma2:2b` | 1.6GB | Fastest, lightweight summaries |
| `mistral:7b-instruct-q4_K_M` | 4.1GB | Best quality, needs decent RAM |
| `tinyllama` | 637MB | Absolute minimum, limited reasoning |

**Current default:** `phi3:mini` — best balance of speed and financial reasoning on constrained hardware.

---

## Agents

### 1. Portfolio Analyst Agent
**Purpose:** Analyze current Robinhood holdings, generate buy/hold/sell signals, flag risk concentrations.

**Trigger:** Every 10 minutes during market hours, on-demand via API.

**Input context:**
- Current holdings with P&L
- Daily movers
- Recent news headlines for held tickers

**Output:**
```json
{
  "signals": [{"ticker": "AAPL", "signal": "hold", "reason": "..."}],
  "top_risk": "...",
  "summary": "..."
}
```

**Prompt strategy:** System prompt sets agent as a conservative financial analyst. User prompt injects live portfolio JSON. No hallucinated prices — all data grounded in live feed.

**Model:** `phi3:mini`

---

### 2. News Sentiment Agent
**Purpose:** Score each news article by sentiment and relevance to held tickers and watchlist.

**Trigger:** Each time news_poller fetches new articles.

**Input context:**
- Article headline + summary
- List of held tickers

**Output:**
```json
{
  "ticker": "AAPL",
  "sentiment": "negative",
  "score": -0.72,
  "impact": "earnings guidance cut"
}
```

**Model:** `gemma2:2b` (fast, high throughput for many articles)

---

### 3. Daily Briefing Agent
**Purpose:** Generate a 3-5 sentence morning briefing combining portfolio status, top news, and market conditions.

**Trigger:** 8:00 AM ET daily (before market open).

**Input context:**
- Portfolio snapshot
- Overnight news digest
- Weather (affects mood/context)

**Output:** Plain text briefing displayed as dashboard hero card.

**Model:** `phi3:mini`

---

### 4. Cybersecurity/DIB Intelligence Agent
**Purpose:** Summarize and prioritize cyber/AI/defense news. Flag items relevant to Defense Industrial Base (DIB) contractors and CMMC compliance.

**Trigger:** Every 30 minutes.

**Input context:**
- Raw cyber/DIB RSS feed items

**Output:**
- Priority-ranked summaries
- Tags: `[cmmc]`, `[ai]`, `[dib]`, `[threat]`

**Model:** `phi3:mini`

---

### 5. ESPP/Moog Analyst Agent (Future)
**Purpose:** Track Moog.B (MOG.B) position from ESPP, analyze discount vs current price, flag optimal sell windows.

**Status:** Blocked on Empower integration. Moog.B price feeds via yfinance in the meantime.

**Model:** `phi3:mini`

---

## Training Plan

> Kyle will work with Claude to fine-tune or prompt-tune models for financial domain tasks.

### Phase 1 — Prompt Engineering (Now)
- Craft system prompts for each agent
- Evaluate output quality on real portfolio data
- No training required, zero cost

### Phase 2 — RAG Layer (Near-term)
- Embed historical news + price action into a vector store (ChromaDB — lightweight, runs locally)
- Agents retrieve relevant historical context before answering
- Improves picks without model training

### Phase 3 — Fine-tuning (Future)
- Collect agent outputs + user feedback (agree/disagree with signal)
- Fine-tune `phi3:mini` or `gemma2:2b` using LoRA (low-rank adaptation) — works on CPU
- Tools: `llama.cpp` + `axolotl` for LoRA training
- Dataset: portfolio decisions, news outcomes, market movements

---

## API Endpoints (AI Layer)

```
POST /ai/analyze-portfolio     ← on-demand portfolio analysis
POST /ai/sentiment             ← score a news article
GET  /ai/briefing              ← today's morning briefing
GET  /ai/cyber-digest          ← prioritized cyber/DIB summary
GET  /ai/status                ← ollama health + loaded model
```

---

## Notes

- All agents are stateless — context is injected per-call from Redis cache
- No financial decisions should be taken solely on agent output (disclaimer)
- Agent prompts are versioned in `api/services/ollama.py`
- Future: swap Ollama for Claude API for higher-quality analysis on non-constrained hardware
