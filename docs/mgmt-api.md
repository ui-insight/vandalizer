# Vandalizer Management API

Read-only-ish surface designed for service consumers — dashboards, agentic coding tools (Claude Code, Cursor, etc.), and other automation. Authenticated with **scoped, named API keys** that are independent of any user's session and revocable individually.

> **Not the same as the per-user `x-api-key` in [`api.md`](./api.md).** That key inherits the issuing user's full role and is meant for `POST /api/extractions/run-integrated`-style integrations. The management keys documented here have explicit scopes and are mounted under `/api/mgmt/v1`.

## Issuing a key

**Admins and staff** (`is_admin=True` or `is_staff=True`) can issue management keys. Every issuance writes to the admin audit log.

### From the Admin UI

`Admin → API Keys → New key`. Set a human name, pick the scopes, optionally set an expiry. The full token is shown **once** at creation — copy it immediately and store it like a password. Only the prefix (`vk_live_AbCd…`) is recoverable afterward.

### From the API

```bash
curl -X POST "$BASE/api/admin/api-keys" \
  -H "Content-Type: application/json" \
  --cookie "access_token=$ADMIN_JWT;csrf_token=$CSRF" \
  -H "X-CSRF-Token: $CSRF" \
  -d '{
    "name": "claude-code-readonly",
    "scopes": ["metrics:read", "users:read", "validation:read"],
    "expires_at": "2027-01-01T00:00:00Z"
  }'
```

Response includes `token` (full key, returned once) and `prefix` (saved for display).

## Using a key

```
X-API-Key: vk_live_<the-rest-of-the-token>
```

```bash
curl "$BASE/api/mgmt/v1/stats" -H "X-API-Key: $VK_KEY"
```

Every call writes an `AuditLog` entry with `actor_type=api_key`, `actor_user_id=<key id>`, the request path, and the requesting IP. Inspect with `GET /api/mgmt/v1/audit?actor_type=api_key`.

## Scopes

A key authorizes only what its scopes list includes. The wildcard `*` grants everything (use sparingly).

| Scope | What it allows |
|---|---|
| `metrics:read` | `GET /stats` (system-wide counts, active users, run health) |
| `users:read` | `GET /users`, `GET /users/{id}` |
| `teams:read` | `GET /teams` |
| `workflows:read` | `GET /workflows`, `GET /workflows/runs` |
| `documents:read` | `GET /documents` (metadata only, no content) |
| `documents:upload` | Send files with `POST /workflows/{id}/run` or `POST /knowledge-bases/{uuid}/query` (multipart). Needed **in addition to** `workflows:run` / `knowledge:query`; files are stored in the key's API uploads folder |
| `activity:read` | `GET /activity` |
| `audit:read` | `GET /audit` |
| `config:read` | `GET /config` (secrets redacted) |
| `validation:read` | `GET /validation/runs`, `/validation/test-cases`, `/validation/extractions/{ss}/plan`, `/validation/workflows/{wf}/plan` |
| `validation:write` | `POST/PUT/DELETE` on test cases; `PUT` on cross-field rules and workflow validation plans |
| `validation:run` | `POST /validation/run` (spends LLM tokens) |
| `workflows:run` | `POST /workflows/{id}/run` (spends LLM tokens, kicks off Celery work); `GET /workflows/runs/{session_id}` for runs the key's issuer started |
| `extractions:run` | `POST /extractions/run` (spends LLM tokens) |
| `knowledge:query` | `POST /knowledge-bases/{uuid}/query` and `GET /knowledge-bases/queries/{query_id}` (spends LLM tokens) |

## Rate limits

Limits are bucketed **per key**, not per IP, so a noisy automation gets throttled by its key without affecting other consumers from the same network.

| Endpoint | Limit |
|---|---|
| `POST /validation/run` | 10/minute |
| `POST /workflows/{id}/run` | 20/minute |
| `POST /extractions/run` | 30/minute |
| `POST /knowledge-bases/{uuid}/query` | 30/minute |
| All read endpoints | (none currently — global FastAPI defaults apply) |

A throttled call returns `429 Rate limit exceeded.`

Files sent with a run or query have their own per-key limits, by volume:

| Limit | Default | Setting (environment variable) |
|---|---|---|
| Files per request | 10 | `MGMT_UPLOAD_MAX_FILES_PER_REQUEST` |
| Files per key per hour | 100 | `MGMT_UPLOAD_MAX_FILES_PER_HOUR` |
| MB per key per hour | 2048 | `MGMT_UPLOAD_MAX_MB_PER_HOUR` |
| Size of one file | the in-app upload limit (500 MB) | `MAX_UPLOAD_SIZE_MB` |

