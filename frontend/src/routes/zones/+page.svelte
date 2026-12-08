<script>
	import { onMount } from 'svelte';
	import { api } from '#lib/api/client.js';
	import { imageUrl, relativeTime } from '#lib/utils/format.js';

	let zones = $state([]);
	let loading = $state(true);
	let error = $state(null);

	async function load() {
		loading = true;
		try {
			const data = await api.get('/zones');
			zones = data.items || data || [];
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}
	onMount(load);

	function bar(zone) {
		const c = zone.counts || {};
		const total = Math.max(1, c.total || 0);
		const bands = [
			{ key: 'occupied', n: c.occupied || 0 },
			{ key: 'empty', n: c.empty || 0 },
			{ key: 'unknown', n: c.unknown || 0 }
		].filter((b) => b.n > 0);
		return bands.map((b) => ({ ...b, style: `flex: ${Math.max(b.n / total, 0.02)}` }));
	}
</script>

<svelte:head><title>Zones · WareSight</title></svelte:head>

<div class="page-head">
	<div>
		<h1>Zones</h1>
		<p>Each zone groups the cameras covering one aisle. A camera sees a fixed rack of four slots.</p>
	</div>
	<div class="page-actions"><a class="btn" href="/cameras">Cameras</a></div>
</div>

{#if loading}
	<div class="grid grid-3">{#each Array(3) as _}<div class="skeleton" style="height: 200px"></div>{/each}</div>
{:else if error}
	<div class="error-state"><strong>Could not load zones</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else if !zones.length}
	<div class="empty-state">
		<strong>No zones provisioned</strong>
		<p>Run <span class="mono">python -m tools.provision_production</span> to build the warehouse.</p>
	</div>
{:else}
	<div class="grid grid-3">
		{#each zones as zone (zone.zone_id)}
			<a class="zone-card" href={`/zones/${zone.zone_id}`}>
				{#if zone.latest_frame_url}
					<div class="frame-wrap" style="margin-bottom: 4px">
						<img src={imageUrl(zone.latest_frame_url)} alt={`Latest frame in ${zone.name}`} style="max-height: 130px; object-fit: cover" />
					</div>
				{/if}
				<div class="row">
					<strong>{zone.name}</strong>
					<span class="spacer"></span>
					<span class="badge neutral">{(zone.camera_ids || []).length} cameras</span>
					<span class="badge neutral">{zone.counts?.total ?? 0} slots</span>
				</div>
				<div class="muted small">{zone.description || 'No description'}</div>
				<div class="mini-strip" aria-hidden="true">
					{#each bar(zone) as band (band.key)}
						<span class="mini-slot {band.key}" style={band.style}></span>
					{/each}
				</div>
				<div class="row">
					<span class="badge occupied">{zone.counts?.occupied ?? 0} occupied</span>
					<span class="badge empty">{zone.counts?.empty ?? 0} empty</span>
					{#if zone.counts?.unknown}<span class="badge unknown">{zone.counts.unknown} not observed</span>{/if}
					{#if zone.counts?.damaged}<span class="badge damaged">{zone.counts.damaged} damaged</span>{/if}
				</div>
				{#if zone.counts?.needs_review}
					<span class="badge review">{zone.counts.needs_review} need review</span>
				{/if}
				{#if zone.counts?.wrong_location}
					<span class="badge wrong">{zone.counts.wrong_location} wrong location</span>
				{/if}
				<div class="muted tiny">Last frame {relativeTime(zone.last_frame_at)}</div>
			</a>
		{/each}
	</div>
{/if}
