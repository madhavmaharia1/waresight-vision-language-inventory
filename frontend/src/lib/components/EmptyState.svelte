<script>
	let { title = 'Nothing here yet', message = '', actionLabel = '', onaction = null } = $props();
</script>

<div class="empty-state">
	<strong>{title}</strong>
	{#if message}<p>{message}</p>{/if}
	{#if actionLabel && onaction}
		<button class="btn primary" onclick={onaction}>{actionLabel}</button>
	{/if}
</div>
