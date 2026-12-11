'use strict';
// Re-creation of the Workbench Workflows page: Setup (workflows) and Job status (runs + logs).
const $ = (sel, root = document) => root.querySelector(sel);
const state = { tab: 'setup', cfg: null, workflows: [], selected: null, runs: [], runId: null, timer: null };

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) if (kid != null) el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  return el;
}

async function api(path, opts = {}) {
  const res = await fetch('api' + path, {
    method: opts.method || 'GET',
    headers: opts.body ? { 'Content-Type': 'application/json' } : {},
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `${res.status} ${res.statusText}`);
  return data;
}

function banner(msg) { const b = $('#banner'); b.hidden = !msg; b.textContent = msg || ''; }
const fmtDate = (s) => (s ? new Date(s).toLocaleString() : '');
const sourceLabel = (w) => (w.source.type === 'git' ? 'Git' : 'Bucket');

// ---------- shell ----------
document.querySelectorAll('.tab').forEach((t) => t.addEventListener('click', () => switchTab(t.dataset.tab)));
function switchTab(tab) {
  state.tab = tab; state.runId = null;
  document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('active', t.dataset.tab === tab));
  render();
}
function closeOverlay() { const o = $('#overlay'); o.hidden = true; o.replaceChildren(); }
function openPanel(content) {
  const o = $('#overlay'); o.replaceChildren(h('div', { class: 'panel' }, content)); o.hidden = false;
  o.onclick = (e) => { if (e.target === o) closeOverlay(); };
}

async function init() {
  try {
    state.cfg = await api('/config');
    $('#ctx').textContent = `${state.cfg.workspace.name || state.cfg.workspace.id} · ${state.cfg.region} · account ${state.cfg.account}`;
    if (!state.cfg.queues.spot && !state.cfg.queues.ondemand) banner(`No Nextflow Batch queues found in ${state.cfg.region}. Is the Batch feature enabled for this account?`);
    else banner('');
  } catch (e) { banner('Could not load workspace configuration: ' + e.message); }
  render();
}

function render() {
  clearInterval(state.timer);
  const main = $('#main'); main.className = '';
  if (state.tab === 'setup') return renderSetup(main);
  if (state.runId) return renderRunDetail(main);
  return renderStatus(main);
}

// ---------- Setup tab ----------
async function renderSetup(main) {
  main.className = 'split';
  const left = h('div', { class: 'card' }), right = h('div', { class: 'card' }, h('p', { class: 'muted' }, 'Select a workflow to see details and run it.'));
  main.replaceChildren(left, right);
  const load = async () => {
    try { state.workflows = (await api('/workflows')).workflows; banner(''); } catch (e) { banner(e.message); }
    drawTable();
  };
  const drawTable = () => {
    left.replaceChildren(
      h('div', { class: 'bar' }, h('h2', {}, 'Workflows'), h('button', { class: 'btn primary', onclick: addWorkflowFlow }, 'Add workflow')),
      state.workflows.length === 0
        ? h('p', { class: 'muted' }, 'Run scientific jobs at scale with workflows. Add a Nextflow workflow from GitHub or a workspace bucket to get started.')
        : h('table', {}, h('thead', {}, h('tr', {}, ['Name', 'Type', 'Source', 'Added'].map((c) => h('th', {}, c)))),
            h('tbody', {}, state.workflows.map((w) => h('tr', { class: 'row' + (state.selected === w.id ? ' sel' : ''), onclick: () => { state.selected = w.id; drawTable(); drawDetails(w); } },
              h('td', {}, h('strong', {}, w.displayName), h('div', { class: 'muted' }, w.description || '')),
              h('td', {}, 'Nextflow'), h('td', {}, sourceLabel(w)), h('td', {}, fmtDate(w.created * 1000)))))));
  };
  const drawDetails = (w) => right.replaceChildren(
    h('h2', {}, w.displayName), h('p', { class: 'muted' }, w.description || ''),
    h('div', { class: 'kv' }, ...(w.source.type === 'git'
      ? ['Source', 'GitHub', 'Repository', `${w.source.owner}/${w.source.repo}`, `${w.source.refType}`, w.source.ref, 'Path', w.source.path]
      : ['Source', 'Workspace bucket', 'Bucket resource', w.source.bucketResourceId, 'Path', w.source.path]).map((t) => h('div', {}, t))),
    h('div', { class: 'mono muted', style: 'margin-top:8px' }, 'Job definition: ' + w.id),
    h('div', { class: 'actions', style: 'display:flex;gap:8px;margin-top:16px' },
      h('button', { class: 'btn primary', onclick: () => runWorkflowFlow(w) }, 'Run workflow'),
      h('button', { class: 'btn danger', onclick: () => deleteWorkflow(w) }, 'Delete')));
  const deleteWorkflow = async (w) => {
    if (!confirm(`Delete "${w.displayName}"? This deregisters its job definition. Existing runs are not affected.`)) return;
    try { await api('/workflows/' + encodeURIComponent(w.id), { method: 'DELETE' }); state.selected = null; right.replaceChildren(h('p', { class: 'muted' }, 'Workflow deleted.')); await load(); }
    catch (e) { banner('Delete failed: ' + e.message); }
  };
  await load();
  window.__reloadWorkflows = load;
}

