<script>
	import { session } from '../stores/session.svelte.js';
</script>

{#if session.mockMode}
	<div class="sim-banner" role="status">
		<span>SIMULATED DATA</span>
		<span class="tiny">Readings are scripted, not from the vision model. Fixture numbers are for layout work only.</span>
	</div>
{/if}
