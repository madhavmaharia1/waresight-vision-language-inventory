import { json } from '@sveltejs/kit';

const fixtureFiles = import.meta.glob('../../../lib/mock/fixtures/*', {
	query: '?raw',
	import: 'default',
	eager: true
});

const fixtures = new Map();
for (const [path, content] of Object.entries(fixtureFiles)) {
	fixtures.set(path.split('/').pop(), content);
}

const API_ORIGIN = process.env.API_ORIGIN || 'http://127.0.0.1:8000';
const MOCK = ['1', 'true', 'yes'].includes(String(process.env.PUBLIC_MOCK || '').toLowerCase());

function fixture(name) {
	return fixtures.get(name) ?? null;
}

function sendJson(name, status = 200) {
	const body = fixture(name);
	if (body == null) return problem(404, 'fixture_not_found', `No fixture for ${name}`);
	return new Response(body, {
		status,
		headers: { 'content-type': 'application/json', 'cache-control': 'no-store' }
	});
}

function sendSse(name) {
	const body = fixture(name);
	if (body == null) return problem(404, 'fixture_not_found', `No fixture for ${name}`);
	return new Response(body, {
		status: 200,
		headers: {
			'content-type': 'text/event-stream',
			'cache-control': 'no-cache',
			connection: 'keep-alive'
		}
	});
}

function problem(status, code, detail) {
	return json(
		{ type: 'about:blank', title: code, status, code, detail },
		{ status, headers: { 'content-type': 'application/problem+json' } }
	);
}

function imageRedirect(path) {
	return new Response(null, {
		status: 302,
		headers: { location: `/fixtures/images/${path}` }
	});
}

function pick(items, id, key) {
	return (items || []).find((item) => String(item[key]) === String(id));
}

