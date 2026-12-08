<script>
	import '../app.css';
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import Sidebar from '#lib/components/Sidebar.svelte';
	import Topbar from '#lib/components/Topbar.svelte';
	import SimulatedBanner from '#lib/components/SimulatedBanner.svelte';
	import ToastStack from '#lib/components/ToastStack.svelte';
	import SlotDrawer from '#lib/components/SlotDrawer.svelte';
	import { loadSession, session, clearSession } from '#lib/stores/session.svelte.js';
	import { live } from '#lib/stores/live.svelte.js';
	import { api } from '#lib/api/client.js';
	import { toast } from '#lib/stores/toast.svelte.js';
	import { drawer } from '#lib/stores/drawer.svelte.js';

	/** @type {{children: import('svelte').Snippet}} */
	let { children } = $props();

	let ready = $state(false);
	const slotId = $derived(page.url.searchParams.get('slot'));

	onMount(() => {
		let mounted = true;
		loadSession().then(() => {
			if (mounted) {
				ready = true;
				live.start();
			}
		});
		return () => {
			mounted = false;
			live.stop();
		};
	});

	// The drawer is driven by the ?slot= query param; "closed" is tracked in the drawer store so a failed
	// URL update cannot trap the drawer and reopening the same slot always works.
	const drawerOpen = $derived(!!slotId && !drawer.dismissed);

	function closeSlot() {
		drawer.close();
		const url = new URL(page.url.href);
		url.searchParams.delete('slot');
		// Update the URL for shareability, but never let a router problem keep the drawer open.
		goto(url.pathname + url.search, { replace: true }).catch(
			() => {}
		);
	}

	async function logout() {
		try {
			await api.post('/auth/logout', {});
		} catch {
			// ignore
		}
		clearSession();
		toast('Signed out.', 'success');
		goto('/login');
	}
</script>

<svelte:head>
	<title>WareSight</title>
	<meta name="description" content="WareSight warehouse inventory intelligence" />
</svelte:head>

{#if page.url.pathname === '/login'}
	{@render children()}
{:else}
	<div class="app-shell">
		<Sidebar />
		<div class="main">
			<SimulatedBanner />
			<Topbar onlogout={logout} />
			<main class="content">
				{#if !ready}
					<div class="grid grid-3">
						<div class="skeleton" style="height: 90px"></div>
						<div class="skeleton" style="height: 90px"></div>
						<div class="skeleton" style="height: 90px"></div>
					</div>
				{:else}
					{@render children()}
				{/if}
			</main>
		</div>
	</div>
{/if}

{#if drawerOpen}
	<SlotDrawer {slotId} onclose={closeSlot} />
{/if}

<ToastStack />
