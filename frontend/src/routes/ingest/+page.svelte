<script>
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { api } from '#lib/api/client.js';
	import { live } from '#lib/stores/live.svelte.js';
	import { session } from '#lib/stores/session.svelte.js';
	import { toast } from '#lib/stores/toast.svelte.js';
	import Panel from '#lib/components/Panel.svelte';
	import { relativeTime } from '#lib/utils/format.js';

	let cameras = $state([]);
	let jobs = $state([]);
	let cameraId = $state(page.url.searchParams.get('camera') || '');
	let file = $state(null);
	let preview = $state('');
	let busy = $state(false);
	let loading = $state(true);
	let error = $state(null);
	let activeJob = $state(null);
	let fileInput = $state(null);

	async function load() {
		loading = true;
		try {
			const [cams, jobList] = await Promise.all([api.get('/cameras'), api.get('/jobs?limit=25')]);
			cameras = cams.items || cams || [];
			jobs = jobList.items || jobList || [];
			if (!cameraId && cameras.length) cameraId = cameras[0].camera_id;
		} catch (err) {
			error = err;
		} finally {
			loading = false;
		}
	}

	function chooseFile(event) {
		const selected = event.target.files?.[0] || null;
		file = selected;
		if (preview) URL.revokeObjectURL(preview);
		preview = selected ? URL.createObjectURL(selected) : '';
	}

	async function upload() {
		if (!file) {
			toast('Choose a frame image first.', 'warn');
			return;
		}
		if (!cameraId) {
			toast('Choose a camera.', 'warn');
			return;
		}
		busy = true;
		try {
			const form = new FormData();
			form.append('file', file);
			const job = await api.post(`/cameras/${encodeURIComponent(cameraId)}/frames`, form);
			activeJob = job;
			jobs = [job, ...jobs];
			toast(`Frame queued as ${job.job_id}.`, 'success');
			file = null;
			if (preview) URL.revokeObjectURL(preview);
			preview = '';
			if (fileInput) fileInput.value = '';
		} catch (err) {
			toast(err.message || 'Upload failed', 'error');
		} finally {
			busy = false;
		}
	}

	async function refreshJob(jobId) {
		try {
			const job = await api.get(`/jobs/${encodeURIComponent(jobId)}`);
			activeJob = job;
			jobs = jobs.map((j) => (j.job_id === job.job_id ? job : j));
		} catch (err) {
			toast(err.message || 'Could not refresh the job', 'error');
		}
	}

	function outcomeBadge(outcome) {
		if (!outcome.read_ok) return 'damaged';
		if (outcome.status === 'committed') return 'occupied';
		if (outcome.status === 'pending') return 'pending';
		return 'neutral';
	}

	onMount(() => {
		load();
		const offs = [
			live.on('job.progress', (payload) => {
				if (activeJob && payload?.job_id === activeJob.job_id) refreshJob(activeJob.job_id);
			}),
			live.on('job.completed', (payload) => {
				const id = payload?.job?.job_id || payload?.job_id;
				if (!id) return;
				refreshJob(id);
				if (activeJob?.job_id === id) toast(`Job ${id} finished.`, 'success');
			})
		];
		return () => offs.forEach((off) => off());
	});
</script>

<svelte:head><title>Ingest · WareSight</title></svelte:head>

<div class="page-head">
	<div>
		<h1>Ingest a frame</h1>
		<p>Upload a still from a fixed camera. The pipeline reads every slot ROI and commits changes through the tracker.</p>
	</div>
	<div class="page-actions">
		<a class="btn" href="/cameras">Cameras</a>
		<button class="btn" onclick={load} disabled={loading}>Refresh jobs</button>
	</div>
</div>

