export function titleCase(value) {
	if (!value) return '';
	return String(value)
		.replace(/[_-]+/g, ' ')
		.replace(/\b\w/g, (c) => c.toUpperCase());
}

export function relativeTime(iso) {
	if (!iso) return 'never';
	const then = new Date(iso).getTime();
	if (Number.isNaN(then)) return String(iso);
	const seconds = Math.round((Date.now() - then) / 1000);
	const future = seconds < 0;
	const abs = Math.abs(seconds);
	let text;
	if (abs < 45) text = 'just now';
	else if (abs < 90) text = '1 min';
	else if (abs < 3600) text = `${Math.round(abs / 60)} min`;
	else if (abs < 7200) text = '1 hr';
	else if (abs < 86400) text = `${Math.round(abs / 3600)} hr`;
	else if (abs < 172800) text = '1 day';
	else text = `${Math.round(abs / 86400)} days`;
	if (text === 'just now') return text;
	return future ? `in ${text}` : `${text} ago`;
}

export function absoluteTime(iso) {
	if (!iso) return '—';
	const date = new Date(iso);
	if (Number.isNaN(date.getTime())) return String(iso);
	return new Intl.DateTimeFormat(undefined, {
		year: 'numeric',
		month: 'short',
		day: '2-digit',
		hour: '2-digit',
		minute: '2-digit',
		second: '2-digit'
	}).format(date);
}

export function shortTime(iso) {
	if (!iso) return '—';
	const date = new Date(iso);
	if (Number.isNaN(date.getTime())) return String(iso);
	return new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit' }).format(date);
}

export function number(value, fallback = '—') {
	if (value === null || value === undefined || Number.isNaN(Number(value))) return fallback;
	return new Intl.NumberFormat().format(Number(value));
}

export function pct(value, digits = 0) {
	if (value === null || value === undefined || Number.isNaN(Number(value))) return '—';
	return `${(Number(value) * 100).toFixed(digits)}%`;
}

export function seconds(value) {
	if (value === null || value === undefined) return '—';
	return `${Number(value).toFixed(2)}s`;
}

export function statusOf(slot) {
	if (!slot?.state || slot.state.status === 'unknown' || slot.state.status === null) return 'unknown';
	if (slot.flags?.needs_review) return 'review';
	if (slot.flags?.wrong_location) return 'wrong';
	if (slot.flags?.damaged) return 'damaged';
	if (slot.state.pending) return 'pending';
	if (slot.state.status === 'occupied') return 'occupied';
	if (slot.state.status === 'empty') return 'empty';
	return 'unknown';
}

export function statusLabel(status) {
	return (
		{
			occupied: 'Occupied',
			empty: 'Empty',
			unknown: 'Not observed',
			pending: 'Pending change',
			review: 'Needs review',
			wrong: 'Wrong location',
			damaged: 'Damaged'
		}[status] || titleCase(status)
	);
}

export function eventLabel(type) {
	return (
		{
			BASELINE: 'First reading',
			PALLET_PLACED: 'Pallet placed',
			PALLET_REMOVED: 'Pallet removed',
			SKU_CHANGED: 'SKU changed',
			LOAD_STATE_CHANGED: 'Load changed',
			DAMAGE_FLAGGED: 'Damage flagged',
			WRONG_LOCATION: 'Wrong location',
			NEEDS_REVIEW: 'Needs review',
			READ_FAILED: 'Read failed',
			REVIEW_RESOLVED: 'Review resolved',
			MANUAL_OVERRIDE: 'Manual override'
		}[type] || titleCase(type)
	);
}

export function eventClass(severity) {
	return (
		{
			info: 'blue',
			warn: 'amber',
			error: 'red',
			critical: 'red'
		}[severity] || 'neutral'
	);
}

export function safeText(value, max = 10000) {
	if (value === null || value === undefined) return '';
	const text = String(value)
		.replace(/[\u0000-\u0008\u000b-\u001f\u007f]/g, '')
		.replace(/\s+/g, ' ')
		.trim();
	return text.length > max ? `${text.slice(0, max)}…` : text;
}

export function loadStateLabel(value) {
	return (
		{
			loaded: 'Loaded',
			partial: 'Partial',
			empty_pallet: 'Empty pallet'
		}[value] || (value ? titleCase(value) : '—')
	);
}

export function damageLabel(value) {
	return titleCase(value);
}

export function imageUrl(path) {
	if (!path) return null;
	if (/^https?:\/\//.test(path) || path.startsWith('/')) return path;
	return `/api/v1/${path.replace(/^\/+/, '')}`;
}
