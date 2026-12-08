<script>
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { drawer } from '#lib/stores/drawer.svelte.js';
	import { api, qs } from '#lib/api/client.js';
	import Panel from '#lib/components/Panel.svelte';
	import StatusBadge from '#lib/components/StatusBadge.svelte';
	import { loadStateLabel, relativeTime, statusOf } from '#lib/utils/format.js';

	let slots = $state([]);
	let nextCursor = $state(null);
	let loading = $state(true);
	let error = $state(null);
	let search = $state(page.url.searchParams.get('q') || '');
	let aisle = $state(page.url.searchParams.get('aisle') || '');
	let status = $state(page.url.searchParams.get('status') || '');
	let flag = $state(page.url.searchParams.get('flag') || '');

	function params(cursor) {
		return {
			q: search,
			aisle,
			status,
			flag,
			cursor,
			limit: 50
		};
	}

	async function load(cursor = null, append = false) {
		loading = true;
		error = null;
		try {
			const data = await api.get(`/slots${qs(params(cursor))}`);
			const items = data.items || data || [];
			slots = append ? [...slots, ...items] : items;
			nextCursor = data.next_cursor || null;
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	function apply() {
		const url = new URL(page.url.href);
		const p = params(null);
		for (const [key, value] of Object.entries(p)) {
			if (key === 'cursor' || key === 'limit') continue;
			if (value === undefined || value === '') url.searchParams.delete(key);
			else url.searchParams.set(key, value);
		}
		goto(url.pathname + url.search, { replace: true });
		load();
	}

	function openSlot(id) {
		drawer.open();
		// Set, never append: reading page.url here and concatenating produced ?slot=A&slot=B&slot=C,
		// and SearchParams.get() always returns the first one, so the drawer kept showing slot A.
		const url = new URL(page.url.href);
		url.searchParams.set('slot', id);
		goto(url.pathname + url.search);
	}

	onMount(() => load());
</script>

<svelte:head><title>Slots · WareSight</title></svelte:head>

<div class="page-head">
	<div><h1>Slots</h1><p>Every pallet position and its committed state.</p></div>
	<div class="page-actions"><a class="btn" href="/zones">Zone view</a></div>
</div>

<Panel>
	<div class="row" style="margin-bottom: 12px">
		<input placeholder="Search slot id" bind:value={search} onkeydown={(e) => e.key === 'Enter' && apply()} style="max-width: 220px" />
		<select bind:value={aisle} onchange={apply} style="max-width: 140px">
			<option value="">All aisles</option>
			<option value="A">Aisle A</option>
			<option value="B">Aisle B</option>
			<option value="C">Aisle C</option>
		</select>
		<select bind:value={status} onchange={apply} style="max-width: 160px">
			<option value="">Any status</option>
			<option value="occupied">Occupied</option>
			<option value="empty">Empty</option>
			<option value="unknown">Not observed</option>
		</select>
		<select bind:value={flag} onchange={apply} style="max-width: 190px">
			<option value="">Any flag</option>
			<option value="wrong_location">Wrong location</option>
			<option value="damaged">Damaged</option>
			<option value="needs_review">Needs review</option>
			<option value="stale">Stale</option>
		</select>
		<button class="btn primary sm" onclick={apply}>Apply</button>
		<span class="spacer"></span>
		<span class="muted small">{slots.length} shown</span>
	</div>

	{#if loading && !slots.length}
		<div class="skeleton" style="height: 240px"></div>
	{:else if error}
		<div class="error-state"><strong>Could not load slots</strong><p>{error.message}</p><button class="btn" onclick={() => load()}>Retry</button></div>
	{:else}
		<div class="table-wrap">
			<table>
				<thead><tr><th>Slot</th><th>Status</th><th>SKU</th><th>Load</th><th>Updated</th><th>Flags</th></tr></thead>
				<tbody>
					{#each slots as slot (slot.slot_id)}
						<tr class="clickable" onclick={() => openSlot(slot.slot_id)}>
							<td class="mono strong">{slot.slot_id}</td>
							<td><StatusBadge status={statusOf(slot)} /></td>
							<td>
								<div>{slot.state?.sku || '—'}</div>
								<div class="muted tiny truncate" style="max-width: 240px">{slot.state?.sku_name || ''}</div>
							</td>
							<td class="muted small">{loadStateLabel(slot.state?.load_state)}</td>
							<td class="muted small nowrap">{relativeTime(slot.state?.updated_at)}</td>
							<td>
								<div class="row" style="gap: 4px">
									{#if slot.flags?.needs_review}<span class="badge review">Review</span>{/if}
									{#if slot.flags?.wrong_location}<span class="badge wrong">Wrong</span>{/if}
									{#if slot.flags?.damaged}<span class="badge damaged">Damage</span>{/if}
									{#if slot.flags?.stale}<span class="badge stale">Stale</span>{/if}
									{#if slot.state?.pending}<span class="badge pending">Pending</span>{/if}
								</div>
							</td>
						</tr>
					{:else}
						<tr><td colspan="6"><div class="empty-state">No slots match these filters.</div></td></tr>
					{/each}
				</tbody>
			</table>
		</div>
		{#if nextCursor}
			<button class="btn" style="margin-top: 10px" onclick={() => load(nextCursor, true)} disabled={loading}>
				{loading ? 'Loading…' : 'Load more'}
			</button>
		{/if}
	{/if}
</Panel>
