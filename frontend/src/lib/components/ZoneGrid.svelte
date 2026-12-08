<script>
	import SlotTile from './SlotTile.svelte';

	let { slots = [], rows = 2, cols = 3, onopen } = $props();

	const ordered = $derived(
		[...slots].sort((a, b) => {
			const ar = a.grid_row ?? 0;
			const br = b.grid_row ?? 0;
			if (ar !== br) return ar - br;
			return (a.grid_col ?? 0) - (b.grid_col ?? 0);
		})
	);
</script>

{#if ordered.length}
	<div class="zone-grid" style={`grid-template-columns: repeat(${cols}, minmax(0, 1fr));`}>
		{#each ordered as slot (slot.slot_id)}
			<SlotTile {slot} {onopen} />
		{/each}
	</div>
{:else}
	<div class="empty-state">No slots in this zone yet.</div>
{/if}
