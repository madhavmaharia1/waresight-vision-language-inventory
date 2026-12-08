<script>
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { drawer } from '#lib/stores/drawer.svelte.js';
	import { api } from '#lib/api/client.js';
	import Panel from '#lib/components/Panel.svelte';
	import StatusBadge from '#lib/components/StatusBadge.svelte';
	import { relativeTime, statusOf } from '#lib/utils/format.js';

	const sku = $derived(page.params.sku);
	let data = $state(null);
	let loading = $state(true);
	let error = $state(null);

	async function load() {
		loading = true;
		try {
			data = await api.get(`/skus/${encodeURIComponent(sku)}/locations`);
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}
	onMount(load);
</script>

<svelte:head><title>{sku} · WareSight</title></svelte:head>

<div class="page-head">
	<div><h1 class="mono">{sku}</h1><p>{data?.sku?.name || 'SKU locations'}</p></div>
	<div class="page-actions"><a class="btn" href="/inventory">All inventory</a></div>
</div>

{#if loading}
	<div class="skeleton" style="height: 240px"></div>
{:else if error}
	<div class="error-state"><strong>Could not load this SKU</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else}
	<Panel title="Locations" subtitle={`${data?.slots?.length ?? 0} slots hold this SKU`}>
		<div class="table-wrap">
			<table>
				<thead><tr><th>Slot</th><th>Zone</th><th>Status</th><th>Updated</th></tr></thead>
				<tbody>
					{#each data?.slots || [] as item (item.slot_id)}
						<tr class="clickable" onclick={() => { drawer.open(); goto(`/inventory/${encodeURIComponent(sku)}?slot=${encodeURIComponent(item.slot_id)}`); }}>
							<td class="mono strong">{item.slot_id}</td>
							<td>{item.zone_id || '—'}</td>
							<td><StatusBadge status={statusOf(item)} /></td>
							<td class="muted small">{relativeTime(item.state?.updated_at)}</td>
						</tr>
					{:else}
						<tr><td colspan="4"><div class="empty-state">No slots currently hold this SKU.</div></td></tr>
					{/each}
				</tbody>
			</table>
		</div>
	</Panel>
{/if}
