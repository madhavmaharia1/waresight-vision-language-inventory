<script>
	let { points = [], width = 260, height = 56, color = 'var(--primary)' } = $props();
	const values = $derived(points.map((p) => Number(p.value ?? p)));
	const min = $derived(values.length ? Math.min(...values) : 0);
	const max = $derived(values.length ? Math.max(...values) : 1);
	const span = $derived(max - min || 1);
	const path = $derived(
		values
			.map((v, i) => {
				const x = values.length === 1 ? 0 : (i / (values.length - 1)) * width;
				const y = height - 4 - ((v - min) / span) * (height - 8);
				return `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`;
			})
			.join(' ')
	);
</script>

{#if values.length}
	<svg viewBox={`0 0 ${width} ${height}`} width="100%" height={height} role="img" aria-label="Trend">
		<path d={path} fill="none" stroke={color} stroke-width="2" stroke-linejoin="round" stroke-linecap="round" />
	</svg>
{:else}
	<div class="muted tiny">No data</div>
{/if}
