<script>
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { drawer } from '#lib/stores/drawer.svelte.js';
	import { api } from '#lib/api/client.js';
	import { live } from '#lib/stores/live.svelte.js';
	import { session } from '#lib/stores/session.svelte.js';
	import ZoneGrid from '#lib/components/ZoneGrid.svelte';
	import Panel from '#lib/components/Panel.svelte';
	import { toast } from '#lib/stores/toast.svelte.js';
	import { imageUrl, relativeTime, statusOf } from '#lib/utils/format.js';

	const zoneId = $derived(page.params.zoneId);
	let zone = $state(null);
	let cameras = $state([]);
	let slots = $state([]);
	let selectedCamera = $state(null);
	let loading = $state(true);
	let error = $state(null);
	let busy = $state(false);

	const cameraSlots = $derived(
		selectedCamera ? slots.filter((s) => s.camera_id === selectedCamera) : []
	);
	const currentCamera = $derived(cameras.find((c) => c.camera_id === selectedCamera) || null);

	async function load() {
		loading = true;
		error = null;
		try {
			const data = await api.get(`/zones/${encodeURIComponent(zoneId)}`);
			zone = data.zone;
			cameras = data.cameras || [];
			slots = data.slots || [];
			if (!selectedCamera || !cameras.some((c) => c.camera_id === selectedCamera)) {
				selectedCamera = cameras[0]?.camera_id || null;
			}
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	onMount(() => {
		load();
		const off = live.on('slot.updated', (payload) => {
			if (payload?.slot?.zone_id === zoneId) {
				const idx = slots.findIndex((s) => s.slot_id === payload.slot.slot_id);
				if (idx >= 0) slots[idx] = payload.slot;
			}
		});
		return off;
	});

	function openSlot(id) {
		drawer.open();
		// Set the param; appending would give ?slot=A&slot=B and get() always returns A.
		const url = new URL(page.url.href);
		url.searchParams.set('slot', id);
		goto(url.pathname + url.search);
	}

	function selectCamera(id) {
		selectedCamera = id;
	}

	function stepCamera(delta) {
		const i = cameras.findIndex((c) => c.camera_id === selectedCamera);
		if (i < 0) return;
		const next = cameras[(i + delta + cameras.length) % cameras.length];
		selectedCamera = next.camera_id;
	}

	function onKeydown(event) {
		if (event.target instanceof HTMLElement && ['INPUT', 'TEXTAREA', 'SELECT'].includes(event.target.tagName)) return;
		if (event.key === 'ArrowRight' || event.key === 'ArrowDown') stepCamera(1);
		else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') stepCamera(-1);
	}

	async function rereadZone() {
		busy = true;
		try {
			await api.post(`/zones/${encodeURIComponent(zoneId)}/reread`, {});
			toast('Zone re-read queued.', 'success');
		} catch (err) {
			toast(err.message || 'Could not queue a re-read', 'error');
		} finally {
			busy = false;
		}
	}

	const frameUrl = $derived(imageUrl(currentCamera?.latest_frame_url));
	const cameraIndex = $derived(cameras.findIndex((c) => c.camera_id === selectedCamera));
</script>

<svelte:window onkeydown={onKeydown} />

<svelte:head><title>{zone?.name || 'Zone'} · WareSight</title></svelte:head>

<div class="page-head">
	<div>
		<h1>{zone?.name || zoneId}</h1>
		<p>
			{zone?.description || ''}
			{#if zone}{cameras.length} cameras · {slots.length} slots{/if}
			{zone?.last_frame_at ? ` · last frame ${relativeTime(zone.last_frame_at)}` : ''}
		</p>
	</div>
	<div class="page-actions">
		{#if session.canOperate}
			<button class="btn" onclick={rereadZone} disabled={busy}>{busy ? 'Queueing…' : 'Re-read zone (L1)'}</button>
		{/if}
		<a class="btn" href="/zones">All zones</a>
	</div>
</div>

{#if loading}
	<div class="skeleton" style="height: 420px"></div>
{:else if error}
	<div class="error-state"><strong>Could not load this zone</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else}
	<Panel title="Cameras in this zone" subtitle="Each camera is one fixed view of a rack. Select one to see its slots.">
		<div class="row" style="gap: 6px">
			{#each cameras as cam (cam.camera_id)}
				<button
					class="btn sm"
					class:primary={cam.camera_id === selectedCamera}
					onclick={() => selectCamera(cam.camera_id)}
					title={`${cam.slot_count} slots · last frame ${relativeTime(cam.last_frame_at)}`}
				>
					{cam.camera_id.replace(/^cam-/, '')}
					<span class="muted tiny">{cam.slot_count}</span>
				</button>
			{/each}
		</div>
	</Panel>

	{#if selectedCamera}
		<div class="split" style="margin-top: 14px">
			<Panel
				title={selectedCamera}
				subtitle={`${cameraSlots.length} slots · frame ${relativeTime(currentCamera?.last_frame_at)}`}
			>
				<div class="row" style="margin-bottom: 8px">
					<button class="btn sm" onclick={() => stepCamera(-1)} disabled={cameras.length < 2} aria-label="Previous camera">←</button>
					<span class="muted small">camera {cameraIndex + 1} of {cameras.length}</span>
					<button class="btn sm" onclick={() => stepCamera(1)} disabled={cameras.length < 2} aria-label="Next camera">→</button>
					<span class="spacer"></span>
					<a class="btn sm" href={`/ingest?camera=${encodeURIComponent(selectedCamera)}`}>Ingest</a>
				</div>
				{#if frameUrl}
					<div class="frame-wrap">
						<img src={frameUrl} alt={`Latest frame from ${selectedCamera}`} />
						{#each cameraSlots as slot (slot.slot_id)}
							{@const st = statusOf(slot)}
							<button
								class="roi-box roi-{st}"
								style={`left:${slot.roi.x0 * 100}%; top:${slot.roi.y0 * 100}%; width:${(slot.roi.x1 - slot.roi.x0) * 100}%; height:${(slot.roi.y1 - slot.roi.y0) * 100}%;`}
								onclick={() => openSlot(slot.slot_id)}
								title={`${slot.slot_id} · ${slot.state?.sku || st}`}
								aria-label={`Open ${slot.slot_id}`}
							>
								<span class="roi-label">{slot.slot_id.split('-').pop()}</span>
							</button>
						{/each}
					</div>
				{:else}
					<div class="empty-state">No frame stored for this camera yet.</div>
				{/if}
				<div class="row" style="margin-top: 10px">
					<span class="badge occupied">Occupied</span>
					<span class="badge empty">Empty</span>
					<span class="badge unknown">Not observed</span>
					<span class="badge pending">Pending</span>
					<span class="badge review">Review</span>
					<span class="badge wrong">Wrong location</span>
				</div>
			</Panel>

			<Panel title="Slots in this camera" subtitle="Click a tile for state, history and events">
				<ZoneGrid slots={cameraSlots} rows={2} cols={2} onopen={openSlot} />
				<p class="muted tiny" style="margin: 10px 0 0">
					Use ← / → on the keyboard to step through cameras.
				</p>
			</Panel>
		</div>
	{:else}
		<div class="empty-state" style="margin-top: 14px">This zone has no cameras yet.</div>
	{/if}
{/if}
