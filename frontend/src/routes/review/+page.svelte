<script>
	import { onMount } from 'svelte';
	import { api } from '#lib/api/client.js';
	import { session } from '#lib/stores/session.svelte.js';
	import { toast } from '#lib/stores/toast.svelte.js';
	import Panel from '#lib/components/Panel.svelte';
	import StatusBadge from '#lib/components/StatusBadge.svelte';
	import { absoluteTime, loadStateLabel, relativeTime, safeText } from '#lib/utils/format.js';

	let items = $state([]);
	let selected = $state(null);
	let loading = $state(true);
	let error = $state(null);
	let busy = $state('');
	let editing = $state(false);
	let note = $state('');
	let edit = $state({ occupied: true, load_state: 'loaded', sku: '', label_text: '', damage: '' });

	async function load() {
		loading = true;
		error = null;
		try {
			const data = await api.get('/review?limit=100');
			items = data.items || data || [];
			if (selected) selected = items.find((i) => i.obs_id === selected.obs_id) || null;
			if (!selected && items.length) select(items[0]);
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	function select(item) {
		selected = item;
		editing = false;
		note = '';
		edit = {
			occupied: item.current_state?.status === 'occupied',
			load_state: item.current_state?.load_state || 'loaded',
			sku: item.reading?.pallets?.[0]?.sku || item.current_state?.sku || '',
			label_text: item.reading?.pallets?.[0]?.label_text || '',
			damage: (item.reading?.pallets?.[0]?.damage || []).join(', ')
		};
	}

	async function resolve(decision) {
		if (!selected) return;
		if (decision === 'edit' && !edit.sku.trim() && edit.occupied) {
			toast('Enter a SKU before saving an edit.', 'warn');
			return;
		}
		busy = decision;
		const body = { decision };
		if (note.trim()) body.note = note.trim();
		if (decision === 'edit') {
			body.edits = {
				occupied: edit.occupied,
				load_state: edit.occupied ? edit.load_state : null,
				sku: edit.occupied ? edit.sku.trim() || null : null,
				label_text: edit.label_text.trim() || null,
				damage: edit.damage
					.split(',')
					.map((s) => s.trim())
					.filter(Boolean)
			};
		}
		try {
			await api.post(`/review/${selected.obs_id}/resolve`, body);
			toast(`Review ${selected.obs_id} ${decision === 'reject' ? 'rejected' : 'resolved'}.`, 'success');
			selected = null;
			await load();
		} catch (err) {
			toast(err.message || 'Could not resolve this item', 'error');
		} finally {
			busy = '';
		}
	}

	onMount(load);
</script>

<svelte:head><title>Review queue · WareSight</title></svelte:head>

<div class="page-head">
	<div>
		<h1>Review queue</h1>
		<p>Readings the tracker refused to commit on its own. Accept, reject, or correct them.</p>
	</div>
	<div class="page-actions">
		<button class="btn" onclick={load} disabled={loading}>Refresh</button>
		<a class="btn" href="/events?type=NEEDS_REVIEW">Review events</a>
	</div>
</div>

{#if loading && !items.length}
	<div class="skeleton" style="height: 360px"></div>
{:else if error}
	<div class="error-state"><strong>Could not load the review queue</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else if !items.length}
	<div class="empty-state"><strong>Queue is clear</strong><p>No observations need a human decision right now.</p></div>
{:else}
	<div class="split">
		<Panel title="Pending items" subtitle={`${items.length} waiting · newest first`}>
			<div class="list">
				{#each items as item (item.obs_id)}
					<button
						class="list-item"
						style={`text-align:left;width:100%;border-color:${selected?.obs_id === item.obs_id ? 'var(--primary)' : ''}`}
						onclick={() => select(item)}
					>
						<div class="row">
							<strong class="mono">{item.slot_id}</strong>
							<span class="spacer"></span>
							<span class="muted tiny">{relativeTime(item.ts)}</span>
						</div>
						<div class="muted small" style="margin-top: 4px">{item.reason}</div>
						<div class="row" style="margin-top: 6px">
							<span class="badge neutral">#{item.obs_id}</span>
							<span class="badge blue">conf {(item.confidence * 100).toFixed(0)}%</span>
							{#if item.sightings > 1}
								<span class="badge warn" title={`Seen ${item.sightings} times; last at ${absoluteTime(item.last_seen_at)}`}>
									seen {item.sightings}×
								</span>
							{/if}
							{#if item.simulated}<span class="badge sim">SIM</span>{/if}
						</div>
					</button>
				{/each}
			</div>
		</Panel>

		{#if selected}
			<div class="grid" style="gap: 14px; align-content: start">
				<Panel title={`Observation ${selected.obs_id}`} subtitle={`${selected.slot_id} · ${absoluteTime(selected.ts)}`}>
					{#if selected.image_url}
						<img class="crop full" style="max-height: 420px" src={selected.image_url} alt={`Review crop for ${selected.slot_id}`} />
					{:else}
						<div class="empty-state">No crop stored for this observation.</div>
					{/if}

					<div class="grid grid-2" style="margin-top: 12px">
						<div class="panel">
							<div class="kpi-label">Tracker says</div>
							<div class="row" style="margin-top: 4px"><StatusBadge status={selected.current_state?.status || 'unknown'} /></div>
							<div class="muted small" style="margin-top: 6px">
								{selected.current_state?.sku || '—'} · {loadStateLabel(selected.current_state?.load_state)}
							</div>
							<div class="muted tiny">Updated {relativeTime(selected.current_state?.updated_at)}</div>
						</div>
						<div class="panel">
							<div class="kpi-label">Reading says</div>
							<div class="strong" style="margin-top: 4px">{selected.reading?.pallet_count ?? '—'} pallet(s)</div>
							<div class="muted small">Scene confidence {(selected.reading?.scene_confidence * 100).toFixed(0)}%</div>
							<div class="muted tiny">{selected.reason}</div>
						</div>
					</div>

					{#if selected.expected_sku}
						<div class="row" style="margin-top: 10px">
							<span class="badge blue">Expected {selected.expected_sku}</span>
							{#if selected.current_state?.sku && selected.current_state.sku !== selected.expected_sku}
								<span class="badge wrong">Found {selected.current_state.sku}</span>
							{/if}
						</div>
					{/if}
				</Panel>

				<Panel title="Reading detail" subtitle="Untrusted text from the image is rendered as plain text">
					{#each selected.reading?.pallets || [] as pallet, i (i)}
						<div class="list-item" style="margin-bottom: 8px">
							<div class="row"><strong>Pallet {i + 1}</strong><span class="spacer"></span><span class="badge neutral">{loadStateLabel(pallet.load_state)}</span></div>
							<div class="mono small" style="margin-top: 4px">{safeText(pallet.label_text) || 'No label read'}</div>
							<div class="muted tiny">SKU {pallet.sku || '—'} · {pallet.legible ? 'legible' : 'illegible'} · layers {pallet.stack_layers ?? '—'}</div>
							{#if pallet.damage?.length}<div class="row" style="margin-top: 4px">{#each pallet.damage as d}<span class="badge damaged">{d}</span>{/each}</div>{/if}
						</div>
					{:else}
						<div class="empty-state">No pallet readings.</div>
					{/each}
				</Panel>

				<Panel title="Decision" subtitle="Every decision is written to the audit log">
					{#if session.canReview}
						<div class="field">
							<label for="note">Note (optional, max 500 chars)</label>
							<textarea id="note" bind:value={note} maxlength="500" placeholder="Why did you decide this?"></textarea>
						</div>
						{#if editing}
							<div class="panel" style="margin-bottom: 12px">
								<div class="row">
									<label class="row small"><input type="checkbox" bind:checked={edit.occupied} /> Occupied</label>
									<select bind:value={edit.load_state} disabled={!edit.occupied} style="max-width: 160px">
										<option value="loaded">Loaded</option>
										<option value="partial">Partial</option>
										<option value="empty_pallet">Empty pallet</option>
									</select>
									<input bind:value={edit.sku} placeholder="SKU" disabled={!edit.occupied} style="max-width: 150px" />
								</div>
								<div class="field" style="margin-top: 10px">
									<label for="edit-label">Label text</label>
									<input id="edit-label" bind:value={edit.label_text} disabled={!edit.occupied} />
								</div>
								<div class="field">
									<label for="edit-damage">Damage flags (comma separated)</label>
									<input id="edit-damage" bind:value={edit.damage} placeholder="torn_wrap, crushed_box" />
								</div>
							</div>
						{/if}
						<div class="row">
							<button class="btn primary" onclick={() => resolve('accept')} disabled={!!busy}>{busy === 'accept' ? 'Saving…' : 'Accept reading'}</button>
							<button class="btn" onclick={() => (editing = !editing)} disabled={!!busy}>{editing ? 'Hide edit form' : 'Edit and accept…'}</button>
							{#if editing}<button class="btn" onclick={() => resolve('edit')} disabled={!!busy}>{busy === 'edit' ? 'Saving…' : 'Save edit'}</button>{/if}
							<button class="btn danger" onclick={() => resolve('reject')} disabled={!!busy}>{busy === 'reject' ? 'Saving…' : 'Reject'}</button>
						</div>
					{:else}
						<div class="error-state">Your role cannot resolve review items. Ask a reviewer or admin.</div>
					{/if}
				</Panel>
			</div>
		{/if}
	</div>
{/if}
