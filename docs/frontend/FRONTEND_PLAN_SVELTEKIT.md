# WareSight frontend: plan and spec (SvelteKit)

Audience: an implementing agent or developer who has never seen this project. Read sections 0 to 3, then build in the order of section 16.

## 0. Ground rules

1. **The contract is `openapi.yaml`.** Generate types from it (`api.d.ts` is included). Do not invent fields. If something is missing, write it under "Contract changes needed" in your PR and ask.
2. **Build against fixtures first.** `fixtures/` holds contract-valid responses and SSE transcripts produced by running the real backend logic. Every page must work from fixtures alone (mock mode), then be switched to the live API with no page changes.
3. **Everything read from images is untrusted text** (`label_text`, `raw`, `notes`, `reading` fields, SKU strings from readings). Render it as plain text only: never `{@html}`, never markdown, never as a URL. Use the `<Untrusted>` component for all of it (section 13).
4. **Never fake data silently.** If `meta.mock_mode` is true, show the persistent SIMULATED banner. Fixture numbers (evaluation, KPIs, time series) are fabricated for layout work only.
5. **No optimistic updates for writes** (review resolution, overrides, settings, calibration). Show a pending state, then reflect the server's response or the SSE event.
6. **Priorities:** P0 is the minimum demonstrable product. P1 is the feature-rich target. P2 is polish. Do all P0 first.

## 1. Users and roles

| Role | Who | Can do |
|---|---|---|
| viewer | manager, procurement | read everything, use chat (read-only tools) |
| operator | floor lead | viewer + upload frames, re-read slots (L1), run audits, annotate |
| reviewer | inventory controller | operator + resolve review items, override slots, edit SKUs (L2) |
| admin | engineer | everything: settings, users, API keys, zones, calibration, alert rules |

The UI hides or disables controls the role cannot use and shows why in a tooltip. The server enforces it too (`x-required-role` in the contract).
Agent permission levels: **L0** read, **L1** side effect (rate-limited, logged), **L2** writes inventory (needs a human decision). Show the level on any action that has one.

## 2. Backend today versus what the UI needs

| Capability | In code today | Exposed over HTTP | UI needs |
|---|---|---|---|
| Slot state, summary, SKU lookup, events | `db.py` read queries | no | endpoints in contract |
| Chat agent with 6 read-only tools | `agent.py` (non-streaming, history in memory, unused by any UI) | no | streaming, persistence, tool trace, approvals |
| Review queue | `db.review_queue()` read-only | no | list plus resolve (accept, reject, edit) |
| Observation history and crops | rows exist, images not stored | no | stored crops, history endpoint |
| Zones (camera groups, 2x3 grids) | not in schema | no | `migrations/001_frontend_support.sql` |
| Pipeline (crop, read, track) | CLI `ingest` only | no | upload frame, async job, live progress |
| Model servers and thinking flags | `config.py` | no | health, settings, test button |
| Evaluation results and dataset cards | `eval/*.json`, `data_out/` files | no | browse and compare |
| Mock mode | `--mock` flag | no | SIMULATED banner and scripted demo scenarios |
| L1 `request_fresh_reading`, L2 writes | designed in the report | no | approval cards and role gating |
| Alerts to Slack, rollout stages, KPIs, audits | designed in the report | no | alert rules, shadow mode, audit and KPI pages |
| Hand-labelled evaluation set | team must make one | no | annotation page |

`BACKEND_TASKS.md` lists the backend work. The frontend does not wait for it: fixtures stand in.

## 3. Architecture

```
Browser (SvelteKit app, Svelte 5)
   |  same-origin only: /api/v1/*  (cookie session, CSRF header)
SvelteKit server (adapter-node)  ---- hooks: auth guard, proxy, security headers
   |  http, server-to-server (API key never reaches the browser)
FastAPI backend (waresight)  ---->  SQLite / media dir
   |                         \-->  vision model server, agent model server (OpenAI-compatible, local)
```

- **BFF proxy:** `src/routes/api/[...path]/+server.ts` forwards to `API_ORIGIN`, streams bodies and SSE responses unbuffered, strips hop-by-hop headers. The browser never talks to the backend or model servers directly.
- **Auth:** httpOnly cookie `ws_session`, SameSite=Lax, plus `X-CSRF-Token` (from `/auth/me`) on every POST, PUT, PATCH, DELETE. `auth_mode: off` means every request is admin (local demo): the login page redirects away.
- **Mock mode for development:** `PUBLIC_MOCK=1` makes `hooks.server.ts` answer `/api/v1/*` from `fixtures/` (routing table in `src/lib/mock/routes.ts`), including the SSE files, with a small delay. Writes return plausible responses and mutate an in-memory copy.
- **Run:** `docker compose` service `web` (node adapter) beside `api`. Model servers run outside the compose file.