// ---------- Add workflow (2 steps: source, review) ----------
function select(options, { value, onchange, placeholder } = {}) {
  const s = h('select', { onchange: (e) => onchange && onchange(e.target.value) },
    placeholder ? h('option', { value: '' }, placeholder) : null,
    options.map((o) => h('option', { value: o.value ?? o, selected: (o.value ?? o) === value }, o.label ?? o)));
  return s;
}

function addWorkflowFlow() {
  const m = { sourceType: 'bucket', bucket: state.cfg?.buckets?.[0]?.id || '', nfKind: 'file', path: '', gitUrl: '', repo: null, refType: 'branch', ref: '', candidates: null, name: '', description: '' };
  const body = h('div'); const err = h('div', { class: 'err' });
  let step = 1;
  const stepOne = () => {
    const pathList = () => {
      if (!m.candidates) return h('p', { class: 'hint' }, 'Load files to choose a workflow.');
      const items = m.nfKind === 'folder' ? m.candidates.folders : m.candidates.files;
      if (!items.length) return h('p', { class: 'hint' }, m.nfKind === 'folder' ? 'No folders containing main.nf found.' : 'No .nf files found.');
      return select(items.map((p) => ({ value: p, label: p })), { value: m.path, placeholder: 'Select…', onchange: (v) => (m.path = v) });
    };
    const loadBucket = async () => { err.textContent = ''; try { m.candidates = await api(`/buckets/${encodeURIComponent(m.bucket)}/nextflow`); m.path = ''; stepOne(); } catch (e) { err.textContent = e.message; } };
    const loadRepo = async () => {
      err.textContent = '';
      try {
        m.repo = await api('/git/repo?url=' + encodeURIComponent(m.gitUrl));
        m.ref = (m.repo.refHint && [...m.repo.branches, ...m.repo.tags].includes(m.repo.refHint)) ? m.repo.refHint : m.repo.defaultBranch;
        m.refType = m.repo.tags.includes(m.ref) && !m.repo.branches.includes(m.ref) ? 'tag' : 'branch';
        await loadFiles();
      } catch (e) { err.textContent = e.message; }
    };
    const loadFiles = async () => { m.candidates = await api(`/git/files?owner=${m.repo.owner}&repo=${m.repo.repo}&ref=${encodeURIComponent(m.ref)}`); m.path = ''; stepOne(); };
    body.replaceChildren(
      h('h2', {}, 'Add workflow · 1. Provide source'),
      h('label', {}, 'Source'),
      select([{ value: 'bucket', label: 'Workspace bucket' }, { value: 'git', label: 'Git repository (GitHub)' }], { value: m.sourceType, onchange: (v) => { m.sourceType = v; m.candidates = null; stepOne(); } }),
      ...(m.sourceType === 'bucket' ? [
        h('label', {}, 'Bucket resource'),
        select((state.cfg.buckets || []).map((b) => ({ value: b.id, label: `${b.id} (s3://${b.bucket}/${b.prefix})` })), { value: m.bucket, onchange: (v) => { m.bucket = v; m.candidates = null; } }),
        h('button', { class: 'btn', style: 'margin-top:8px', onclick: loadBucket }, 'Load Nextflow files'),
      ] : [
        h('label', {}, 'Repository URL'),
        h('input', { type: 'text', value: m.gitUrl, placeholder: 'https://github.com/owner/repo', oninput: (e) => (m.gitUrl = e.target.value) }),
        h('button', { class: 'btn', style: 'margin-top:8px', onclick: loadRepo }, 'Load repository'),
        ...(m.repo ? [
          !m.repo.linked ? h('p', { class: 'hint' }, 'GitHub account not linked: only public repositories are accessible. Link it on your Workbench profile for private repos.') : null,
          h('label', {}, 'Ref type'),
          select(['branch', 'tag'], { value: m.refType, onchange: (v) => { m.refType = v; m.ref = (v === 'branch' ? m.repo.branches : m.repo.tags)[0] || ''; stepOne(); } }),
          h('label', {}, 'Ref'),
          select(m.refType === 'branch' ? m.repo.branches : m.repo.tags, { value: m.ref, onchange: async (v) => { m.ref = v; try { await loadFiles(); } catch (e) { err.textContent = e.message; } } }),
        ] : []),
      ]),
      h('label', {}, 'Nextflow source'),
      select([{ value: 'file', label: 'Single .nf file' }, { value: 'folder', label: 'Folder containing main.nf' }], { value: m.nfKind, onchange: (v) => { m.nfKind = v; m.path = ''; stepOne(); } }),
      h('label', {}, m.nfKind === 'folder' ? 'Folder' : 'Workflow file'), pathList(),
      err,
      h('div', { class: 'actions' }, h('button', { class: 'btn', onclick: closeOverlay }, 'Cancel'),
        h('button', { class: 'btn primary', onclick: () => { if (!m.path) { err.textContent = 'Choose a workflow to continue.'; return; } if (!m.name) m.name = m.path.split('/').filter(Boolean).pop().replace(/\.nf$/, '') || (m.repo ? m.repo.repo : 'workflow'); step = 2; stepTwo(); } }, 'Next')));
  };
  const stepTwo = () => {
    body.replaceChildren(
      h('h2', {}, 'Add workflow · 2. Review details'),
      h('label', {}, 'Workflow name'), h('input', { type: 'text', value: m.name, oninput: (e) => (m.name = e.target.value) }),
      h('label', {}, 'Description (optional)'), h('textarea', { rows: '3', oninput: (e) => (m.description = e.target.value) }, m.description),
      h('p', { class: 'hint' }, 'Adding registers an AWS Batch job definition for this workflow in the workspace; deleting the workflow deregisters it.'),
      err,
      h('div', { class: 'actions' }, h('button', { class: 'btn', onclick: () => { step = 1; stepOne(); } }, 'Back'),
        h('button', { class: 'btn primary', onclick: submit }, 'Add to workspace')));
  };
  const submit = async () => {
    err.textContent = '';
    const payload = { displayName: m.name, description: m.description };
    if (m.sourceType === 'bucket') payload.bucketSource = { bucketResourceId: m.bucket, nfKind: m.nfKind, path: m.path };
    else payload.gitSource = { owner: m.repo.owner, repo: m.repo.repo, ref: m.ref, refType: m.refType, nfKind: m.nfKind, path: m.path };
    try { await api('/workflows', { method: 'POST', body: payload }); closeOverlay(); window.__reloadWorkflows && window.__reloadWorkflows(); }
    catch (e) { err.textContent = e.message; }
  };
  openPanel(body); stepOne();
}

