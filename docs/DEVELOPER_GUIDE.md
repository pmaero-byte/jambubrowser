# Developer Guide

## Project Structure

```
jambubrowser/
├── backend/
│   ├── engine.py              # FastAPI app factory (~320 lines): middleware + router includes
│   ├── routes/                # Domain route modules (research, browser, vault, knowledge, ...)
│   ├── engine_runtime.py      # Shared runtime state (ConnectionManager, broadcast helpers)
│   ├── core/
│   │   ├── database.py        # SQLite + migrations + memory
│   │   ├── privacy.py         # PII detection + network isolation
│   │   ├── audit.py           # Tamper-evident logging
│   │   ├── vault.py           # Fernet (AES-128-CBC + HMAC) credential storage
│   │   ├── vector_search.py   # sqlite-vec / numpy fallback
│   │   ├── sandbox.py         # Sandboxed code execution
│   │   ├── rate_limiter.py    # Per-endpoint rate limiting
│   │   ├── supply_chain.py    # Dependency verification
│   │   └── llm_config.py      # LLM provider configuration
│   └── modules/
│       ├── search.py          # Multi-engine search
│       ├── browser.py         # Session isolation + privacy
│       ├── scraper.py         # Crawl4ai scraping
│       ├── playwright_scraper.py  # Playwright fallback
│       ├── fingerprint_rotator.py # Browser fingerprint rotation
│       ├── knowledge_graph.py # Entity-relation graph
│       ├── missions.py        # Cron-based scheduler
│       ├── consensus_engine.py # Multi-node voting
│       ├── shadow_browser.py  # Autonomous browsing
│       ├── risk_shield.py     # URL risk assessment
│       ├── vision.py          # Computer vision
│       ├── form_filler.py     # Auto form filling
│       ├── local_connector.py # macOS integration
│       ├── multimodal_input.py # Image/file/text processing
│       ├── skill_synthesizer.py # Auto skill creation
│       ├── notifications.py   # System notifications
│       ├── model_manager.py   # LLM model management
│       ├── p2p_discovery.py   # Peer discovery
│       ├── federated_rag.py   # Federated RAG
│       ├── harness_bridge.py  # Harness integration
│       └── youtube.py         # YouTube analysis
├── browser-app/               # Tauri 2 desktop app + web UI (React 19 + Vite + Tailwind)
│   ├── src/
│   │   ├── App.tsx            # AppShell layout + lazy-loaded panels
│   │   ├── main.tsx           # Entry point
│   │   ├── components/        # Feature panels (chat, browser, audit, vault, knowledge, ...)
│   │   │   └── layout/        # AppShell, Sidebar, TopBar, StatusBar
│   │   ├── store/             # Zustand app state
│   │   └── utils/
│   │       ├── api.ts         # HTTP helpers
│   │       └── useAgentWebSocket.ts  # Agent state hook
│   ├── src-tauri/             # Rust shell: orchestrator, deep links, auto-updater
│   ├── package.json
│   └── vite.config.ts
├── tests/
│   ├── test_backend.py        # 22 unit tests
│   └── test_e2e.py            # 30 E2E tests
├── docs/
│   ├── API.md                 # Complete API reference
│   ├── ARCHITECTURE.md        # Technical architecture
│   ├── USER_GUIDE.md          # User guide
│   ├── FEATURES.md            # Feature map
│   └── DEVELOPER_GUIDE.md     # This file
└── models/
    └── gemma-3-12b-it-Q4_K_M.gguf  # Local LLM
```

## Setup