Environment variables

| Variable | Where | Meaning |
|---|---|---|
| `API_ORIGIN` | server | backend URL, e.g. `http://api:8000` |
| `API_KEY` | server | optional machine key used by the proxy for unauthenticated health checks |
| `PUBLIC_MOCK` | build/runtime | `1` = serve fixtures |
| `ORIGIN` | server | public URL (required by adapter-node for CSRF) |

## 4. Tech stack (decisions made, do not relitigate)

| Concern | Choice | Why |
|---|---|---|
| Framework | SvelteKit 2, Svelte 5 (runes), TypeScript strict | owner already uses SvelteKit 5 |
| UI kit | Carbon Design System (`carbon-components-svelte`, `carbon-icons-svelte`, `@carbon/charts-svelte`) | dense data tables, tags, structured lists, charts; owner has used it. If a component does not work with Svelte 5, wrap it or build a small local one. Do not fork |
| API client | `openapi-typescript` types plus `openapi-fetch` | types come from the contract |
| Server state | small cache in `src/lib/api/query.svelte.ts` (section 7) | avoids a heavy dependency |
| Markdown (chat only) | `marked` plus `DOMPurify`, with link allowlist | answers are model text |
| ROI editor | SVG overlay with pointer events, no canvas library | simple, testable |
| Tests | Vitest, `@testing-library/svelte`, Playwright, `jsonschema`-style contract check on fixtures | see section 15 |
| Lint/format | ESLint, Prettier, `svelte-check` in CI | |
| Dates | `Intl.DateTimeFormat` with `meta.timezone` (default Asia/Dubai) | no moment |

Pin exact versions in `package.json` after install. Do not add libraries without a stated reason.

## 5. Repository layout

```
web/
  src/
    app.html  app.css  hooks.server.ts  hooks.client.ts
    lib/
      api/        client.ts  query.svelte.ts  sse.ts  chat-stream.ts  errors.ts  schema.d.ts (generated)
      mock/       routes.ts  fixtures/ (symlink to ../../fixtures)
      stores/     session.svelte.ts  live.svelte.ts  meta.svelte.ts  notifications.svelte.ts  context.svelte.ts  palette.svelte.ts
      components/
        common/   Untrusted  StatusChip  SeverityTag  EventBadge  FreshnessBadge  RelativeTime  EmptyState  ErrorState  Skeleton  ConfirmDialog
                  SimulatedBanner  RolloutBadge  ConnectionDot  KpiTile  ImageWithFallback  Kbd  RoleGate
        slots/    SlotTile  ZoneGrid  FrameOverlay  SlotDrawer  PendingStreak  ObservationCard  ReadingView  SlotHistory
        events/   EventTable  EventRow  EventFilters
        review/   ReviewCard  ResolveDialog  EditStateForm
        chat/     ChatPanel  MessageBubble  ToolTrace  ApprovalCard  CitationChip  Composer  SuggestionChips  Markdown
        ingest/   Dropzone  JobProgress  OutcomeTable
        calibration/ RoiEditor  GridGenerator
        charts/   Sparkline  LineChart  BarChart  ConfusionMatrix
        eval/     RunCard  CompareCard  FailureGallery  DatasetCard
        annotate/ AnnotationForm  ImageStage
      utils/      format.ts  slot-id.ts  keyboard.ts  csv.ts  download.ts
    routes/       (see section 6)
  static/
  tests/          unit/  component/  e2e/  contract/
  playwright.config.ts  vite.config.ts  svelte.config.js  package.json
```

## 6. Routes