// ---------- Run workflow (3 steps: details, parameters, outputs) ----------
function runWorkflowFlow(w) {
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const m = { name: `${w.displayName}_job_${stamp}`, queueType: state.cfg.queues.spot ? 'spot' : 'ondemand', profile: '', resume: false, pBucket: '', pPath: '', outBucket: state.cfg.buckets[0]?.id || '', outPath: '' };
  m.outPath = m.name.replace(/[^\w-]/g, '_');
  const body = h('div'); const err = h('div', { class: 'err' });
  const step1 = () => body.replaceChildren(
    h('h2', {}, `Run ${w.displayName} · 1. Job details`),
    h('label', {}, 'Job name'), h('input', { type: 'text', value: m.name, oninput: (e) => (m.name = e.target.value) }),
    h('label', {}, 'Compute'),
    select([{ value: 'spot', label: 'Spot (cheaper, can be interrupted)', }, { value: 'ondemand', label: 'On-Demand' }].filter((o) => state.cfg.queues[o.value]), { value: m.queueType, onchange: (v) => (m.queueType = v) }),
    h('label', {}, 'Nextflow profiles (comma separated, optional)'), h('input', { type: 'text', value: m.profile, oninput: (e) => (m.profile = e.target.value) }),
    err, nav(null, step2));
  const step2 = () => {
    const fileSel = h('select', { onchange: (e) => (m.pPath = e.target.value) }, h('option', { value: '' }, '(none)'));
    const loadFiles = async () => { if (!m.pBucket) return; try { (await api(`/buckets/${encodeURIComponent(m.pBucket)}/files?suffixes=.json,.yaml,.yml`)).forEach((p) => fileSel.append(h('option', { value: p, selected: p === m.pPath }, p))); } catch (e) { err.textContent = e.message; } };
    body.replaceChildren(
      h('h2', {}, `Run ${w.displayName} · 2. Set up parameters`),
      h('label', {}, 'Params file bucket (optional)'),
      select([{ value: '', label: '(none)' }, ...state.cfg.buckets.map((b) => ({ value: b.id, label: b.id }))], { value: m.pBucket, onchange: (v) => { m.pBucket = v; m.pPath = ''; step2(); } }),
      m.pBucket ? [h('label', {}, 'Params file (.json, .yaml, .yml)'), fileSel] : null,
      h('label', {}, h('input', { type: 'checkbox', checked: m.resume, onchange: (e) => (m.resume = e.target.checked) }), ' Resume previous run (-resume)'),
      err, nav(step1, step3));
    loadFiles();
  };
  const step3 = () => body.replaceChildren(
    h('h2', {}, `Run ${w.displayName} · 3. Set up outputs`),
    h('label', {}, 'Output resource bucket'),
    select(state.cfg.buckets.map((b) => ({ value: b.id, label: `${b.id} (s3://${b.bucket}/${b.prefix})` })), { value: m.outBucket, onchange: (v) => (m.outBucket = v) }),
    h('label', {}, 'Output folder'), h('input', { type: 'text', value: m.outPath, oninput: (e) => (m.outPath = e.target.value) }),
    h('p', { class: 'hint' }, 'Results, nextflow.log, reports and the work directory go to <bucket>/<folder>/<run id>/. Letters, numbers, _, - and / only.'),
    err, nav(step2, submit, 'Run workflow'));
  function nav(back, next, label = 'Next') {
    return h('div', { class: 'actions' }, h('button', { class: 'btn', onclick: back || closeOverlay }, back ? 'Back' : 'Cancel'), h('button', { class: 'btn primary', onclick: next }, label));
  }
  const submit = async () => {
    err.textContent = '';
    try {
      await api('/runs', { method: 'POST', body: { workflowId: w.id, outputResourceId: m.outBucket, outputResourcePath: m.outPath, displayName: m.name, queueType: m.queueType, profile: m.profile || null, paramsResourceId: m.pBucket || null, paramsPath: m.pPath || null, resume: m.resume } });
      closeOverlay(); switchTab('status');
    } catch (e) { err.textContent = e.message; }
  };
  openPanel(body); step1();
}

