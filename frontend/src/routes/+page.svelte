<script>
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { drawer } from '#lib/stores/drawer.svelte.js';
	import { page } from '$app/state';
	import { api } from '#lib/api/client.js';
	import { live } from '#lib/stores/live.svelte.js';
	import { session } from '#lib/stores/session.svelte.js';
	import KpiTile from '#lib/components/KpiTile.svelte';
	import Panel from '#lib/components/Panel.svelte';
	import Sparkline from '#lib/components/Sparkline.svelte';
	import { eventClass, eventLabel, number, relativeTime, statusLabel } from '#lib/utils/format.js';

	let summary = $state(null);
	let zones = $state([]);
	let events = $state([]);
	let models = $state([]);
	let occupiedSeries = $state([]);
	let eventSeries = $state([]);
	let loading = $state(true);
	let error = $state(null);

	async function load() {
		loading = true;
		error = null;
		try {
			const [s, z, e, m, os, es] = await Promise.all([
				api.get('/summary'),
				api.get('/zones'),
				api.get('/events?limit=10'),
				api.get('/system/models'),
				api.get('/timeseries?metric=occupied_slots&bucket=1h'),
				api.get('/timeseries?metric=events&bucket=1h')
			]);
			summary = s;
			zones = z.items || z || [];
			events = e.items || e || [];
			models = m.items || m || [];
			occupiedSeries = os.points || [];
			eventSeries = es.points || [];
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	onMount(() => {
		load();
		const offs = [
			live.on('slot.updated', () => load()),
			live.on('event.created', () => load()),
			live.on('review.created', () => load()),
			live.on('review.resolved', () => load())
		];
		return () => offs.forEach((off) => off());
	});

	function openSlot(id) {
		drawer.open();
		// Set the param; appending would give ?slot=A&slot=B and get() always returns A.
		const url = new URL(page.url.href);
		url.searchParams.set('slot', id);
		goto(url.pathname + url.search);
	}

	// A proportional strip, not a floor plan: a zone can hold 32 or 48 slots across several cameras, so
	// drawing one square per slot would be unreadable. Each band is sized by its share of the zone.
	function miniSlots(zone) {
		const c = zone.counts || {};
		const total = Math.max(1, c.total || 0);
		const bands = [
			{ key: 'occupied', n: c.occupied || 0 },
			{ key: 'empty', n: c.empty || 0 },
			{ key: 'unknown', n: c.unknown || 0 }
		];
		if (c.needs_review) bands.push({ key: 'review', n: c.needs_review });
		else if (c.wrong_location) bands.push({ key: 'wrong', n: c.wrong_location });
		if (c.damaged) bands.push({ key: 'damaged', n: c.damaged });
		return bands
			.filter((b) => b.n > 0)
			.map((b) => ({ ...b, style: `flex: ${Math.max(b.n / total, 0.02)}` }));
	}

	const healthTone = (status) => (status === 'up' ? 'occupied' : status === 'down' ? 'damaged' : 'pending');
</script>

<svelte:head><title>Overview · WareSight</title></svelte:head>

<div class="page-head">
	<div>
		<h1>Warehouse overview</h1>
		<p>Live inventory, review queue and model health. {summary?.last_frame_at ? `Last frame ${relativeTime(summary.last_frame_at)}.` : ''}</p>
	</div>
	<div class="page-actions">
		<a class="btn" href="/review">Open review queue</a>
		{#if session.canOperate}<a class="btn primary" href="/ingest">Upload frame</a>{/if}
	</div>
</div>

{#if loading}
	<div class="grid grid-4">
		{#each Array(4) as _}<div class="skeleton" style="height: 94px"></div>{/each}
	</div>
{:else if error}
	<div class="error-state">
		<strong>Could not load the overview</strong>
		<p>{error.message}</p>
		<button class="btn" onclick={load}>Retry</button>
	</div>
{:else if summary}
	<section class="grid grid-4" style="margin-bottom: 14px">
		<KpiTile
			label="Occupied"
			value={`${summary.occupied}/${summary.total_slots}`}
			note={`${summary.empty} empty · ${summary.not_yet_observed} not observed`}
			href="/slots?status=occupied"
		/>
		<KpiTile
			label="Needs review"
			value={summary.open_review_items ?? summary.observations_in_review_queue}
			note="Readings the system refused to trust"
			href="/review"
		/>
		<KpiTile
			label="Wrong location"
			value={summary.wrong_location_slots ?? 0}
			note={`${summary.occupied_with_damage ?? 0} damaged`}
			href="/slots?flag=wrong_location"
		/>
		<KpiTile
			label="Events · 24h"
			value={number(summary.events_last_24h ?? 0)}
			note={`${summary.read_failures_24h ?? 0} read failures`}
			href="/events"
		/>
	</section>

	<div class="split">
		<div class="grid" style="gap: 14px">
			<Panel title="Zones" subtitle="Aisle groups and their latest slot counts">
				{#if zones.length}
					<div class="grid grid-3">
						{#each zones as zone (zone.zone_id)}
							<a class="zone-card" href={`/zones/${zone.zone_id}`}>
								<div class="row">
									<strong>{zone.name}</strong>
									<span class="spacer"></span>
									<span class="badge neutral">{zone.counts?.total ?? 0} slots</span>
								</div>
								<div class="mini-strip" aria-hidden="true">
									{#each miniSlots(zone) as band (band.key)}
										<span class="mini-slot {band.key}" style={band.style}></span>
									{/each}
								</div>
								<div class="muted tiny">
									{zone.counts?.occupied ?? 0} occupied · {zone.counts?.empty ?? 0} empty
									{#if zone.counts?.unknown}· {zone.counts.unknown} not observed{/if}
									{#if zone.counts?.damaged}· {zone.counts.damaged} damaged{/if}
								</div>
								{#if zone.counts?.needs_review}
									<span class="badge review">{zone.counts.needs_review} review</span>
								{/if}
								{#if zone.counts?.wrong_location}
									<span class="badge wrong">{zone.counts.wrong_location} wrong location</span>
								{/if}
							</a>
						{/each}
					</div>
				{:else}
					<div class="empty-state">No zones yet. Seed the database or upload a frame.</div>
				{/if}
			</Panel>

			<div class="grid grid-2">
				<Panel title="Occupied slots" subtitle="Last 24 hours">
					<div class="row" style="align-items: baseline">
						<strong style="font-size: 1.5rem">{summary.occupied}</strong>
						<span class="muted small">of {summary.total_slots}</span>
					</div>
					<Sparkline points={occupiedSeries} />
				</Panel>
				<Panel title="Events per hour" subtitle="Last 24 hours">
					<div class="row" style="align-items: baseline">
						<strong style="font-size: 1.5rem">{summary.events_last_24h ?? 0}</strong>
						<span class="muted small">events</span>
					</div>
					<Sparkline points={eventSeries} color="var(--amber)" />
				</Panel>
			</div>
		</div>

		<div class="grid" style="gap: 14px; align-content: start">
			<Panel title="Recent events" subtitle="Newest first">
				<div class="list">
					{#each events.slice(0, 8) as event (event.event_id)}
						<button class="list-item" style="text-align: left; width: 100%" onclick={() => openSlot(event.slot_id)}>
							<div class="row">
								<span class="badge {eventClass(event.severity)}">{eventLabel(event.type)}</span>
								<span class="spacer"></span>
								<span class="muted tiny">{relativeTime(event.ts)}</span>
							</div>
							<div class="mono tiny" style="margin-top: 4px">
								{event.slot_id}
								{#if event.simulated}<span class="badge sim">SIM</span>{/if}
							</div>
						</button>
					{:else}
						<div class="empty-state">No events yet.</div>
					{/each}
				</div>
			</Panel>

			<Panel title="Model health" subtitle="Vision and agent servers">
				<div class="list">
					{#each models as model (model.role)}
						<div class="list-item">
							<div class="row">
								<strong>{model.role}</strong>
								<span class="spacer"></span>
								<span class="badge {healthTone(model.status)}">{model.status}</span>
							</div>
							<div class="muted tiny mono" style="margin-top: 4px">{model.model || model.base_url}</div>
							{#if model.latency_ms != null}
								<div class="muted tiny">{model.latency_ms} ms · thinking {model.thinking || 'off'}</div>
							{/if}
							{#if model.error}
								<div class="tiny" style="color: var(--red); margin-top: 4px">{model.error}</div>
							{/if}
						</div>
					{:else}
						<div class="empty-state">No model endpoints configured.</div>
					{/each}
				</div>
				<a class="btn sm" href="/models" style="margin-top: 10px">Open models</a>
			</Panel>
		</div>
	</div>
{/if}
