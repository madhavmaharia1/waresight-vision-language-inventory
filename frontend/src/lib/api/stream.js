import { getCsrfToken } from './client.js';

/**
 * POST an SSE request and dispatch parsed events. EventSource only supports GET,
 * so chat streaming needs a small fetch-based parser.
 */
export async function streamSse(path, body, { signal, onEvent } = {}) {
	const res = await fetch(`/api/v1${path}`, {
		method: 'POST',
		headers: {
			'content-type': 'application/json',
			accept: 'text/event-stream',
			'x-csrf-token': getCsrfToken()
		},
		body: JSON.stringify(body ?? {}),
		credentials: 'include',
		signal
	});

	if (!res.ok) {
		let problem = {};
		try {
			problem = await res.json();
		} catch {
			// not problem+json
		}
		const error = new Error(problem.detail || problem.title || `HTTP ${res.status}`);
		error.status = res.status;
		error.code = problem.code;
		throw error;
	}
	if (!res.body) throw new Error('This browser cannot stream responses.');

	const reader = res.body.getReader();
	const decoder = new TextDecoder();
	let buffer = '';
	let event = 'message';
	let data = [];
	let id = null;

	function flush() {
		if (data.length) {
			const raw = data.join('\n');
			let parsed = raw;
			try {
				parsed = JSON.parse(raw);
			} catch {
				// keep raw text
			}
			onEvent?.({ event, data: parsed, id });
		}
		event = 'message';
		data = [];
		id = null;
	}

	while (true) {
		const { done, value } = await reader.read();
		if (done) break;
		buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');
		let index;
		while ((index = buffer.indexOf('\n\n')) >= 0) {
			const block = buffer.slice(0, index);
			buffer = buffer.slice(index + 2);
			for (const line of block.split('\n')) {
				if (line.startsWith('event:')) event = line.slice(6).trim();
				else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''));
				else if (line.startsWith('id:')) id = line.slice(3).trim();
			}
			flush();
		}
	}
	flush();
}