| Route | Page | Min role | Pri | Data loaded (`+page.ts`) |
|---|---|---|---|---|
| `/login` | Sign in | none | P0 | none |
| `/` | Overview | viewer | P0 | `getSummary`, `listZones`, `listEvents?limit=10`, `listModelEndpoints`, `getTimeSeries` |
| `/zones` | Zone list | viewer | P1 | `listZones` |
| `/zones/[zoneId]` | Live zone view | viewer | P0 | `getZone` |
| `/slots` | Slot table | viewer | P1 | `listSlots` with filters in the URL |
| `/slots/[slotId]` | Slot detail (same content as the drawer) | viewer | P0 | `getSlot`, observations, events |
| `/inventory` | SKUs, find a SKU | viewer | P0 | `listSkus` |
| `/inventory/[sku]` | SKU locations | viewer | P1 | `getSkuLocations` |
| `/events` | Event log | viewer | P0 | `listEvents` with filters in the URL |
| `/review` | Review queue | viewer (act: reviewer) | P0 | `listReview` |
| `/chat`, `/chat/[convId]` | Assistant | viewer | P0 | `listConversations`, `getConversation` |
| `/ingest` | Upload frames, jobs | operator | P0 | `listCameras`, `listJobs` |
| `/cameras`, `/cameras/[id]/calibrate` | Cameras, ROI editor | admin | P1 | `getCamera` |
| `/alerts` | Rules, deliveries, Slack | operator (edit: admin) | P1 | `listAlertRules`, `listAlertDeliveries` |
| `/audit` | Ledger audits and KPIs | operator | P1 | `listAudits`, `getKpis` |
| `/models` | Model servers and settings | viewer (edit: admin) | P1 | `listModelEndpoints`, `getSettings` |
| `/models/eval`, `/models/eval/compare` | Evaluation runs | viewer | P1 | `listEvalRuns`, `compareEvalRuns` |
| `/annotate`, `/annotate/[setId]` | Ground-truth builder | operator | P1 | `listAnnotationSets`, items |
| `/demo` | Scripted scenarios (mock mode) | operator | P1 | `listDemoScenarios` |
| `/settings` | General, users, API keys, audit log | admin | P1 | `getSettings`, `listUsers`, `listApiKeys`, `listAuditLog` |

URL state: all filters, sort order, selected slot (`?slot=A-03-1` opens the drawer on any page) and tabs live in the query string so links are shareable and back/forward works.

## 7. Data layer

**Client:** `createClient<paths>({ baseUrl: '/api/v1' })`. A middleware adds `X-CSRF-Token` for unsafe methods and `Idempotency-Key` (uuid) for POSTs that start work. Every non-2xx is parsed as problem+json into `ApiError { status, code, title, detail, errors }`. 401 redirects to `/login?next=`. 429 shows a toast with the `Retry-After` countdown.

**Query helper** (`query.svelte.ts`): `resource(key, fetcher, { staleMs })` returns `{ data, error, loading, refreshing, refresh() }` using `$state`. Rules:
- keyed cache, stale-while-revalidate, de-duplicated in flight;
- `invalidate(prefix)` re-fetches matching keys;
- the SSE manager calls `patch(key, fn)` to update cached data in place when an event arrives.

**SSE manager** (`sse.ts`): one `EventSource('/api/v1/stream?topics=...')` opened in the root layout after login.
- Reconnect with exponential backoff (1 s up to 15 s). The browser sends `Last-Event-ID` itself. On a gap longer than 60 s, invalidate everything.
- Connection state feeds `ConnectionDot` (green connected, amber reconnecting, red offline) and an "offline, data may be stale" banner after 20 s.
- Event to cache mapping:

| SSE event | Payload | UI effect |
|---|---|---|
| `slot.updated` | `{ slot }` | patch the slot in zone, slot and list caches; pulse the tile once |
| `event.created` | `{ event }` | prepend to the overview feed and open event lists (unless the user scrolled or filtered it out); bump counters |
| `review.created` | `{ item }` | add to the queue, badge in the nav |
| `review.resolved` | `{ obs_id, decision, resolved_by }` | remove from the queue (a second reviewer sees it vanish) |
| `job.progress` | `{ job_id, done, total, outcome }` | update `JobProgress` and the per-slot outcome table |
| `job.completed` | `{ job }` | finalise, toast "Frame processed" with a link |
| `health.changed` | `{ role, status, error }` | update model status chips and the global warning |
| `notification.created` | `{ notification }` | bell badge, toast for severity warn or critical |
| `config.changed` | `{ keys, settings }` | refresh meta and settings; show a toast if the rollout mode changed |

**Chat streaming** is `POST` with an SSE body, so `EventSource` cannot be used. Use `fetch` with a stream reader:

```ts
// chat-stream.ts
export async function* streamChat(convId: string, body: ChatRequest, signal: AbortSignal) {
  const res = await fetch(`/api/v1/chat/conversations/${convId}/messages`, {
    method: 'POST', signal,
    headers: { 'content-type': 'application/json', 'x-csrf-token': csrf(), 'idempotency-key': crypto.randomUUID() },
    body: JSON.stringify(body)
  });
  if (!res.ok || !res.body) throw await toApiError(res);
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buf = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += value;
    let i: number;
    while ((i = buf.indexOf('\n\n')) >= 0) {
      const block = buf.slice(0, i); buf = buf.slice(i + 2);
      const ev = parseSse(block);            // { id?, event, data } with data JSON.parsed
      if (ev) yield ev;
    }
  }
}
```

