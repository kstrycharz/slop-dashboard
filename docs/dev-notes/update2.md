# Dashboard Update Log
_Agent session — 2026-06-08_

---

## What changed this session

### 1. Portfolio AI Analysis — switched to prose output

**Before:** `analyze_portfolio()` called `gemma2:2b` with `json_mode=True` and parsed structured JSON (`signals[]`, `top_risk`, `summary`). The model frequently returned blank or malformed JSON when asked for prose, so the panel showed `—`.

**After:** `analyze_portfolio()` now calls `phi3-briefing` with `json_mode=False` and returns the raw text as `summary`. No JSON parsing.

**Why `phi3-briefing`:** `gemma2:2b` is tuned for structured JSON — it produces empty/garbage output when asked for free-form text. `phi3-briefing` is the same model already writing the morning briefing prose successfully.

**Files changed:**
- `api/services/ollama.py` — prompt rewritten, model switched, all JSON parsing removed
- `api/routers/ai.py` — `result["model"]` updated to `OLLAMA_BRIEFING_MODEL`

**Current prompt** (`SYSTEM_PROMPTS["portfolio_analyst"]`):
> Write exactly 3 short sentences. Sentence 1: overall portfolio direction today and total equity. Sentence 2: biggest mover up and biggest mover down with percentages. Sentence 3: one risk or opportunity from the news. Use ticker symbols. No markdown, no bullets, no extra text. Stop after 3 sentences.

**Rendering:** `panels.js` `P.aiPortfolio()` renders `d.summary` as prose — no signals table, no top_risk block. The `d.signals` and `d.top_risk` fields are always empty now but the render code still handles them in case they come back.

---

### 2. Morning Briefing — extended to 3 sentences

**Before:** 2 sentences — portfolio line + world headline.

**After:** 3 sentences — portfolio line, top stock-news headline, world headline.

**Prompt change** (`SYSTEM_PROMPTS["daily_briefing"]`):
- Added SENTENCE 2 — Markets: paraphrase the first stock-related headline from `watch_headlines`
- SENTENCE 3 — World: most significant non-market item
- Rule updated: "Exactly 3 sentences. Stop immediately after the period of sentence 3."

**File changed:** `api/services/ollama.py`

---

### 3. Portfolio panel — parse_error fallback (defensive)

Added fallback in `panels.js`: if `html` is still empty but `d.raw` exists on the response object (old stale cached result), renders the raw text rather than showing `—`. This is a safety net only — should never trigger with the current prose flow.

---

## Model roles (updated)

| Model | Task | Why |
|---|---|---|
| `phi3-briefing` | Morning briefing prose | Persona fine-tune, low temp |
| `phi3-briefing` | Portfolio analysis prose | **New** — prose output, same reason |
| `gemma2:2b` + `format:json` | Cyber digest, global digest | Better structured JSON |

---

## Outstanding / things to know

- **Cache must be cleared** after any prompt change — old result stays in Redis until TTL. Use admin "Force Regenerate" button or wait for TTL expiry.
- Portfolio analysis TTL key is `ai_analysis` → check `config/settings.py` or env for actual TTL value.
- The `d.signals` / `d.top_risk` rendering blocks in `panels.js` are dead code now (always empty). Safe to remove if desired — left in for now in case signals come back.
- `watch_headlines` in the briefing snapshot is: 3 stock headlines + 3 global headlines + 2 cyber headlines. Sentence 2 of the briefing pulls from the stock ones first.