// ---------- Job status tab ----------
async function renderStatus(main) {
  const search = h('input', { type: 'text', placeholder: 'Search jobs', style: 'max-width:240px' });
  const statusSel = select(['', 'RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED'].map((s) => ({ value: s, label: s || 'All statuses' })), { onchange: () => load() });
  const holder = h('div');
  main.replaceChildren(h('div', { class: 'card' }, h('div', { class: 'bar' }, h('h2', {}, 'Jobs'), h('div', { style: 'display:flex;gap:8px' }, search, statusSel)), holder));
  search.addEventListener('input', () => load());
  const load = async () => {
    try {
      const q = new URLSearchParams(); if (search.value) q.set('search', search.value); if (statusSel.value) q.set('status', statusSel.value);
      state.runs = (await api('/runs?' + q)).runs;
    } catch (e) { banner(e.message); return; }
    holder.replaceChildren(state.runs.length === 0 ? h('p', { class: 'muted' }, 'No jobs yet. Run a workflow from the Setup tab.') :
      h('table', {}, h('thead', {}, h('tr', {}, ['Job name', 'Workflow', 'Status', 'Compute', 'Created'].map((c) => h('th', {}, c)))),
        h('tbody', {}, state.runs.map((r) => h('tr', { class: 'row', onclick: () => { state.runId = r.id; render(); } },
          h('td', {}, h('strong', {}, r.name), h('div', { class: 'mono muted' }, r.id)), h('td', {}, r.workflowName),
          h('td', {}, h('span', { class: 'chip ' + r.status }, r.status)), h('td', {}, r.queueType), h('td', {}, fmtDate(r.created)))))));
  };
  await load();
  state.timer = setInterval(load, 5000);
}

