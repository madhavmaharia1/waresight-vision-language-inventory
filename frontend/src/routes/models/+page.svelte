<script>
	import { onMount } from 'svelte';
	import { api } from '#lib/api/client.js';
	import { session } from '#lib/stores/session.svelte.js';
	import { toast } from '#lib/stores/toast.svelte.js';
	import Panel from '#lib/components/Panel.svelte';
	import { relativeTime } from '#lib/utils/format.js';

	let models = $state([]);
	let datasets = $state([]);
	let loading = $state(true);
	let error = $state(null);
	let testing = $state('');

	async function load() {
		loading = true;
		error = null;
		try {
			const [m, d] = await Promise.all([api.get('/system/models'), api.get('/datasets')]);
			models = m.items || m || [];
			datasets = d.items || d || [];
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	async function testModel(role) {
		testing = role;
		try {
			const result = await api.post(`/system/models/${encodeURIComponent(role)}/test`, {});
			models = models.map((m) => (m.role === role ? { ...m, ...result } : m));
			toast(result.status === 'up' ? `${role} is reachable.` : `${role} test failed.`, result.status === 'up' ? 'success' : 'error');
		} catch (err) {
			toast(err.message || 'Model test failed', 'error');
		} finally {
			testing = '';
		}
	}

	function tone(status) {
		return status === 'up' ? 'green' : status === 'down' ? 'red' : 'amber';
	}

	onMount(load);
</script>

<svelte:head><title>Models & evaluation · WareSight</title></svelte:head>

<div class="page-head">
	<div><h1>Models & evaluation</h1><p>Vision and agent endpoints, plus the offline pallet-count evaluation.</p></div>
	<div class="page-actions">
		<a class="btn" href="/models/eval">Eval runs</a>
		<a class="btn" href="/models/eval/compare">Compare runs</a>
		{#if session.isAdmin}<a class="btn" href="/settings">Settings</a>{/if}
		<button class="btn" onclick={load} disabled={loading}>Refresh</button>
	</div>
</div>

{#if loading}
	<div class="grid grid-2">{#each Array(2) as _}<div class="skeleton" style="height: 220px"></div>{/each}</div>
{:else if error}
	<div class="error-state"><strong>Could not load model status</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else}
	<div class="grid grid-2" style="margin-bottom: 14px">
		{#each models as model (model.role)}
			<Panel title={model.role} subtitle={`${model.model || 'no model'} · ${model.base_url}`}>
				<div class="row" style="margin-bottom: 10px">
					<span class="badge {tone(model.status)}">{model.status}</span>
					{#if model.latency_ms != null}<span class="badge neutral">{model.latency_ms} ms</span>{/if}
					<span class="badge neutral">thinking {model.thinking || 'off'}</span>
					<span class="spacer"></span>
					<span class="muted tiny">{relativeTime(model.last_checked_at)}</span>
				</div>
				{#if model.served_models?.length}
					<div class="muted small">Served: <span class="mono">{model.served_models.join(', ')}</span></div>
				{/if}
				<div class="muted small">max tokens {model.max_tokens ?? '—'}</div>
				{#if model.error}<div class="error-state" style="margin-top: 10px">{model.error}</div>{/if}
				{#if session.isAdmin}
					<button class="btn sm" style="margin-top: 10px" onclick={() => testModel(model.role)} disabled={testing === model.role}>
						{testing === model.role ? 'Testing…' : 'Test connection'}
					</button>
				{/if}
			</Panel>
		{:else}
			<div class="empty-state">No model endpoints configured.</div>
		{/each}
	</div>

	<Panel title="Datasets" subtitle="Built evaluation sets on disk">
		<div class="list">
			{#each datasets as dataset (dataset.name)}
				<div class="list-item">
					<div class="row">
						<strong class="mono">{dataset.name}</strong>
						<span class="spacer"></span>
						<span class="muted tiny">built {relativeTime(dataset.built_at)}</span>
					</div>
					<div class="row" style="margin-top: 6px">
						{#each dataset.splits || [] as split (split.split)}
							<span class="badge neutral">{split.split}: {split.crops} crops</span>
						{/each}
					</div>
					{#if dataset.card_markdown}
						<details style="margin-top: 8px">
							<summary class="muted small">Data card</summary>
							<pre class="mono tiny" style="white-space: pre-wrap; margin-top: 6px">{dataset.card_markdown}</pre>
						</details>
					{/if}
					{#if dataset.qa_sheet_urls?.length}
						<div class="row" style="margin-top: 6px">
							{#each dataset.qa_sheet_urls as url, i (i)}<a class="btn sm" href={url} target="_blank" rel="noreferrer">QA sheet {i + 1}</a>{/each}
						</div>
					{/if}
				</div>
			{:else}
				<div class="empty-state">No datasets found. Run the dataset builder.</div>
			{/each}
		</div>
	</Panel>
{/if}
