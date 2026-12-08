<script>
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { api } from '#lib/api/client.js';
	import { session } from '#lib/stores/session.svelte.js';
	import { toast } from '#lib/stores/toast.svelte.js';
	import Panel from '#lib/components/Panel.svelte';
	import { relativeTime, safeText } from '#lib/utils/format.js';

	const setId = $derived(page.params.setId);
	let items = $state([]);
	let nextCursor = $state(null);
	let selected = $state(null);
	let loading = $state(true);
	let error = $state(null);
	let busy = $state('');
	let adding = $state(false);
	let obsId = $state('');
	let file = $state(null);
	let form = $state({ pallet_count: 0, notes: '', pallets: [] });

	async function load(cursor = null, append = false) {
		loading = true;
		error = null;
		try {
			const data = await api.get(`/annotation/sets/${encodeURIComponent(setId)}/items?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''}`);
			const list = data.items || data || [];
			items = append ? [...items, ...list] : list;
			nextCursor = data.next_cursor || null;
			if (!selected && items.length) select(items[0]);
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	function select(item) {
		selected = item;
		form = {
			pallet_count: item.pallet_count ?? item.pallets?.length ?? 0,
			notes: item.notes || '',
			pallets: (item.pallets || []).map((p) => ({
				load_state: p.load_state || 'loaded',
				label_text: p.label_text || '',
				sku: p.sku || '',
				damage: (p.damage || []).join(', '),
				legible: p.legible ?? true
			}))
		};
		if (!form.pallets.length) addPallet();
	}

	function addPallet() {
		form.pallets = [...form.pallets, { load_state: 'loaded', label_text: '', sku: '', damage: '', legible: true }];
		form.pallet_count = form.pallets.length;
	}

	function removePallet(index) {
		form.pallets = form.pallets.filter((_, i) => i !== index);
		form.pallet_count = form.pallets.length;
	}

	async function save() {
		if (!selected) return;
		busy = 'save';
		try {
			const updated = await api.put(`/annotation/items/${encodeURIComponent(selected.item_id)}`, {
				pallet_count: Number(form.pallet_count) || 0,
				pallets: form.pallets.map((p) => ({
					load_state: p.load_state,
					label_text: p.label_text.trim() || null,
					sku: p.sku.trim() || null,
					damage: p.damage.split(',').map((s) => s.trim()).filter(Boolean),
					legible: !!p.legible
				})),
				notes: form.notes.trim()
			});
			items = items.map((i) => (i.item_id === selected.item_id ? updated : i));
			selected = updated;
			toast('Annotation saved.', 'success');
		} catch (err) {
			toast(err.message || 'Could not save the annotation', 'error');
		} finally {
			busy = '';
		}
	}

	async function addItem() {
		if (!file && !obsId.trim()) {
			toast('Choose an image or enter an observation id.', 'warn');
			return;
		}
		busy = 'add';
		try {
			const body = new FormData();
			if (file) body.append('file', file);
			else body.append('obs_id', obsId.trim());
			const created = await api.post(`/annotation/sets/${encodeURIComponent(setId)}/items`, body);
			items = [created, ...items];
			adding = false;
			file = null;
			obsId = '';
			select(created);
			toast('Item added.', 'success');
		} catch (err) {
			toast(err.message || 'Could not add the item', 'error');
		} finally {
			busy = '';
		}
	}

	async function removeItem(item) {
		if (!confirm(`Remove ${item.item_id} from this set?`)) return;
		try {
			await api.del(`/annotation/items/${encodeURIComponent(item.item_id)}`);
			items = items.filter((i) => i.item_id !== item.item_id);
			if (selected?.item_id === item.item_id) selected = items[0] || null;
			toast('Item removed.', 'success');
		} catch (err) {
			toast(err.message || 'Could not remove the item', 'error');
		}
	}

	onMount(() => load());
</script>

<svelte:head><title>{setId} · Annotation · WareSight</title></svelte:head>

<div class="page-head">
	<div>
		<h1>Annotation set {setId}</h1>
		<p>{items.length} loaded · save labels to build the eval export.</p>
	</div>
	<div class="page-actions">
		<a class="btn" href="/annotate">All sets</a>
		<a class="btn" href={`/api/v1/annotation/sets/${encodeURIComponent(setId)}/export?format=counts`}>Export counts</a>
		<a class="btn" href={`/api/v1/annotation/sets/${encodeURIComponent(setId)}/export?format=full`}>Export full</a>
		{#if session.canOperate}<button class="btn primary" onclick={() => (adding = !adding)}>Add item</button>{/if}
	</div>
</div>

{#if adding}
	<Panel title="Add item" subtitle="Upload an image or reuse a stored observation crop">
		<div class="row">
			<div class="field" style="margin: 0; min-width: 240px">
				<label for="obs-id">Observation id</label>
				<input id="obs-id" bind:value={obsId} placeholder="e.g. 29" />
			</div>
			<div class="field" style="margin: 0; min-width: 240px">
				<label for="item-file">or upload image</label>
				<input id="item-file" type="file" accept="image/jpeg,image/png,image/webp" onchange={(e) => (file = e.target.files?.[0] || null)} />
			</div>
			<button class="btn primary" style="margin-top: 16px" onclick={addItem} disabled={busy === 'add'}>{busy === 'add' ? 'Adding…' : 'Add'}</button>
			<button class="btn ghost" style="margin-top: 16px" onclick={() => (adding = false)}>Cancel</button>
		</div>
	</Panel>
{/if}

{#if loading && !items.length}
	<div class="skeleton" style="height: 360px"></div>
{:else if error}
	<div class="error-state"><strong>Could not load this set</strong><p>{error.message}</p><button class="btn" onclick={() => load()}>Retry</button></div>
{:else if !items.length}
	<div class="empty-state"><strong>This set is empty</strong><p>Add an observation crop to start labelling.</p></div>
{:else}
	<div class="split">
		<div class="grid" style="gap: 14px; align-content: start">
			<Panel title="Items" subtitle="Select one to label">
				<div class="grid grid-3">
					{#each items as item (item.item_id)}
						<button
							class="list-item"
							style={`text-align:left;padding:6px;border-color:${selected?.item_id === item.item_id ? 'var(--primary)' : ''}`}
							onclick={() => select(item)}
						>
							{#if item.image_url}<img class="crop" style="max-height: 100px" src={item.image_url} alt={`Item ${item.item_id}`} />{/if}
							<div class="row" style="margin-top: 5px">
								<span class="mono tiny">{item.item_id}</span>
								<span class="spacer"></span>
								{#if item.pallet_count !== null}<span class="badge green">{item.pallet_count}</span>{:else}<span class="badge neutral">unlabelled</span>{/if}
							</div>
						</button>
					{/each}
				</div>
				{#if nextCursor}<button class="btn" style="margin-top: 10px" onclick={() => load(nextCursor, true)}>Load more</button>{/if}
			</Panel>
		</div>

		{#if selected}
			<Panel title={`Label ${selected.item_id}`} subtitle={selected.annotator ? `last edited by ${selected.annotator}` : 'unlabelled'}>
				{#if selected.image_url}
					<img class="crop" style="max-height: 320px; object-fit: contain; margin-bottom: 12px" src={selected.image_url} alt={`Item ${selected.item_id}`} />
				{/if}

				<div class="row" style="margin-bottom: 10px">
					<div class="field" style="margin: 0; max-width: 160px">
						<label for="pallet-count">Pallet count</label>
						<input id="pallet-count" type="number" min="0" bind:value={form.pallet_count} />
					</div>
					<span class="spacer"></span>
					<button class="btn sm" onclick={addPallet} disabled={!session.canOperate}>Add pallet</button>
				</div>

				{#each form.pallets as pallet, i (i)}
					<div class="list-item" style="margin-bottom: 8px">
						<div class="row">
							<strong>Pallet {i + 1}</strong>
							<span class="spacer"></span>
							<label class="row tiny"><input type="checkbox" bind:checked={pallet.legible} disabled={!session.canOperate} /> Legible</label>
							<button class="btn danger sm" onclick={() => removePallet(i)} disabled={!session.canOperate}>Remove</button>
						</div>
						<div class="row" style="margin-top: 6px">
							<select bind:value={pallet.load_state} disabled={!session.canOperate} style="max-width: 150px">
								<option value="loaded">Loaded</option>
								<option value="partial">Partial</option>
								<option value="empty_pallet">Empty pallet</option>
							</select>
							<input bind:value={pallet.sku} placeholder="SKU" disabled={!session.canOperate} style="max-width: 150px" />
							<input bind:value={pallet.damage} placeholder="damage flags, comma separated" disabled={!session.canOperate} />
						</div>
						<div class="field" style="margin-top: 8px">
							<label for={`label-${i}`}>Label text (untrusted)</label>
							<input id={`label-${i}`} bind:value={pallet.label_text} disabled={!session.canOperate} />
						</div>
					</div>
				{/each}

				<div class="field">
					<label for="notes">Notes</label>
					<textarea id="notes" bind:value={form.notes} disabled={!session.canOperate}></textarea>
				</div>

				<div class="row">
					<button class="btn primary" onclick={save} disabled={busy === 'save' || !session.canOperate}>{busy === 'save' ? 'Saving…' : 'Save labels'}</button>
					<button class="btn danger" onclick={() => removeItem(selected)} disabled={!session.canOperate}>Remove item</button>
					<span class="spacer"></span>
					<span class="muted tiny">updated {relativeTime(selected.updated_at)}</span>
				</div>

				{#if selected.pallets?.length}
					<details style="margin-top: 12px">
						<summary class="muted small">Stored labels</summary>
						<pre class="mono tiny" style="white-space: pre-wrap; margin-top: 6px">{JSON.stringify(selected.pallets, null, 2)}</pre>
					</details>
				{/if}
			</Panel>
		{/if}
	</div>
{/if}
