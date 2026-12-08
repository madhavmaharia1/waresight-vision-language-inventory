<script>
	import { onMount, tick } from 'svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { api } from '#lib/api/client.js';
	import { streamSse } from '#lib/api/stream.js';
	import { session } from '#lib/stores/session.svelte.js';
	import { toast } from '#lib/stores/toast.svelte.js';
	import { relativeTime } from '#lib/utils/format.js';
	import { renderMarkdown } from '#lib/utils/markdown.js';

	let conversations = $state([]);
	let activeId = $state(null);
	let detail = $state(null);
	let messages = $state([]);
	let suggestions = $state([]);
	let draft = $state('');
	let loadingList = $state(true);
	let loadingThread = $state(false);
	let streaming = $state(false);
	let streamText = $state('');
	let toolCalls = $state([]);
	let approval = $state(null);
	let retrieval = $state(null);
	let error = $state(null);
	let threadEl = $state(null);
	let controller = null;

	const context = $derived.by(() => {
		const raw = page.url.searchParams.get('context') || '';
		const [kind, value] = raw.split(':');
		if (kind === 'slot') return { page: '/slots', slot_id: value };
		if (kind === 'zone') return { page: '/zones', zone_id: value };
		if (kind === 'sku') return { page: '/inventory', sku: value };
		return { page: page.url.pathname };
	});

	const activeConv = $derived(conversations.find((c) => c.conv_id === activeId) || null);

	async function loadList() {
		loadingList = true;
		try {
			const data = await api.get('/chat/conversations?limit=100');
			conversations = data.items || data || [];
			if (!activeId && conversations.length) await open(conversations[0].conv_id);
		} catch (err) {
			error = err;
		} finally {
			loadingList = false;
		}
	}

	async function loadSuggestions() {
		try {
			const q = new URLSearchParams();
			if (context.page) q.set('page', context.page);
			if (context.slot_id) q.set('slot_id', context.slot_id);
			if (context.zone_id) q.set('zone_id', context.zone_id);
			const data = await api.get(`/chat/suggestions?${q}`);
			suggestions = Array.isArray(data) ? data : data.items || [];
		} catch {
			suggestions = [];
		}
	}

	async function open(convId) {
		activeId = convId;
		loadingThread = true;
		error = null;
		approval = null;
		streamText = '';
		toolCalls = [];
		try {
			detail = await api.get(`/chat/conversations/${encodeURIComponent(convId)}`);
			messages = detail.messages || [];
			await tick();
			scrollDown();
		} catch (err) {
			error = err;
		} finally {
			loadingThread = false;
		}
	}

	function scrollDown() {
		if (threadEl) threadEl.scrollTop = threadEl.scrollHeight;
	}

	async function newConversation() {
		try {
			const conv = await api.post('/chat/conversations', { title: 'New conversation' });
			conversations = [conv, ...conversations];
			activeId = conv.conv_id;
			detail = { conversation: conv, messages: [] };
			messages = [];
			suggestions.length || (await loadSuggestions());
		} catch (err) {
			toast(err.message || 'Could not start a conversation', 'error');
		}
	}

	async function removeConversation(convId) {
		if (!confirm('Delete this conversation?')) return;
		try {
			await api.del(`/chat/conversations/${encodeURIComponent(convId)}`);
			conversations = conversations.filter((c) => c.conv_id !== convId);
			if (activeId === convId) {
				activeId = null;
				messages = [];
				detail = null;
				if (conversations.length) await open(conversations[0].conv_id);
			}
			toast('Conversation deleted.', 'success');
		} catch (err) {
			toast(err.message || 'Could not delete the conversation', 'error');
		}
	}

	async function renameConversation() {
		if (!activeId) return;
		const current = activeConv?.title || 'Conversation';
		const title = prompt('Conversation title', current);
		if (!title || title === current) return;
		try {
			const updated = await api.patch(`/chat/conversations/${encodeURIComponent(activeId)}`, { title });
			conversations = conversations.map((c) => (c.conv_id === activeId ? { ...c, ...updated } : c));
		} catch (err) {
			toast(err.message || 'Could not rename', 'error');
		}
	}

	async function send(text) {
		const content = (text ?? draft).trim();
		if (!content || streaming) return;
		if (!activeId) await newConversation();
		if (!activeId) return;

		draft = '';
		messages = [
			...messages,
			{ msg_id: `local-${Date.now()}`, role: 'user', content, created_at: new Date().toISOString(), tool_calls: [], references: [] }
		];
		streaming = true;
		streamText = '';
		toolCalls = [];
		approval = null;
		retrieval = null;
		error = null;
		controller = new AbortController();
		await tick();
		scrollDown();

		try {
			await streamSse(
				`/chat/conversations/${encodeURIComponent(activeId)}/messages`,
				{ content, context },
				{
					signal: controller.signal,
					onEvent: ({ event, data }) => {
						if (event === 'message.start') {
							if (data?.model) detail = { ...detail, model: data.model };
						} else if (event === 'retrieval') {
							retrieval = data;
						} else if (event === 'tool.call') {
							toolCalls = [...toolCalls, { ...data, status: 'running' }];
						} else if (event === 'tool.result') {
							toolCalls = toolCalls.map((t) =>
								t.call_id === data.call_id ? { ...t, status: data.ok ? 'ok' : 'error', result: data } : t
							);
						} else if (event === 'approval.request') {
							approval = data;
						} else if (event === 'token') {
							streamText += data?.delta || '';
							scrollDown();
						} else if (event === 'message.end') {
							streamText = streamText || data?.content || '';
						} else if (event === 'error') {
							toast(data?.message || data?.detail || 'The assistant failed.', 'error');
						}
					}
				}
			);
		} catch (err) {
			if (err.name !== 'AbortError') {
				toast(err.message || 'The assistant failed.', 'error');
				error = err;
			}
		} finally {
			streaming = false;
			controller = null;
			await refreshThread();
		}
	}

	async function refreshThread() {
		if (!activeId) return;
		try {
			detail = await api.get(`/chat/conversations/${encodeURIComponent(activeId)}`);
			messages = detail.messages || [];
			streamText = '';
			await tick();
			scrollDown();
			const list = await api.get('/chat/conversations?limit=100');
			conversations = list.items || list || [];
		} catch {
			// keep the local transcript
		}
	}

	async function stop() {
		if (!activeId) return;
		controller?.abort();
		try {
			await api.post(`/chat/conversations/${encodeURIComponent(activeId)}/stop`, {});
		} catch {
			// best effort
		}
		streaming = false;
		await refreshThread();
	}

	async function decide(decision) {
		if (!approval) return;
		try {
			await api.post(`/chat/approvals/${encodeURIComponent(approval.approval_id)}/decision`, { decision });
			toast(decision === 'approve' ? 'Action approved.' : 'Action denied.', 'success');
			approval = null;
			await refreshThread();
		} catch (err) {
			toast(err.message || 'Could not record the decision', 'error');
		}
	}

	function formatArgs(args) {
		const parts = Object.entries(args || {})
			.filter(([, v]) => v !== null && v !== undefined && v !== '')
			.map(([k, v]) => `${k}=${typeof v === 'object' ? JSON.stringify(v) : v}`);
		return parts.join(' · ');
	}

	function onkeydown(event) {
		if (event.key === 'Enter' && !event.shiftKey) {
			event.preventDefault();
			send();
		}
	}

	onMount(async () => {
		await Promise.all([loadList(), loadSuggestions()]);
	});
