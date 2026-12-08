let status = $state('closed');
let lastEventId = $state(null);
let lastMessage = $state(null);
const handlers = new Map();
let source = null;
let retry = 0;
let timer = null;

function emit(name, data) {
	lastMessage = { name, data, at: Date.now() };
	const set = handlers.get(name);
	if (set) for (const fn of set) fn(data);
	const all = handlers.get('*');
	if (all) for (const fn of all) fn({ name, data });
}

function connect() {
	if (typeof window === 'undefined') return;
	if (source) source.close();
	const topics = 'slots,events,review,jobs,health,notifications,config';
	const url = `/api/v1/stream?topics=${encodeURIComponent(topics)}`;
	source = new EventSource(url, { withCredentials: true });
	status = 'connecting';
	source.onopen = () => {
		status = 'open';
		retry = 0;
	};
	source.onerror = () => {
		status = 'reconnecting';
		source?.close();
		source = null;
		retry = Math.min(retry + 1, 6);
		const delay = Math.min(1000 * 2 ** retry, 15000);
		clearTimeout(timer);
		timer = setTimeout(connect, delay);
	};
	for (const name of [
		'slot.updated',
		'event.created',
		'review.created',
		'review.resolved',
		'job.progress',
		'job.completed',
		'health.changed',
		'notification.created',
		'config.changed'
	]) {
		source.addEventListener(name, (event) => {
			lastEventId = event.lastEventId || lastEventId;
			let data = {};
			try {
				data = JSON.parse(event.data);
			} catch {
				data = { raw: event.data };
			}
			emit(name, data);
		});
	}
}

export const live = {
	get status() {
		return status;
	},
	get lastEventId() {
		return lastEventId;
	},
	get lastMessage() {
		return lastMessage;
	},
	start() {
		if (typeof window === 'undefined' || source) return;
		connect();
	},
	stop() {
		clearTimeout(timer);
		source?.close();
		source = null;
		status = 'closed';
	},
	on(name, fn) {
		if (!handlers.has(name)) handlers.set(name, new Set());
		handlers.get(name).add(fn);
		return () => {
			handlers.get(name)?.delete(fn);
		};
	}
};
