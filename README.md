# Movon Sales Multi-Agent System

Google ADK multi-agent system for Movon sales operations. A root coordinator routes customer interactions to specialist sub-agents, enforces language guardrails, and automates the full purchase onboarding journey.

**Stack:** Google ADK · Azure OpenAI (via LiteLLM) · Vertex AI RAG Engine · Python 3.11+

---

## Architecture

```
User message
     │
     ▼
before_model_callback: enforce_language_callback   ← blocks non-EN/MS via LLM detection
     │
     ▼
root_agent (sales_team)                            ← coordinator / router
     │   tools: add_pending_intent, get_pending_tasks, clear_pending_tasks
     │   callback: save_memory_callback
     │
     ├── product_info_agent     ← product Q&A via RAG (sales corpus)
     ├── support_agent          ← installation guides + usage guidelines (support corpus)
     ├── purchase_agent         ← 6-stage purchase onboarding
     ├── followup_agent         ← cold-lead re-engagement (scheduler-triggered)
     └── admin_agent            ← corpus management (authenticated only)
```

---

## Setup

### 1. Clone and install

```bash
git clone <repo>
cd sales_multiagent
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env and fill in your real values
```

Required variables (see `.env.example` for full list):

```env
AZURE_API_KEY=...
AZURE_API_BASE=https://your-resource.services.ai.azure.com
AZURE_API_VERSION=2024-02-01
LLM_AZURE=gpt-5-mini

GOOGLE_CLOUD_PROJECT=your-gcp-project-id
GOOGLE_CLOUD_LOCATION=asia-southeast1
RAG_CORPUS_NAME=projects/.../ragCorpora/...
RAG_SUPPORT_CORPUS_NAME=projects/.../ragCorpora/...
```

### 3. Google Cloud authentication

```bash
gcloud auth application-default login
```

---

## Running with ADK Web

```bash
adk web
```

Opens the ADK developer UI at `http://localhost:8000`. Select `sales_team` from the agent dropdown and start chatting.

**What to test:**

| Scenario | What to type |
|---|---|
| Product question | "What's the price of FleetTrack Pro?" |
| Installation help | "How do I install the GPS tracker?" |
| Purchase flow | "I want to buy the FleetTrack Pro" |
| Language block | Type anything in Spanish, French, Chinese, etc. |
| Multi-intent | "Tell me about pricing and also how to install" |
| Admin (auth needed) | Set `auth_status=admin` in session state, then "list corpus files" |

---

## Project Structure

```
sales_multiagent/
├── root_agent/
│   ├── agent.py                # Root coordinator — routing, multi-intent, language enforcement
│   └── __init__.py
│
├── sub_agent/
│   ├── product_info_agent.py   # Product Q&A via RAG
│   ├── support_agent.py        # Installation + usage guides via RAG
│   ├── purchase_agent.py       # 6-stage purchase onboarding
│   ├── followup_agent.py       # Cold-lead re-engagement
│   ├── admin_agent.py          # Corpus management (auth-gated)
│   └── __init__.py
│
├── tools/
│   ├── prompt.py               # All agent instructions
│   ├── multi_intent.py         # Pending intent queue tools
│   ├── product_search.py       # query_product_rag
│   ├── support_search.py       # query_installation_guide, query_product_guideline
│   ├── admin_corpus.py         # Corpus inspect/import/delete tools
│   ├── purchase_tools.py       # 6-stage purchase tools
│   ├── followup_tools.py       # Follow-up workflow tools
│   ├── followup_artifacts.py   # Day-tier message/image/CTA content
│   ├── save_memory.py          # after_agent_callback
│   ├── _rag_client.py          # Shared Vertex AI init + chunking config
│   └── __init__.py
│
├── plugins/
│   ├── language_plugin.py      # enforce_language_callback (before_model_callback)
│   └── __init__.py
│
├── utils/
│   ├── llm_model.py            # Centralised get_llm_model() — used by all agents
│   └── __init__.py
│
├── tests/
│   └── evaluation/
│       └── evalsets/           # .evalset.json files per agent
│
├── .env.example                # Template — copy to .env and fill in values
├── .gitignore
└── requirements.txt
```

---

## Agent Design

### Language Enforcement

`enforce_language_callback` runs as `before_model_callback` on the root agent before every LLM call. It makes a lightweight Azure LLM call (max 5 tokens) to detect the language. If not English or Bahasa Malaysia, it returns a bilingual refusal immediately — the main LLM never sees the message.

Fails open on detection error (never blocks a real user by mistake).

### LLM Model

All agents share a single `LiteLlm` instance via `get_llm_model()` in `utils/llm_model.py` (`@lru_cache` singleton). Model: `azure/gpt-5-mini`. LiteLLM reads `AZURE_API_KEY`, `AZURE_API_BASE`, `AZURE_API_VERSION` from environment automatically.

### Multi-Intent Handling

Root agent tools: `add_pending_intent` (queue), `get_pending_tasks` (check), `clear_pending_tasks` (reset).

Sub-agents call `get_pending_tasks` once when done — if `count > 0`, call `resolve_pending_task` and return control to coordinator. If `count == 0`, respond and stop.

### RAG Corpus

Both RAG tools (`product_search.py`, `support_search.py`) use the new Vertex AI RAG API:

```python
rag.retrieval_query(
    rag_resources=[rag.RagResource(rag_corpus=corpus_name)],
    text=query,
    rag_retrieval_config=rag.RagRetrievalConfig(
        top_k=top_k,
        filter=rag.Filter(vector_distance_threshold=...),
    ),
)
```

`RAG_CORPUS_NAME` and `RAG_SUPPORT_CORPUS_NAME` must be **full resource paths**:
```
projects/{project}/locations/{location}/ragCorpora/{id}
```

---

## Routing

| User says | Agent |
|---|---|
| Product features, pricing, specs, FAQs | `product_info_agent` |
| Install, setup, wire, configure, troubleshoot device | `support_agent` |
| "I want to buy", "Let's proceed", "I'm ready" | `purchase_agent` |
| Cold lead silent 1+ days (`lead_status=cold_lead`) | `followup_agent` |
| Corpus import/delete/list (with `auth_status=admin`) | `admin_agent` |

---

## Purchase Flow

```
Stage 1  raise_purchase_ticket(product)     → TKT-YYYYMMDD-XXXXXX
Stage 2  get_payment_qr()                   → RM 1 QR code
         verify_payment_receipt()           → confirms payment
Stage 3  get_kyc_status()                   → check missing fields
         save_kyc_field(field, value) ×5    → name, IC, phone, email, address
Stage 4  generate_purchase_form()           → pre-filled summary
         record_user_signature()            → "I confirm and sign"
Stage 5  store_purchase_documents()         → upload to GCS
Stage 6  escalate_to_live_agent()           → handoff; sets registration_status=Registered
```

---

## Production TODOs

| Item | Status |
|---|---|
| `send_followup_message` — real WhatsApp Business API | Stub |
| `store_purchase_documents` — real GCS upload | Stub |
| `escalate_to_live_agent` — CRM / live chat handoff | Stub |
| `get_payment_qr` — real payment gateway | Stub |
| Admin auth — real JWT/session check middleware | Placeholder |
| Follow-up image URLs — replace GCS placeholders with CDN URLs | Placeholder |
