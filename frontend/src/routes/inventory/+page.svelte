<script>
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { api } from '#lib/api/client.js';
	import Panel from '#lib/components/Panel.svelte';

	let skus = $state([]);
	let search = $state('');
	let loading = $state(true);
	let error = $state(null);

	const filtered = $derived(
		skus.filter((s) => {
			const q = search.toLowerCase();
			return !q || s.sku.toLowerCase().includes(q) || (s.name || '').toLowerCase().includes(q);
		})
	);

	async function load() {
		loading = true;
		try {
			const data = await api.get('/skus?limit=200');
			skus = data.items || data || [];
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}
	onMount(load);
</script>

<svelte:head><title>Inventory · WareSight</title></svelte:head>

<div class="page-head">
	<div><h1>Inventory</h1><p>SKUs and the slots currently holding them.</p></div>
	<div class="page-actions"><a class="btn" href="/events">Event log</a></div>
</div>

<Panel>
	<div class="row" style="margin-bottom: 12px">
		<input placeholder="Find a SKU by code or name" bind:value={search} style="max-width: 340px" />
		<span class="spacer"></span>
		<span class="muted small">{filtered.length} SKUs</span>
	</div>
	{#if loading}
		<div class="skeleton" style="height: 220px"></div>
	{:else if error}
		<div class="error-state"><strong>Could not load inventory</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
	{:else}
		<div class="table-wrap">
			<table>
				<thead><tr><th>SKU</th><th>Name</th><th>Pallets on hand</th><th>Locations</th></tr></thead>
				<tbody>
					{#each filtered as sku (sku.sku)}
						<tr class="clickable" onclick={() => goto(`/inventory/${encodeURIComponent(sku.sku)}`)}>
							<td class="mono strong">{sku.sku}</td>
							<td>{sku.name}</td>
							<td>{sku.pallets_on_hand ?? 0}</td>
							<td>{sku.locations ?? 0}</td>
						</tr>
					{:else}
						<tr><td colspan="4"><div class="empty-state">No SKUs match.</div></td></tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
</Panel>
