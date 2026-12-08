<script>
	import { page } from '$app/state';
	import { session } from '../stores/session.svelte.js';
	import Icon from './Icon.svelte';

	const groups = [
		{
			label: 'Operate',
			items: [
				{ href: '/', label: 'Overview', icon: 'dashboard' },
				{ href: '/zones', label: 'Zones', icon: 'grid' },
				{ href: '/slots', label: 'Slots', icon: 'list' },
				{ href: '/inventory', label: 'Inventory', icon: 'cube' },
				{ href: '/events', label: 'Events', icon: 'activity' }
			]
		},
		{
			label: 'Work',
			items: [
				{ href: '/review', label: 'Review queue', icon: 'flag' },
				{ href: '/ingest', label: 'Ingest', icon: 'upload' },
				{ href: '/chat', label: 'Assistant', icon: 'chat' },
				{ href: '/knowledge', label: 'Knowledge', icon: 'search' }
			]
		},
		{
			label: 'System',
			items: [
				{ href: '/cameras', label: 'Cameras', icon: 'camera' },
				{ href: '/models', label: 'Models & eval', icon: 'chart' },
				{ href: '/alerts', label: 'Alerts', icon: 'alert' },
				{ href: '/audit', label: 'Audit & KPIs', icon: 'check' },
				{ href: '/annotate', label: 'Annotate', icon: 'edit' },
				{ href: '/settings', label: 'Settings', icon: 'settings' }
			]
		}
	];

	function isActive(href) {
		if (href === '/') return page.url.pathname === '/';
		return page.url.pathname === href || page.url.pathname.startsWith(href + '/');
	}
</script>

<aside class="sidebar">
	<a class="brand" href="/" aria-label="WareSight overview">
		<div class="brand-mark">W</div>
		<div>
			<div class="brand-name">WareSight</div>
			<div class="brand-sub">Warehouse intelligence</div>
		</div>
	</a>

	<nav class="nav" aria-label="Main navigation">
		{#each groups as group}
			<div class="nav-group">{group.label}</div>
			{#each group.items as item}
				{#if item.href !== '/settings' || session.isAdmin}
					<a href={item.href} class:active={isActive(item.href)}>
						<span class="nav-icon"><Icon name={item.icon} size={16} /></span>
						<span>{item.label}</span>
					</a>
				{/if}
			{/each}
		{/each}
	</nav>

	<div class="sidebar-foot">
		<div class="muted tiny">
			{session.user ? `${session.user.username} · ${session.user.role}` : 'Not signed in'}
		</div>
		<div class="tiny faint">v1.0 · local-first</div>
	</div>
</aside>
