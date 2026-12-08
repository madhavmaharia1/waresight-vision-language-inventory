<script>
	let { title = '', subtitle = '', actions = null, children } = $props();
</script>

<section class="panel">
	{#if title}
		<div class="panel-head">
			<div>
				<h2>{title}</h2>
				{#if subtitle}<p>{subtitle}</p>{/if}
			</div>
			{#if actions}<div class="page-actions">{@render actions()}</div>{/if}
		</div>
	{/if}
	{@render children()}
</section>