// ---------- Run detail: status, tasks, logs ----------
async function renderRunDetail(main) {
  const top = h('div', { class: 'card' }), tasks = h('div', { class: 'card' }), logs = h('div', { class: 'card' });
  main.replaceChildren(h('div', {}, h('button', { class: 'btn', onclick: () => { state.runId = null; render(); } }, '← All jobs')), top, tasks, logs);
  let logOffset = 0; const logBox = h('div', { class: 'logbox' }, 'Loading…'); let logLoaded = false;
  logs.replaceChildren(h('h2', {}, 'Logs (nextflow.log)'), logBox);
  const refresh = async () => {
    let r;
    try { r = await api('/runs/' + state.runId); } catch (e) { banner(e.message); return; }
    const terminal = ['COMPLETED', 'FAILED', 'CANCELLED', 'DELETED'].includes(r.status);
    top.replaceChildren(
      h('div', { class: 'bar' }, h('h2', {}, r.name), h('span', { class: 'chip ' + r.status }, r.status)),
      r.statusMessage ? h('p', { class: 'err' }, r.statusMessage) : null,
      h('div', { class: 'kv' }, ...[['Workflow', r.workflowName], ['Run ID', r.id], ['Compute', `${r.queueType} · ${r.queue}`], ['Output', r.outputUri], ['Work dir', r.workDir]].flat().map((t, i) => h('div', { class: i % 2 ? 'mono' : '' }, t))),
      h('div', { style: 'display:flex;gap:8px;margin-top:12px' },
        !terminal ? h('button', { class: 'btn danger', onclick: async () => { try { await api(`/runs/${r.id}/cancel`, { method: 'POST' }); refresh(); } catch (e) { banner(e.message); } } }, 'Abort') : null,
        terminal ? h('button', { class: 'btn danger', onclick: async () => { if (!confirm('Delete this job record?')) return; await api(`/runs/${r.id}/delete`, { method: 'POST' }); state.runId = null; render(); } }, 'Delete') : null,
        ['nf_report.html', 'nf_timeline.html'].map((f) => h('a', { class: 'btn', href: `api/runs/${r.id}/files/${f}`, target: '_blank' }, f.replace('nf_', '').replace('.html', '') + ' report'))));
    try {
      const t = (await api(`/runs/${r.id}/trace`)).tasks;
      tasks.replaceChildren(h('h2', {}, `Tasks (${t.length})`), t.length === 0 ? h('p', { class: 'muted' }, 'No task trace yet.') :
        h('table', {}, h('thead', {}, h('tr', {}, ['Process', 'Name', 'Status', 'Exit', 'Duration', ''].map((c) => h('th', {}, c)))),
          h('tbody', {}, t.map((row) => h('tr', {}, h('td', {}, row.process), h('td', {}, row.name), h('td', {}, row.status), h('td', {}, row.exit), h('td', {}, row.duration),
            h('td', {}, h('button', { class: 'btn', onclick: () => taskLogs(r.id, row) }, 'Logs')))))));
    } catch (e) { tasks.replaceChildren(h('h2', {}, 'Tasks'), h('p', { class: 'muted' }, e.message)); }
    try {
      let more = true;
      while (more) {
        const page = await api(`/runs/${r.id}/logs?offset=${logOffset}&limit=1000`);
        if (!logLoaded) { logBox.textContent = ''; logLoaded = true; }
        logBox.append(page.messages.map((m) => m.message).join('\n') + (page.messages.length ? '\n' : ''));
        if (page.next == null) more = false; else logOffset = page.next;
        if (page.next == null) logOffset += page.messages.length;
      }
      if (!logBox.textContent.trim()) logBox.textContent = terminal ? '(no log available)' : 'Waiting for Nextflow to start…';
    } catch (e) { logBox.textContent = e.message; }
    if (terminal) clearInterval(state.timer);
  };
  await refresh();
  state.timer = setInterval(refresh, 5000);
}

async function taskLogs(runId, row) {
  const body = h('div', {}, h('h2', {}, `${row.name} · logs`), h('p', { class: 'muted' }, 'Loading…'));
  openPanel(body);
  try {
    const d = await api(`/runs/${runId}/tasks/${encodeURIComponent(row.task_id)}/logs`);
    body.replaceChildren(h('h2', {}, `${row.name} · logs`), h('h3', {}, 'stdout (.command.log)'), h('div', { class: 'logbox' }, d.stdout || '(empty)'),
      h('h3', {}, 'stderr (.command.err)'), h('div', { class: 'logbox' }, d.stderr || '(empty)'), h('div', { class: 'actions' }, h('button', { class: 'btn', onclick: closeOverlay }, 'Close')));
  } catch (e) { body.replaceChildren(h('h2', {}, 'Task logs'), h('div', { class: 'err' }, e.message)); }
}

init();
