<script>
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { api, qs } from '#lib/api/client.js';
	import { live } from '#lib/stores/live.svelte.js';
	import Panel from '#lib/components/Panel.svelte';
	import { eventClass, eventLabel, relativeTime } from '#lib/utils/format.js';

	let events = $state([]);
	let nextCursor = $state(null);
	let loading = $state(true);
	let error = $state(null);
	let liveTail = $state(true);
	let expanded = $state(null);
	let type = $state(page.url.searchParams.get('type') || '');
	let severity = $state(page.url.searchParams.get('severity') || '');
	let slot = $state(page.url.searchParams.get('slot_id') || '');
	let hideSimulated = $state(page.url.searchParams.get('simulated') === 'false');
	let newCount = $state(0);

	function params(cursor) {
		return {
			type,
			severity,
			slot_id: slot,
			simulated: hideSimulated ? 'false' : undefined,
			cursor,
			limit: 50
		};
	}

	async function load(cursor = null, append = false) {
		loading = true;
		error = null;
		try {
			const data = await api.get(`/events${qs(params(cursor))}`);
			const items = data.items || data || [];
			events = append ? [...events, ...items] : items;
			nextCursor = data.next_cursor || null;
			newCount = 0;
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	function apply() {
		const url = new URL(page.url.href);
		for (const [key, value] of Object.entries({ type, severity, slot_id: slot, simulated: hideSimulated ? 'false' : '' })) {
			if (!value) url.searchParams.delete(key);
			else url.searchParams.set(key, value);
		}
		goto(url.pathname + url.search, { replace: true });
		load();
	}

	function matches(event) {
		if (type && event.type !== type) return false;
		if (severity && event.severity !== severity) return false;
		if (slot && !event.slot_id.includes(slot)) return false;
		if (hideSimulated && event.simulated) return false;
		return true;
	}

	onMount(() => {
		load();
		const off = live.on('event.created', (payload) => {
			if (!liveTail || !payload?.event) return;
			if (!matches(payload.event)) return;
			if (window.scrollY > 200) {
				newCount += 1;
				return;
			}
			events = [payload.event, ...events].slice(0, 100);
		});
		return off;
	});

	const exportUrl = $derived(`/api/v1/events/export${qs({ ...params(null), limit: 1000 })}`);
</script>

<svelte:head><title>Events · WareSight</title></svelte:head>

<div class="page-head">
	<div><h1>Event log</h1><p>Every committed change, review decision and read failure.</p></div>
	<div class="page-actions">
		<button class="btn" class:primary={liveTail} onclick={() => (liveTail = !liveTail)}>
			Live tail {liveTail ? 'on' : 'off'}
		</button>
		<a class="btn" href={exportUrl}>Export CSV</a>
	</div>
</div>

<Panel>
	<div class="row" style="margin-bottom: 12px">
		<select bind:value={type} onchange={apply} style="max-width: 210px">
			<option value="">All event types</option>
			<option value="PALLET_PLACED">Pallet placed</option>
			<option value="PALLET_REMOVED">Pallet removed</option>
			<option value="SKU_CHANGED">SKU changed</option>
			<option value="LOAD_STATE_CHANGED">Load changed</option>
			<option value="DAMAGE_FLAGGED">Damage flagged</option>
			<option value="WRONG_LOCATION">Wrong location</option>
			<option value="NEEDS_REVIEW">Needs review</option>
			<option value="READ_FAILED">Read failed</option>
			<option value="REVIEW_RESOLVED">Review resolved</option>
			<option value="MANUAL_OVERRIDE">Manual override</option>
		</select>
		<select bind:value={severity} onchange={apply} style="max-width: 140px">
			<option value="">Any severity</option>
			<option value="info">Info</option>
			<option value="warn">Warning</option>
			<option value="error">Error</option>
		</select>
		<input placeholder="Filter by slot id" bind:value={slot} onkeydown={(e) => e.key === 'Enter' && apply()} style="max-width: 200px" />
		<label class="row small"><input type="checkbox" bind:checked={hideSimulated} onchange={apply} /> Hide simulated</label>
		<button class="btn primary sm" onclick={apply}>Apply</button>
		<span class="spacer"></span>
		{#if newCount}<button class="btn sm" onclick={() => load()}>{newCount} new events</button>{/if}
	</div>

	{#if loading && !events.length}
		<div class="skeleton" style="height: 240px"></div>
	{:else if error}
		<div class="error-state"><strong>Could not load events</strong><p>{error.message}</p><button class="btn" onclick={() => load()}>Retry</button></div>
	{:else}
		<div class="table-wrap">
			<table>
				<thead><tr><th>When</th><th>Type</th><th>Slot</th><th>Detail</th><th></th></tr></thead>
				<tbody>
					{#each events as event (event.event_id)}
						<tr class="clickable" onclick={() => (expanded = expanded === event.event_id ? null : event.event_id)}>
							<td class="muted small nowrap" title={event.ts}>{relativeTime(event.ts)}</td>
							<td><span class="badge {eventClass(event.severity)}">{eventLabel(event.type)}</span></td>
							<td class="mono">{event.slot_id}</td>
							<td class="muted small truncate" style="max-width: 360px">{JSON.stringify(event.detail)}</td>
							<td>{event.simulated ? '<span class="badge sim">SIM</span>' : ''}</td>
						</tr>
						{#if expanded === event.event_id}
							<tr>
								<td colspan="5">
									<div class="mono small" style="white-space: pre-wrap">{JSON.stringify(event.detail, null, 2)}</div>
									<div class="row" style="margin-top: 8px">
										<a class="btn sm" href={`/slots/${encodeURIComponent(event.slot_id)}`}>Open slot</a>
										{#if event.obs_id}<a class="btn sm" href={`/api/v1/observations/${event.obs_id}`}>Observation JSON</a>{/if}
									</div>
								</td>
							</tr>
						{/if}
					{:else}
						<tr><td colspan="5"><div class="empty-state">No events match these filters.</div></td></tr>
					{/each}
				</tbody>
			</table>
		</div>
		{#if nextCursor}<button class="btn" style="margin-top: 10px" onclick={() => load(nextCursor, true)}>Load more</button>{/if}
	{/if}
</Panel>
