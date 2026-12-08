<script>
	let { label, value, note, href, tone = '' } = $props();
</script>

{#if href}
	<a class="kpi clickable" {href}>
		<span class="kpi-label">{label}</span>
		<span class="kpi-value" class:tone>{value}</span>
		{#if note}<span class="kpi-note">{note}</span>{/if}
	</a>
{:else}
	<div class="kpi">
		<span class="kpi-label">{label}</span>
		<span class="kpi-value" class:tone>{value}</span>
		{#if note}<span class="kpi-note">{note}</span>{/if}
	</div>
{/if}
