<script>
	import { onMount } from 'svelte';
	import { api } from '#lib/api/client.js';
	import { session } from '#lib/stores/session.svelte.js';
	import Panel from '#lib/components/Panel.svelte';
	import { relativeTime } from '#lib/utils/format.js';

	let cameras = $state([]);
	let loading = $state(true);
	let error = $state(null);

	async function load() {
		loading = true;
		error = null;
		try {
			const data = await api.get('/cameras');
			cameras = data.items || data || [];
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	onMount(load);
</script>

<svelte:head><title>Cameras · WareSight</title></svelte:head>

<div class="page-head">
	<div><h1>Cameras</h1><p>Fixed cameras, their zones, and the latest stored frame.</p></div>
	<div class="page-actions">
		<a class="btn" href="/ingest">Upload frame</a>
		<button class="btn" onclick={load} disabled={loading}>Refresh</button>
	</div>
</div>

{#if loading}
	<div class="grid grid-3">{#each Array(3) as _}<div class="skeleton" style="height: 240px"></div>{/each}</div>
{:else if error}
	<div class="error-state"><strong>Could not load cameras</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else if !cameras.length}
	<div class="empty-state"><strong>No cameras</strong><p>Seed the database or add a camera through the API.</p></div>
{:else}
	<div class="grid grid-3">
		{#each cameras as camera (camera.camera_id)}
			<Panel title={camera.camera_id} subtitle={camera.description}>
				{#if camera.latest_frame_url}
					<a href={camera.latest_frame_url} target="_blank" rel="noreferrer">
						<div class="frame-wrap" style="margin-bottom: 10px">
							<img src={camera.latest_frame_url} alt={`Latest frame from ${camera.camera_id}`} style="max-height: 220px; width: 100%; object-fit: contain" />
						</div>
					</a>
				{:else}
					<div class="empty-state" style="padding: 22px">No frame stored.</div>
				{/if}
				<div class="row" style="margin-bottom: 6px">
					<span class="badge neutral">{camera.zone_id || 'unassigned'}</span>
					<span class="badge blue">{camera.slot_count} slots</span>
					<span class="badge neutral">{camera.source_type}</span>
				</div>
				<div class="muted small">Aisle {camera.aisle} · last frame {relativeTime(camera.last_frame_at)}</div>
				<div class="mono tiny faint" style="margin-top: 4px">ROI etag {camera.rois_etag}</div>
				<div class="row" style="margin-top: 10px">
					{#if session.isAdmin}
						<a class="btn sm" href={`/cameras/${encodeURIComponent(camera.camera_id)}/calibrate`}>Calibrate ROIs</a>
					{/if}
					{#if session.canOperate}
						<a class="btn sm primary" href={`/ingest?camera=${encodeURIComponent(camera.camera_id)}`}>Ingest</a>
					{/if}
				</div>
			</Panel>
		{/each}
	</div>
{/if}
