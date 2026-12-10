# Evaluations made outside Vandalizer

Vandalizer measures its own workflows: validation runs, test cases, the reports people file after trying a sample. An office can also evaluate a workflow somewhere else, with its own documents, its own answer keys and its own scoring, usually driven by a coding agent through the [Management API](mgmt-api.md). This page is how that work shows up for the people using the workflow, without Vandalizer needing to understand or agree with how it was scored.

Nothing here is required. A site that never posts an evaluation sees no change.

## What people see

The card that asks to run a workflow in chat carries a provenance pill. When an outside evaluation is on record, opening the pill shows a separate block under what this site knows itself:

> **Evaluated elsewhere**
> AI4RA evaluated version v3.1.0 outside this site on Dec 4, 2026: 20 RFAs × 5 runs, with Qwen3.8-27B.
> How it was scored: CLEF judge against RA-checked answers.
> They caution: The judge has not been checked against human ratings.
> That is their result on their own documents. It was not measured here.
> [Results ↗] [Analysis ↗]

- It is the evaluator's own words and their own links. There is no score field, so there is nothing to compare across evaluators who measure differently.
- Cautions are shown with the same weight as everything else.
- It never changes a quality score, tier, alert or gate. A workflow this site measured and found weak still says so; the outside evaluation is listed beneath.
- The pill's headline reads **Evaluated elsewhere** only when nothing at all is known here (a sample nobody has reported on, or an untested copy). The pill then also says "It has not been tested on examples on this site."
- Chat mentions it when asked how a workflow was evaluated or whether to trust it, and gives the cautions and links. It does not bring it up otherwise.
- **When the run will use a different model.** The fingerprint does not cover the model. On the card that asks to run the workflow from chat, an evaluation made with another model adds: "Their result is for moonshotai/kimi-k3. This run will use Qwen3.8-27B, which they did not evaluate." Names are compared as people write them, ignoring case, punctuation and a provider prefix (`moonshotai/kimi-k3` is `Kimi K3`); a longer name such as `…-instruct` or `…-mini` counts as a different model. The line is added only when the run's model is what every step will run on. Nothing is added when the same workflow also has an evaluation made with the run's model (that one is listed first), when a step names its own model (unless the person named a model for the run, which overrides it), when the workflow has an extraction step (it runs on the model the extraction settings pin), when the record names no model, or when the card does not know the run's model (a project's pinned workflow).

## Which workflow an evaluation is about: the fingerprint

An evaluation is about one exact workflow. Workflow ids differ on every install, so each export file carries a `fingerprint`:

```json
{ "vandalizer_export": true, "export_type": "workflow",
  "items": [{ "name": "…", "steps": [ … ], "fingerprint": "vf1:913dd48f…" }] }
```

The fingerprint is the same for the file that was evaluated, the copy imported at another university, and a copy of that copy. It changes when a step is edited.

| Covered | Not covered |
|---|---|
| Each step's name and whether it is an output | The workflow's name and description |
| What each step reads: the previous step, the uploaded documents, earlier steps | Which knowledge bases, documents and form templates a step is pinned to (different objects on every install) |
| Each task's settings: prompts, format templates, what a grounded step searches its knowledge bases for | An optimizer result applied to the workflow (see below) |
| An extraction's fields, their descriptions and options, and its settings | The model (chosen at run time; say it in the record) |
| | Where results are delivered |

So an evaluation shows on every copy of the workflow it was made on, and stops applying when someone edits a copy. On the workflow it was posted for, an edit turns it into "changed since, so that evaluation is about an earlier version".

A Prompt or Formatter step linked to a saved Library item is fingerprinted by that item's current text, which the export writes into the step. Editing the saved item changes the fingerprint of every workflow linked to it. The export writes that text only for someone who can open the saved item. A file exported by anyone else carries the copy the step already shows, so its fingerprint can differ from the one this site computes, and posting with it and a `workflow_id` is refused as a mismatch.

A grounded step whose knowledge base is not found on import loses that base's search queries, so that copy has a different fingerprint: it is not grounded the way the evaluated workflow was. Two of the file's knowledge bases that match one base here keep both sets of queries on that base, and the fingerprint stays the same.

**Optimizer results.** When an optimizer result is applied to a workflow (a rewritten prompt, another model), its runs send something the export file does not carry. One applied to an extraction template is not counted: a workflow's extraction step does not use it. The fingerprint is of the authored steps, so on such a workflow an evaluation is shown with "An optimizer result is applied to this workflow here… Their evaluation did not include it" and does not count as being about the current version. `GET /workflows/{id}/export` reports `overrides_applied`, and posting an evaluation with that `workflow_id` is refused (`409 overrides_applied`) until the result is reverted.

To get a fingerprint:

```bash
# Of a workflow on a Vandalizer site
curl -s "$BASE/api/mgmt/v1/workflows/$WF/export" -H "X-API-Key: $K" | jq -r '.items[0].fingerprint'

# Of an export file, without importing it
curl -s -X POST "$BASE/api/mgmt/v1/evaluations/fingerprint" -H "X-API-Key: $K" \
  -H "Content-Type: application/json" --data @workflow.vandalizer.json

# Offline, from a checkout of this repository
cd backend && uv run python -m app.services.workflow_fingerprint ../workflow.vandalizer.json
```

## The record

Schema: [`schemas/external-evaluation.schema.json`](schemas/external-evaluation.schema.json). Only `issuer` and the fingerprint are required.