### Prerequisites
- Python 3.9+ (Apple's system Python works)
- Node.js 18+
- Ollama (for local LLM)
- Playwright (optional, for browser automation)

### Backend Setup
```bash
# Install dependencies
pip install fastapi uvicorn pydantic httpx psutil \
    cryptography sentence-transformers numpy \
    playwright crawl4ai markdownify sqlite-vec websockets

# Start backend
python3 -m uvicorn backend.engine:app --host 127.0.0.1 --port 8001
```

### Frontend Setup
```bash
cd browser-app
npm install
npm run dev    # Development server on port 1420
npm run build  # Production build to dist/
```

### LLM Setup
```bash
# Install Ollama
curl -fsSL https://ollama.com/install.sh | sh

# Pull Gemma 3 model
ollama pull gemma3:4b

# Start Ollama
ollama serve
```

## Development Workflow

### Running Tests
```bash
# All 52 tests
python3 -m pytest tests/test_backend.py tests/test_e2e.py -v

# Unit tests only (no backend required)
python3 -m pytest tests/test_backend.py -v

# E2E tests (backend must be running)
python3 -m pytest tests/test_e2e.py -v
```

### Code Style
- Backend: Python 3.9 compatible (no `X | Y` union syntax)
- Frontend: TypeScript strict mode
- No comments unless requested
- Follow existing patterns in neighboring files

### Adding a New Endpoint

1. Add request model and endpoint to the relevant module in `backend/routes/`
   (or create a new one — see `backend/routes/system.py` for the pattern):
```python
class MyRequest(BaseModel):
    field: str
    optional_field: str = ""

@router.post("/my/endpoint")
async def my_endpoint(req: MyRequest):
    # Implementation
    return {"result": "success"}
```

2. If you created a new route module, include its router in `backend/engine.py`.

3. Add to Vite proxy in `browser-app/vite.config.ts` (if not already covered):
```typescript
'/my': { target: 'http://localhost:8001', changeOrigin: true },
```

4. Add test in `tests/test_e2e.py`:
```python
class TestMyEndpoint:
    def test_my_endpoint(self, client):
        resp = client.post("/my/endpoint", json={"field": "test"})
        assert resp.status_code == 200
```

### Adding a New Frontend Component

1. Create component in `browser-app/src/components/<feature>/MyComponent.tsx`:
```tsx
export function MyComponent() {
    return <div className="...">...</div>;
}
```

2. Import and use in `App.tsx` (large panels are lazy-loaded — follow the
   existing `lazy(() => import(...))` pattern):
```tsx
import { MyComponent } from "./components/<feature>/MyComponent";
```

3. Style with Tailwind utility classes (the v4 UI does not use a monolithic `App.css`).

### Adding a New Backend Module

1. Create module in `backend/modules/my_module.py`:
```python
class MyModule:
    def __init__(self):
        self._data = {}

    def do_something(self):
        return {"result": "success"}

_module = None

def get_my_module() -> MyModule:
    global _module
    if _module is None:
        _module = MyModule()
    return _module
```

2. Import in the relevant `backend/routes/` module and add an endpoint:
```python
from backend.modules.my_module import get_my_module

@router.get("/my/module")
async def my_module_endpoint():
    return get_my_module().do_something()
```

## Configuration

### Environment Variables
```bash
# LLM Provider
OLLAMA_BASE_URL=http://localhost:11434/v1
MINIMAX_API_KEY=your_key_here

# Database
JAMBU_DB_PATH=rag_data.db

# Vault
JAMBU_MASTER_PASSWORD=your_password
JAMBU_VAULT_TIMEOUT=300  # seconds

# Privacy
AGENT_VPN_PROXY=socks5://127.0.0.1:9050

# Search
SEARXNG_URL=http://localhost:8888/search

# Browser-agent operator policy (caps what a model may request at session open)
# JAMBU_BROWSER_ALLOWED_DOMAINS=example.com,localhost  # comma list; outside => blocked_domain
# JAMBU_BROWSER_FORCE_APPROVAL=1    # force require_approval=true on every session
# JAMBU_BROWSER_FORCE_SCRUB_PII=1   # force PII scrubbing even if caller passes false

# Signed one-time operator approvals (default boundary: signed; ignores approve=true)
JAMBU_BROWSER_APPROVAL_MODE=signed  # or boolean for explicit trusted-local opt-out
JAMBU_BROWSER_APPROVAL_SECRET=  # or JAMBU_BROWSER_APPROVAL_SECRET_FILE
JAMBU_BROWSER_APPROVAL_TTL=300  # 1..3600 s
JAMBU_ADMIN_API_KEY=            # required in X-Admin-Api-Key to POST /browser/sessions/{id}/approvals
# Issue: curl -X POST localhost:8001/browser/sessions/$SID/approvals \
#        -H "X-Admin-Api-Key: $JAMBU_ADMIN_API_KEY" -H 'Content-Type: application/json' \
#        -d '{"action":"click","ref":"@e3"}'    # or {"kind":"step","step":{...}}
# Use:   pass the returned token as approval_token on POST /act or the flow step.
# Pending flow: refusal returns session_id + pending_approval; GET /browser/sessions/$SID/approvals/pending
#               then POST .../approvals/pending (same admin header) issues a token for that exact action;
#               desktop Agent Browser pane shows the per-action approval card for this flow.
# MCP tool profile: JAMBU_MCP_PROFILE=core (default) gives the 12-tool external-agent surface (full=60, curated=59).
# Registered MCP tools return typed failures: isError=true, a Hint line in text,
# and _meta["io.jambubrowser/error"] = {code, message, retryable, hint}.
# Direct Python calls to backend.mcp_tools.* still return strings (ToolFailure subclass).

# Receipts archive retention/rotation + signed SIEM webhook push
JAMBU_RECEIPTS_ARCHIVE_RETENTION_DAYS=90  # 0 disables age expiry
JAMBU_RECEIPTS_ARCHIVE_MAX_ROWS=10000     # 0 disables count rotation
# JAMBU_RECEIPTS_WEBHOOK_URL=https://siem.example/ingest
# JAMBU_RECEIPTS_WEBHOOK_SECRET=  # or JAMBU_RECEIPTS_WEBHOOK_SECRET_FILE
# JAMBU_RECEIPTS_WEBHOOK_TIMEOUT=10.0
# JAMBU_RECEIPTS_WEBHOOK_ALLOW_HTTP=0  # 1 only for a local HTTP receiver
# Durable webhook retry queue / DLQ + engine sweep worker
# JAMBU_RECEIPTS_WEBHOOK_MAX_ATTEMPTS=6
# JAMBU_RECEIPTS_WEBHOOK_RETRY_BASE_SECONDS=30
# JAMBU_RECEIPTS_WEBHOOK_RETRY_MAX_SECONDS=3600
# JAMBU_RECEIPTS_WEBHOOK_RETRY_INTERVAL=30
# JAMBU_RECEIPTS_WEBHOOK_WORKER=1  # 0 disables the background sweep worker
# JAMBU_RECEIPTS_WEBHOOK_WORKER_ID=worker-1
# JAMBU_RECEIPTS_WEBHOOK_LEASE_SECONDS=120  # leased claim expires after this
# Every real delivery attempt is appended to browser_receipt_webhook_attempts
# (GET /browser/receipts/webhook/attempts?archive_id=&job_id=&status=).

# WORM-compatible immutable ledger for archives + webhook attempts
# JAMBU_RECEIPTS_WORM_BACKEND=dir  # or s3; auto-detected when unset
# JAMBU_RECEIPTS_WORM_DIR=/mnt/worm/jambubrowser  # dir backend (disabled when unset)
# JAMBU_RECEIPTS_WORM_REQUIRED=0  # 1 = roll back archive/attempt if WORM fails
# S3 Object-Lock backend (requires boto3 / jambu[kms]; bucket must have Object Lock)
# JAMBU_RECEIPTS_WORM_S3_BUCKET=
# JAMBU_RECEIPTS_WORM_S3_PREFIX=jambubrowser/receipts
# JAMBU_RECEIPTS_WORM_S3_REGION=us-east-1
# JAMBU_RECEIPTS_WORM_S3_ENDPOINT_URL=  # optional S3-compatible endpoint
# JAMBU_RECEIPTS_WORM_S3_ACCESS_KEY_ID=  # or default AWS credential chain
# JAMBU_RECEIPTS_WORM_S3_SECRET_ACCESS_KEY=
# JAMBU_RECEIPTS_WORM_S3_USE_SSL=1
# JAMBU_RECEIPTS_WORM_S3_OBJECT_LOCK_MODE=GOVERNANCE  # or COMPLIANCE
# JAMBU_RECEIPTS_WORM_S3_RETENTION_DAYS=365
# JAMBU_RECEIPTS_WORM_S3_KMS_KEY_ID=  # optional aws:kms SSE key
# JAMBU_RECEIPTS_WORM_S3_SSE=  # optional AES256/aws:kms when no key id

# Team mandates with per-member RBAC (origins/caps/action budget/expiry/revocation)
# Managed in the Agent Browser Mandates tab or /browser/mandates. Create needs
# X-Admin-Api-Key = JAMBU_ADMIN_API_KEY; member roles owner/manager/operator/viewer
# manage use/manage/revoke. Actor-auth modes (unknown fails closed to signed):
#   signed (default): HMAC shared secret, mint POST /browser/mandates/actor-tokens
#   ed25519: per-user EdDSA keys in JAMBU_MANDATE_ACTOR_KEYS_FILE/_JSON
#   jwks: IdP-issued JWT verified via JAMBU_MANDATE_ACTOR_JWKS_FILE/_JSON/_URL
#   asserted: trusted-local opt-out accepting plain X-Jambu-Actor
# Tokens go in X-Jambu-Actor-Token (or actor_token on session open); token expiry
# is revalidated before every mutating action. Legacy zero-member mandates
# migrate closed with creator seeded as owner.
# JAMBU_MANDATE_ACTOR_AUTH=signed
# JAMBU_MANDATE_ACTOR_SECRET=  # or JAMBU_MANDATE_ACTOR_SECRET_FILE
# JAMBU_MANDATE_ACTOR_TTL=900
# JAMBU_MANDATE_ACTOR_ISSUER=jambu-local
# JAMBU_MANDATE_ACTOR_KEYS_FILE=  # or JAMBU_MANDATE_ACTOR_KEYS_JSON
# Provision persistent per-user Ed25519 keys:
#   POST /browser/mandates/actor-keys {"email":"alice@example.com"} (X-Admin-Api-Key; ed25519 mode)
# JAMBU_MANDATE_ACTOR_JWKS_FILE=  # or _JSON / _URL
# JAMBU_MANDATE_ACTOR_JWKS_ISSUER=
# JAMBU_MANDATE_ACTOR_JWKS_AUDIENCE=jambu-mandate-actor
# JAMBU_MANDATE_ACTOR_JWKS_ALGORITHMS=RS256,ES256,EdDSA
# JAMBU_MANDATE_ACTOR_JWKS_CACHE_SECONDS=300
# JAMBU_MANDATE_ACTOR_JWKS_CACHE_FILE=  # shared persistent URL JWKS cache (0600)

# OAuth IP throttling: optional Redis-compatible backend (SQLite fallback)
JAMBU_OAUTH_RATE_LIMIT_BACKEND=sqlite  # or redis
JAMBU_OAUTH_REDIS_URL=redis://127.0.0.1:6379/0
JAMBU_OAUTH_REDIS_PREFIX=jambu:oauth:ratelimit:
JAMBU_OAUTH_REDIS_TIMEOUT=1.0

# Pluggable CAPTCHA/edge abuse protection for signup/resend/reset/change-email
JAMBU_OAUTH_CAPTCHA_PROVIDER=off  # or turnstile/hcaptcha/recaptcha/module:attr
JAMBU_OAUTH_CAPTCHA_SITE_KEY=
JAMBU_OAUTH_CAPTCHA_SECRET=  # or JAMBU_OAUTH_CAPTCHA_SECRET_FILE
JAMBU_OAUTH_CAPTCHA_VERIFY_URL=  # optional HTTPS siteverify override
JAMBU_OAUTH_CAPTCHA_TIMEOUT=5.0
JAMBU_OAUTH_CAPTCHA_SCOPES=login,signup,resend,reset,change_email
JAMBU_OAUTH_CAPTCHA_EXPECTED_HOSTNAME=  # optional comma-separated hostnames
JAMBU_OAUTH_CAPTCHA_EXPECTED_ACTION=  # optional exact action (e.g. signup/login)
JAMBU_OAUTH_CAPTCHA_MIN_SCORE=  # optional 0.0-1.0 score threshold
JAMBU_OAUTH_CAPTCHA_REPLAY_PROTECTION=1
JAMBU_OAUTH_CAPTCHA_REPLAY_BACKEND=sqlite  # or redis (existing JAMBU_OAUTH_REDIS_*)
JAMBU_OAUTH_CAPTCHA_REPLAY_TTL=300

# Optional signed edge/CDN headers (HMAC-SHA256 client IP + CAPTCHA bypass)
# JAMBU_OAUTH_EDGE_HMAC_SECRET=  # or JAMBU_OAUTH_EDGE_HMAC_SECRET_FILE
# JAMBU_OAUTH_EDGE_CLIENT_IP_HEADER=X-Jambu-Edge-Client-IP
# JAMBU_OAUTH_EDGE_TIMESTAMP_HEADER=X-Jambu-Edge-Timestamp
# JAMBU_OAUTH_EDGE_SIGNATURE_HEADER=X-Jambu-Edge-Signature
# JAMBU_OAUTH_EDGE_CAPTCHA_HEADER=X-Jambu-Edge-Captcha-Verified
# JAMBU_OAUTH_EDGE_MAX_SKEW=300
# JAMBU_OAUTH_EDGE_CAPTCHA_BYPASS=0  # 1 lets signed CAPTCHA-verified header skip origin verify

# Passkey login per-IP throttle (begin + finish)
JAMBU_OAUTH_PASSKEY_RATE_LIMIT=30
JAMBU_OAUTH_PASSKEY_RATE_WINDOW=300

# Optional env-gated live-service integration tests (tests/test_live_integrations.py)
# JAMBU_LIVE_REDIS_URL=redis://127.0.0.1:6379/0
# JAMBU_LIVE_AWS_KMS_KEY_ID=<symmetric CMK ARN>  # + AWS creds/region + boto3
# JAMBU_LIVE_CAPTCHA_PROVIDER=turnstile  # + SITE_KEY/SECRET/(VALID_TOKEN)
# JAMBU_LIVE_JWKS_URL=https://idp.example/.well-known/jwks.json  # + optional ISSUER/AUDIENCE/ALGORITHMS/ACTOR_TOKEN
# JAMBU_LIVE_S3_WORM_BUCKET=<object-lock-enabled bucket>  # + AWS creds, optional PREFIX/REGION/ENDPOINT/OBJECT_LOCK_MODE/RETENTION_DAYS
# Run: .venv/bin/python -m pytest --noconftest tests/test_live_integrations.py -v

# FIDO MDS3 AAGUID metadata policy (off by default)
JAMBU_OAUTH_WEBAUTHN_MDS_POLICY=off  # or if-present / required
JAMBU_OAUTH_WEBAUTHN_MDS_ROOTS_FILE=/etc/jambu/mds-roots.pem
JAMBU_OAUTH_WEBAUTHN_MDS_TOC_FILE=  # offline signed BLOB JWT (optional)
JAMBU_OAUTH_WEBAUTHN_MDS_STATEMENTS_DIR=  # offline <aaguid>.jwt directory
JAMBU_OAUTH_WEBAUTHN_MDS_CACHE_FILE=  # defaults to <oauth-db>.mds-cache.json
JAMBU_OAUTH_WEBAUTHN_MDS_ALLOWED_ATTESTATION_TYPES=basic_full,basic_surrogate
# Note: metadataStatement.attestationRootCertificates are merged into
# WebAuthn attestation roots per registration when MDS policy is enabled.

# Sandbox (/exec): force SubprocessSandbox instead of Docker
JAMBU_SANDBOX_DISABLE_DOCKER=1
```

### Vite Proxy Configuration
The frontend dev server proxies all backend paths:
```typescript
// vite.config.ts
proxy: {
    '/health': { target: 'http://localhost:8001', changeOrigin: true },
    '/research': { target: 'http://localhost:8001', changeOrigin: true },
    '/ws': { target: 'http://localhost:8001', changeOrigin: true, ws: true },
    // ... 30+ routes
}
```

## Database Migrations

Migrations are handled in `database.py` during `init_db()`:
```python
# Add column if missing
try:
    cursor.execute("SELECT next_run FROM missions LIMIT 1")
except sqlite3.OperationalError:
    cursor.execute("ALTER TABLE missions ADD COLUMN next_run REAL")
```

## Performance Tips

- **Embedding Cache**: Reuses cached embeddings for identical text chunks
- **Vector Search Fallback**: Falls back to numpy when sqlite-vec unavailable
- **HTTP Connection Pooling**: Uses httpx.AsyncClient for connection reuse
- **WebSocket Reconnection**: Auto-reconnects every 3 seconds
- **Fetch Timeout**: 30-second AbortController timeout on all API calls

## Troubleshooting

### "No supported WebSocket library"
```bash
pip install websockets
```

### "Ollama not available"
```bash
ollama serve  # Start Ollama on port 11434
```

### "sqlite-vec not available"
The app falls back to numpy cosine similarity automatically. For better performance:
```bash
pip install sqlite-vec
```

### "Port 8001 already in use"
```bash
lsof -ti:8001 | xargs kill -9
```
