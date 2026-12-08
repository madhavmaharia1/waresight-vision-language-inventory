import { api, setCsrfToken } from '../api/client.js';

let user = $state(null);
let meta = $state(null);
let loading = $state(true);
let error = $state(null);

export const session = {
	get user() {
		return user;
	},
	get meta() {
		return meta;
	},
	get loading() {
		return loading;
	},
	get error() {
		return error;
	},
	get role() {
		return user?.role || 'viewer';
	},
	get isAdmin() {
		return user?.role === 'admin';
	},
	get canOperate() {
		return ['operator', 'reviewer', 'admin'].includes(user?.role);
	},
	get canReview() {
		return ['reviewer', 'admin'].includes(user?.role);
	},
	get mockMode() {
		return !!meta?.mock_mode;
	},
	get csrf() {
		return user?.csrf_token || '';
	}
};

export async function loadSession() {
	loading = true;
	error = null;
	try {
		const [me, metaData] = await Promise.all([api.get('/auth/me'), api.get('/meta')]);
		user = me;
		meta = metaData;
		setCsrfToken(me?.csrf_token || '');
	} catch (err) {
		error = err;
		user = null;
		try {
			meta = await api.get('/meta');
		} catch {
			meta = null;
		}
	} finally {
		loading = false;
	}
}

export function clearSession() {
	user = null;
	setCsrfToken('');
}
