<script>
	import { api } from '../api/client.js';
	import Icon from './Icon.svelte';
	import { session } from '../stores/session.svelte.js';
	import { toast } from '../stores/toast.svelte.js';
	import { goto } from '$app/navigation';
	import {
		absoluteTime,
		damageLabel,
		eventClass,
		eventLabel,
		loadStateLabel,
		relativeTime,
		safeText,
		seconds,
		statusLabel,
		statusOf,
		imageUrl
	} from '../utils/format.js';

	let { slotId, onclose } = $props();

	let slot = $state(null);
	let observations = $state([]);
	let events = $state([]);
	let loading = $state(true);
	let error = $state(null);
	let busy = $state('');
	let tab = $state('state');
	let editing = $state(false);
	let override = $state({
		occupied: true,
		load_state: 'loaded',
		sku: '',
		label_text: '',
		damage: '',
		reason: ''
	});

	const status = $derived(slot ? statusOf(slot) : 'unknown');

	async function load() {
		loading = true;
		error = null;
		try {
			const [s, o, e] = await Promise.all([
				api.get(`/slots/${encodeURIComponent(slotId)}`),
				api.get(`/slots/${encodeURIComponent(slotId)}/observations?limit=20`),
				api.get(`/slots/${encodeURIComponent(slotId)}/events?limit=20`)
			]);
			slot = s;
			observations = o.items || o || [];
			events = e.items || e || [];
			override = {
				occupied: s.state?.status !== 'empty',
				load_state: s.state?.load_state || 'loaded',
				sku: s.state?.sku || '',
				label_text: s.state?.label_text || '',
				damage: (s.state?.damage || []).join(', '),
				reason: ''
			};
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	$effect(() => {
		if (slotId) load();
	});

	function close() {
		onclose?.();
	}

	async function reread() {
		busy = 'reread';
		try {
			await api.post(`/slots/${encodeURIComponent(slotId)}/reread`, {});
			toast('Re-read queued. Watch the event stream.', 'success');
		} catch (err) {
			toast(err.message || 'Could not queue a re-read', 'error');
		} finally {
			busy = '';
		}
	}

	async function saveOverride() {
		if (!override.reason.trim()) {
			toast('A reason is required for a manual override.', 'warn');
			return;
		}
		busy = 'override';
		try {
			await api.post(`/slots/${encodeURIComponent(slotId)}/override`, {
				state: {
					occupied: override.occupied,
					load_state: override.occupied ? override.load_state : null,
					sku: override.occupied ? override.sku || null : null,
					label_text: override.label_text || null,
					damage: override.damage
						.split(',')
						.map((s) => s.trim())
						.filter(Boolean)
				},
				reason: override.reason
			});
			toast('Override saved and audit-logged.', 'success');
			editing = false;
			await load();
		} catch (err) {
			toast(err.message || 'Override failed', 'error');
		} finally {
			busy = '';
		}
	}

	function askAssistant() {
		goto(`/chat?context=${encodeURIComponent(`slot:${slotId}`)}`);
	}

	function onkeydown(event) {
		if (event.key === 'Escape') close();
	}
</script>

<svelte:window onkeydown={onkeydown} />

<div class="overlay" onclick={close} role="presentation"></div>
<aside class="drawer" aria-label="Slot detail">
	<div class="drawer-head">
		<div>
			<div class="row">
				<h2 class="mono">{slotId}</h2>
				<span class="badge {status}">{statusLabel(status)}</span>
			</div>
			<div class="muted small">
				{slot?.aisle ? `Aisle ${slot.aisle}` : ''}
				{slot?.bay ? ` · Bay ${slot.bay}` : ''}
				{slot?.level ? ` · Level ${slot.level}` : ''}
				{slot?.expected_sku ? ` · Expected ${slot.expected_sku}` : ''}
			</div>
		</div>
		<button class="btn icon" onclick={close} aria-label="Close"><Icon name="close" size={16} /></button>
	</div>

	{#if loading}
		<div class="list">
			<div class="skeleton" style="height: 28px"></div>
			<div class="skeleton"></div>
			<div class="skeleton" style="width: 70%"></div>
		</div>
	{:else if error}
		<div class="error-state">
			<strong>Could not load this slot</strong>
			<p>{error.message}</p>
			<button class="btn" onclick={load}>Retry</button>
		</div>
	{:else if slot}
		<div class="row" style="margin-bottom: 12px">
			{#if session.canOperate}
				<button class="btn primary sm" onclick={reread} disabled={busy === 'reread'}>
					{busy === 'reread' ? 'Queueing…' : 'Re-read slot (L1)'}
				</button>
			{/if}
			{#if session.canReview}
				<button class="btn sm" onclick={() => (editing = !editing)}>Manual override (L2)</button>
			{/if}
			<button class="btn sm" onclick={askAssistant}>Ask assistant</button>
		</div>

		{#if editing}
			<div class="panel" style="margin-bottom: 12px">
				<h3>Manual override</h3>
				<p class="muted small">This changes the ledger and is audit-logged.</p>
				<div class="row">
					<label class="row small"><input type="checkbox" bind:checked={override.occupied} /> Occupied</label>
					<select bind:value={override.load_state} disabled={!override.occupied} style="max-width: 160px">
						<option value="loaded">Loaded</option>
						<option value="partial">Partial</option>
						<option value="empty_pallet">Empty pallet</option>
					</select>
					<input bind:value={override.sku} placeholder="SKU" disabled={!override.occupied} style="max-width: 140px" />
				</div>
				<div class="field" style="margin-top: 10px">
					<label for="ov-label">Label text (untrusted)</label>
					<input id="ov-label" bind:value={override.label_text} disabled={!override.occupied} />
				</div>
				<div class="field">
					<label for="ov-damage">Damage flags (comma separated)</label>
					<input id="ov-damage" bind:value={override.damage} placeholder="torn_wrap, crushed_box" />
				</div>
				<div class="field">
					<label for="ov-reason">Reason (required)</label>
					<textarea id="ov-reason" bind:value={override.reason} placeholder="Why is the ledger being changed?"></textarea>
				</div>
				<div class="row">
					<button class="btn primary sm" onclick={saveOverride} disabled={busy === 'override'}>
						{busy === 'override' ? 'Saving…' : 'Save override'}
					</button>
					<button class="btn ghost sm" onclick={() => (editing = false)}>Cancel</button>
				</div>
			</div>
		{/if}

		<div class="tabs" role="tablist">
			<button class="tab" class:active={tab === 'state'} onclick={() => (tab = 'state')}>State</button>
			<button class="tab" class:active={tab === 'history'} onclick={() => (tab = 'history')}>
				History ({observations.length})
			</button>
			<button class="tab" class:active={tab === 'events'} onclick={() => (tab = 'events')}>
				Events ({events.length})
			</button>
			<button class="tab" class:active={tab === 'raw'} onclick={() => (tab = 'raw')}>Raw</button>
		</div>

		{#if tab === 'state'}
			<div class="grid grid-2">
				<div class="panel">
					<div class="kpi-label">Status</div>
					<div class="strong">{statusLabel(status)}</div>
					<div class="muted small">Updated {relativeTime(slot.state?.updated_at)}</div>
					<div class="muted tiny">{absoluteTime(slot.state?.updated_at)}</div>
				</div>
				<div class="panel">
					<div class="kpi-label">SKU</div>
					<div class="strong">{slot.state?.sku || '—'}</div>
					<div class="muted small">{slot.state?.sku_name || 'No SKU name'}</div>
					<div class="muted small">Load: {loadStateLabel(slot.state?.load_state)}</div>
				</div>
			</div>

			{#if slot.state?.pending}
				<div class="panel" style="margin-top: 12px">
					<div class="row">
						<span class="badge pending">Pending change</span>
						<span class="muted small">
							{slot.state.pending_streak} of {slot.state.commit_streak_required} consecutive agreeing readings
						</span>
					</div>
					<pre class="mono small" style="white-space: pre-wrap; margin: 8px 0 0">{JSON.stringify(
						slot.state.pending,
						null,
						2
					)}</pre>
				</div>
			{/if}

			{#if slot.state?.label_text}
				<div class="panel" style="margin-top: 12px">
					<div class="kpi-label">Label text (read from image, untrusted)</div>
					<div class="mono small">{safeText(slot.state.label_text)}</div>
				</div>
			{/if}

			{#if slot.state?.damage?.length}
				<div class="row" style="margin-top: 12px">
					{#each slot.state.damage as flag}
						<span class="badge damaged">{damageLabel(flag)}</span>
					{/each}
				</div>
			{/if}

			{#if slot.flags?.wrong_location && slot.expected_sku}
				<div class="error-state" style="margin-top: 12px">
					<strong>Wrong location</strong>
					<p>Expected {slot.expected_sku}, found {slot.state?.sku || 'unknown'}.</p>
				</div>
			{/if}

			{#if slot.camera_id}
				<div style="margin-top: 12px">
					<div class="row" style="margin-bottom: 4px">
						<span class="kpi-label">Camera view</span>
						<span class="spacer"></span>
						<span class="muted tiny">{slot.camera_id}</span>
					</div>
					<div class="frame-wrap">
						<img src={imageUrl(`/api/v1/cameras/${slot.camera_id}/frame`)} alt={`Latest frame from ${slot.camera_id}`} />
						{#if slot.roi}
							<div
								class="roi-box active"
								style={`left:${slot.roi.x0 * 100}%; top:${slot.roi.y0 * 100}%; width:${(slot.roi.x1 - slot.roi.x0) * 100}%; height:${(slot.roi.y1 - slot.roi.y0) * 100}%;`}
								title={slotId}
							></div>
						{/if}
					</div>
					<p class="muted tiny" style="margin: 4px 0 0">The highlighted region is this slot.</p>
				</div>
			{/if}

			{#if slot.last_observation?.image_url}
				<div style="margin-top: 12px">
					<div class="kpi-label">Latest crop (what the model read)</div>
					<img class="crop full" src={slot.last_observation.image_url} alt={`Crop for slot ${slotId}`} />
				</div>
			{/if}
		{:else if tab === 'history'}
			<div class="list">
				{#each observations as obs (obs.obs_id)}
					<div class="list-item">
						<div class="row">
							<span class="badge neutral">{obs.status}</span>
							<span class="muted small">#{obs.obs_id}</span>
							<span class="spacer"></span>
							<span class="muted tiny">{relativeTime(obs.ts)}</span>
						</div>
						<div class="muted small" style="margin-top: 5px">
							Confidence {obs.confidence?.toFixed?.(2) ?? obs.confidence}
							{obs.latency_s ? ` · ${seconds(obs.latency_s)}` : ''}
							{obs.model ? ` · ${obs.model}` : ''}
							{obs.simulated ? ' · SIM' : ''}
						</div>
						{#if obs.image_url}
							<img class="crop full" style="margin-top: 7px" src={obs.image_url} alt={`Observation ${obs.obs_id}`} />
						{/if}
					</div>
				{:else}
					<div class="empty-state">No observations recorded.</div>
				{/each}
			</div>
		{:else if tab === 'events'}
			<div class="list">
				{#each events as event (event.event_id)}
					<div class="list-item">
						<div class="row">
							<span class="badge {eventClass(event.severity)}">{eventLabel(event.type)}</span>
							<span class="spacer"></span>
							<span class="muted tiny">{relativeTime(event.ts)}</span>
						</div>
						<div class="mono tiny" style="margin-top: 5px; white-space: pre-wrap">{JSON.stringify(
							event.detail,
							null,
							2
						)}</div>
					</div>
				{:else}
					<div class="empty-state">No events for this slot.</div>
				{/each}
			</div>
		{:else}
			<pre class="mono small" style="white-space: pre-wrap; overflow-wrap: anywhere">{JSON.stringify(
				slot,
				null,
				2
			)}</pre>
		{/if}
	{/if}
</aside>
