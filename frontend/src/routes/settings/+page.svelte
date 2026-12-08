<script>
	import { onMount } from 'svelte';
	import { api } from '#lib/api/client.js';
	import { session } from '#lib/stores/session.svelte.js';
	import { toast } from '#lib/stores/toast.svelte.js';
	import Panel from '#lib/components/Panel.svelte';
	import KnowledgePanel from '#lib/components/KnowledgePanel.svelte';
	import { relativeTime } from '#lib/utils/format.js';

	let tab = $state('runtime');
	let settings = $state(null);
	let form = $state(null);
	let users = $state([]);
	let apiKeys = $state([]);
	let auditLog = $state([]);
	let loading = $state(true);
	let error = $state(null);
	let busy = $state('');
	let newUser = $state({ username: '', password: '', role: 'viewer' });
	let newKey = $state({ name: '', role: 'viewer' });
	let createdSecret = $state('');

	async function load() {
		loading = true;
		error = null;
		try {
			const requests = [api.get('/system/settings')];
			if (session.isAdmin) {
				requests.push(api.get('/users'), api.get('/api-keys'), api.get('/audit-log?limit=100'));
			}
			const [s, u, k, a] = await Promise.all(requests);
			settings = s;
			form = { ...s };
			users = u?.items || u || [];
			apiKeys = k?.items || k || [];
			auditLog = a?.items || a || [];
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	async function saveSettings() {
		busy = 'settings';
		try {
			const updated = await api.put('/system/settings', {
				...form,
				commit_streak: Number(form.commit_streak),
				min_confidence: Number(form.min_confidence),
				parallel_reads: Number(form.parallel_reads),
				max_image_side: Number(form.max_image_side),
				temperature: Number(form.temperature),
				stale_after_s: Number(form.stale_after_s),
				frame_retention_days: Number(form.frame_retention_days)
			});
			settings = updated;
			form = { ...updated };
			toast('Settings saved and audit-logged.', 'success');
		} catch (err) {
			toast(err.message || 'Could not save settings', 'error');
		} finally {
			busy = '';
		}
	}

	async function createUser() {
		if (!newUser.username.trim() || newUser.password.length < 8) {
			toast('Username is required and the password must be at least 8 characters.', 'warn');
			return;
		}
		busy = 'user';
		try {
			const created = await api.post('/users', {
				username: newUser.username.trim(),
				password: newUser.password,
				role: newUser.role
			});
			users = [...users, created];
			newUser = { username: '', password: '', role: 'viewer' };
			toast('User created.', 'success');
		} catch (err) {
			toast(err.message || 'Could not create the user', 'error');
		} finally {
			busy = '';
		}
	}

	async function patchUser(user, patch) {
		busy = user.user_id;
		try {
			const updated = await api.patch(`/users/${encodeURIComponent(user.user_id)}`, patch);
			users = users.map((u) => (u.user_id === user.user_id ? { ...u, ...updated } : u));
			toast('User updated.', 'success');
		} catch (err) {
			toast(err.message || 'Could not update the user', 'error');
		} finally {
			busy = '';
		}
	}

	async function createKey() {
		if (!newKey.name.trim()) {
			toast('Name the API key.', 'warn');
			return;
		}
		busy = 'key';
		try {
			const created = await api.post('/api-keys', { name: newKey.name.trim(), role: newKey.role });
			apiKeys = [created, ...apiKeys];
			createdSecret = created.secret || '';
			newKey = { name: '', role: 'viewer' };
			toast('API key created. Copy the secret now.', 'success');
		} catch (err) {
			toast(err.message || 'Could not create the key', 'error');
		} finally {
			busy = '';
		}
	}

	async function revokeKey(key) {
		if (!confirm(`Revoke API key "${key.name}"?`)) return;
		busy = key.key_id;
		try {
			await api.del(`/api-keys/${encodeURIComponent(key.key_id)}`);
			apiKeys = apiKeys.map((k) => (k.key_id === key.key_id ? { ...k, revoked_at: new Date().toISOString() } : k));
			toast('API key revoked.', 'success');
		} catch (err) {
			toast(err.message || 'Could not revoke the key', 'error');
		} finally {
			busy = '';
		}
	}

	onMount(load);
</script>

<svelte:head><title>Settings · WareSight</title></svelte:head>

<div class="page-head">
	<div><h1>Settings</h1><p>Runtime configuration, users, API keys and the audit log.</p></div>
	<div class="page-actions"><button class="btn" onclick={load} disabled={loading}>Refresh</button></div>
</div>

<div class="tabs" role="tablist">
	<button class="tab" class:active={tab === 'runtime'} onclick={() => (tab = 'runtime')}>Runtime</button>
	{#if session.isAdmin}
		<button class="tab" class:active={tab === 'users'} onclick={() => (tab = 'users')}>Users ({users.length})</button>
		<button class="tab" class:active={tab === 'keys'} onclick={() => (tab = 'keys')}>API keys ({apiKeys.length})</button>
		<button class="tab" class:active={tab === 'audit'} onclick={() => (tab = 'audit')}>Audit log ({auditLog.length})</button>
	{/if}
	<button class="tab" class:active={tab === 'knowledge'} onclick={() => (tab = 'knowledge')}>Knowledge</button>
</div>

{#if loading}
	<div class="skeleton" style="height: 300px"></div>
{:else if error}
	<div class="error-state"><strong>Could not load settings</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else if tab === 'runtime' && form}
	<Panel title="Runtime" subtitle="Changes are audit-logged. Only admins can save.">
		<div class="grid grid-3">
			<div class="field">
				<label for="rollout">Rollout mode</label>
				<select id="rollout" bind:value={form.rollout_mode} disabled={!session.isAdmin}>
					<option value="shadow">Shadow</option>
					<option value="assisted">Assisted</option>
					<option value="trusted">Trusted</option>
				</select>
			</div>
			<div class="field">
				<label for="commit">Commit streak</label>
				<input id="commit" type="number" min="1" max="10" bind:value={form.commit_streak} disabled={!session.isAdmin} />
			</div>
			<div class="field">
				<label for="conf">Minimum confidence</label>
				<input id="conf" type="number" min="0" max="1" step="0.01" bind:value={form.min_confidence} disabled={!session.isAdmin} />
			</div>
			<div class="field">
				<label for="parallel">Parallel reads</label>
				<input id="parallel" type="number" min="1" max="16" bind:value={form.parallel_reads} disabled={!session.isAdmin} />
			</div>
			<div class="field">
				<label for="image-side">Max image side (px)</label>
				<input id="image-side" type="number" bind:value={form.max_image_side} disabled={!session.isAdmin} />
			</div>
			<div class="field">
				<label for="temp">Temperature</label>
				<input id="temp" type="number" step="0.1" bind:value={form.temperature} disabled={!session.isAdmin} />
			</div>
			<div class="field">
				<label for="stale">Stale after (seconds)</label>
				<input id="stale" type="number" bind:value={form.stale_after_s} disabled={!session.isAdmin} />
			</div>
			<div class="field">
				<label for="retention">Frame retention (days)</label>
				<input id="retention" type="number" bind:value={form.frame_retention_days} disabled={!session.isAdmin} />
			</div>
			<div class="field">
				<label for="tz">Timezone</label>
				<input id="tz" bind:value={form.timezone} disabled={!session.isAdmin} />
			</div>
		</div>
		<div class="row" style="margin-bottom: 12px">
			<span class="badge {form.slack_webhook_configured ? 'green' : 'neutral'}">
				Slack webhook {form.slack_webhook_configured ? 'configured' : 'not configured'}
			</span>
		</div>
		{#if session.isAdmin}
			<button class="btn primary" onclick={saveSettings} disabled={busy === 'settings'}>{busy === 'settings' ? 'Saving…' : 'Save settings'}</button>
		{:else}
			<p class="muted small">Read-only for your role.</p>
		{/if}
	</Panel>
{:else if tab === 'users'}
	<div class="grid" style="gap: 14px">
		<Panel title="Create user">
			<div class="row">
				<input bind:value={newUser.username} placeholder="Username" style="max-width: 200px" />
				<input bind:value={newUser.password} type="password" placeholder="Password (min 8)" style="max-width: 220px" />
				<select bind:value={newUser.role} style="max-width: 150px">
					<option value="viewer">Viewer</option>
					<option value="operator">Operator</option>
					<option value="reviewer">Reviewer</option>
					<option value="admin">Admin</option>
				</select>
				<button class="btn primary" onclick={createUser} disabled={busy === 'user'}>{busy === 'user' ? 'Creating…' : 'Create'}</button>
			</div>
		</Panel>
		<Panel title="Users">
			<div class="table-wrap">
				<table>
					<thead><tr><th>Username</th><th>Role</th><th>Status</th><th>Created</th><th>Actions</th></tr></thead>
					<tbody>
						{#each users as user (user.user_id)}
							<tr>
								<td class="mono strong">{user.username}</td>
								<td>
									<select value={user.role} onchange={(e) => patchUser(user, { role: e.currentTarget.value })} disabled={busy === user.user_id}>
										<option value="viewer">Viewer</option>
										<option value="operator">Operator</option>
										<option value="reviewer">Reviewer</option>
										<option value="admin">Admin</option>
									</select>
								</td>
								<td><span class="badge {user.disabled ? 'red' : 'green'}">{user.disabled ? 'disabled' : 'active'}</span></td>
								<td class="muted small">{relativeTime(user.created_at)}</td>
								<td>
									<button class="btn sm" onclick={() => patchUser(user, { disabled: !user.disabled })} disabled={busy === user.user_id}>
										{user.disabled ? 'Enable' : 'Disable'}
									</button>
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		</Panel>
	</div>
{:else if tab === 'keys'}
	<div class="grid" style="gap: 14px">
		{#if createdSecret}
			<div class="panel" style="border:1px solid rgba(66,190,101,0.5);border-left:3px solid var(--green);background:var(--green-wash);color:var(--text)">
				<strong>Copy this secret now — it is shown once</strong>
				<pre class="mono small" style="white-space:pre-wrap;margin:8px 0 0">{createdSecret}</pre>
				<button class="btn sm" style="margin-top:8px" onclick={() => (createdSecret = '')}>Dismiss</button>
			</div>
		{/if}
		<Panel title="Create API key">
			<div class="row">
				<input bind:value={newKey.name} placeholder="Key name" style="max-width: 240px" />
				<select bind:value={newKey.role} style="max-width: 150px">
					<option value="viewer">Viewer</option>
					<option value="operator">Operator</option>
					<option value="reviewer">Reviewer</option>
					<option value="admin">Admin</option>
				</select>
				<button class="btn primary" onclick={createKey} disabled={busy === 'key'}>{busy === 'key' ? 'Creating…' : 'Create key'}</button>
			</div>
		</Panel>
		<Panel title="API keys">
			<div class="table-wrap">
				<table>
					<thead><tr><th>Name</th><th>Role</th><th>Created</th><th>Last used</th><th>Status</th><th></th></tr></thead>
					<tbody>
						{#each apiKeys as key (key.key_id)}
							<tr>
								<td class="strong">{key.name}</td>
								<td><span class="badge neutral">{key.role}</span></td>
								<td class="muted small">{relativeTime(key.created_at)}</td>
								<td class="muted small">{relativeTime(key.last_used_at)}</td>
								<td><span class="badge {key.revoked_at ? 'red' : 'green'}">{key.revoked_at ? 'revoked' : 'active'}</span></td>
								<td>{#if !key.revoked_at}<button class="btn danger sm" onclick={() => revokeKey(key)} disabled={busy === key.key_id}>Revoke</button>{/if}</td>
							</tr>
						{:else}
							<tr><td colspan="6"><div class="empty-state">No API keys.</div></td></tr>
						{/each}
					</tbody>
				</table>
			</div>
		</Panel>
	</div>
{:else if tab === 'knowledge'}
	<KnowledgePanel />
{:else if tab === 'audit'}
	<Panel title="Audit log" subtitle="Newest first">
		<div class="table-wrap">
			<table>
				<thead><tr><th>When</th><th>Actor</th><th>Action</th><th>Target</th><th>Detail</th></tr></thead>
				<tbody>
					{#each auditLog as entry (entry.id)}
						<tr>
							<td class="muted small nowrap">{relativeTime(entry.ts)}</td>
							<td class="mono">{entry.actor}</td>
							<td>{entry.action}</td>
							<td class="mono">{entry.target || '—'}</td>
							<td class="muted tiny" style="max-width: 420px; overflow-wrap: anywhere">{JSON.stringify(entry.detail)}</td>
						</tr>
					{:else}
						<tr><td colspan="5"><div class="empty-state">No audit entries.</div></td></tr>
					{/each}
				</tbody>
			</table>
		</div>
	</Panel>
{/if}