function mockResponse(method, path, url, body) {
	const parts = path.split('/').filter(Boolean);
	const [root, one, two, three] = parts;

	if (path === '/meta') return sendJson('meta.json');
	if (path === '/health') return sendJson('health.json');
	if (path === '/auth/me') return sendJson('me_admin.json');
	if (path === '/auth/login' && method === 'POST') return sendJson('me_admin.json');
	if (path === '/auth/logout') return new Response(null, { status: 204 });

	if (path === '/summary') return sendJson('summary.json');
	if (path === '/timeseries') {
		const metric = url.searchParams.get('metric') || 'occupied_slots';
		return sendJson(metric === 'events' ? 'timeseries_events.json' : 'timeseries_occupied_slots.json');
	}
	if (path === '/zones') return sendJson('zones.json');
	if (root === 'zones' && one) return sendJson(`zone_${one}.json`);
	if (path === '/slots') return sendJson('slots_page1.json');
	if (root === 'slots' && one && !two) {
		const raw = fixture(`slot_${one}.json`) || fixture('slot_A-03-1.json');
		return raw ? new Response(raw, { headers: { 'content-type': 'application/json' } }) : problem(404, 'not_found', one);
	}
	if (root === 'slots' && two === 'observations') return sendJson('slot_A-03-1_observations.json');
	if (root === 'slots' && two === 'events') return sendJson('slot_A-03-1_events.json');
	if (root === 'slots' && two === 'reread') return json({ job_id: 'job-0007', status: 'queued' }, { status: 202 });
	if (root === 'slots' && two === 'override') return json({ ok: true });

	if (path === '/events') return sendJson('events_page1.json');
	if (root === 'events' && one === 'export') {
		return new Response('event_id,ts,slot_id,type,severity\n1,2026-11-01T10:00:00Z,A-01-1,BASELINE,info\n', {
			headers: { 'content-type': 'text/csv' }
		});
	}
	if (root === 'events' && one) return sendJson('event_detail.json');

	if (path === '/review') return sendJson('review.json');
	if (root === 'review' && two === 'resolve') {
		return json({ obs_id: Number(one), decision: body?.decision || 'accept', resolved_by: 'reviewer1', resolved_at: new Date().toISOString() });
	}
	if (root === 'review' && one) {
		const review = JSON.parse(fixture('review.json') || '{"items":[]}');
		const item = pick(review.items, one, 'obs_id');
		return item ? json(item) : problem(404, 'not_found', one);
	}

	if (path === '/skus') return sendJson('skus.json');
	if (root === 'skus' && two === 'locations') return sendJson('sku_locations_SKU-1001.json');

	if (path === '/cameras') return sendJson('cameras.json');
	if (root === 'cameras' && one && !two) {
		const cameras = JSON.parse(fixture('cameras.json') || '[]');
		const camera = pick(cameras, one, 'camera_id');
		if (!camera) return problem(404, 'not_found', one);
		if (method !== 'GET') return json(camera);
		const zone = JSON.parse(fixture(`zone_${camera.zone_id}.json`) || '{}');
		const slots = (zone.slots || []).filter((slot) => slot.camera_id === one);
		return json({ camera, slots });
	}
	if (root === 'cameras' && two === 'frame') return imageRedirect('frame_zone-A.jpg');
	if (root === 'cameras' && two === 'frames') return sendJson('job_running.json', 202);

	if (path === '/jobs') {
		return json([JSON.parse(fixture('job_running.json') || '{}'), JSON.parse(fixture('job_done.json') || '{}')]);
	}
	if (root === 'jobs' && one) return sendJson('job_done.json');

	if (path === '/chat/conversations' && method === 'GET') return sendJson('chat_conversations.json');
	if (path === '/chat/conversations' && method === 'POST') {
		const now = new Date().toISOString();
		return json({ conv_id: `conv-${Date.now()}`, title: body?.title || 'New conversation', created_at: now, updated_at: now, message_count: 0 }, { status: 201 });
	}
	if (path === '/chat/suggestions') return sendJson('chat_suggestions.json');
	if (root === 'chat' && one === 'conversations' && two && three === 'stop') return new Response(null, { status: 204 });
	if (root === 'chat' && one === 'conversations' && two && method === 'DELETE') return new Response(null, { status: 204 });
	if (root === 'chat' && one === 'conversations' && two && method === 'PATCH') {
		const raw = JSON.parse(fixture('chat_conversation_1.json') || '{}');
		return json({ ...raw.conversation, title: body?.title || raw.conversation?.title });
	}
	if (root === 'chat' && one === 'conversations' && two && !three) return sendJson('chat_conversation_1.json');
	if (root === 'chat' && one === 'conversations' && three === 'messages') {
		const text = JSON.stringify(body || {});
		return sendSse(text.includes('approve') ? 'chat_stream_with_approval.sse' : 'chat_stream_example.sse');
	}
	if (root === 'chat' && one === 'approvals' && three === 'decision') {
		return json({
			approval_id: two,
			action: 'request_fresh_reading',
			args: {},
			level: 'L1',
			summary: 'Fixture approval',
			status: body?.decision === 'deny' ? 'denied' : 'approved',
			created_at: new Date().toISOString()
		});
	}
	if (root === 'chat' && one === 'approvals') return json({ ok: true });

	if (path === '/system/models') return sendJson('models_status.json');
	if (root === 'system' && one === 'models' && three === 'test') {
		const models = JSON.parse(fixture('models_status.json') || '[]');
		const model = pick(models, two, 'role') || {};
		return json({ ...model, status: 'up', latency_ms: 42, last_checked_at: new Date().toISOString(), error: null });
	}
	if (path === '/system/settings' && method === 'GET') return sendJson('settings.json');
	if (path === '/system/settings' && method === 'PUT') return json(body || {});
	if (path === '/system/env') return json({ python: '3.14', platform: 'fixture', packages: {} });

	if (path === '/alert-rules' && method === 'GET') return sendJson('alert_rules.json');
	if (path === '/alert-rules' && method === 'POST') {
		return json({ ...body, rule_id: `rule-${Date.now()}`, enabled: body?.enabled ?? true }, { status: 201 });
	}
	if (root === 'alert-rules' && one && method === 'PUT') return json({ ...body, rule_id: one });
	if (root === 'alert-rules' && one && method === 'DELETE') return new Response(null, { status: 204 });
	if (path === '/alert-deliveries') return sendJson('alert_deliveries.json');
	if (path === '/notifications') return sendJson('notifications.json');
	if (path === '/notifications/read') return new Response(null, { status: 204 });
	if (path === '/audits' && method === 'GET') return sendJson('audits.json');
	if (path === '/audits' && method === 'POST') {
		return json({
			audit_id: `aud-${Date.now()}`,
			name: body?.name || 'Audit',
			created_at: new Date().toISOString(),
			sample_size: body?.sample_size || 6,
			status: 'open',
			checked: 0,
			matches: 0,
			entries: []
		}, { status: 201 });
	}
	if (root === 'audits' && one && two === 'close') {
		const detail = JSON.parse(fixture('audit_detail.json') || '{}');
		return json({ ...detail, audit_id: one, status: 'closed' });
	}
	if (root === 'audits' && one && two === 'entries') {
		const slotId = three;
		const detail = JSON.parse(fixture('audit_detail.json') || '{}');
		const entry = pick(detail.entries, slotId, 'slot_id') || {};
		return json({ ...entry, slot_id: slotId, truth: body?.truth, match: false, checked_by: 'talha', checked_at: new Date().toISOString() });
	}
	if (root === 'audits' && one) return sendJson('audit_detail.json');
	if (path === '/kpis') return sendJson('kpis.json');
	if (path === '/eval/runs') return sendJson('eval_runs.json');
	if (root === 'eval' && one === 'runs' && two && three === 'failures') return sendJson('eval_failures.json');
	if (root === 'eval' && one === 'runs' && two) return sendJson('eval_run_tuned_val.json');
	if (path === '/eval/compare') return sendJson('eval_compare.json');
	if (path === '/datasets') return sendJson('datasets.json');
	if (path === '/annotation/sets' && method === 'GET') return sendJson('annotation_sets.json');
	if (path === '/annotation/sets' && method === 'POST') {
		return json({ set_id: `set-${Date.now()}`, name: body?.name || 'Set', created_at: new Date().toISOString(), items: 0, annotated: 0 }, { status: 201 });
	}
	if (root === 'annotation' && one === 'sets' && three === 'export') {
		const items = JSON.parse(fixture('annotation_items.json') || '{"items":[]}');
		const lines = (items.items || []).map((item) => JSON.stringify({ id: item.item_id, pallet_count: item.pallet_count }));
		return new Response(lines.join('\n') + '\n', { headers: { 'content-type': 'application/x-ndjson' } });
	}
	if (root === 'annotation' && one === 'sets' && three === 'items' && method === 'GET') return sendJson('annotation_items.json');
	if (root === 'annotation' && one === 'sets' && three === 'items' && method === 'POST') {
		const items = JSON.parse(fixture('annotation_items.json') || '{"items":[]}');
		return json({ ...(items.items?.[1] || {}), item_id: `it-${Date.now()}`, set_id: two, updated_at: new Date().toISOString() }, { status: 201 });
	}
	if (root === 'annotation' && one === 'items' && two && method === 'PUT') {
		const items = JSON.parse(fixture('annotation_items.json') || '{"items":[]}');
		const existing = pick(items.items, two, 'item_id') || {};
		return json({ ...existing, ...body, item_id: two, updated_at: new Date().toISOString(), annotator: 'talha' });
	}
	if (root === 'annotation' && one === 'items' && two && method === 'DELETE') return new Response(null, { status: 204 });
	if (path === '/users' && method === 'GET') return sendJson('users.json');
	if (path === '/users' && method === 'POST') {
		return json({ user_id: `u-${Date.now()}`, username: body?.username, role: body?.role || 'viewer', disabled: false, created_at: new Date().toISOString() }, { status: 201 });
	}
	if (root === 'users' && one && method === 'PATCH') {
		const users = JSON.parse(fixture('users.json') || '[]');
		const user = pick(users, one, 'user_id') || { user_id: one, username: one };
		return json({ ...user, ...body, password: undefined });
	}
	if (path === '/api-keys' && method === 'GET') return json([]);
	if (path === '/api-keys' && method === 'POST') {
		return json({ key_id: `key-${Date.now()}`, name: body?.name, role: body?.role || 'viewer', created_at: new Date().toISOString(), last_used_at: null, revoked_at: null, secret: `wsk_${crypto.randomUUID()}` }, { status: 201 });
	}
	if (root === 'api-keys' && one && method === 'DELETE') return new Response(null, { status: 204 });
	if (path === '/audit-log') return sendJson('audit_log.json');
	if (path === '/stream') return sendSse('stream_example.sse');

	if (root === 'observations' && two === 'image') {
		const id = Number(one);
		return imageRedirect(`obs_${Number.isFinite(id) ? id : 1}.jpg`);
	}
	if (root === 'annotation' && one === 'items' && three === 'image') return imageRedirect('obs_1.jpg');
	if (root === 'datasets' && two === 'images') return imageRedirect('obs_1.jpg');
	if (root === 'frames' && two === 'image') return imageRedirect('frame_zone-A.jpg');

	if (method !== 'GET') return json({ ok: true });
	return problem(404, 'not_found', `No mock route for ${method} ${path}`);
}