| Field | Meaning |
|---|---|
| `fingerprint` | The workflow that was evaluated. |
| `issuer` | Who evaluated it: "AI4RA, University of Idaho". |
| `summary` | Their conclusion in their own words, at most 400 characters. |
| `evaluated_on` | Date, `YYYY-MM-DD`. |
| `model` | The model the workflow ran with. |
| `sample` | How much it was run on, as they describe it: "20 RFAs × 5 runs". |
| `method` | How it was scored: "CLEF judge against RA-checked answers". |
| `version` | Their own label for what they tested: "v3.1.0". |
| `caveats` | Up to 6 short cautions. Say what has not been checked. |
| `requirements` | Up to 6 things it needs to run as evaluated: "A model with more than 8,192 tokens of context". |
| `links` | Up to 5 `{label, url}` pairs. `https` only. |

All text is shown as plain text on one line. There is deliberately no numeric score.

## Two ways to attach one

### 1. Post it with a Management API key

Needs the `evaluations:write` scope. Keys are issued by admins, so a posted record is treated as the site's own: it applies to every workflow on the site with that fingerprint, and its links are shown.

```bash
curl -s -X POST "$BASE/api/mgmt/v1/evaluations" -H "X-API-Key: $K" -H "Content-Type: application/json" -d '{
  "workflow_id": "'"$WF"'",
  "fingerprint": "vf1:913dd48f…",
  "issuer": "AI4RA, University of Idaho",
  "version": "v3.1.0",
  "evaluated_on": "2026-12-04",
  "model": "Qwen3.8-27B",
  "sample": "20 RFAs × 5 runs",
  "method": "CLEF judge against RA-checked answers",
  "caveats": ["The judge has not been checked against human ratings"],
  "requirements": ["A model with more than 8,192 tokens of context"],
  "links": [{"label": "Results", "url": "https://evidence.example.edu/rfa/clef-summary"}]
}'
```

- Give `fingerprint`, `workflow_id`, or both. With both, the site checks that the workflow still has that fingerprint and answers `409 fingerprint_mismatch` if it was edited after the evaluation. Send both whenever the evaluation was made from an export: it is the check that stops a result being attached to different text.
- Posting the same evaluation again replaces it, so a corrected caveat is one more call. "The same" means the same fingerprint, issuer, first link, model, version and date; change any of those and it is a second evaluation beside the first.
- `GET /evaluations?fingerprint=…` lists them; `DELETE /evaluations/{uuid}` removes one.

### 2. Carry it in the workflow file

Add an `evaluations` list to the item in the export file. Each entry is a record; `fingerprint` may be left out and is taken from the file's own workflow.

```json
{ "items": [{ "name": "…", "steps": [ … ],
  "evaluations": [{ "issuer": "AI4RA", "evaluated_on": "2026-12-04", "sample": "15 documents × 5 runs",
                    "links": [{"label": "Results", "url": "https://evidence.example.edu/prior-approval"}] }] }] }
```

Anyone can write anything in a file, so a file's record is treated as a claim:

- It applies only to the workflow the file was imported as, not to other workflows with the same fingerprint.
- It is worded "Its file says …", ends "Nobody here has confirmed that", and never changes the pill's headline.
- Its links are shown only when every one of them points at a site listed in the admin setting `evaluation_link_hosts` (subdomains included). It stays worded as the file's claim: a page on a listed site does not make the claim that site's. To have it read as the site's own, post it with a key.

An exported workflow carries the records about exactly its current version, so a file passed between universities keeps its evaluations.

A malformed record is skipped. It never stops a workflow importing.

## Admin settings

Both are on the system configuration (`PUT /api/admin/config`):

| Setting | Default | Effect |
|---|---|---|
| `evaluation_link_hosts` | `[]` | Domains whose links a workflow file's records may show. |
| `external_evaluations_off` | `false` | `true` hides every outside evaluation everywhere. |

There is no form for these in the admin pages yet.

## Evaluating a workflow from a coding agent

The loop, each step one Management API call (scopes in brackets):

1. **Export** the workflow and note its `fingerprint` and `definition_hash` [`workflows:export`].
1a. If the export says `overrides_applied: true`, stop: runs on this install use an optimizer result the file does not carry.
2. **Run** it on each document, as many times as the design needs [`workflows:run`]. Send `"model": "…", "force_model": true` so every step runs on that model; without `force_model`, a step that names its own model keeps it. An extraction step is the exception: it runs on the model the system extraction settings pin (for every extraction, or for one pass), when they pin one, and a forced run of such a workflow is refused (`409 extraction_model_pinned`, naming the pinned model) rather than started and misreported. Run it unforced and name both models in the record. Each run in `GET /workflows/runs?workflow_id=…` reports `models_used` (what ran; `model` is only what the run was started with) and the `definition_hash` it started from: check both against step 1 so every scored run used the definition you exported and the model you will name in the record. `definition_hash` does not cover the text of a Library prompt or formatter a step is linked to, and the `fingerprint` does: export again after the last run and check that the `fingerprint` is still step 1's. If it is not, a linked item was edited while you were running.
3. **Score** the outputs however the office chooses. Vandalizer takes no part in this.
4. **Publish** the results wherever the office publishes: a static site, a repository, a shared drive with an https link.
5. **Post** the record with the fingerprint from step 1 and the `workflow_id` [`evaluations:write`].

The downloadable Claude Code skill (Admin → API keys) includes this loop.

## What this does not do

- It does not verify the evaluation. A posted record is as trustworthy as the admin who issued the key and the evaluator they name.
- It covers workflows only. Extractions, Skills and knowledge bases have no fingerprint yet.