## 8. Chat and agent integration

Events on the message stream (see `fixtures/chat_stream_*.sse`):

| Event | Payload | Rendering |
|---|---|---|
| `message.start` | `{ conversation_id, message_id, model }` | create an empty assistant bubble with a typing indicator |
| `tool.call` | `{ call_id, name, arguments, level, requires_approval }` | add a ToolTrace row "Looking up SKU-1001" (spinner), show the level tag (L0 grey, L1 amber, L2 red) |
| `tool.result` | `{ call_id, ok, duration_ms, result_preview, references[] }` | complete the row, show duration, expandable result preview (as Untrusted text) |
| `approval.request` | `{ approval_id, action, args, level, summary }` | render an ApprovalCard with Approve and Deny. Disabled with a reason if the role is too low. Decision calls `decideApproval` |
| `token` | `{ delta }` | append to the answer. If one token event carries the whole answer, that is fine |
| `message.end` | `{ message_id, finish_reason, usage, references[] }` | stop typing, show usage in a small footer, render citation chips |
| `error` | `{ code, message }` | inline error in the bubble with Retry. Never leave a spinner |

Behaviours:
- **Citations:** `references[]` become chips (slot, SKU, event, zone) that navigate or open the drawer. As a fallback, linkify text that matches known slot ids (`^[A-Z]-\d{2}-\d$`) and SKUs from the cache.
- **Context:** the composer sends `context: { page, slot_id, zone_id, sku }` from `context.svelte.ts` (set by the current page or open drawer). A visible pill shows it and can be dismissed.
- **Stop:** the Stop button aborts the fetch and calls `stopGeneration`.
- **Suggestions:** empty state and the chip row call `getChatSuggestions` with the context.
- **History:** sidebar list with rename, delete, search by title. New chat is Ctrl+Shift+O.
- **Side panel:** on every page, Ctrl+J toggles a docked ChatPanel (P1). It shares the stores with `/chat`.
- **Markdown:** `marked` then `DOMPurify`, no raw HTML, no images, links only to internal routes. Code blocks allowed.
- **Failure:** model server down shows "The assistant is offline" with a link to `/models`. No retries in a loop.
- **Thinking text is never shown.** If any `<think>` content appears, strip it client-side as a safety net.

## 9. Design system and global UX

Layout: Carbon UI shell. Left rail navigation (collapsible), header with global search (Ctrl+K), ConnectionDot, RolloutBadge, notification bell, user menu, theme toggle. Content max width 1584 px, 16 px grid.

Status language (never colour alone: always an icon and text):

| Concept | Colour | Icon (suggested Carbon) | Label |
|---|---|---|---|
| occupied | teal | `Cube` | Occupied |
| empty | neutral grey | `CircleDash` | Empty |
| unknown | hatched grey | `Help` | Not observed |
| pending change | amber outline plus "1/2" | `Hourglass` | Pending 1 of 2 |
| needs review | purple | `Review` | Needs review |
| wrong location | orange | `Location` | Wrong location |
| damaged | red | `WarningAlt` | Damaged |
| stale | grey clock | `Time` | Stale |

Event types

| Type | Label | Severity colour | Icon |
|---|---|---|---|
| BASELINE | First reading | blue | `Flag` |
| PALLET_PLACED | Pallet placed | green | `AddAlt` |
| PALLET_REMOVED | Pallet removed | grey | `SubtractAlt` |
| SKU_CHANGED | SKU changed | amber | `Renew` |
| LOAD_STATE_CHANGED | Load changed | blue | `Layers` |
| DAMAGE_FLAGGED | Damage flagged | red | `WarningAlt` |
| WRONG_LOCATION | Wrong location | orange | `Location` |
| NEEDS_REVIEW | Needs review | purple | `Review` |
| READ_FAILED | Read failed | red | `ErrorOutline` |
| REVIEW_RESOLVED | Review resolved | green | `CheckmarkOutline` |
| MANUAL_OVERRIDE | Manual override | amber | `Edit` |

