<script>
	import { statusOf, statusLabel, relativeTime, loadStateLabel } from '../utils/format.js';

	let { slot, onopen } = $props();
	const status = $derived(statusOf(slot));
	const state = $derived(slot?.state || {});
	const flags = $derived(slot?.flags || {});
	const title = $derived(
		`${slot?.slot_id || 'Slot'} · ${statusLabel(status)}` +
			(state.sku ? ` · ${state.sku}` : '') +
			(flags.stale ? ' · stale' : '')
	);
</script>

<button class="slot-tile {status}" onclick={() => onopen?.(slot.slot_id)} title={title}>
	<div class="slot-id">
		<span>{slot.slot_id}</span>
		{#if flags.stale}<span class="tiny faint">stale</span>{/if}
	</div>
	<div class="slot-sku">
		{#if state.status === 'occupied'}
			{state.sku || 'Occupied'}
		{:else if state.status === 'empty'}
			Empty
		{:else}
			Not observed
		{/if}
	</div>
	<div class="slot-meta">
		{#if state.sku_name}
			{state.sku_name}
		{:else if state.status === 'occupied'}
			{loadStateLabel(state.load_state)}
		{:else}
			{relativeTime(state.updated_at)}
		{/if}
	</div>
	<div class="slot-flags">
		{#if state.pending}
			<span class="badge pending">Pending {state.pending_streak}/{state.commit_streak_required}</span>
		{/if}
		{#if flags.needs_review}<span class="badge review">Review</span>{/if}
		{#if flags.wrong_location}<span class="badge wrong">Wrong loc.</span>{/if}
		{#if flags.damaged}<span class="badge damaged">Damaged</span>{/if}
		{#if flags.stale && !state.pending}<span class="badge stale">Stale</span>{/if}
	</div>
</button>
