<script>
	import { onMount } from 'svelte';
	import { api } from '#lib/api/client.js';
	import Panel from '#lib/components/Panel.svelte';
	import { absoluteTime, pct, relativeTime } from '#lib/utils/format.js';

	let runs = $state([]);
	let selectedName = $state(null);
	let run = $state(null);
	let failures = $state([]);
	let loading = $state(true);
	let loadingRun = $state(false);
	let error = $state(null);

	async function load() {
		loading = true;
		error = null;
		try {
			const data = await api.get('/eval/runs');
			runs = data.items || data || [];
			if (!selectedName && runs.length) await select(runs[0].name);
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	async function select(name) {
		selectedName = name;
		loadingRun = true;
		try {
			const [detail, fails] = await Promise.all([
				api.get(`/eval/runs/${encodeURIComponent(name)}`),
				api.get(`/eval/runs/${encodeURIComponent(name)}/failures?limit=24`).catch(() => [])
			]);
			run = detail;
			failures = fails.items || fails || [];
		} catch (err) {
			error = err;
		} finally {
			loadingRun = false;
		}
	}

	function confusionEntries(summary) {
		return Object.entries(summary?.confusion_gt_pred || {}).sort((a, b) => b[1] - a[1]);
	}

	onMount(load);
</script>

<svelte:head><title>Eval runs · WareSight</title></svelte:head>

<div class="page-head">
	<div><h1>Evaluation runs</h1><p>Pallet-count accuracy against held-out splits. Fixture values are synthetic.</p></div>
	<div class="page-actions">
		<a class="btn" href="/models">Models</a>
		<a class="btn primary" href="/models/eval/compare">Compare runs</a>
	</div>
</div>

{#if loading}
	<div class="skeleton" style="height: 320px"></div>
{:else if error}
	<div class="error-state"><strong>Could not load eval runs</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else if !runs.length}
	<div class="empty-state"><strong>No eval runs</strong><p>Run the evaluator and drop results into results/.</p></div>
{:else}
	<div class="split">
		<div class="grid" style="gap: 14px; align-content: start">
			<Panel title="Runs" subtitle="Newest first">
				<div class="list">
					{#each runs as item (item.name)}
						<button class="list-item" style="text-align:left;width:100%" onclick={() => select(item.name)}>
							<div class="row">
								<strong class="mono">{item.name}</strong>
								{#if item.synthetic_fixture}<span class="badge sim">FIXTURE</span>{/if}
								<span class="spacer"></span>
								<span class="muted tiny">{relativeTime(item.created_at)}</span>
							</div>
							<div class="muted small" style="margin-top: 4px">
								{item.model} · {item.split} · n={item.n} · exact {pct(item.exact_match, 1)} · MAE {item.mae}
							</div>
						</button>
					{/each}
				</div>
			</Panel>

			{#if selectedName}
				<Panel title="Failures" subtitle="Largest mismatches first">
					{#if loadingRun}
						<div class="skeleton" style="height: 160px"></div>
					{:else}
						<div class="grid grid-3">
							{#each failures as failure (failure.id)}
								<div class="list-item">
									{#if failure.image_url}<img class="crop" src={failure.image_url} alt={`Failure ${failure.id}`} style="max-height: 110px" />{/if}
									<div class="row" style="margin-top: 5px">
										<span class="mono tiny">{failure.id}</span>
										<span class="spacer"></span>
										<span class="badge {failure.gt === failure.pred ? 'green' : 'red'}">{failure.gt}→{failure.pred}</span>
									</div>
									<div class="muted tiny">{failure.kind}</div>
									<div class="mono tiny faint truncate" title={failure.raw}>{failure.raw}</div>
								</div>
							{:else}
								<div class="muted small">No failures recorded.</div>
							{/each}
						</div>
					{/if}
				</Panel>
			{/if}
		</div>

		{#if run}
			<div class="grid" style="gap: 14px; align-content: start">
				<Panel title={run.name} subtitle={`${run.model} · ${run.split} · extra body ${JSON.stringify(run.extra_body)}`}>
					{#if loadingRun}
						<div class="skeleton" style="height: 200px"></div>
					{:else if run.summary}
						<div class="grid grid-2">
							<div><div class="kpi-label">Exact match</div><div class="kpi-value">{pct(run.summary.exact_match, 1)}</div><div class="muted tiny">n={run.summary.n}</div></div>
							<div><div class="kpi-label">Within 1</div><div class="kpi-value">{pct(run.summary.within_1, 1)}</div></div>
							<div><div class="kpi-label">MAE</div><div class="kpi-value">{run.summary.mae}</div></div>
							<div><div class="kpi-label">Median latency</div><div class="kpi-value">{run.summary.median_latency_s}s</div></div>
						</div>
						<div class="row" style="margin-top: 10px">
							<span class="badge blue">presence F1 {pct(run.summary.presence_f1, 1)}</span>
							<span class="badge neutral">parse failures {run.summary.parse_failures}</span>
							{#if run.summary.exact_match_ci95}<span class="badge neutral">95% CI {run.summary.exact_match_ci95.map((v) => pct(v, 1)).join('–')}</span>{/if}
						</div>
						{#if run.summary.baselines}
							<div class="muted tiny" style="margin-top: 8px">
								Baselines: always-0 {pct(run.summary.baselines.always_0_exact, 1)} · majority {pct(run.summary.baselines.majority_exact, 1)} · prior guess {pct(run.summary.baselines.guess_from_prior_exact, 1)}
							</div>
						{/if}
					{:else}
						<div class="muted small">No summary in this run file.</div>
					{/if}
				</Panel>

				{#if run.summary?.by_kind}
					<Panel title="By kind">
						<div class="list">
							{#each Object.entries(run.summary.by_kind) as [kind, value] (kind)}
								<div class="list-item">
									<div class="row">
										<strong>{kind}</strong>
										<span class="spacer"></span>
										<span class="muted small">n={value.n}</span>
										<span class="badge blue">{pct(value.exact_match, 1)}</span>
									</div>
								</div>
							{/each}
						</div>
					</Panel>
				{/if}

				{#if run.summary?.confusion_gt_pred}
					<Panel title="Confusion (ground truth → prediction)">
						<div class="table-wrap">
							<table>
								<thead><tr><th>Pair</th><th>Count</th></tr></thead>
								<tbody>
									{#each confusionEntries(run.summary) as [pair, count] (pair)}
										<tr><td class="mono">{pair}</td><td>{count}</td></tr>
									{/each}
								</tbody>
							</table>
						</div>
					</Panel>
				{/if}
			</div>
		{/if}
	</div>
{/if}
