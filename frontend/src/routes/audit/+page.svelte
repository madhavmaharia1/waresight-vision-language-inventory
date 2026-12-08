<script>
	import { onMount } from 'svelte';
	import { api } from '#lib/api/client.js';
	import { session } from '#lib/stores/session.svelte.js';
	import { toast } from '#lib/stores/toast.svelte.js';
	import Panel from '#lib/components/Panel.svelte';
	import KpiTile from '#lib/components/KpiTile.svelte';
	import { absoluteTime, pct, relativeTime } from '#lib/utils/format.js';

	let audits = $state([]);
	let kpis = $state(null);
	let zones = $state([]);
	let selected = $state(null);
	let loading = $state(true);
	let error = $state(null);
	let busy = $state('');
	let creating = $state(false);
	let form = $state({ name: '', sample_size: 6, zone_id: '' });
	let editingSlot = $state(null);
	let truth = $state({ occupied: true, load_state: 'loaded', sku: '', label_text: '', damage: '' });

	async function load() {
		loading = true;
		error = null;
		try {
			const [a, k, z] = await Promise.all([api.get('/audits?limit=50'), api.get('/kpis'), api.get('/zones')]);
			audits = a.items || a || [];
			kpis = k;
			zones = z.items || z || [];
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	async function openAudit(id) {
		try {
			selected = await api.get(`/audits/${encodeURIComponent(id)}`);
			editingSlot = null;
		} catch (err) {
			toast(err.message || 'Could not load the audit', 'error');
		}
	}

	async function createAudit() {
		if (!form.name.trim()) {
			toast('Name the audit.', 'warn');
			return;
		}
		busy = 'create';
		try {
			const body = { name: form.name.trim(), sample_size: Number(form.sample_size) || 6 };
			if (form.zone_id) body.zone_id = form.zone_id;
			const created = await api.post('/audits', body);
			audits = [created, ...audits];
			creating = false;
			form = { name: '', sample_size: 6, zone_id: '' };
			await openAudit(created.audit_id);
			toast('Audit created.', 'success');
		} catch (err) {
			toast(err.message || 'Could not create the audit', 'error');
		} finally {
			busy = '';
		}
	}

	function startEntry(entry) {
		editingSlot = entry.slot_id;
		truth = {
			occupied: entry.truth?.occupied ?? entry.ledger?.occupied ?? false,
			load_state: entry.truth?.load_state || entry.ledger?.load_state || 'loaded',
			sku: entry.truth?.sku || entry.ledger?.sku || '',
			label_text: entry.truth?.label_text || entry.ledger?.label_text || '',
			damage: (entry.truth?.damage || entry.ledger?.damage || []).join(', ')
		};
	}

	async function saveEntry(slotId) {
		busy = slotId;
		try {
			const updated = await api.put(`/audits/${encodeURIComponent(selected.audit_id)}/entries/${encodeURIComponent(slotId)}`, {
				truth: {
					occupied: truth.occupied,
					load_state: truth.occupied ? truth.load_state : null,
					sku: truth.occupied ? truth.sku.trim() || null : null,
					label_text: truth.label_text.trim() || null,
					damage: truth.damage.split(',').map((s) => s.trim()).filter(Boolean)
				}
			});
			const entries = selected.entries.map((e) => (e.slot_id === slotId ? { ...e, ...updated } : e));
			selected = {
				...selected,
				entries,
				checked: entries.filter((e) => e.truth !== null && e.truth !== undefined).length,
				matches: entries.filter((e) => e.match === true).length
			};
			editingSlot = null;
			toast('Entry recorded.', 'success');
		} catch (err) {
			toast(err.message || 'Could not record the entry', 'error');
		} finally {
			busy = '';
		}
	}

	async function closeAudit() {
		if (!confirm('Close this audit? Accuracy is computed from the recorded entries.')) return;
		busy = 'close';
		try {
			selected = await api.post(`/audits/${encodeURIComponent(selected.audit_id)}/close`, {});
			audits = audits.map((a) => (a.audit_id === selected.audit_id ? { ...a, ...selected } : a));
			toast('Audit closed.', 'success');
		} catch (err) {
			toast(err.message || 'Could not close the audit', 'error');
		} finally {
			busy = '';
		}
	}

	onMount(load);
</script>

<svelte:head><title>Audit & KPIs · WareSight</title></svelte:head>

<div class="page-head">
	<div><h1>Audit & KPIs</h1><p>Spot-check the ledger against the physical shelf and track the pilot metrics.</p></div>
	<div class="page-actions">
		<button class="btn" onclick={load} disabled={loading}>Refresh</button>
		{#if session.canOperate}<button class="btn primary" onclick={() => (creating = !creating)}>New audit</button>{/if}
	</div>
</div>

{#if loading}
	<div class="skeleton" style="height: 260px"></div>
{:else if error}
	<div class="error-state"><strong>Could not load audit data</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else}
	{#if kpis}
		<section class="grid grid-4" style="margin-bottom: 14px">
			<KpiTile label="Ledger accuracy" value={pct(kpis.ledger_accuracy?.current, 1)} note={`${kpis.ledger_accuracy?.audits ?? 0} audits`} />
			<KpiTile label="Review queue rate" value={pct(kpis.review_queue_rate?.value, 1)} note={`${kpis.review_queue_rate?.window_days ?? 7} day window`} />
			<KpiTile label="Mis-slotted found" value={kpis.mis_slotted_found ?? 0} note="From audits" />
			<KpiTile label="Damage flagged" value={kpis.damage_flagged ?? 0} note="From audits" />
		</section>

		<Panel title="Time to locate" subtitle="Chat versus manual lookup">
			<div class="grid grid-3">
				<div>
					<div class="kpi-label">Chat median</div>
					<div class="kpi-value">{kpis.time_to_locate?.chat_median_s ?? '—'}s</div>
					<div class="muted tiny">n = {kpis.time_to_locate?.n_chat ?? 0}</div>
				</div>
				<div>
					<div class="kpi-label">Manual median</div>
					<div class="kpi-value">{kpis.time_to_locate?.manual_median_s ?? '—'}s</div>
					<div class="muted tiny">n = {kpis.time_to_locate?.n_manual ?? 0}</div>
				</div>
				<div>
					<div class="kpi-label">Alert rejection</div>
					<div class="kpi-value">{pct(kpis.alert_rejection_rate?.value, 1)}</div>
					<div class="muted tiny">{kpis.alert_rejection_rate?.note || ''}</div>
				</div>
			</div>
			{#if kpis.baseline_note}<p class="muted tiny" style="margin-top: 10px">{kpis.baseline_note}</p>{/if}
		</Panel>
	{/if}

	<div class="split" style="margin-top: 14px">
		<div class="grid" style="gap: 14px; align-content: start">
			{#if creating}
				<Panel title="New audit" subtitle="A random sample of slots is snapshotted">
					<div class="grid grid-3">
						<div class="field">
							<label for="audit-name">Name</label>
							<input id="audit-name" bind:value={form.name} placeholder="Friday spot check" />
						</div>
						<div class="field">
							<label for="audit-size">Sample size</label>
							<input id="audit-size" type="number" min="1" max="200" bind:value={form.sample_size} />
						</div>
						<div class="field">
							<label for="audit-zone">Zone (optional)</label>
							<select id="audit-zone" bind:value={form.zone_id}>
								<option value="">All zones</option>
								{#each zones as zone (zone.zone_id)}<option value={zone.zone_id}>{zone.name}</option>{/each}
							</select>
						</div>
					</div>
					<div class="row">
						<button class="btn primary" onclick={createAudit} disabled={busy === 'create'}>{busy === 'create' ? 'Creating…' : 'Create audit'}</button>
						<button class="btn ghost" onclick={() => (creating = false)}>Cancel</button>
					</div>
				</Panel>
			{/if}

			<Panel title="Audits" subtitle="Newest first">
				<div class="list">
					{#each audits as audit (audit.audit_id)}
						<button class="list-item" style="text-align:left;width:100%" onclick={() => openAudit(audit.audit_id)}>
							<div class="row">
								<strong>{audit.name}</strong>
								<span class="badge {audit.status === 'open' ? 'pending' : 'green'}">{audit.status}</span>
								<span class="spacer"></span>
								<span class="muted tiny">{relativeTime(audit.created_at)}</span>
							</div>
							<div class="muted small" style="margin-top: 4px">
								{audit.checked}/{audit.sample_size} checked · {audit.matches} match
								{audit.checked ? ` · ${pct(audit.matches / audit.checked, 0)} accuracy` : ''}
							</div>
						</button>
					{:else}
						<div class="empty-state">No audits yet.</div>
					{/each}
				</div>
			</Panel>
		</div>

		{#if selected}
			<Panel title={selected.name} subtitle={`${selected.audit_id} · ${selected.status} · ${selected.checked}/${selected.sample_size} checked`}>
				<div class="row" style="margin-bottom: 10px">
					<span class="badge {selected.status === 'open' ? 'pending' : 'green'}">{selected.status}</span>
					<span class="spacer"></span>
					{#if selected.status === 'open' && session.canOperate}
						<button class="btn primary sm" onclick={closeAudit} disabled={busy === 'close'}>{busy === 'close' ? 'Closing…' : 'Close audit'}</button>
					{/if}
				</div>
				<div class="list">
					{#each selected.entries || [] as entry (entry.slot_id)}
						<div class="list-item">
							<div class="row">
								<strong class="mono">{entry.slot_id}</strong>
								<span class="spacer"></span>
								{#if entry.truth === null}
									<span class="badge neutral">unchecked</span>
								{:else}
									<span class="badge {entry.match ? 'green' : 'red'}">{entry.match ? 'match' : 'mismatch'}</span>
								{/if}
							</div>
							<div class="muted tiny" style="margin-top: 4px">
								Ledger: {entry.ledger?.occupied ? entry.ledger?.sku || 'occupied' : 'empty'}
								{#if entry.truth !== null} · Truth: {entry.truth?.occupied ? entry.truth?.sku || 'occupied' : 'empty'}{/if}
								{#if entry.checked_by} · by {entry.checked_by}{/if}
							</div>

							{#if editingSlot === entry.slot_id}
								<div class="panel" style="margin-top: 8px">
									<div class="row">
										<label class="row small"><input type="checkbox" bind:checked={truth.occupied} /> Occupied</label>
										<select bind:value={truth.load_state} disabled={!truth.occupied} style="max-width: 150px">
											<option value="loaded">Loaded</option>
											<option value="partial">Partial</option>
											<option value="empty_pallet">Empty pallet</option>
										</select>
										<input bind:value={truth.sku} placeholder="SKU" disabled={!truth.occupied} style="max-width: 140px" />
									</div>
									<div class="field" style="margin-top: 8px">
										<label for={`truth-label-${entry.slot_id}`}>Label text</label>
										<input id={`truth-label-${entry.slot_id}`} bind:value={truth.label_text} disabled={!truth.occupied} />
									</div>
									<div class="field">
										<label for={`truth-damage-${entry.slot_id}`}>Damage flags</label>
										<input id={`truth-damage-${entry.slot_id}`} bind:value={truth.damage} placeholder="torn_wrap" />
									</div>
									<div class="row">
										<button class="btn primary sm" onclick={() => saveEntry(entry.slot_id)} disabled={busy === entry.slot_id}>{busy === entry.slot_id ? 'Saving…' : 'Save truth'}</button>
										<button class="btn ghost sm" onclick={() => (editingSlot = null)}>Cancel</button>
									</div>
								</div>
							{:else if selected.status === 'open' && session.canOperate}
								<button class="btn sm" style="margin-top: 6px" onclick={() => startEntry(entry)}>
									{entry.truth === null ? 'Record truth' : 'Correct truth'}
								</button>
							{/if}
						</div>
					{:else}
						<div class="empty-state">This audit has no entries.</div>
					{/each}
				</div>
			</Panel>
		{:else}
			<Panel><div class="empty-state">Select an audit to inspect its sample.</div></Panel>
		{/if}
	</div>
{/if}
