# PMO.md — Project Management & Decisions

## Project: Personal Intelligence Dashboard

**Owner:** Kyle  
**Stack decisions owner:** Kyle + Claude  
**Frontend:** Claude Design (separate repo)  
**Backend:** This repo

---

## Status

| Phase | Status | Notes |
|---|---|---|
| API + Data Layer | 🟡 In Progress | This repo |
| AI Agent Layer | 🟡 In Progress | Ollama, see AGENTS.md |
| Frontend | ⏳ Pending | Claude Design will consume this API |
| Empower Integration | ⏳ Blocked | No public API — Plaid route TBD |
| Deployment | ⏳ Pending | Linux server, display on LattePanda or Fire Stick |

---

## Architecture Decisions

### ADR-001: RSS over NewsAPI
**Decision:** Use RSS feeds + yfinance instead of NewsAPI or Alpha Vantage.  
**Reason:** 100% free, no rate limits, no API key dependency.  
**Trade-off:** Less structured filtering vs paid APIs. Mitigated by keyword matching in aggregator.

### ADR-002: Infisical for Secret Management
**Decision:** Self-hosted Infisical over HashiCorp Vault.  
**Reason:** Simpler to operate, open source (MIT), Docker-native, Python SDK.  
**Trade-off:** Less battle-tested than Vault at scale. Acceptable for personal use.

### ADR-003: Redis as Cache + PubSub
**Decision:** Redis for both caching worker output and WebSocket fan-out.  
**Reason:** Single dependency for two concerns, low memory footprint.  
**Trade-off:** Not persisted by default — acceptable since all data is re-fetchable.

### ADR-004: robin-stocks over Official Robinhood API
**Decision:** robin-stocks (unofficial) for Robinhood access.  
**Reason:** Official Robinhood API is in closed beta, institutional-only.  
**Trade-off:** Unofficial, could break on API changes. No read-only scope available.  
**Mitigation:** Containerized with network egress restricted to `*.robinhood.com` only.

### ADR-005: Ollama for Local AI
**Decision:** Ollama running phi3:mini as default model.  
**Reason:** Runs on constrained hardware, no cloud dependency, free.  
**Trade-off:** Lower quality than Claude/GPT-4. Mitigated by grounded prompts with live data.  
**Future:** API abstraction layer allows swapping to Claude API for higher-quality analysis.

### ADR-006: yfinance for ESPP/Moog.B Pricing
**Decision:** yfinance for MOG.B price tracking until Empower integration is built.  
**Reason:** Free, no API key, reliable for NYSE-listed stocks.

---

## Roadmap

### v0.1 — MVP (Current)
- [x] Project scaffolding
- [ ] Robinhood polling worker
- [ ] RSS news aggregation
- [ ] Weather (Open-Meteo)
- [ ] FastAPI with all endpoints
- [ ] WebSocket live push
- [ ] Docker Compose stack
- [ ] Infisical secrets

### v0.2 — AI Layer
- [ ] Ollama integration
- [ ] Portfolio Analyst agent
- [ ] News Sentiment agent
- [ ] Daily Briefing agent
- [ ] Cyber/DIB Intelligence agent

### v0.3 — ESPP + Empower
- [ ] Plaid integration research
- [ ] Empower retirement account connection
- [ ] ESPP/Moog.B analyst agent

### v0.4 — Display Layer
- [ ] LattePanda deployment config
- [ ] Fire Stick / Android TV compatibility research
- [ ] Kiosk mode config

### v0.5 — Fine-tuning
- [ ] Feedback collection mechanism
- [ ] LoRA fine-tune pipeline (see AGENTS.md Phase 3)
- [ ] ChromaDB RAG layer

---

## Open Questions

| # | Question | Owner | Status |
|---|---|---|---|
| 1 | Fire Stick vs LattePanda as primary display? | Kyle | Open |
| 2 | Empower: Plaid vs browser scraping? | Kyle | Open |
| 3 | Linux server specs for deployment? | Kyle | Open |
| 4 | Network egress firewall — iptables vs Docker networks? | Kyle/Claude | Open |
| 5 | Dashboard refresh rate preference? | Kyle | Open |

---

## Dependencies / External Accounts Needed

| Service | Purpose | Status | URL |
|---|---|---|---|
| Robinhood account | Portfolio data | ✅ Have it | — |
| Infisical (self-hosted) | Secret management | 🟡 Setup needed | docker-compose |
| Ollama | Local AI inference | 🟡 Install needed | ollama.ai |
| Open-Meteo | Weather | ✅ No account needed | open-meteo.com |
| yfinance | Stock prices | ✅ No account needed | pip install |