</script>

<svelte:head><title>Assistant · WareSight</title></svelte:head>

<div class="page-head">
	<div>
		<h1>Assistant</h1>
		<p>Ask about inventory, events or model state. Actions that change the ledger need approval.</p>
	</div>
	<div class="page-actions">
		<button class="btn primary" onclick={newConversation}>New conversation</button>
	</div>
</div>

<div class="chat-layout">
	<aside class="chat-list" aria-label="Conversations">
		{#if loadingList}
			<div class="skeleton" style="height: 40px"></div>
		{:else if !conversations.length}
			<div class="muted small">No conversations yet.</div>
		{:else}
			{#each conversations as conv (conv.conv_id)}
				<a
					href={`/chat?conv=${encodeURIComponent(conv.conv_id)}`}
					class="chat-conv"
					class:active={conv.conv_id === activeId}
					onclick={(e) => {
						e.preventDefault();
						open(conv.conv_id);
					}}
				>
					<div class="truncate strong">{conv.title || 'Untitled'}</div>
					<div class="tiny faint">{conv.message_count ?? 0} messages · {relativeTime(conv.updated_at)}</div>
				</a>
			{/each}
		{/if}
	</aside>

	<section class="chat-main">
		<div class="row" style="padding: 10px 12px; border-bottom: 1px solid var(--border)">
			<strong class="truncate">{activeConv?.title || 'Assistant'}</strong>
			{#if context.slot_id}<span class="badge blue">slot {context.slot_id}</span>{/if}
			<span class="spacer"></span>
			{#if activeId}
				<button class="btn ghost sm" onclick={renameConversation}>Rename</button>
				<button class="btn ghost sm" onclick={() => removeConversation(activeId)}>Delete</button>
			{/if}
		</div>

		<div class="chat-thread" bind:this={threadEl}>
			{#if loadingThread}
				<div class="skeleton" style="height: 60px"></div>
				<div class="skeleton" style="height: 90px"></div>
			{:else if !messages.length && !streaming}
				<div class="empty-state">
					<strong>Ask the warehouse</strong>
					<p>Try one of the suggestions, or ask where a SKU is.</p>
				</div>
			{/if}

			{#each messages as message (message.msg_id)}
				<div class="msg {message.role}">
					{#if message.role === 'assistant'}
						<div class="md">{@html renderMarkdown(message.content)}</div>
					{:else}
						<div>{message.content}</div>
					{/if}
					{#if message.tool_calls?.length}
						{#each message.tool_calls as call (call.call_id)}
							<div class="tool-trace">
								<div class="tool-head">
									<span class="badge {call.level === 'L0' ? 'neutral' : 'amber'}">{call.level}</span>
									<strong class="mono">{call.name}</strong>
									{#if call.arguments && Object.keys(call.arguments).length}
										<span class="faint tiny">{formatArgs(call.arguments)}</span>
									{/if}
									<span class="spacer"></span>
									<span class="faint tiny">{call.status || (call.ok === false ? 'failed' : 'ok')}</span>
								</div>
								{#if call.result_preview}
									<div class="tool-result">{call.result_preview}</div>
								{/if}
							</div>
						{/each}
					{/if}
					{#if message.references?.length}
						<div class="row" style="margin-top: 8px; gap: 4px">
							{#each message.references as ref, i (i)}
								{#if ref.type === 'slot'}
									<a class="badge blue" href={`/slots/${encodeURIComponent(ref.id)}`}>{ref.id}</a>
								{:else if ref.type === 'sku'}
									<a class="badge neutral" href={`/inventory/${encodeURIComponent(ref.id)}`}>{ref.id}</a>
								{:else}
									<span class="badge neutral">{ref.id}</span>
								{/if}
							{/each}
						</div>
					{/if}
					<div class="msg-meta">{message.role} · {relativeTime(message.created_at)}</div>
				</div>
			{/each}

			{#if streaming && retrieval}
				<div class="tool-trace retrieval">
					<div class="tool-head">
						<span class="badge blue">knowledge</span>
						<strong>Retrieved {retrieval.hits?.length ?? 0} document(s)</strong>
						<span class="spacer"></span>
						<span class="faint tiny">EmbeddingGemma 2</span>
					</div>
					{#each retrieval.hits || [] as hit (hit.id)}
						<div class="retrieval-hit">
							<span class="mono tiny">{hit.score.toFixed(2)}</span>
							<span class="badge neutral">{hit.kind}</span>
							<span class="truncate">{hit.title}</span>
						</div>
					{:else}
						<div class="muted tiny" style="margin-top: 4px">
							Nothing in the knowledge base matched, so the answer relies on the SQL tools alone.
						</div>
					{/each}
				</div>
			{/if}

			{#if streaming}
				{#each toolCalls as call (call.call_id)}
					<div class="tool-trace">
						<div class="tool-head">
							<span class="badge {call.level === 'L0' ? 'neutral' : 'amber'}">{call.level}</span>
							<strong class="mono">{call.name}</strong>
							<span class="spacer"></span>
							<span class="faint tiny">{call.status}</span>
						</div>
						{#if call.arguments && Object.keys(call.arguments).length}
							<div class="mono tiny" style="margin-top: 4px; overflow-wrap: anywhere">
								{formatArgs(call.arguments)}
							</div>
						{/if}
						{#if call.result?.result_preview}
							<div class="tool-result" style="margin-top: 4px">{call.result.result_preview}</div>
						{/if}
					</div>
				{/each}

				{#if streamText}
					<div class="msg assistant">
						<div class="md">{@html renderMarkdown(streamText)}</div>
						<div class="msg-meta">streaming…</div>
					</div>
				{:else if !toolCalls.length && !approval}
					<div class="msg assistant"><span class="muted">Thinking…</span></div>
				{/if}
			{/if}

			{#if approval}
				<div class="panel" style="border-left:3px solid var(--amber)">
					<div class="row">
						<span class="badge pending">{approval.level} approval</span>
						<strong>{approval.action}</strong>
					</div>
					<p class="muted small" style="margin: 6px 0">{approval.summary}</p>
					<pre class="mono tiny" style="white-space: pre-wrap; margin: 0 0 8px">{JSON.stringify(approval.args, null, 2)}</pre>
					<div class="row">
						<button class="btn primary sm" onclick={() => decide('approve')} disabled={!session.canOperate}>Approve</button>
						<button class="btn danger sm" onclick={() => decide('deny')} disabled={!session.canOperate}>Deny</button>
						{#if !session.canOperate}<span class="muted tiny">Your role cannot approve actions.</span>{/if}
					</div>
				</div>
			{/if}

			{#if error}
				<div class="error-state"><strong>Assistant error</strong><p>{error.message}</p></div>
			{/if}
		</div>

		<div class="composer">
			<textarea
				bind:value={draft}
				placeholder="Ask about a SKU, slot, event, or model…"
				onkeydown={onkeydown}
				disabled={streaming}
				aria-label="Message"
			></textarea>
			{#if streaming}
				<button class="btn danger" onclick={stop}>Stop</button>
			{:else}
				<button class="btn primary" onclick={() => send()} disabled={!draft.trim()}>Send</button>
			{/if}
		</div>
	</section>

	<aside class="chat-side">
		<h3>Suggestions</h3>
		<div class="list">
			{#each suggestions as suggestion, i (i)}
				<button class="list-item" style="text-align:left;width:100%" onclick={() => send(suggestion)} disabled={streaming}>
					{suggestion}
				</button>
			{:else}
				<div class="muted small">No suggestions for this page.</div>
			{/each}
		</div>
		<h3 style="margin-top: 18px">Context</h3>
		<div class="mono tiny muted" style="overflow-wrap: anywhere">{JSON.stringify(context)}</div>
		<h3 style="margin-top: 18px">Safety</h3>
		<p class="muted tiny">
			L0 tools only read. L1 and L2 actions create an approval and never run from the model directly.
		</p>
	</aside>
</div>