async function proxy(event) {
	// The client calls /api/v1/*, and this catch-all route receives "v1/*" in params.path.
	const target = new URL(`/api/${event.params.path || ''}${event.url.search}`, API_ORIGIN);
	const headers = new Headers(event.request.headers);
	for (const name of ['host', 'connection', 'content-length', 'accept-encoding']) headers.delete(name);
	const init = { method: event.request.method, headers, redirect: 'manual' };
	if (!['GET', 'HEAD'].includes(event.request.method)) init.body = await event.request.arrayBuffer();
	const upstream = await fetch(target, init);
	const responseHeaders = new Headers(upstream.headers);
	for (const name of ['connection', 'transfer-encoding', 'content-encoding']) responseHeaders.delete(name);
	return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
}

async function handle(event) {
	const raw = `/${event.params.path || ''}`;
	const path = raw.replace(/^\/v1(?=\/|$)/, '') || '/';
	if (MOCK) {
		let body = null;
		if (!['GET', 'HEAD'].includes(event.request.method)) {
			body = await event.request.json().catch(() => ({}));
		}
		return mockResponse(event.request.method, path, event.url, body);
	}
	try {
		return await proxy(event);
	} catch (err) {
		return problem(502, 'api_unreachable', `Cannot reach the API at ${API_ORIGIN}: ${err.message}`);
	}
}

export const GET = handle;
export const POST = handle;
export const PUT = handle;
export const PATCH = handle;
export const DELETE = handle;
export const OPTIONS = handle;