Global behaviours
- **Freshness:** a slot older than `settings.stale_after_s` shows the stale flag (the API already sets `flags.stale`). Relative times ("4 min ago") with the absolute time in a tooltip.
- **States:** every page implements loading skeleton, empty state with an action, error state with Retry and the problem code, and offline state.
- **SIMULATED banner:** full-width, amber, sticky, text "Simulated data. Readings are scripted, not from the vision model." Also a small "SIM" tag on any event, observation or crop with `simulated: true`.
- **Rollout mode badge** (shadow, assisted, trusted) in the header with a tooltip explaining what alerts do in that mode.
- **Command palette (Ctrl+K):** jump to pages, slots (type `A-03-1`), SKUs, zones; run actions (Upload frame, Open review queue, New chat, Toggle theme).
- **Keyboard:** `g o` overview, `g z` zones, `g e` events, `g r` review, `g c` chat, `?` shortcut help, `j/k` move in lists, `Enter` open, `Esc` close drawer. Review: `a` accept, `x` reject, `e` edit, `n` next.
- **Responsive:** desktop first, usable on a 10-inch tablet (floor staff): the zone grid, review queue and chat must work at 768 px wide.
- **Theme:** Carbon white and g100 themes, saved in `localStorage` (preference only, never tokens).
- **Copy:** short, plain, no jargon in labels ("Not observed", not "unknown state").

## 10. Pages

For each page: **purpose, data, layout, interactions, states, acceptance**. Priority in brackets.

### 10.1 Overview `/` [P0]
- **Layout:** row of `KpiTile`s (Occupied of total, Needs review, Wrong location, Damaged, Not observed, Events 24 h, Read failures 24 h); zone cards with a 2x3 mini grid coloured by status; live event feed (10 latest); two sparklines (occupied slots, events per hour); system health card (vision, agent, API, SSE).
- **Interactions:** tiles and zone cards link to filtered views (`/slots?flag=wrong_location`, `/zones/zone-A`). Feed rows open the slot drawer. Health card links to `/models`.
- **Acceptance:** all numbers equal `getSummary`; a `slot.updated` event changes the matching mini tile within 1 s without a reload; with the agent server down the health card shows red and the chat nav item shows a warning dot.

### 10.2 Zone view `/zones/[zoneId]` [P0]
- **Layout:** left: latest camera frame with the 2x3 ROI overlay (`FrameOverlay`, toggle labels, confidence, expected SKU mismatch). Right: slot grid of `SlotTile`s in the zone's `grid_rows` x `grid_cols` layout.
- **SlotTile anatomy:** slot id, status chip, SKU and name (truncate with tooltip), load state, damage icons, flag icons, `PendingStreak` (dots filled by `pending_streak` of `commit_streak_required`), freshness, thumbnail of the last crop.
- **Actions:** click opens the drawer; "Re-read slot" (operator, L1) and "Re-read zone" (L1) show job progress inline; overlay mode switch (Status, Confidence, Expected vs actual); hover a tile highlights its ROI on the frame and vice versa.
- **States:** zone with unobserved slots shows hatched tiles and a hint "No reading yet. Upload a frame."
- **Acceptance:** tile order follows `grid_row`, `grid_col`; wrong-location tiles show both SKUs; re-read disabled with a tooltip for viewers; 429 shows the Retry-After countdown.

### 10.3 Slot detail drawer and page [P0]
- **Sections:** current committed state (status, load, SKU with name, label text as Untrusted, damage); expected SKU with a mismatch banner; pending change with streak; last observation crop (zoom on click); observation timeline (crop thumbnail, status tag, confidence, latency, model, `simulated` tag); events list; raw reading JSON (collapsed, Untrusted); actions.
- **Actions:** Re-read (L1); Set expected SKU (reviewer, L2); Manual override (reviewer, L2: form for occupied, load, SKU, damage and a required reason, confirm dialog stating "This changes the ledger and is audit-logged"); Ask the assistant about this slot (opens chat with context).
- **Acceptance:** the drawer opens from any page via `?slot=`; timeline loads 20 at a time with cursor paging; override shows the new state only after the server responds.

### 10.4 Inventory `/inventory` [P0]
- Table of SKUs (sku, name, pallets on hand, locations) with search; row opens a SKU panel listing slots (`getSkuLocations`) with a mini map of zones; "Find SKU" box in the page header mirrors UC2 and records a locate trial when launched from the Audit page (P1).
- P1: add, rename, delete SKU (reviewer), CSV import with a dry-run preview (`importSkus`), bulk set expected SKU per slot row, CSV export of the table.

### 10.5 Events `/events` [P0]
- Table with filters (type multi-select, severity, zone, slot, SKU, date range, hide simulated), cursor paging, live tail toggle (new rows animate in, a "N new events" bar if the user scrolled), row expands to detail (JSON as Untrusted) with links to the slot and observation crop; export CSV of the current filter (`exportEvents`).
- **Acceptance:** filters are in the URL; the export respects the filters; live tail never reorders rows under the cursor.

