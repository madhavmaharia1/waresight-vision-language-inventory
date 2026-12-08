<script>
	import { onMount } from 'svelte';
	import { api } from '#lib/api/client.js';
	import { session } from '#lib/stores/session.svelte.js';
	import { toast } from '#lib/stores/toast.svelte.js';
	import Panel from '#lib/components/Panel.svelte';

	let status = $state(null);
	let documents = $state([]);
	let loading = $state(true);
	let error = $state(null);
	let busy = $state('');
	let query = $state('');
	let results = $state([]);
	let fileInput = $state(null);

	async function load() {
		loading = true;
		error = null;
		try {
			const [s, d] = await Promise.all([api.get('/knowledge/status'), api.get('/knowledge/documents')]);
			status = s;
			documents = Array.isArray(d) ? d : d.items || [];
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	async function search() {
		if (!query.trim()) return;
		busy = 'search';
		try {
			const data = await api.get(`/knowledge/search?q=${encodeURIComponent(query)}&k=8`);
			results = data.results || [];
		} catch (err) {
			toast(err.message || 'Search failed', 'error');
		} finally {
			busy = '';
		}
	}

	async function rebuild() {
		busy = 'rebuild';
		try {
			status = await api.post('/knowledge/rebuild', {});
			toast('Knowledge index rebuilt.', 'success');
		} catch (err) {
			toast(err.message || 'Rebuild failed', 'error');
		} finally {
			busy = '';
		}
	}

	async function upload(event) {
		const file = event.target.files?.[0];
		if (!file) return;
		busy = 'upload';
		try {
			const form = new FormData();
			form.append('file', file);
			await api.post('/knowledge/documents', form);
			toast('Document uploaded and indexed.', 'success');
			if (fileInput) fileInput.value = '';
			await load();
		} catch (err) {
			toast(err.message || 'Upload failed', 'error');
		} finally {
			busy = '';
		}
	}

	async function remove(doc) {
		if (!confirm(`Delete ${doc.name} and rebuild the index?`)) return;
		try {
			await api.del(`/knowledge/documents/${encodeURIComponent(doc.name)}`);
			toast('Document removed.', 'success');
			await load();
		} catch (err) {
			toast(err.message || 'Delete failed', 'error');
		}
	}

	onMount(load);
</script>

{#if !error}
	<div class="grid" style="gap: 14px">
		<Panel title="Knowledge base" subtitle="Operator documents the assistant can read alongside the ledger">
			{#if loading}
				<div class="skeleton" style="height: 90px"></div>
			{:else if status}
				<div class="row" style="margin-bottom: 10px">
					<span class="badge neutral">{status.documents} documents</span>
					{#if status.semantic}
						<span class="badge green">semantic embeddings</span>
					{:else}
						<span class="badge amber">fallback embedder (no semantics)</span>
					{/if}
					{#each Object.entries(status.kinds || {}) as [kind, n] (kind)}
						<span class="badge blue">{kind}: {n}</span>
					{/each}
					<span class="spacer"></span>
					{#if session.isAdmin}
						<button class="btn sm" onclick={rebuild} disabled={busy === 'rebuild'}>
							{busy === 'rebuild' ? 'Rebuilding…' : 'Rebuild index'}
						</button>
					{/if}
				</div>
				<p class="muted small">
					Every event, SKU and review reason is indexed automatically. Upload the warehouse handbook,
					damage procedures or label standards as <span class="mono">.md</span> or
					<span class="mono">.txt</span> and the assistant can answer questions about them.
				</p>
				{#if session.isAdmin}
					<div class="field" style="margin-top: 10px">
						<label for="kb-upload">Add a document</label>
						<input id="kb-upload" type="file" accept=".md,.txt" bind:this={fileInput} onchange={upload} disabled={busy === 'upload'} />
					</div>
				{/if}
				<div class="list">
					{#each documents as doc (doc.name)}
						<div class="list-item">
							<div class="row">
								<strong class="mono">{doc.name}</strong>
								<span class="muted tiny">{Math.round(doc.bytes / 1024)} KB</span>
								<span class="spacer"></span>
								{#if session.isAdmin}
									<button class="btn danger sm" onclick={() => remove(doc)}>Delete</button>
								{/if}
							</div>
						</div>
					{:else}
						<div class="empty-state">No uploaded documents yet.</div>
					{/each}
				</div>
			{/if}
		</Panel>

		<Panel title="Test retrieval" subtitle="See exactly what the assistant would retrieve for a question">
			<div class="row">
				<input
					bind:value={query}
					placeholder="e.g. what should I do with a crushed pallet?"
					onkeydown={(e) => e.key === 'Enter' && search()}
				/>
				<button class="btn primary" onclick={search} disabled={busy === 'search'}>
					{busy === 'search' ? 'Searching…' : 'Search'}
				</button>
			</div>
			<div class="list" style="margin-top: 10px">
				{#each results as hit (hit.id)}
					<div class="list-item">
						<div class="row">
							<span class="badge neutral">{hit.kind}</span>
							<strong>{hit.title}</strong>
							<span class="spacer"></span>
							<span class="badge {hit.score > 0.7 ? 'green' : 'blue'}">{hit.score.toFixed(2)}</span>
						</div>
						<div class="muted small" style="margin-top: 4px">{hit.text}</div>
					</div>
				{:else}
					{#if query && busy !== 'search'}<div class="muted small">No results.</div>{/if}
				{/each}
			</div>
		</Panel>
	</div>
{/if}
