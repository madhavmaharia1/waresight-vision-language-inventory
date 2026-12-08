<script>
	/**
	 * Minimal Carbon-style 16px line icons. Inline SVG rather than an icon font, so they inherit
	 * `currentColor` and stay crisp at any zoom, and so the stroke weight matches the 400-weight text.
	 */
	let { name = 'dashboard', size = 16 } = $props();

	const paths = {
		dashboard: 'M2 2h5v5H2zM9 2h5v3H9zM9 7h5v7H9zM2 9h5v5H2z',
		grid: 'M2 2h5v5H2zM9 2h5v5H9zM2 9h5v5H2zM9 9h5v5H9z',
		list: 'M2 3h12M2 8h12M2 13h12',
		cube: 'M8 1.5 14 5v6L8 14.5 2 11V5zM2 5l6 3.5L14 5M8 8.5V14.5',
		activity: 'M1 9h3l2-6 3 11 2-5h4',
		flag: 'M3 14V2M3 2h8l-1.5 3L11 8H3',
		upload: 'M8 11V2M5 5l3-3 3 3M2 11v3h12v-3',
		chat: 'M2 3h12v8H6l-4 3V3z',
		camera: 'M2 5h3l1-2h4l1 2h3v8H2zM8 6a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z',
		chart: 'M2 14V2M2 14h12M5 11V7M8 11V4M11 11V6',
		alert: 'M8 2 15 14H1zM8 6v4M8 12v.5',
		check: 'M2 8.5 6 12.5 14 3.5',
		edit: 'M11 2 14 5 5 14H2v-3zM9.5 3.5l2 2',
		play: 'M4 2 13 8l-9 6z',
		settings:
			'M8 5.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5zM8 1v2M8 13v2M1 8h2M13 8h2M3 3l1.5 1.5M11.5 11.5 13 13M13 3l-1.5 1.5M4.5 11.5 3 13',
		close: 'M3 3l10 10M13 3 3 13',
		arrowLeft: 'M10 2 4 8l6 6',
		arrowRight: 'M6 2l6 6-6 6',
		search: 'M10.5 10.5 14 14M7 2a5 5 0 1 0 0 10A5 5 0 0 0 7 2z',
		logout: 'M6 2H3v12h3M10 5l3 3-3 3M13 8H6'
	};
</script>

<svg
	width={size}
	height={size}
	viewBox="0 0 16 16"
	fill="none"
	stroke="currentColor"
	stroke-width="1.4"
	stroke-linecap="square"
	stroke-linejoin="miter"
	aria-hidden="true"
	focusable="false"
>
	<path d={paths[name] ?? paths.dashboard} />
</svg>
