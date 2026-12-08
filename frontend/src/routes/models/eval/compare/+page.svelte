<script>
	import { onMount } from 'svelte';
	import { api } from '#lib/api/client.js';
	import Panel from '#lib/components/Panel.svelte';
	import { pct } from '#lib/utils/format.js';

	let runs = $state([]);
	let a = $state('');
	let b = $state('');
	let result = $state(null);
	let loading = $state(true);
	let comparing = $state(false);
	let error = $state(null);

	async function load() {
		loading = true;
		try {
			const data = await api.get('/eval/runs');
			runs = data.items || data || [];
			if (runs.length) {
				a = runs[0].name;
				b = runs[1]?.name || runs[0].name;
				await compare();
			}
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	async function compare() {
		if (!a || !b) return;
		comparing = true;
		error = null;
		try {
			result = await api.get(`/eval/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`);
		} catch (err) {
			error = err;
			result = null;
		} finally {
			comparing = false;
		}
	}

	onMount(load);
</script>

<svelte:head><title>Compare eval runs · WareSight</title></svelte:head>

<div class="page-head">
	<div><h1>Compare runs</h1><p>Paired comparison with McNemar's test and a MAE improvement interval.</p></div>
	<div class="page-actions">
		<a class="btn" href="/models/eval">All runs</a>
		<a class="btn" href="/models">Models</a>
	</div>
</div>

{#if loading}
	<div class="skeleton" style="height: 220px"></div>
{:else if !runs.length}
	<div class="empty-state"><strong>No eval runs</strong><p>Run the evaluator first.</p></div>
{:else}
	<Panel title="Select runs">
		<div class="row">
			<div class="field" style="margin: 0; min-width: 220px">
				<label for="run-a">Run A (baseline)</label>
				<select id="run-a" bind:value={a}>
					{#each runs as run (run.name)}<option value={run.name}>{run.name} · {run.model}</option>{/each}
				</select>
			</div>
			<div class="field" style="margin: 0; min-width: 220px">
				<label for="run-b">Run B (candidate)</label>
				<select id="run-b" bind:value={b}>
					{#each runs as run (run.name)}<option value={run.name}>{run.name} · {run.model}</option>{/each}
				</select>
			</div>
			<button class="btn primary" style="margin-top: 16px" onclick={compare} disabled={comparing || a === b}>
				{comparing ? 'Comparing…' : 'Compare'}
			</button>
		</div>
		{#if a === b}<p class="muted tiny" style="margin-top: 8px">Pick two different runs.</p>{/if}
	</Panel>

	{#if error}
		<div class="error-state" style="margin-top: 14px"><strong>Comparison failed</strong><p>{error.message}</p></div>
	{:else if result}
		<div class="grid grid-2" style="margin-top: 14px">
			<Panel title="Accuracy" subtitle={`${result.n_paired} paired items`}>
				<div class="grid grid-2">
					<div><div class="kpi-label">{result.A}</div><div class="kpi-value">{pct(result.exact_A, 1)}</div></div>
					<div><div class="kpi-label">{result.B}</div><div class="kpi-value">{pct(result.exact_B, 1)}</div></div>
				</div>
				<div class="row" style="margin-top: 10px">
					<span class="badge green">only B right {result.only_B_right}</span>
					<span class="badge red">only A right {result.only_A_right}</span>
				</div>
				<div class="muted small" style="margin-top: 8px">McNemar exact p = {result.mcnemar_exact_p}</div>
			</Panel>

			<Panel title="MAE improvement" subtitle="B over A, with 95% interval">
				<div class="kpi-value">{result.mae_improvement_B_over_A}</div>
				{#if result.mae_improvement_ci95}
					<div class="muted small">95% CI {result.mae_improvement_ci95.map((v) => Number(v).toFixed(3)).join(' to ')}</div>
				{/if}
				<p class="muted tiny" style="margin-top: 10px">
					Positive values mean B has lower error. Values come from the stored run files.
				</p>
			</Panel>
		</div>
	{:else}
		<div class="empty-state" style="margin-top: 14px">Choose two runs and compare.</div>
	{/if}
{/if}
