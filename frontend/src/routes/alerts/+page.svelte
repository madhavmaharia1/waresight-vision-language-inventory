<script>
	import { onMount } from 'svelte';
	import { api } from '#lib/api/client.js';
	import { session } from '#lib/stores/session.svelte.js';
	import { toast } from '#lib/stores/toast.svelte.js';
	import Panel from '#lib/components/Panel.svelte';
	import { eventClass, relativeTime } from '#lib/utils/format.js';

	let tab = $state('rules');
	let rules = $state([]);
	let deliveries = $state([]);
	let notifications = $state([]);
	let loading = $state(true);
	let error = $state(null);
	let busy = $state('');
	let creating = $state(false);
	let form = $state({ name: '', event_types: 'WRONG_LOCATION, DAMAGE_FLAGGED', severities: 'warn', channels: ['in_app'], cooldown_s: 600 });

	async function load() {
		loading = true;
		error = null;
		try {
			const [r, d, n] = await Promise.all([
				api.get('/alert-rules'),
				api.get('/alert-deliveries?limit=100'),
				api.get('/notifications?limit=100')
			]);
			rules = r.items || r || [];
			deliveries = d.items || d || [];
			notifications = n.items || n || [];
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	async function toggleRule(rule) {
		busy = rule.rule_id;
		try {
			const updated = await api.put(`/alert-rules/${encodeURIComponent(rule.rule_id)}`, { ...rule, enabled: !rule.enabled });
			rules = rules.map((r) => (r.rule_id === rule.rule_id ? updated : r));
			toast(`${rule.name} ${updated.enabled ? 'enabled' : 'disabled'}.`, 'success');
		} catch (err) {
			toast(err.message || 'Could not update the rule', 'error');
		} finally {
			busy = '';
		}
	}

	async function removeRule(rule) {
		if (!confirm(`Delete alert rule "${rule.name}"?`)) return;
		busy = rule.rule_id;
		try {
			await api.del(`/alert-rules/${encodeURIComponent(rule.rule_id)}`);
			rules = rules.filter((r) => r.rule_id !== rule.rule_id);
			toast('Rule deleted.', 'success');
		} catch (err) {
			toast(err.message || 'Could not delete the rule', 'error');
		} finally {
			busy = '';
		}
	}

	async function createRule() {
		if (!form.name.trim()) {
			toast('Give the rule a name.', 'warn');
			return;
		}
		busy = 'create';
		try {
			const created = await api.post('/alert-rules', {
				name: form.name.trim(),
				enabled: true,
				match: {
					event_types: form.event_types.split(',').map((s) => s.trim()).filter(Boolean),
					severities: form.severities.split(',').map((s) => s.trim()).filter(Boolean),
					zone_ids: [],
					skus: []
				},
				channels: form.channels,
				cooldown_s: Number(form.cooldown_s) || 300
			});
			rules = [created, ...rules];
			creating = false;
			form = { name: '', event_types: 'WRONG_LOCATION, DAMAGE_FLAGGED', severities: 'warn', channels: ['in_app'], cooldown_s: 600 };
			toast('Alert rule created.', 'success');
		} catch (err) {
			toast(err.message || 'Could not create the rule', 'error');
		} finally {
			busy = '';
		}
	}

	async function markRead(notif) {
		try {
			await api.post('/notifications/read', { notif_ids: [notif.notif_id] });
			notifications = notifications.map((n) =>
				n.notif_id === notif.notif_id ? { ...n, read_at: new Date().toISOString() } : n
			);
		} catch (err) {
			toast(err.message || 'Could not mark as read', 'error');
		}
	}

	async function markAllRead() {
		try {
			await api.post('/notifications/read', { all: true });
			const now = new Date().toISOString();
			notifications = notifications.map((n) => ({ ...n, read_at: n.read_at || now }));
			toast('All notifications marked read.', 'success');
		} catch (err) {
			toast(err.message || 'Could not mark all as read', 'error');
		}
	}

	function toggleChannel(channel) {
		form.channels = form.channels.includes(channel)
			? form.channels.filter((c) => c !== channel)
			: [...form.channels, channel];
	}

	onMount(load);
</script>

<svelte:head><title>Alerts · WareSight</title></svelte:head>

<div class="page-head">
	<div><h1>Alerts</h1><p>Rules, delivery attempts, and the in-app notification inbox.</p></div>
	<div class="page-actions">
		<button class="btn" onclick={load} disabled={loading}>Refresh</button>
		{#if session.isAdmin}<button class="btn primary" onclick={() => (creating = !creating)}>New rule</button>{/if}
	</div>
</div>

<div class="tabs" role="tablist">
	<button class="tab" class:active={tab === 'rules'} onclick={() => (tab = 'rules')}>Rules ({rules.length})</button>
	<button class="tab" class:active={tab === 'deliveries'} onclick={() => (tab = 'deliveries')}>Deliveries ({deliveries.length})</button>
	<button class="tab" class:active={tab === 'notifications'} onclick={() => (tab = 'notifications')}>Inbox ({notifications.length})</button>
</div>

{#if loading}
	<div class="skeleton" style="height: 300px"></div>
{:else if error}
	<div class="error-state"><strong>Could not load alerts</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else if tab === 'rules'}
	{#if creating}
		<Panel title="New alert rule" subtitle="Rules are evaluated against committed events">
			<div class="grid grid-2">
				<div class="field">
					<label for="rule-name">Name</label>
					<input id="rule-name" bind:value={form.name} placeholder="Wrong location or damage" />
				</div>
				<div class="field">
					<label for="rule-cooldown">Cooldown (seconds)</label>
					<input id="rule-cooldown" type="number" min="0" bind:value={form.cooldown_s} />
				</div>
				<div class="field">
					<label for="rule-types">Event types (comma separated)</label>
					<input id="rule-types" bind:value={form.event_types} />
				</div>
				<div class="field">
					<label for="rule-sev">Severities (comma separated)</label>
					<input id="rule-sev" bind:value={form.severities} />
				</div>
			</div>
			<div class="row" style="margin-bottom: 12px">
				<label class="row small"><input type="checkbox" checked={form.channels.includes('in_app')} onchange={() => toggleChannel('in_app')} /> In-app</label>
				<label class="row small"><input type="checkbox" checked={form.channels.includes('slack')} onchange={() => toggleChannel('slack')} /> Slack</label>
			</div>
			<div class="row">
				<button class="btn primary" onclick={createRule} disabled={busy === 'create'}>{busy === 'create' ? 'Creating…' : 'Create rule'}</button>
				<button class="btn ghost" onclick={() => (creating = false)}>Cancel</button>
			</div>
		</Panel>
	{:else}
		<div class="grid" style="gap: 12px">
			{#each rules as rule (rule.rule_id)}
				<Panel title={rule.name} subtitle={`${rule.rule_id} · cooldown ${rule.cooldown_s}s`}>
					<div class="row" style="margin-bottom: 8px">
						<span class="badge {rule.enabled ? 'green' : 'neutral'}">{rule.enabled ? 'enabled' : 'disabled'}</span>
						{#each rule.channels as channel}<span class="badge blue">{channel}</span>{/each}
						<span class="spacer"></span>
						{#if session.isAdmin}
							<button class="btn sm" onclick={() => toggleRule(rule)} disabled={busy === rule.rule_id}>
								{rule.enabled ? 'Disable' : 'Enable'}
							</button>
							<button class="btn danger sm" onclick={() => removeRule(rule)} disabled={busy === rule.rule_id}>Delete</button>
						{/if}
					</div>
					<div class="muted small">
						Events: {rule.match?.event_types?.join(', ') || 'any'} · severities: {rule.match?.severities?.join(', ') || 'any'}
					</div>
					{#if rule.match?.zone_ids?.length}<div class="muted tiny">Zones: {rule.match.zone_ids.join(', ')}</div>{/if}
					{#if rule.match?.skus?.length}<div class="muted tiny">SKUs: {rule.match.skus.join(', ')}</div>{/if}
				</Panel>
			{:else}
				<div class="empty-state"><strong>No alert rules</strong><p>Create one to start notifying staff.</p></div>
			{/each}
		</div>
	{/if}
{:else if tab === 'deliveries'}
	<Panel title="Delivery attempts" subtitle="Shadow rollout suppresses external channels">
		<div class="table-wrap">
			<table>
				<thead><tr><th>When</th><th>Rule</th><th>Event</th><th>Channel</th><th>Status</th><th>Detail</th></tr></thead>
				<tbody>
					{#each deliveries as delivery (delivery.delivery_id)}
						<tr>
							<td class="muted small nowrap">{relativeTime(delivery.ts)}</td>
							<td class="mono">{delivery.rule_id || '—'}</td>
							<td class="mono">{delivery.event_id ?? '—'}</td>
							<td><span class="badge neutral">{delivery.channel}</span></td>
							<td><span class="badge {delivery.status === 'sent' ? 'green' : delivery.status === 'failed' ? 'red' : 'amber'}">{delivery.status}</span></td>
							<td class="muted small">{delivery.detail || '—'}</td>
						</tr>
					{:else}
						<tr><td colspan="6"><div class="empty-state">No deliveries yet.</div></td></tr>
					{/each}
				</tbody>
			</table>
		</div>
	</Panel>
{:else}
	<Panel title="Inbox" subtitle={`${notifications.filter((n) => !n.read_at).length} unread`}>
		<div class="row" style="margin-bottom: 10px">
			<span class="spacer"></span>
			<button class="btn sm" onclick={markAllRead}>Mark all read</button>
		</div>
		<div class="list">
			{#each notifications as notif (notif.notif_id)}
				<div class="list-item" style={notif.read_at ? 'opacity:0.65' : ''}>
					<div class="row">
						<span class="badge {eventClass(notif.severity)}">{notif.severity}</span>
						<strong>{notif.title}</strong>
						<span class="spacer"></span>
						<span class="muted tiny">{relativeTime(notif.created_at)}</span>
					</div>
					<div class="muted small" style="margin-top: 4px">{notif.body}</div>
					<div class="row" style="margin-top: 6px">
						{#if notif.link}<a class="btn sm" href={notif.link}>Open</a>{/if}
						{#if !notif.read_at}<button class="btn ghost sm" onclick={() => markRead(notif)}>Mark read</button>{:else}<span class="badge neutral">read</span>{/if}
					</div>
				</div>
			{:else}
				<div class="empty-state"><strong>Inbox is empty</strong><p>Alert notifications will appear here.</p></div>
			{/each}
		</div>
	</Panel>
{/if}