Every file received counts, including one that turns out to be a copy of a
file already stored. A request refused before any file is stored (a bad file
type, a file whose content doesn't match its extension, a document id you
can't see) doesn't count. Going over an hourly limit returns `429` with a
`Retry-After` header (seconds until the oldest upload in the window ages out).
A single request with more files or bytes than a whole hour allows can never
fit, so it gets `413` (no `Retry-After`): send fewer or smaller files.
An upload must declare its size: a multipart request without a
`Content-Length` header (chunked transfer) gets `411 Length Required`. curl
and the common HTTP libraries send one for file uploads.

The declared size is checked and held against the hourly byte limit before
the request body is read. A body larger than the per-request file count times
the file size limit (plus 17 MB for the JSON field and form framing) gets
`413` without being read. Parallel requests that together would go over the
hour get `429` before they are read. Once the files are stored, the held size
is replaced by the bytes actually received; a refused request gives it back.

## Endpoint reference

Full schemas are served by OpenAPI at `$BASE/api/openapi.json` (or `$BASE/api/docs` in non-production environments) under tag `mgmt`.

### Read

```bash
curl "$BASE/api/mgmt/v1/stats"                           -H "X-API-Key: $K"
curl "$BASE/api/mgmt/v1/users?limit=50&skip=0"           -H "X-API-Key: $K"
curl "$BASE/api/mgmt/v1/teams"                           -H "X-API-Key: $K"
curl "$BASE/api/mgmt/v1/workflows"                       -H "X-API-Key: $K"
curl "$BASE/api/mgmt/v1/workflows/runs?status=failed"    -H "X-API-Key: $K"
curl "$BASE/api/mgmt/v1/documents?team_id=…"             -H "X-API-Key: $K"
curl "$BASE/api/mgmt/v1/activity?since=2026-01-01"       -H "X-API-Key: $K"
curl "$BASE/api/mgmt/v1/audit?action=mgmt.workflows:run" -H "X-API-Key: $K"
curl "$BASE/api/mgmt/v1/config"                          -H "X-API-Key: $K"
```

### Validation — read

```bash
# All validation runs for a single search set, newest first:
curl "$BASE/api/mgmt/v1/validation/runs?item_kind=search_set&item_id=$SS&limit=20" \
  -H "X-API-Key: $K"

# Full snapshot (score breakdown + result snapshot + extraction config used):
curl "$BASE/api/mgmt/v1/validation/runs/$RUN_UUID" -H "X-API-Key: $K"

# Test cases + cross-field rules in one call:
curl "$BASE/api/mgmt/v1/validation/extractions/$SS/plan" -H "X-API-Key: $K"

# Workflow validation plan + inputs:
curl "$BASE/api/mgmt/v1/validation/workflows/$WORKFLOW_ID/plan" -H "X-API-Key: $K"
```

### Validation — write

```bash
# Create a single test case
curl -X POST "$BASE/api/mgmt/v1/validation/test-cases" \
  -H "X-API-Key: $K" -H "Content-Type: application/json" \
  -d '{
    "search_set_uuid": "'"$SS"'",
    "label": "Q1 invoice golden case",
    "source_type": "text",
    "source_text": "Invoice total: $1,234.56  Due: 2026-04-30",
    "expected_values": {"total": "$1,234.56", "due_date": "2026-04-30"}
  }'

# Bulk upload from a JSON file
curl -X POST "$BASE/api/mgmt/v1/validation/test-cases/bulk" \
  -H "X-API-Key: $K" -H "Content-Type: application/json" \
  --data @cases.json     # { "cases": [ {...}, {...} ] }

# Update cross-field rules wholesale
curl -X PUT "$BASE/api/mgmt/v1/validation/extractions/$SS/cross-field-rules" \
  -H "X-API-Key: $K" -H "Content-Type: application/json" \
  -d '{"rules": [{"if": "...", "then": "..."}]}'

# Update a workflow's validation plan
curl -X PUT "$BASE/api/mgmt/v1/validation/workflows/$WORKFLOW_ID/plan" \
  -H "X-API-Key: $K" -H "Content-Type: application/json" \
  -d '{"validation_plan": [{"step": "...", "checks": [...]}]}'
```

### Run

```bash
# Run a validation pass on a search set
curl -X POST "$BASE/api/mgmt/v1/validation/run" \
  -H "X-API-Key: $K" -H "Content-Type: application/json" \
  -d '{
    "search_set_uuid": "'"$SS"'",
    "sources": [{"document_uuid": "'"$DOC"'"}],
    "num_runs": 3,
    "model": "claude-opus-4-7"
  }'

# Run a workflow against documents
curl -X POST "$BASE/api/mgmt/v1/workflows/$WORKFLOW_ID/run" \
  -H "X-API-Key: $K" -H "Content-Type: application/json" \
  -d '{"document_uuids": ["'"$DOC"'"], "model": "claude-opus-4-7"}'

# Run an extraction
curl -X POST "$BASE/api/mgmt/v1/extractions/run" \
  -H "X-API-Key: $K" -H "Content-Type: application/json" \
  -d '{"search_set_uuid": "'"$SS"'", "document_uuids": ["'"$DOC"'"]}'
```

### Run a workflow on JSON data

A workflow can run on data sent with the request, with nothing uploaded first.
Put each piece of data in `inline_inputs`: `content` is a string or any JSON
value, and `label` names it in the run's sources. The steps read it the way
they read a document's text (JSON arrives pretty-printed), and it is stored
with the run, not as a document. It can be combined with `document_uuids`,
but not with `batch_mode`.

```bash
# 1. Send budget data to a budget-review workflow
SESSION=$(curl -s -X POST "$BASE/api/mgmt/v1/workflows/$WORKFLOW_ID/run" \
  -H "X-API-Key: $K" -H "Content-Type: application/json" \
  -d '{
    "inline_inputs": [{
      "label": "FY27 budget",
      "content": {
        "personnel": [{"role": "PI", "effort_pct": 10, "salary": 120000}],
        "travel": 6500,
        "equipment": 0,
        "indirect_rate": 0.48
      }
    }]
  }' | jq -r .session_id)

# 2. Check on it until status is completed (or error / failed)
curl -s "$BASE/api/mgmt/v1/workflows/runs/$SESSION" -H "X-API-Key: $K" | jq .status

# 3. Read the results
curl -s "$BASE/api/mgmt/v1/workflows/runs/$SESSION" -H "X-API-Key: $K" | jq .final_output
```

Limits: at most 20 inputs and 2,000,000 characters per run. A blank input,
or input plus documents too large for the selected model, is refused before
any model call. `GET /workflows/runs/{session_id}` returns only runs the key's
issuer started; any other id is a 404.

Treat the data as you would a document: the model reads it, so free-text
fields that come from outside parties can carry instructions to the model.
See the security note in `services/workflow_inputs.py`.

### Ask a knowledge base a question

Send a `question`, plus optional context: text or JSON in `inline_inputs`
(same shape as a workflow run's) and/or `document_uuids` of documents already
in Vandalizer. The search runs on the question; the context is what the
question is about, so the answer applies the knowledge base's rules to your
data. It works like a workflow run: submit, then check back with the
`query_id`.

```bash
# 1. Ask, with the budget as context
QUERY=$(curl -s -X POST "$BASE/api/mgmt/v1/knowledge-bases/$KB_UUID/query" \
  -H "X-API-Key: $K" -H "Content-Type: application/json" \
  -d '{
    "question": "Does this budget comply with the travel and equipment policies?",
    "inline_inputs": [{"label": "FY27 budget", "content": {"travel": 6500, "equipment": 0}}]
  }' | jq -r .query_id)

# 2. Check on it until status is completed (or failed)
curl -s "$BASE/api/mgmt/v1/knowledge-bases/queries/$QUERY" -H "X-API-Key: $K" | jq .status

# 3. Read the cited answer and the passages behind it
curl -s "$BASE/api/mgmt/v1/knowledge-bases/queries/$QUERY" -H "X-API-Key: $K" | jq '{answer, passages}'
```

`answer` cites passages as `[n]`; `passages[n-1]` holds that passage's
`document_title`, `page` / `sheet`, scores and full `content`. Optional
fields: `model`, and `k` (passages to retrieve, 1–20, default 8). The
question is capped at 4,000 characters; context has the same limits as a
workflow run's. A query reading a document that is still extracting waits for
it. `GET /knowledge-bases/queries/{query_id}` returns only queries the key's
issuer submitted. Queries expire on the workflow-result retention schedule.

### Send files with a run or query

Both `POST /workflows/{id}/run` and `POST /knowledge-bases/{uuid}/query` also
take `multipart/form-data`: the files in one or more `files` fields, and the
same JSON object as the JSON form in a `body` field (optional for a workflow
run). The key needs `documents:upload` as well as the run or query scope.

```bash
# Run a budget-review workflow on a spreadsheet and a PDF
RUN=$(curl -s -X POST "$BASE/api/mgmt/v1/workflows/$WORKFLOW_ID/run" \
  -H "X-API-Key: $K" \
  -F 'files=@FY27-budget.xlsx' \
  -F 'files=@budget-justification.pdf' \
  -F 'body={"model": "claude-opus-4-7"}')
echo "$RUN" | jq '{session_id, status, uploaded_documents}'
# {"session_id": "1a2b3c4d", "status": "waiting_for_documents",
#  "uploaded_documents": [{"uuid": "…", "title": "FY27-budget.xlsx", "reused": false}, …]}

# Check on it as for any run: waiting_for_documents → queued → running → completed
curl -s "$BASE/api/mgmt/v1/workflows/runs/$(echo "$RUN" | jq -r .session_id)" \
  -H "X-API-Key: $K" | jq '{status, current_step_detail, error}'

# Ask a knowledge base about an uploaded file
curl -s -X POST "$BASE/api/mgmt/v1/knowledge-bases/$KB_UUID/query" \
  -H "X-API-Key: $K" \
  -F 'files=@FY27-budget.xlsx' \
  -F 'body={"question": "Does this budget comply with the travel policy?"}'
```

- **Checks.** Each file passes the same rules as an upload in the app: the
  allowed file types, the size limit, and the content matching its extension.
  If any file fails the type or size check, nothing is stored. The limits
  above apply too.
- **Where files go.** A folder named `API uploads (<key name>)` in the key
  issuer's personal space, one per key, made on the key's first upload. Files
  stay there after the run or query; remove them in the app when they are no
  longer needed. A file with the same bytes as one already in the folder,
  under any name, is reused (`"reused": true`) and not read again, whether
  that copy's text is read or still being read. A copy whose reading failed
  is never reused: the file is stored and read afresh. A different file with
  the same name as one in the folder is stored beside it under a new name,
  and sending that revision again reuses the renamed copy.
- **Waiting.** The request returns at once. The run or query reports
  `waiting_for_documents` until the files' text is read, then starts. If a
  file can't be read (for example a scan with no text when OCR isn't set up),
  or reading takes longer than 75 minutes
  (`MGMT_UPLOAD_EXTRACTION_WAIT_MINUTES`), the run or query fails with an
  error naming the file. A workflow run shows `status: "error"`; a query shows
  `status: "failed"`. A run cancelled while it waits stays `canceled`. A
  file whose text was read counts as read even if a later indexing step
  failed. If the check of the files is lost (a worker restarted), a periodic
  sweep fails a run or query still waiting 30 minutes past that limit, with a
  message to send it again; a late check never starts it. A query stranded by
  a lost message is failed by the same sweep: one no worker picked up after a
  day (the queue it shares with workflow runs can be busy for hours, counted
  from its latest pickup if it went back to the queue for a retry), or one a
  worker is answering whose latest pickup is more than about two hours old.
- The uploaded files are added to any `document_uuids` you send. With
  `batch_mode`, each uploaded file gets its own run.

Every stored file is recorded in the audit log as `mgmt.documents:upload`
as it is stored (document id, file name, bytes, whether it was reused), so the
files a request stored before a later file was refused are on record too.

Authorization for run/write endpoints uses the **issuing admin's** access scope. If that admin is later deleted, the key returns `403 API key issuer no longer exists; revoke this key.` — revoke and reissue.

## Using from Claude Code

Two reasonable patterns:

**1. Shell aliases.** Set the env vars once and let the model curl directly:

```bash
export VK_BASE="https://vandalizer.example.edu"
export VK_KEY="vk_live_…"
alias vk='curl -s -H "X-API-Key: $VK_KEY"'
```

Then in a Claude Code session, the model can run `vk "$VK_BASE/api/mgmt/v1/stats" | jq` itself.

**2. Pre-pull context into the conversation.** Before asking Claude Code to investigate, dump the relevant slices into a file it reads:

```bash
mkdir -p .vk-context
vk "$VK_BASE/api/mgmt/v1/validation/runs?item_kind=search_set&item_id=$SS" > .vk-context/runs.json
vk "$VK_BASE/api/mgmt/v1/validation/extractions/$SS/plan"                  > .vk-context/plan.json
```

Then: *"Look at .vk-context/runs.json and .vk-context/plan.json. Why is accuracy regressing on field X? Propose a test-case bulk upload that would catch it earlier."*

Whichever pattern, **start with a read-only key**. Add `validation:write` once you've reviewed what the model actually wants to do, and only add `*:run` keys when you're ready to spend tokens.

## Auditing usage

```bash
# Everything a specific key has done:
vk "$VK_BASE/api/mgmt/v1/audit?actor_user_id=$KEY_ID&limit=200" | jq

# Just the run actions across all keys, last 24h:
vk "$VK_BASE/api/mgmt/v1/audit?action=mgmt.workflows:run&since=2026-05-04T00:00:00Z" | jq
```

Each audit entry has `action` (e.g. `mgmt.validation:write`), `resource_id` (the request path), `ip_address`, and a `detail` block with the HTTP method and the key's display name.

## Revoking

```bash
curl -X DELETE "$BASE/api/admin/api-keys/$KEY_ID" \
  --cookie "access_token=$ADMIN_JWT;csrf_token=$CSRF" \
  -H "X-CSRF-Token: $CSRF"
```

Revocation is immediate; the key returns `401 API key revoked` on the next call. Revoked keys remain in `GET /api/admin/api-keys?include_revoked=true` for audit continuity.
