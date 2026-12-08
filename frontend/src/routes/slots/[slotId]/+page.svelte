<script>
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { api } from '#lib/api/client.js';
	import Panel from '#lib/components/Panel.svelte';
	import StatusBadge from '#lib/components/StatusBadge.svelte';
	import {
		absoluteTime,
		damageLabel,
		eventClass,
		eventLabel,
		loadStateLabel,
		relativeTime,
		safeText,
		statusLabel,
		statusOf
	} from '#lib/utils/format.js';

	const slotId = $derived(page.params.slotId);
	let slot = $state(null);
	let observations = $state([]);
	let events = $state([]);
	let loading = $state(true);
	let error = $state(null);

	async function load() {
		loading = true;
		try {
			const [s, o, e] = await Promise.all([
				api.get(`/slots/${encodeURIComponent(slotId)}`),
				api.get(`/slots/${encodeURIComponent(slotId)}/observations?limit=20`),
				api.get(`/slots/${encodeURIComponent(slotId)}/events?limit=20`)
			]);
			slot = s;
			observations = o.items || o || [];
			events = e.items || e || [];
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}
	onMount(load);
</script>

<svelte:head><title>{slotId} · WareSight</title></svelte:head>

<div class="page-head">
	<div>
		<h1 class="mono">{slotId}</h1>
		<p>{slot?.aisle ? `Aisle ${slot.aisle} · Bay ${slot.bay} · Level ${slot.level}` : 'Slot detail'}</p>
	</div>
	<div class="page-actions"><a class="btn" href="/slots">All slots</a></div>
</div>

{#if loading}
	<div class="skeleton" style="height: 320px"></div>
{:else if error}
	<div class="error-state"><strong>Could not load this slot</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else if slot}
	<div class="split">
		<div class="grid" style="gap: 14px">
			<Panel title="Current state">
				<div class="row" style="margin-bottom: 10px">
					<StatusBadge status={statusOf(slot)} />
					{#if slot.flags?.stale}<span class="badge stale">Stale</span>{/if}
					{#if slot.state?.pending}<span class="badge pending">Pending {slot.state.pending_streak}/{slot.state.commit_streak_required}</span>{/if}
				</div>
				<div class="grid grid-2">
					<div><div class="kpi-label">SKU</div><div class="strong">{slot.state?.sku || '—'}</div><div class="muted small">{slot.state?.sku_name || ''}</div></div>
					<div><div class="kpi-label">Load</div><div>{loadStateLabel(slot.state?.load_state)}</div></div>
					<div><div class="kpi-label">Expected SKU</div><div>{slot.expected_sku || '—'}</div></div>
					<div><div class="kpi-label">Updated</div><div>{relativeTime(slot.state?.updated_at)}</div><div class="muted tiny">{absoluteTime(slot.state?.updated_at)}</div></div>
				</div>
				{#if slot.state?.label_text}
					<div style="margin-top: 12px"><div class="kpi-label">Label text (untrusted)</div><div class="mono small">{safeText(slot.state.label_text)}</div></div>
				{/if}
				{#if slot.state?.damage?.length}
					<div class="row" style="margin-top: 10px">{#each slot.state.damage as flag}<span class="badge damaged">{damageLabel(flag)}</span>{/each}</div>
				{/if}
			</Panel>

			<Panel title="Observations" subtitle={`${observations.length} latest`}>
				<div class="list">
					{#each observations as obs (obs.obs_id)}
						<div class="list-item">
							<div class="row"><span class="badge neutral">{obs.status}</span><span class="spacer"></span><span class="muted tiny">{relativeTime(obs.ts)}</span></div>
							<div class="muted small">Confidence {obs.confidence} {obs.simulated ? '· SIM' : ''}</div>
							{#if obs.image_url}<img class="crop full" src={obs.image_url} alt={`Observation ${obs.obs_id}`} />{/if}
						</div>
					{:else}<div class="empty-state">No observations.</div>{/each}
				</div>
			</Panel>
		</div>

		<Panel title="Events">
			<div class="list">
				{#each events as event (event.event_id)}
					<div class="list-item">
						<div class="row"><span class="badge {eventClass(event.severity)}">{eventLabel(event.type)}</span><span class="spacer"></span><span class="muted tiny">{relativeTime(event.ts)}</span></div>
						<pre class="mono tiny" style="white-space: pre-wrap; margin: 6px 0 0">{JSON.stringify(event.detail, null, 2)}</pre>
					</div>
				{:else}<div class="empty-state">No events.</div>{/each}
			</div>
		</Panel>
	</div>
{/if}
