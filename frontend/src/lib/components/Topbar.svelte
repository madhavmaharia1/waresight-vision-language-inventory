<script>
	import { page } from '$app/state';
	import { live } from '../stores/live.svelte.js';
	import { session } from '../stores/session.svelte.js';

	let { onlogout } = $props();

	const titles = {
		'/': 'Overview',
		'/zones': 'Zones',
		'/slots': 'Slots',
		'/inventory': 'Inventory',
		'/events': 'Event log',
		'/review': 'Review queue',
		'/ingest': 'Ingest',
		'/chat': 'Assistant',
		'/cameras': 'Cameras & calibration',
		'/models': 'Models & evaluation',
		'/alerts': 'Alerts',
		'/audit': 'Audit & KPIs',
		'/annotate': 'Annotation',
		'/settings': 'Settings'
	};

	const title = $derived(titles[page.url.pathname] || page.url.pathname.split('/').filter(Boolean)[0] || 'Overview');
	const statusText = $derived(
		{ open: 'Live', connecting: 'Connecting', reconnecting: 'Reconnecting', closed: 'Offline' }[
			live.status
		] || 'Offline'
	);
</script>

<header class="topbar">
	<div class="topbar-title">
		<span class="crumb">Workspace / {title}</span>
		<strong>{title}</strong>
	</div>
	<div class="topbar-actions">
		<span class="badge neutral" title="Live event stream">
			<span class="conn-dot {live.status === 'open' ? 'up' : live.status === 'closed' ? 'down' : 'warn'}"></span>
			{statusText}
		</span>
		{#if session.meta?.rollout_mode}
			<span class="badge blue" title="Alert rollout mode">{session.meta.rollout_mode}</span>
		{/if}
		{#if session.user}
			<span class="badge neutral">{session.user.role}</span>
			<button class="btn ghost sm" onclick={onlogout}>Sign out</button>
		{:else}
			<a class="btn sm" href="/login">Sign in</a>
		{/if}
	</div>
</header>
