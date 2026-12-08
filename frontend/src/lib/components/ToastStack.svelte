<script>
	import { toastStore, dismissToast } from '../stores/toast.svelte.js';
	import Icon from './Icon.svelte';
</script>

{#if toastStore.items.length}
	<div class="toast-stack" aria-live="polite">
		{#each toastStore.items as item (item.id)}
			<div class="toast {item.type}" role="status">
				<div class="row">
					<span>{item.message}</span>
					<span class="spacer"></span>
					<button class="btn icon" style="width:24px;height:24px" onclick={() => dismissToast(item.id)} aria-label="Dismiss"><Icon name="close" size={12} /></button>
				</div>
			</div>
		{/each}
	</div>
{/if}