### 10.6 Review queue `/review` [P0]
- **Layout:** list of `ReviewCard`s: crop (large), model reading (fields and confidence), reason (for example "low confidence (0.31 < 0.5)"), current committed state, expected SKU.
- **Actions (reviewer, L2):** Accept (apply this reading), Reject (keep current state), Edit and accept (`EditStateForm`, pre-filled from the reading), note field. Bulk select with bulk accept or reject. Keyboard flow `a x e n`.
- **Rules:** buttons show a spinner until the server answers; the card leaves the list on `review.resolved` (also for other users); a 409 (already resolved) shows "Resolved by <user>" and removes the card.
- **Acceptance:** viewers see items read-only; every resolution shows in the slot timeline and events as REVIEW_RESOLVED.

### 10.7 Chat `/chat` [P0]
As in section 8. Layout: conversation list left, thread centre, "Context and tools" panel right (shows the context pill, the tools available with their levels, and the model status). Empty state shows suggestion chips.

### 10.8 Ingest `/ingest` [P0]
- Choose camera, drag and drop one or many JPEG or PNG frames (max `limits.max_upload_mb`), optional "mark as simulated". Each file becomes a job with `JobProgress` (done of total slots) and a live `OutcomeTable` per slot (status, events, latency, error). Frame preview with ROI overlay and crops as they arrive.
- **Replay mode (P1):** upload N frames in order to show the debounce: pending then committed.
- **Camera sources (P2):** configure HTTP polling per camera with an interval.
- **Acceptance:** unsupported type shows the 415 message; a failed slot read shows its error and does not stop the others; leaving the page does not cancel the job.

### 10.9 Cameras and calibration `/cameras` [P1]
- Camera list with zone assignment (admin). Calibrate page: reference frame with an SVG overlay; "Generate grid" (rows, columns, gap, margin) creates ROIs; drag and resize rectangles, snap to a 1% grid, arrow-key nudge; table of slots (id, aisle, bay, level, expected SKU); live crop preview using the stored frame; validation (inside 0..1, no overlap above 20%, minimum size); Save sends `If-Match: rois_etag`; on 412 show "Changed by someone else" with a reload.
- **Acceptance:** after saving, a re-read uses the new regions; the dialog warns that changing regions affects debouncing history.

### 10.10 Alerts `/alerts` [P1]
- Tabs: Rules (create or edit: event types, severities, zones, SKUs, channels, cooldown), Deliveries (including `suppressed_shadow`, `suppressed_cooldown`, `failed`), Slack (webhook field is write-only, "Send test"), Notifications (in-app list, mark read).
- A banner explains the current rollout mode: in shadow mode alerts are recorded but not sent.

### 10.11 Audit and KPIs `/audit` [P1]
- Implements the pilot measures from report Section 3.7. New audit draws a random sample of slots and snapshots the ledger. The audit sheet shows each slot's ledger value; the auditor records what is physically there; the page computes accuracy live. Closing an audit stores it. KPI tiles: ledger accuracy over time, median time to locate (chat versus manual, with a stopwatch widget that posts `recordLocateTrial`), review-queue rate, alert rejection rate, mis-slotted pallets found, damage flagged. Print view for paper audits.
- Baselines come from the pilot. The fixture values are fake and the page says so in mock mode.

### 10.12 Models and evaluation `/models`, `/models/eval` [P1]
- **Models:** a card per role (vision, agent) with URL, model id, status, latency, thinking mode, token budget, last check; admin "Test" button; settings form (commit streak, minimum confidence, parallel reads, image side, temperature, stale-after, rollout mode, retention) with validation and a "requires restart" hint where the API says so. Hardware snapshot (`getEnvSnapshot`) as a table for the report.
- **Evaluation:** list of runs (exact match, MAE, n, model, date); run page with the summary (exact match with CI, within 1, MAE, presence F1, parse failures, latency), the three dumb baselines drawn as reference lines on the exact-match bar, `ConfusionMatrix` from `confusion_gt_pred`, by-kind bars, and a `FailureGallery` (crop, ground truth, prediction, raw reply as Untrusted); compare two runs (McNemar p, MAE improvement with its CI, plain-language verdict: "Tuned is better, p = 0.001" or "No clear difference"); dataset cards and QA contact sheets.
- **Acceptance:** a run whose exact match does not exceed `baselines.majority_exact` shows an amber note "No better than guessing the common answer".

