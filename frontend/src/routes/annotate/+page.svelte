<script>
	import { onMount } from 'svelte';
	import { api } from '#lib/api/client.js';
	import { session } from '#lib/stores/session.svelte.js';
	import { toast } from '#lib/stores/toast.svelte.js';
	import Panel from '#lib/components/Panel.svelte';
	import { relativeTime } from '#lib/utils/format.js';

	let sets = $state([]);
	let loading = $state(true);
	let error = $state(null);
	let creating = $state(false);
	let name = $state('');

	async function load() {
		loading = true;
		error = null;
		try {
			const data = await api.get('/annotation/sets');
			sets = data.items || data || [];
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	async function create() {
		if (!name.trim()) return;
		try {
			const created = await api.post('/annotation/sets', { name: name.trim() });
			sets = [created, ...sets];
			creating = false;
			name = '';
			toast('Annotation set created.', 'success');
		} catch (err) {
			toast(err.message || 'Could not create the set', 'error');
		}
	}

	onMount(load);
</script>

<svelte:head><title>Annotation · WareSight</title></svelte:head>

<div class="page-head">
	<div><h1>Annotation</h1><p>Hand-label crops to build an evaluation set for label reading.</p></div>
	<div class="page-actions">
		{#if session.canOperate}<button class="btn primary" onclick={() => (creating = !creating)}>New set</button>{/if}
		<button class="btn" onclick={load} disabled={loading}>Refresh</button>
	</div>
</div>

{#if loading}
	<div class="grid grid-3">{#each Array(3) as _}<div class="skeleton" style="height: 160px"></div>{/each}</div>
{:else if error}
	<div class="error-state"><strong>Could not load annotation sets</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else}
	{#if creating}
		<Panel title="New annotation set">
			<div class="field">
				<label for="set-name">Name</label>
				<input id="set-name" bind:value={name} placeholder="Label reading eval set v2" onkeydown={(e) => e.key === 'Enter' && create()} />
			</div>
			<div class="row">
				<button class="btn primary" onclick={create}>Create set</button>
				<button class="btn ghost" onclick={() => (creating = false)}>Cancel</button>
			</div>
		</Panel>
	{/if}

	<div class="grid grid-3">
		{#each sets as set (set.set_id)}
			<a class="zone-card" href={`/annotate/${encodeURIComponent(set.set_id)}`}>
				<div class="row">
					<strong>{set.name}</strong>
					<span class="spacer"></span>
					<span class="badge neutral">{set.annotated}/{set.items}</span>
				</div>
				<div class="muted tiny">created {relativeTime(set.created_at)}</div>
				<div class="progress">
					<span style={`width:${set.items ? (set.annotated / set.items) * 100 : 0}%`}></span>
				</div>
				<div class="muted small">{set.items - set.annotated} remaining</div>
			</a>
		{:else}
			<div class="empty-state" style="grid-column: 1 / -1"><strong>No annotation sets</strong><p>Create a set and add crops from observations.</p></div>
		{/each}
	</div>
{/if}
