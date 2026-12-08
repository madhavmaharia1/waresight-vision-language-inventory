<script>
	import KnowledgePanel from '#lib/components/KnowledgePanel.svelte';
</script>

<svelte:head><title>Knowledge · WareSight</title></svelte:head>

<div class="page-head">
	<div>
		<h1>Knowledge base</h1>
		<p>
			The assistant searches these documents before it answers. The index is built from the warehouse
			database automatically; operator documents are uploaded here.
		</p>
	</div>
	<a class="btn" href="/settings">Settings</a>
</div>

<KnowledgePanel />