### 10.13 Annotation `/annotate` [P1]
- For building the hand-labelled evaluation set. Pick a set, upload images or reuse stored observations. Image stage with zoom; form: pallet count and, per pallet, load state, label text, SKU, damage flags, legible; notes; Save and Next (Ctrl+Enter); progress "7 of 24"; filter unannotated; export JSONL (`counts` or `full`).
- **Acceptance:** keyboard-only labelling works; export matches the format `eval_crops.py` reads (for `counts`).

### 10.14 Demo `/demo` [P1]
- Lists scripted scenarios (mock mode only). "Run" starts the scenario and the page shows a step list that ticks as events arrive, with links to what changed. "Reset demo data" (admin). Includes a presenter mode: hides admin menus, enlarges fonts, shows a step hint strip. Supports the 10-minute presentation and the demo video.

### 10.15 Settings `/settings` [P1]
- Tabs: General (theme, density, timezone display), Users (admin: create, role, disable, reset password), API keys (create shows the secret once with copy button), Audit log (filter by actor, action; cursor paging), About (versions from `getMeta`).

### 10.16 Auth and errors [P0]
- `/login` (username, password, error text, "Remember me" off by default). Error pages for 403 (explains the role needed) and 404. Session expiry mid-use shows a modal, not a lost page.

## 11. Accessibility, performance, i18n

- WCAG 2.2 AA: keyboard operable everywhere, visible focus, colour never the only signal, `aria-live="polite"` for live counters and job progress, `aria-live="assertive"` only for errors, drawer traps focus and restores it, tables have captions and sortable headers with `aria-sort`, images have alt text built from state ("Slot A-03-1, occupied, SKU-3003").
- Reduced motion respected (no pulse animation).
- Budgets on a mid laptop with fixtures: first load under 2.5 s (LCP), route change under 300 ms, zone view with 18 slots updates under 100 ms, event table virtualised past 500 rows, images lazy-loaded with `?w=` thumbnails (320 px tiles, 960 px drawer).
- i18n: all strings in `src/lib/i18n/en.ts` behind `t('key')`. English only now.

## 12. Live data and consistency rules

- The SSE stream is an optimisation. After a reconnect, refetch what is visible.
- Counters on the overview are derived from `getSummary`, refreshed on `slot.updated` and `review.*` events (debounced 500 ms), never incremented locally.
- Times are shown in `meta.timezone`; storage and URLs use UTC ISO strings.
- IDs are opaque strings (slot ids contain dashes); URL-encode them.

## 13. Security and privacy (frontend)

1. `<Untrusted text={...}/>` renders text through Svelte's normal escaping, collapses control characters, truncates with a "show more", and never creates links. Used for `label_text`, `notes`, `raw`, `reading` JSON, tool results and any string that came from an image.
2. No `{@html}` anywhere except sanitised chat markdown (`DOMPurify`, allowlist, no images, no external links). Lint rule forbids it elsewhere.
3. CSP via `svelte.config.js` (`kit.csp`): `default-src 'self'; img-src 'self' data: blob:; connect-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'`. No inline scripts.
4. Cookies only for the session. Nothing secret in `localStorage`. API keys are shown once.
5. Every state-changing call carries the CSRF header. The proxy rejects missing `Origin` on unsafe methods.
6. Model and Slack secrets never reach the browser. The Slack webhook field is write-only.
7. Privacy: crops can show staff. Respect `frame_retention_days`; show "Frames are kept for N days" in settings. Provide a "Hide images" toggle (blurs all crops) for presentations.
8. Prompt-injection awareness: show a small shield tag on chat answers when a tool result contained `label_text` ("Contains text read from images").

## 14. Mock mode and fixtures

`fixtures/` index (all validated by `tools/validate_fixtures.py`):

| Group | Files |
|---|---|
| Overview | `summary.json`, `timeseries_*.json`, `meta.json`, `health.json` |
| Zones and slots | `zones.json`, `zone_zone-A|B|C.json`, `cameras.json`, `slots_page1/2.json`, `slot_A-03-1*.json` |
| Events and review | `events_page1/2.json`, `event_detail.json`, `review.json`, `observation_detail.json` |
| Inventory | `skus.json`, `sku_locations_SKU-1001.json` |
| Jobs | `job_running.json`, `job_done.json` |
| Chat | `chat_conversations.json`, `chat_conversation_1.json`, `chat_suggestions.json`, `chat_stream_example.sse`, `chat_stream_with_approval.sse`, `chat_stream_error.sse` |
| Live | `stream_example.sse` |
| Alerts | `alert_rules.json`, `alert_deliveries.json`, `notifications.json` |
| Audit | `audits.json`, `audit_detail.json`, `kpis.json` |
| Models and evaluation | `models_status.json`, `settings.json`, `eval_runs.json`, `eval_run_tuned_val.json`, `eval_compare.json`, `eval_failures.json`, `datasets.json` |
| Other | `annotation_*.json`, `demo_scenarios.json`, `users.json`, `me_admin.json`, `audit_log.json`, `problem_example.json`, `images/` |

