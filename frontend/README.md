# WareSight frontend

SvelteKit 5 single-page console for WareSight. Plain CSS, dark-only, no component library.

## Run

```sh
yarn install
yarn dev
```

The app talks to the FastAPI backend through the SvelteKit proxy at `/api/v1/*`.
By default the proxy forwards to `http://127.0.0.1:8000`.

```sh
# terminal 1 — backend
.venv/bin/uvicorn waresight.api.main:app --reload

# terminal 2 — frontend
cd frontend
yarn dev
```

### Mock mode

To run the frontend with the contract fixtures (no backend):

```sh
cd frontend
PUBLIC_MOCK=1 yarn dev
```

Mock mode serves `src/lib/mock/fixtures/*` through `src/routes/api/[...path]/+server.js`
and shows a SIMULATED banner. Fixture numbers are fabricated for layout work and must
not be presented as real pilot results.

### Proxy target

```sh
API_ORIGIN=http://127.0.0.1:8000 yarn dev
```

## Checks and build

```sh
yarn check   # svelte-check
yarn build   # adapter-node output in build/
node build   # serve the production build
```

## Routes

| Route | Purpose |
| --- | --- |
| `/` | Overview: KPIs, zones, trends, recent events, model health |
| `/zones`, `/zones/[zoneId]` | Zone frame, ROI overlay, slot grid |
| `/slots`, `/slots/[slotId]` | Slot table and detail |
| `/inventory`, `/inventory/[sku]` | SKU list and locations |
| `/events` | Filterable event log with live tail |
| `/review` | Review queue: accept, reject, edit |
| `/chat` | Streaming assistant with tool trace and approvals |
| `/ingest` | Frame upload and job progress |
| `/cameras`, `/cameras/[id]/calibrate` | Camera list and ROI calibration |
| `/alerts` | Rules, deliveries, notification inbox |
| `/audit` | Ledger audits and pilot KPIs |
| `/models`, `/models/eval`, `/models/eval/compare` | Model health and offline eval |
| `/annotate`, `/annotate/[setId]` | Annotation sets and label editor |
| `/demo` | Scripted simulated scenarios |
| `/settings` | Runtime settings, users, API keys, audit log |
| `/login` | Local sign-in |
