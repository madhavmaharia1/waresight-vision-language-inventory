<script>
	let { status = 'unknown', label = '' } = $props();
	const text = $derived(
		label ||
			{
				occupied: 'Occupied',
				empty: 'Empty',
				unknown: 'Not observed',
				pending: 'Pending',
				review: 'Needs review',
				wrong: 'Wrong location',
				damaged: 'Damaged',
				ok: 'OK',
				warn: 'Warning',
				error: 'Error'
			}[status] ||
			status
	);
</script>

<span class="badge {status}">{text}</span>
