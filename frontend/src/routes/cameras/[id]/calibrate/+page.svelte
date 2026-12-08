<script>
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { api, apiFetch } from '#lib/api/client.js';
	import { session } from '#lib/stores/session.svelte.js';
	import { toast } from '#lib/stores/toast.svelte.js';
	import Panel from '#lib/components/Panel.svelte';
	import { relativeTime } from '#lib/utils/format.js';

	const cameraId = $derived(page.params.id);
	let camera = $state(null);
	let etag = $state('');
	let rois = $state([]);
	let selected = $state(null);
	let loading = $state(true);
	let saving = $state(false);
	let error = $state(null);

	async function load() {
		loading = true;
		error = null;
		try {
			const data = await api.get(`/cameras/${encodeURIComponent(cameraId)}`);
			camera = data.camera;
			etag = camera.rois_etag || '';
			rois = (data.slots || []).map((slot) => ({
				slot_id: slot.slot_id,
				roi: { ...slot.roi },
				grid_row: slot.grid_row,
				grid_col: slot.grid_col,
				aisle: slot.aisle,
				bay: slot.bay,
				level: slot.level,
				expected_sku: slot.expected_sku
			}));
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	async function save() {
		if (!session.isAdmin) {
			toast('Only admins can change camera ROIs.', 'warn');
			return;
		}
		saving = true;
		try {
			const result = await apiFetch(`/cameras/${encodeURIComponent(cameraId)}/rois`, {
				method: 'PUT',
				headers: { 'if-match': etag },
				body: { slots: rois }
			});
			etag = result.rois_etag || etag;
			camera = { ...camera, rois_etag: etag };
			toast('ROIs saved.', 'success');
		} catch (err) {
			if (err.status === 412) toast('The ROI set changed elsewhere. Reload before saving.', 'warn');
			else toast(err.message || 'Could not save ROIs', 'error');
		} finally {
			saving = false;
		}
	}

	function nudge(slot, key, delta) {
		const next = Math.min(1, Math.max(0, Number(slot.roi[key]) + delta));
		slot.roi[key] = Number(next.toFixed(3));
		if (key === 'x0' && slot.roi.x1 <= next) slot.roi.x1 = Math.min(1, Number((next + 0.01).toFixed(3)));
		if (key === 'y0' && slot.roi.y1 <= next) slot.roi.y1 = Math.min(1, Number((next + 0.01).toFixed(3)));
		if (key === 'x1' && slot.roi.x0 >= next) slot.roi.x0 = Math.max(0, Number((next - 0.01).toFixed(3)));
		if (key === 'y1' && slot.roi.y0 >= next) slot.roi.y0 = Math.max(0, Number((next - 0.01).toFixed(3)));
	}

	onMount(load);
</script>

<svelte:head><title>Calibrate {cameraId} · WareSight</title></svelte:head>

<div class="page-head">
	<div>
		<h1>Calibrate {cameraId}</h1>
		<p>Slot regions are normalized 0–1 coordinates. The etag prevents overwriting a newer calibration.</p>
	</div>
	<div class="page-actions">
		<a class="btn" href="/cameras">All cameras</a>
		{#if session.isAdmin}
			<button class="btn primary" onclick={save} disabled={saving || loading}>{saving ? 'Saving…' : 'Save ROIs'}</button>
		{/if}
	</div>
</div>

{#if loading}
	<div class="skeleton" style="height: 420px"></div>
{:else if error}
	<div class="error-state"><strong>Could not load this camera</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else}
	<div class="split">
		<Panel title="Frame" subtitle={`${rois.length} slot regions · etag ${etag}`}>
			{#if camera?.latest_frame_url}
				<div class="frame-wrap">
					<img src={camera.latest_frame_url} alt={`Frame from ${cameraId}`} />
					{#each rois as slot (slot.slot_id)}
						<button
							class="roi-box"
							class:active={selected === slot.slot_id}
							style={`left:${slot.roi.x0 * 100}%;top:${slot.roi.y0 * 100}%;width:${(slot.roi.x1 - slot.roi.x0) * 100}%;height:${(slot.roi.y1 - slot.roi.y0) * 100}%;`}
							onclick={() => (selected = slot.slot_id)}
							title={slot.slot_id}
						>
							<span class="roi-label">{slot.slot_id}</span>
						</button>
					{/each}
				</div>
			{:else}
				<div class="empty-state">No frame stored for this camera.</div>
			{/if}
			<p class="muted tiny" style="margin-top: 10px">Last frame {relativeTime(camera?.last_frame_at)}. Click a box to edit it.</p>
		</Panel>

		<Panel title="Regions" subtitle="Adjust coordinates, then save">
			{#if !session.isAdmin}
				<div class="error-state" style="margin-bottom: 10px">Only admins can edit calibration.</div>
			{/if}
			<div class="list">
				{#each rois as slot (slot.slot_id)}
					<div class="list-item" style={`border-color:${selected === slot.slot_id ? 'var(--primary)' : ''}`}>
						<button class="btn ghost sm" style="padding: 0" onclick={() => (selected = selected === slot.slot_id ? null : slot.slot_id)}>
							{slot.slot_id}
						</button>
						{#if selected === slot.slot_id}
							<div class="grid grid-2" style="margin-top: 8px; gap: 8px">
								{#each ['x0', 'y0', 'x1', 'y1'] as key}
									<div class="field" style="margin: 0">
										<label for={`${slot.slot_id}-${key}`}>{key.toUpperCase()}</label>
										<div class="row" style="gap: 4px">
											<input
												id={`${slot.slot_id}-${key}`}
												type="number"
												min="0"
												max="1"
												step="0.01"
												bind:value={slot.roi[key]}
												disabled={!session.isAdmin}
											/>
											<button class="btn sm" onclick={() => nudge(slot, key, -0.01)} disabled={!session.isAdmin}>−</button>
											<button class="btn sm" onclick={() => nudge(slot, key, 0.01)} disabled={!session.isAdmin}>+</button>
										</div>
									</div>
								{/each}
							</div>
							<div class="muted tiny" style="margin-top: 6px">
								grid {slot.grid_row ?? '—'},{slot.grid_col ?? '—'} · bay {slot.bay} · expected {slot.expected_sku || '—'}
							</div>
						{:else}
							<div class="muted tiny" style="margin-top: 4px">
								x {slot.roi.x0.toFixed(2)}–{slot.roi.x1.toFixed(2)} · y {slot.roi.y0.toFixed(2)}–{slot.roi.y1.toFixed(2)}
							</div>
						{/if}
					</div>
				{:else}
					<div class="empty-state">No slots assigned to this camera.</div>
				{/each}
			</div>
		</Panel>
	</div>
{/if}