{#if loading}
	<div class="skeleton" style="height: 300px"></div>
{:else if error}
	<div class="error-state"><strong>Could not load ingest state</strong><p>{error.message}</p><button class="btn" onclick={load}>Retry</button></div>
{:else}
	<div class="split">
		<div class="grid" style="gap: 14px; align-content: start">
			<Panel title="Upload" subtitle="JPEG or PNG, max 20 MB">
				{#if !session.canOperate}
					<div class="error-state">Your role cannot upload frames.</div>
				{:else}
					<div class="field">
						<label for="camera">Camera</label>
						<select id="camera" bind:value={cameraId}>
							{#each cameras as cam (cam.camera_id)}
								<option value={cam.camera_id}>{cam.camera_id} · {cam.zone_id} · {cam.description}</option>
							{:else}
								<option value="">No cameras configured</option>
							{/each}
						</select>
					</div>
					<div class="field">
						<label for="frame">Frame image</label>
						<input id="frame" type="file" accept="image/jpeg,image/png,image/webp" bind:this={fileInput} onchange={chooseFile} />
					</div>
					{#if preview}
						<div class="frame-wrap" style="margin-bottom: 12px">
							<img src={preview} alt="Selected frame preview" />
						</div>
					{/if}
					<button class="btn primary" onclick={upload} disabled={busy || !file || !cameraId}>
						{busy ? 'Uploading…' : 'Upload and process'}
					</button>
					<p class="muted tiny" style="margin-top: 10px">
						Processing runs in the background. Progress arrives on the live event stream.
					</p>
				{/if}
			</Panel>

			{#if activeJob}
				<Panel title={`Job ${activeJob.job_id}`} subtitle={`${activeJob.kind} · ${activeJob.status}`}>
					<div class="row" style="margin-bottom: 8px">
						<span class="badge {activeJob.status === 'done' ? 'green' : activeJob.status === 'failed' ? 'red' : 'pending'}">{activeJob.status}</span>
						<span class="muted small">{activeJob.progress?.done ?? 0}/{activeJob.progress?.total ?? 0} slots</span>
						<span class="spacer"></span>
						<button class="btn sm" onclick={() => refreshJob(activeJob.job_id)}>Refresh</button>
					</div>
					<div class="progress"><span style={`width:${((activeJob.progress?.done || 0) / Math.max(1, activeJob.progress?.total || 1)) * 100}%`}></span></div>
					<div class="list" style="margin-top: 12px">
						{#each activeJob.outcomes || [] as outcome (outcome.slot_id)}
							<div class="list-item">
								<div class="row">
									<strong class="mono">{outcome.slot_id}</strong>
									<span class="badge {outcomeBadge(outcome)}">{outcome.read_ok ? outcome.status || 'ok' : 'read failed'}</span>
									<span class="spacer"></span>
									<span class="muted tiny">{outcome.latency_s != null ? `${Number(outcome.latency_s).toFixed(2)}s` : ''}</span>
								</div>
								{#if outcome.error}<div class="tiny" style="color: var(--red); margin-top: 4px">{outcome.error}</div>{/if}
							</div>
						{:else}
							<div class="muted small">No outcomes yet.</div>
						{/each}
					</div>
				</Panel>
			{/if}
		</div>

		<Panel title="Recent jobs" subtitle="Newest first">
			<div class="list">
				{#each jobs as job (job.job_id)}
					<button class="list-item" style="text-align:left;width:100%" onclick={() => refreshJob(job.job_id)}>
						<div class="row">
							<strong class="mono">{job.job_id}</strong>
							<span class="badge {job.status === 'done' ? 'green' : job.status === 'failed' ? 'red' : job.status === 'running' ? 'pending' : 'neutral'}">{job.status}</span>
							<span class="spacer"></span>
							<span class="muted tiny">{relativeTime(job.created_at)}</span>
						</div>
						<div class="muted tiny" style="margin-top: 4px">
							{job.kind} · {job.camera_id || '—'} · {job.progress?.done ?? 0}/{job.progress?.total ?? 0}
						</div>
					</button>
				{:else}
					<div class="empty-state">No jobs yet. Upload a frame to start one.</div>
				{/each}
			</div>
		</Panel>
	</div>
{/if}