The fixtures deliberately include edge cases: 2 unobserved slots, 1 pending change (streak 1 of 2), 2 wrong-location slots, a damaged pallet, 2 open review items and 1 resolved, a failed read, an agent server that is down, a failed Slack delivery. Build each page against them, including the unhappy ones.

## 15. Testing and definition of done

- **Unit (Vitest):** formatters, slot id parsing, SSE parser (split chunks, multi-line data, comments), chat event reducer, query cache (dedupe, stale, patch), permission helpers.
- **Component:** SlotTile (all states), ReviewCard, ToolTrace, ApprovalCard, Untrusted (feeds `<script>`, markdown, URLs, 10 000 characters: renders as inert text), RoiEditor (draw, resize, nudge, validation).
- **Contract:** a test loads every fixture and checks it against the generated types and `openapi.yaml` (run `python tools/validate_fixtures.py` in CI as well). When the real backend exists, run the same check against live responses.
- **E2E (Playwright, mock mode):** (1) overview numbers match fixtures; (2) open zone, open slot drawer, deep link `?slot=`; (3) stream event updates a tile; (4) review: accept one, edit one, reject one, second tab sees removal; (5) chat: stream with tool trace, citation chip navigates, approval card approve and deny, error stream; (6) ingest: upload, progress, outcome table, 415 and 429 handling; (7) role gating for viewer, operator, reviewer; (8) CSRF header present on writes; (9) offline banner after SSE drop; (10) Untrusted text with HTML does not execute (assert no `alert`).
- **A11y:** `axe` on each route in light and dark, zero serious violations.
- **Definition of done (per feature):** works from fixtures and live API; loading, empty, error and offline states; keyboard operable; role gating; tests above; no console errors; strings in `en.ts`; screenshot in the PR.

## 16. Build order

| Step | Deliverable | Pri |
|---|---|---|
| 1 | Project skeleton, Carbon shell, theme, generated types, mock server from fixtures, `/login`, role helpers, SIMULATED banner, ConnectionDot | P0 |
| 2 | Query cache, SSE manager, `meta`, `summary`; Overview page | P0 |
| 3 | Zone view, SlotTile, FrameOverlay, SlotDrawer with timeline and events | P0 |
| 4 | Events page, Inventory page | P0 |
| 5 | Review queue with resolve dialog | P0 |
| 6 | Chat: stream reader, tool trace, citations, approval cards, history | P0 |
| 7 | Ingest with jobs and live outcomes | P0 |
| 8 | Models page (status, settings), command palette, notifications | P1 |
| 9 | Alerts, Audit and KPIs, Evaluation browser | P1 |
| 10 | Calibration editor, Annotation page, Demo page | P1 |
| 11 | Settings (users, keys, audit log), print views, shortcuts help | P1 |
| 12 | Polish: skeletons, transitions, a11y pass, performance pass, hide-images toggle, side chat panel | P2 |

Compressed schedule if time is short (Final Project due 7 Nov 2026): steps 1 to 7 are the demo. Steps 8 and 10 (Models, Demo) raise the presentation value most. Cut the rest first.

## 17. Presentation script the UI must support (about 6 minutes)

1. Overview with the SIMULATED banner visible and honest. 2. Open zone A: show a 2x3 grid and the camera frame with ROIs. 3. Run the Demo scenario "Morning shift": watch events arrive live (wrong location, damage). 4. Open the slot drawer: crop, pending streak (the debounce idea), history. 5. Review queue: resolve one low-confidence reading with an edit. 6. Chat: "Where is SKU-1001?" with the tool trace and citation chip; then an approval card for a re-read. 7. Models page: server status and the evaluation comparison, with its honest "no better than guessing" note if that is the truth. 8. Audit page KPIs (labelled as pilot measures).

## 18. Decisions left to the owner

| Question | Default if unanswered |
|---|---|
| Auth for the demo: `off` or `local` with the 3 fixture users? | `local`, with `auth_mode: off` for the recorded video |
| Show the evaluation page's fixture numbers to assessors? | No: hide the page unless real result files exist |
| Keep the Annotate page in the submitted build? | Yes, it produces the label set the report needs |
| Hosting of the side chat panel on every page | P2, only if time remains |
| Camera polling and RTSP | out of scope for the submission, upload only |
