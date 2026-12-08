<script>
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api } from '#lib/api/client.js';
	import { loadSession, session } from '#lib/stores/session.svelte.js';
	import { toast } from '#lib/stores/toast.svelte.js';

	let username = $state('talha');
	let password = $state('waresight');
	let busy = $state(false);
	let error = $state(null);

	async function submit(event) {
		event.preventDefault();
		busy = true;
		error = null;
		try {
			await api.post('/auth/login', { username, password });
			await loadSession();
			const next = page.url.searchParams.get('next') || '/';
			goto(next);
		} catch (err) {
			error = err;
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head><title>Sign in · WareSight</title></svelte:head>

<div style="min-height: 100vh; display: grid; place-items: center; padding: 24px">
	<div class="panel" style="width: min(400px, 100%); padding: 26px">
		<div class="brand" style="border: none; margin-bottom: 8px; padding-left: 0">
			<div class="brand-mark">W</div>
			<div>
				<div class="brand-name">WareSight</div>
				<div class="brand-sub">Warehouse intelligence</div>
			</div>
		</div>
		<h1>Sign in</h1>
		<p class="muted small">
			Seeded users all use the password <span class="mono">waresight</span>:
			<span class="mono">talha</span> (admin), <span class="mono">reviewer1</span> (reviewer),
			<span class="mono">viewer1</span> (viewer).
		</p>
		{#if error}
			<div class="error-state" style="margin-bottom: 12px">{error.message || 'Sign in failed'}</div>
		{/if}
		<form onsubmit={submit}>
			<div class="field">
				<label for="username">Username</label>
				<input id="username" bind:value={username} autocomplete="username" />
			</div>
			<div class="field">
				<label for="password">Password</label>
				<input id="password" type="password" bind:value={password} autocomplete="current-password" />
			</div>
			<button class="btn primary" type="submit" disabled={busy} style="width: 100%">
				{busy ? 'Signing in…' : 'Sign in'}
			</button>
		</form>
		{#if session.meta?.auth_mode === 'off'}
			<p class="muted tiny" style="margin-top: 12px">
				Auth is off in this build. Any sign-in works as admin; you can also go straight to the
				<a href="/">overview</a>.
			</p>
		{/if}
	</div>
</div>
