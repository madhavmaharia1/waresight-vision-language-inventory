const BASE = '/api/v1';

let csrfToken = '';

export function setCsrfToken(token) {
	csrfToken = token || '';
}

export function getCsrfToken() {
	return csrfToken;
}

export class ApiError extends Error {
	constructor(status, code, title, detail, body) {
		super(detail || title || `HTTP ${status}`);
		this.status = status;
		this.code = code;
		this.title = title;
		this.detail = detail;
		this.body = body;
	}
}

function isUnsafe(method) {
	return ['POST', 'PUT', 'PATCH', 'DELETE'].includes(method);
}

export async function apiFetch(path, options = {}) {
	const method = (options.method || 'GET').toUpperCase();
	const headers = new Headers(options.headers || {});
	if (options.body !== undefined && !(options.body instanceof FormData) && !headers.has('content-type')) {
		headers.set('content-type', 'application/json');
	}
	if (isUnsafe(method) && csrfToken) headers.set('x-csrf-token', csrfToken);
	if (isUnsafe(method) && !headers.has('idempotency-key')) {
		headers.set('idempotency-key', crypto.randomUUID());
	}
	let body = options.body;
	if (body !== undefined && !(body instanceof FormData) && typeof body !== 'string') {
		body = JSON.stringify(body);
	}
	const res = await fetch(`${BASE}${path}`, {
		...options,
		method,
		headers,
		body,
		credentials: 'include'
	});
	if (res.status === 401 && typeof window !== 'undefined' && !location.pathname.startsWith('/login')) {
		location.href = `/login?next=${encodeURIComponent(location.pathname + location.search)}`;
		throw new ApiError(401, 'unauthorized', 'Sign in required', 'Your session has expired.');
	}
	if (!res.ok) {
		let problem = {};
		try {
			problem = await res.json();
		} catch {
			// not problem+json
		}
		throw new ApiError(
			res.status,
			problem.code || `http_${res.status}`,
			problem.title || res.statusText,
			problem.detail || problem.message || '',
			problem
		);
	}
	if (res.status === 204) return null;
	const type = res.headers.get('content-type') || '';
	if (!type.includes('json')) return res.text();
	return res.json();
}

export const api = {
	get: (path) => apiFetch(path),
	post: (path, body) => apiFetch(path, { method: 'POST', body }),
	put: (path, body) => apiFetch(path, { method: 'PUT', body }),
	patch: (path, body) => apiFetch(path, { method: 'PATCH', body }),
	del: (path) => apiFetch(path, { method: 'DELETE' })
};

export function qs(params) {
	const search = new URLSearchParams();
	for (const [key, value] of Object.entries(params || {})) {
		if (value === undefined || value === null || value === '') continue;
		if (Array.isArray(value)) {
			for (const item of value) if (item !== '' && item !== null) search.append(key, item);
		} else {
			search.set(key, String(value));
		}
	}
	const text = search.toString();
	return text ? `?${text}` : '';
}
