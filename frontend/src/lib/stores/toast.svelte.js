let toasts = $state([]);
let nextId = 1;

function remove(id) {
	toasts = toasts.filter((t) => t.id !== id);
}

export const toastStore = {
	get items() {
		return toasts;
	}
};

export function toast(message, type = 'info', ttl = 4500) {
	const id = nextId++;
	toasts = [...toasts, { id, message, type }];
	if (typeof window !== 'undefined') {
		setTimeout(() => remove(id), ttl);
	}
	return id;
}

export function dismissToast(id) {
	remove(id);
}
