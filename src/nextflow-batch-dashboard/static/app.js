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

// Material "round" icons used by the Workbench UI (inline so there is no icon-font dependency).
const ICONS = {
  add: 'M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6z',
  chevron: 'M9.29 6.71a.996.996 0 0 0 0 1.41L13.17 12l-3.88 3.88a.996.996 0 1 0 1.41 1.41l4.59-4.59a.996.996 0 0 0 0-1.41L10.7 6.7c-.38-.38-1.02-.38-1.41.01z',
  close: 'M18.3 5.71a.996.996 0 0 0-1.41 0L12 10.59 7.11 5.7A.996.996 0 1 0 5.7 7.11L10.59 12 5.7 16.89a.996.996 0 1 0 1.41 1.41L12 13.41l4.89 4.89a.996.996 0 1 0 1.41-1.41L13.41 12l4.89-4.89c.38-.38.38-1.02 0-1.4z',
  back: 'M20 11H7.83l4.88-4.88c.39-.39.39-1.03 0-1.42a.996.996 0 0 0-1.41 0l-6.59 6.59a.996.996 0 0 0 0 1.41l6.59 6.59a.996.996 0 1 0 1.41-1.41L7.83 13H20c.55 0 1-.45 1-1s-.45-1-1-1z',
};
function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24'); svg.setAttribute('aria-hidden', 'true');
  const p = document.createElementNS('http://www.w3.org/2000/svg', 'path'); p.setAttribute('d', ICONS[name]); svg.append(p);
  return svg;
}
// Button variants follow the design system: filled / outlined / text, pill shaped.
function btn(label, { variant = 'outlined', tone = '', icon: ic, onclick, disabled, href, target } = {}) {
  const cls = `btn ${variant} ${tone}`.trim();
  if (href) return h('a', { class: cls, href, target }, ic ? icon(ic) : null, label);
  return h('button', { class: cls, onclick, disabled, type: 'button' }, ic ? icon(ic) : null, label);
}
const chip = (status) => h('span', { class: 'chip ' + status }, status);

let pending = 0;
function setBusy(delta) {
  pending += delta;
  const el = $('#busy');
  if (el) el.hidden = pending <= 0;
}
async function api(path, opts = {}) {
  if (opts.quiet) return apiCall(path, opts);
  setBusy(1);
  try { return await apiCall(path, opts); } finally { setBusy(-1); }
}
async function apiCall(path, opts) {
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
const fmtDate = (s) => (s ? new Date(s).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : '');
const sourceLabel = (w) => (w.source.type === 'git' ? 'Git' : 'Bucket');
const sectionHeader = (title, actions) => h('div', { class: 'section-header' }, h('div', { class: 'grow' }, h('h2', { class: 'display6' }, title)), actions ? h('div', { class: 'actions' }, actions) : null);

// ---------- shell ----------
document.querySelectorAll('.tab').forEach((t) => t.addEventListener('click', () => switchTab(t.dataset.tab)));
function switchTab(tab) {
  state.tab = tab; state.runId = null;
  document.querySelectorAll('.tab').forEach((t) => { t.classList.toggle('active', t.dataset.tab === tab); t.setAttribute('aria-selected', t.dataset.tab === tab); });
  render();
}

// Flyover: title bar with close button, scrollable body, footer actions.
const flyover = {
  open(title) {
    const o = $('#overlay');
    this.title = h('h2', { class: 'display6' }, title);
    this.body = h('div', { class: 'panel-body' });
    this.actions = h('div', { class: 'panel-actions' });
    o.replaceChildren(h('div', { class: 'panel', role: 'dialog', 'aria-label': title },
      h('div', { class: 'panel-head' }, this.title, h('button', { class: 'iconbtn', 'aria-label': 'Close', onclick: closeOverlay }, icon('close'))),
      this.body, this.actions));
    o.hidden = false; o.onclick = (e) => { if (e.target === o) closeOverlay(); };
  },
  set(body, actions) { const flat = (x) => [].concat(x || []).flat(Infinity).filter((n) => n != null && n !== false); this.body.replaceChildren(...flat(body)); this.actions.replaceChildren(...flat(actions)); },
};
function closeOverlay() { const o = $('#overlay'); o.hidden = true; o.replaceChildren(); }
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeOverlay(); });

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
  const main = $('#main');
  if (state.tab === 'setup') return renderSetup(main);
  if (state.runId) return renderRunDetail(main);
  return renderStatus(main);
}

// ---------- Setup tab ----------
async function renderSetup(main) {
  const primary = h('div', { class: 'page-primary' });
  const details = h('aside', { class: 'details-pane', hidden: true });
  main.replaceChildren(primary, details);
  let loaded = false;
  const load = async () => {
    try { state.workflows = (await api('/workflows')).workflows; banner(''); loaded = true; } catch (e) { banner(e.message); }
    draw();
  };
  const draw = () => {
    const header = sectionHeader('Workflows', [btn('Run Batch demo', { variant: 'outlined', onclick: batchDemoFlow }), btn('Add workflow', { variant: 'filled', icon: 'add', onclick: addWorkflowFlow })]);
    if (!loaded) { primary.replaceChildren(header); details.hidden = true; return; }
    if (!state.workflows.length) {
      primary.replaceChildren(header, h('div', { class: 'empty' },
        h('div', { class: 'display6' }, 'Run scientific jobs at scale with workflows'),
        h('div', { class: 'muted' }, h('button', { class: 'linkbtn', onclick: addWorkflowFlow }, 'Add your first workflow'), ' to get started.')));
      details.hidden = true; return;
    }
    const rows = state.workflows.map((w) => {
      const select = () => { state.selected = w.id; draw(); };
      return h('tr', { class: 'row' + (state.selected === w.id ? ' sel' : ''), tabindex: '0', 'aria-label': `${w.displayName} workflow`, onclick: select,
        onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(); } } },
        h('td', { class: 'name' }, h('div', {}, w.displayName), w.description ? h('div', { class: 'desc' }, w.description) : null),
        h('td', {}, 'Nextflow'), h('td', {}, sourceLabel(w)), h('td', { class: 'nowrap' }, fmtDate(w.created * 1000)),
        h('td', { class: 'chev' }, state.selected === w.id ? icon('chevron') : null));
    });
    primary.replaceChildren(header, h('div', { class: 'table-container' }, h('table', {},
      h('colgroup', {}, h('col', { style: 'width:42%' }), h('col', { style: 'width:12%' }), h('col', { style: 'width:12%' }), h('col', { style: 'width:28%' }), h('col', { style: 'width:56px' })),
      h('thead', {}, h('tr', {}, ['Name', 'Type', 'Source', 'Added'].map((c) => h('th', {}, c)), h('th', {}))), h('tbody', {}, rows))));
    drawDetails(state.workflows.find((w) => w.id === state.selected));
  };
  const drawDetails = (w) => {
    details.hidden = false;
    if (!w) { details.replaceChildren(h('div', { class: 'details-paper' }, h('div', { class: 'empty small' }, h('div', { class: 'display6' }, 'Select a workflow to view details')))); return; }
    const src = w.source;
    const entries = src.type === 'git'
      ? [['Type', 'Nextflow'], ['Source', 'GitHub'], ['Repository', `${src.owner}/${src.repo}`], [src.refType === 'tag' ? 'Tag' : 'Branch', src.ref], ['Path', src.path]]
      : [['Type', 'Nextflow'], ['Source', 'S3'], ['Source S3 folder', src.bucketResourceId], ['Path', src.path]];
    entries.push(['Containers', (w.containers || []).join(', ') || 'None found (registered at run time)'], ['Added', fmtDate(w.created * 1000)], ['Job definition', w.id]);
    details.replaceChildren(h('div', { class: 'details-paper' },
      h('div', { class: 'details-head' },
        h('div', { class: 'details-title' }, w.displayName),
        h('div', { class: 'details-actions' }, btn('Run workflow', { variant: 'filled', onclick: () => runWorkflowFlow(w) }), btn('Delete', { variant: 'outlined', tone: 'error', onclick: () => deleteWorkflow(w) }))),
      h('div', { class: 'details-body' },
        w.description ? h('p', { class: 'body2 muted', style: 'margin-top:0' }, w.description) : null,
        h('div', { class: 'details-table' }, entries.flatMap(([k, v]) => [h('div', {}, k), h('div', { class: k === 'Job definition' || k === 'Path' ? 'mono' : '' }, v)])))));
  };
  const deleteWorkflow = async (w) => {
    if (!confirm(`Delete "${w.displayName}"? This deregisters its job definition. Existing runs are not affected.`)) return;
    try { await api('/workflows/' + encodeURIComponent(w.id), { method: 'DELETE' }); state.selected = null; await load(); }
    catch (e) { banner('Delete failed: ' + e.message); }
  };
  draw();
  await load();
  window.__reloadWorkflows = load;
}

// ---------- Add workflow (2 steps: provide source, review details) ----------
function select(options, { value, onchange, placeholder } = {}) {
  return h('select', { onchange: (e) => onchange && onchange(e.target.value) },
    placeholder ? h('option', { value: '' }, placeholder) : null,
    options.map((o) => h('option', { value: o.value ?? o, selected: (o.value ?? o) === value }, o.label ?? o)));
}
const field = (label, control, hint) => [h('label', {}, label), control, hint ? h('div', { class: 'hint' }, hint) : null];

function addWorkflowFlow() {
  const m = { sourceType: 'bucket', bucket: state.cfg?.buckets?.[0]?.id || '', nfKind: 'file', path: '', gitUrl: '', repo: null, refType: 'branch', ref: '', candidates: null, name: '', description: '' };
  const err = h('div', { class: 'err' });
  flyover.open('Add workflow');
  const stepOne = () => {
    const pathList = () => {
      if (!m.candidates) return h('div', { class: 'hint' }, 'Load files to choose a workflow.');
      const items = m.nfKind === 'folder' ? m.candidates.folders : m.candidates.files;
      if (!items.length) return h('div', { class: 'hint' }, m.nfKind === 'folder' ? 'No folders containing main.nf found.' : 'No .nf files found.');
      return select(items.map((p) => ({ value: p, label: p })), { value: m.path, placeholder: 'Select…', onchange: (v) => (m.path = v) });
    };
    const loadBucket = async () => { err.textContent = 'Loading…'; try { m.candidates = await api(`/buckets/${encodeURIComponent(m.bucket)}/nextflow`); m.path = ''; err.textContent = ''; stepOne(); } catch (e) { err.textContent = e.message; } };
    const loadFiles = async () => { err.textContent = 'Loading files…'; m.candidates = await api(`/git/files?owner=${m.repo.owner}&repo=${m.repo.repo}&ref=${encodeURIComponent(m.ref)}`); m.path = ''; err.textContent = ''; stepOne(); };
    const loadRepo = async () => {
      err.textContent = 'Loading repository…';
      try {
        m.repo = await api('/git/repo?url=' + encodeURIComponent(m.gitUrl));
        m.ref = (m.repo.refHint && [...m.repo.branches, ...m.repo.tags].includes(m.repo.refHint)) ? m.repo.refHint : m.repo.defaultBranch;
        m.refType = m.repo.tags.includes(m.ref) && !m.repo.branches.includes(m.ref) ? 'tag' : 'branch';
        await loadFiles();
      } catch (e) { err.textContent = e.message; }
    };
    const body = [
      h('div', { class: 'stepper' }, 'Step 1 of 2 · Provide source'),
      field('Source', select([{ value: 'bucket', label: 'Workspace bucket' }, { value: 'git', label: 'Git repository' }], { value: m.sourceType, onchange: (v) => { m.sourceType = v; m.candidates = null; stepOne(); } })),
      ...(m.sourceType === 'bucket' ? [
        field('Bucket resource', select((state.cfg.buckets || []).map((b) => ({ value: b.id, label: `${b.id} (s3://${b.bucket}/${b.prefix})` })), { value: m.bucket, onchange: (v) => { m.bucket = v; m.candidates = null; } })),
        h('div', { style: 'margin-top:12px' }, btn('Load Nextflow files', { onclick: loadBucket })),
      ] : [
        field('Repository URL', h('input', { type: 'text', value: m.gitUrl, placeholder: 'https://github.com/owner/repo', oninput: (e) => (m.gitUrl = e.target.value) })),
        h('div', { style: 'margin-top:12px' }, btn('Load repository', { onclick: loadRepo })),
        ...(m.repo ? [
          !m.repo.linked ? h('div', { class: 'hint' }, 'Only public repositories are accessible. ' + (m.repo.linkMessage || 'Link your GitHub account on your Workbench profile to use private repositories.')) : null,
          field('Ref type', select(['branch', 'tag'], { value: m.refType, onchange: (v) => { m.refType = v; m.ref = (v === 'branch' ? m.repo.branches : m.repo.tags)[0] || ''; stepOne(); } })),
          field('Ref', select(m.refType === 'branch' ? m.repo.branches : m.repo.tags, { value: m.ref, onchange: async (v) => { m.ref = v; try { await loadFiles(); } catch (e) { err.textContent = e.message; } } })),
        ] : []),
      ]),
      field('Nextflow source', select([{ value: 'file', label: 'Single .nf file' }, { value: 'folder', label: 'Folder containing main.nf' }], { value: m.nfKind, onchange: (v) => { m.nfKind = v; m.path = ''; stepOne(); } })),
      field(m.nfKind === 'folder' ? 'Folder' : 'Workflow file', pathList()),
      err,
    ];
    flyover.set(body, [btn('Cancel', { variant: 'text', onclick: closeOverlay }),
      btn('Next', { variant: 'filled', onclick: () => { if (!m.path) { err.textContent = 'Choose a workflow to continue.'; return; } if (!m.name) m.name = m.path.split('/').filter(Boolean).pop().replace(/\.nf$/, '') || (m.repo ? m.repo.repo : 'workflow'); err.textContent = ''; stepTwo(); } })]);
  };
  const stepTwo = () => {
    flyover.set([
      h('div', { class: 'stepper' }, 'Step 2 of 2 · Review details'),
      field('Workflow name', h('input', { type: 'text', value: m.name, oninput: (e) => (m.name = e.target.value) })),
      field('Description (optional)', h('textarea', { rows: '3', oninput: (e) => (m.description = e.target.value) }, m.description)),
      h('div', { class: 'hint', style: 'margin-top:16px' }, 'Adding registers an AWS Batch job definition for this workflow in the workspace; deleting the workflow deregisters it.'),
      err,
    ], [btn('Back', { variant: 'text', onclick: stepOne }), btn('Add to workspace', { variant: 'filled', onclick: submit })]);
  };
  const submit = async () => {
    err.textContent = '';
    const payload = { displayName: m.name, description: m.description };
    if (m.sourceType === 'bucket') payload.bucketSource = { bucketResourceId: m.bucket, nfKind: m.nfKind, path: m.path };
    else payload.gitSource = { owner: m.repo.owner, repo: m.repo.repo, ref: m.ref, refType: m.refType, nfKind: m.nfKind, path: m.path };
    try { const res = await api('/workflows', { method: 'POST', body: payload }); closeOverlay(); banner(res.warning || ''); window.__reloadWorkflows && window.__reloadWorkflows(); }
    catch (e) { err.textContent = e.message; }
  };
  stepOne();
}

// ---------- Run workflow (3 steps: job details, parameters, outputs) ----------
function runWorkflowFlow(w) {
  const stamp = new Date().toISOString().replace(/[:.]/g, '-');
  const m = { name: `${w.displayName}_job_${stamp}`, queueType: state.cfg.queues.spot ? 'spot' : 'ondemand', profile: '', resume: false, pBucket: '', pPath: '', outBucket: state.cfg.buckets[0]?.id || '', outPath: '' };
  m.outPath = m.name.replace(/[^\w-]/g, '_');
  const err = h('div', { class: 'err' });
  flyover.open(`Run ${w.displayName}`);
  const step1 = () => flyover.set([
    h('div', { class: 'stepper' }, 'Step 1 of 3 · Enter job details'),
    field('Job name', h('input', { type: 'text', value: m.name, oninput: (e) => (m.name = e.target.value) })),
    field('Compute', select([{ value: 'spot', label: 'Spot (cheaper, can be interrupted)' }, { value: 'ondemand', label: 'On-Demand' }].filter((o) => state.cfg.queues[o.value]), { value: m.queueType, onchange: (v) => (m.queueType = v) })),
    field('Nextflow profiles (optional)', h('input', { type: 'text', value: m.profile, oninput: (e) => (m.profile = e.target.value) }), 'Comma separated, e.g. test,docker'),
    err], [btn('Cancel', { variant: 'text', onclick: closeOverlay }), btn('Next', { variant: 'filled', onclick: step2 })]);
  const step2 = () => {
    const fileSel = h('select', { onchange: (e) => (m.pPath = e.target.value) }, h('option', { value: '' }, '(none)'));
    const loadFiles = async () => { if (!m.pBucket) return; try { (await api(`/buckets/${encodeURIComponent(m.pBucket)}/files?suffixes=.json,.yaml,.yml`)).forEach((p) => fileSel.append(h('option', { value: p, selected: p === m.pPath }, p))); } catch (e) { err.textContent = e.message; } };
    flyover.set([
      h('div', { class: 'stepper' }, 'Step 2 of 3 · Set up parameters'),
      field('Params file bucket (optional)', select([{ value: '', label: '(none)' }, ...state.cfg.buckets.map((b) => ({ value: b.id, label: b.id }))], { value: m.pBucket, onchange: (v) => { m.pBucket = v; m.pPath = ''; step2(); } })),
      m.pBucket ? field('Params file (.json, .yaml, .yml)', fileSel) : null,
      h('label', { class: 'check', style: 'margin-top:20px' }, h('input', { type: 'checkbox', checked: m.resume, onchange: (e) => (m.resume = e.target.checked) }), 'Resume previous run (-resume)'),
      err], [btn('Back', { variant: 'text', onclick: step1 }), btn('Next', { variant: 'filled', onclick: step3 })]);
    loadFiles();
  };
  const step3 = () => flyover.set([
    h('div', { class: 'stepper' }, 'Step 3 of 3 · Set up outputs'),
    field('Output resource bucket', select(state.cfg.buckets.map((b) => ({ value: b.id, label: `${b.id} (s3://${b.bucket}/${b.prefix})` })), { value: m.outBucket, onchange: (v) => (m.outBucket = v) })),
    field('Output folder', h('input', { type: 'text', value: m.outPath, oninput: (e) => (m.outPath = e.target.value) }), 'Results, nextflow.log, reports and the work directory go to <bucket>/<folder>/<run id>/. Letters, numbers, _, - and / only.'),
    err], [btn('Back', { variant: 'text', onclick: step2 }), btn('Run workflow', { variant: 'filled', onclick: submit })]);
  const submit = async () => {
    err.textContent = '';
    try {
      await api('/runs', { method: 'POST', body: { workflowId: w.id, outputResourceId: m.outBucket, outputResourcePath: m.outPath, displayName: m.name, queueType: m.queueType, profile: m.profile || null, paramsResourceId: m.pBucket || null, paramsPath: m.pPath || null, resume: m.resume } });
      closeOverlay(); switchTab('status');
    } catch (e) { err.textContent = e.message; }
  };
  step1();
}

// ---------- Batch demo (local Nextflow executor, one AWS Batch job, no S3 for the job) ----------
function batchDemoFlow() {
  const m = { greeting: 'Hello from AWS Batch via Nextflow', queueType: state.cfg.queues.spot ? 'spot' : 'ondemand', outBucket: state.cfg.buckets[0]?.id || '', outPath: 'batch-demo' };
  const err = h('div', { class: 'err' });
  flyover.open('Run Batch demo');
  flyover.set([
    h('div', { class: 'stepper' }, 'Nextflow runs on this app VM; its one process submits an AWS Batch job'),
    field('Greeting', h('input', { type: 'text', value: m.greeting, oninput: (e) => (m.greeting = e.target.value) }), 'Letters, numbers, spaces and . , ! _ - only.'),
    field('Compute', select([{ value: 'spot', label: 'Spot' }, { value: 'ondemand', label: 'On-Demand' }].filter((o) => state.cfg.queues[o.value]), { value: m.queueType, onchange: (v) => (m.queueType = v) })),
    field('Log bucket', select(state.cfg.buckets.map((b) => ({ value: b.id, label: b.id })), { value: m.outBucket, onchange: (v) => (m.outBucket = v) })),
    field('Log folder', h('input', { type: 'text', value: m.outPath, oninput: (e) => (m.outPath = e.target.value) })),
    err,
  ], [btn('Cancel', { variant: 'text', onclick: closeOverlay }), btn('Run demo', { variant: 'filled', onclick: async () => {
    try {
      await api('/runs', { method: 'POST', body: { demoGreeting: m.greeting, outputResourceId: m.outBucket, outputResourcePath: m.outPath, queueType: m.queueType, displayName: 'Batch hello demo' } });
      closeOverlay(); switchTab('status');
    } catch (e) { err.textContent = e.message; }
  } })]);
}

// ---------- Job status tab ----------
async function renderStatus(main) {
  const search = h('input', { type: 'text', placeholder: 'Search jobs', 'aria-label': 'Search jobs' });
  const statusSel = select(['', 'RUNNING', 'COMPLETED', 'FAILED', 'CANCELLED'].map((s) => ({ value: s, label: s || 'All statuses' })), { onchange: () => load() });
  const holder = h('div');
  main.replaceChildren(h('div', { class: 'page-primary' }, sectionHeader('Jobs', h('div', { class: 'toolbar' }, search, statusSel)), holder));
  search.addEventListener('input', () => load(true));
  const load = async (quiet = false) => {
    try {
      const q = new URLSearchParams(); if (search.value) q.set('search', search.value); if (statusSel.value) q.set('status', statusSel.value);
      state.runs = (await api('/runs?' + q, { quiet })).runs;
    } catch (e) { banner(e.message); return; }
    holder.replaceChildren(state.runs.length === 0
      ? h('div', { class: 'empty' }, h('div', { class: 'display6' }, 'No jobs yet'), h('div', { class: 'muted' }, 'Run a workflow from the Setup tab to see its status here.'))
      : h('div', { class: 'table-container' }, h('table', {},
          h('colgroup', {}, h('col', { style: 'width:34%' }), h('col', { style: 'width:20%' }), h('col', { style: 'width:14%' }), h('col', { style: 'width:12%' }), h('col', { style: 'width:20%' })),
          h('thead', {}, h('tr', {}, ['Job name', 'Workflow', 'Status', 'Compute', 'Created'].map((c) => h('th', {}, c)))),
          h('tbody', {}, state.runs.map((r) => h('tr', { class: 'row', tabindex: '0', onclick: () => { state.runId = r.id; render(); }, onkeydown: (e) => { if (e.key === 'Enter') { state.runId = r.id; render(); } } },
            h('td', { class: 'name' }, h('div', {}, r.name), h('div', { class: 'mono muted' }, r.id)), h('td', {}, r.workflowName),
            h('td', {}, chip(r.status)), h('td', {}, r.queueType === 'spot' ? 'Spot' : 'On-Demand'), h('td', { class: 'nowrap' }, fmtDate(r.created))))))));
  };
  await load();
  state.timer = setInterval(() => load(true), 5000);
}

// ---------- Run detail: status, tasks, logs ----------
async function renderRunDetail(main) {
  const top = h('div'), tasks = h('div'), logs = h('div');
  main.replaceChildren(h('div', { class: 'page-primary' },
    btn('Job status', { variant: 'text', icon: 'back', onclick: () => { state.runId = null; render(); } }), top,
    h('div', { class: 'cards', style: 'margin-top:24px' }, tasks, logs)));
  let logOffset = 0; const logBox = h('div', { class: 'logbox' }, 'Loading…'); let logLoaded = false;
  logs.replaceChildren(h('h2', { class: 'display6 section-title' }, 'Logs'), h('div', { class: 'hint', style: 'margin:-8px 0 8px' }, 'nextflow.log'), logBox);
  const refresh = async (quiet = false) => {
    let r;
    try { r = await api('/runs/' + state.runId, { quiet }); } catch (e) { banner(e.message); return; }
    const terminal = ['COMPLETED', 'FAILED', 'CANCELLED', 'DELETED'].includes(r.status);
    const actions = [
      !terminal ? btn('Abort', { tone: 'error', onclick: async () => { try { await api(`/runs/${r.id}/cancel`, { method: 'POST' }); refresh(); } catch (e) { banner(e.message); } } }) : null,
      terminal ? btn('Delete', { tone: 'error', onclick: async () => { if (!confirm('Delete this job record?')) return; await api(`/runs/${r.id}/delete`, { method: 'POST' }); state.runId = null; render(); } }) : null,
      ...['nf_report.html', 'nf_timeline.html'].map((f) => btn(f.replace('nf_', '').replace('.html', '') + ' report', { href: `api/runs/${r.id}/files/${f}`, target: '_blank' })),
    ];
    top.replaceChildren(
      h('div', { class: 'section-header' }, h('div', { class: 'grow' }, h('h2', { class: 'display6' }, r.name), h('div', { style: 'margin-top:8px' }, chip(r.status))), h('div', { class: 'actions' }, actions)),
      r.statusMessage ? h('div', { class: 'err', style: 'margin:0 0 16px' }, r.statusMessage) : null,
      h('div', { class: 'details-table' }, [['Workflow', r.workflowName], ['Run ID', r.id], ['Compute', `${r.queueType} · ${r.queue}`], ['Output', r.outputUri], ['Work dir', r.workDir]]
        .flatMap(([k, v]) => [h('div', {}, k), h('div', { class: k === 'Workflow' || k === 'Compute' ? '' : 'mono' }, v)])));
    try {
      const t = (await api(`/runs/${r.id}/trace`, { quiet })).tasks;
      tasks.replaceChildren(h('h2', { class: 'display6 section-title' }, `Tasks (${t.length})`), t.length === 0 ? h('div', { class: 'muted body2' }, 'No task trace yet.') :
        h('div', { class: 'table-container' }, h('table', {},
          h('colgroup', {}, h('col', { style: 'width:22%' }), h('col', { style: 'width:30%' }), h('col', { style: 'width:14%' }), h('col', { style: 'width:8%' }), h('col', { style: 'width:14%' }), h('col', { style: 'width:12%' })),
          h('thead', {}, h('tr', {}, ['Process', 'Name', 'Status', 'Exit', 'Duration', ''].map((c) => h('th', {}, c)))),
          h('tbody', {}, t.map((row) => h('tr', { style: 'height:48px' }, h('td', {}, row.process), h('td', {}, row.name), h('td', {}, row.status), h('td', {}, row.exit), h('td', {}, row.duration),
            h('td', {}, btn('Logs', { variant: 'text', onclick: () => taskLogs(r.id, row) }))))))));
    } catch (e) { tasks.replaceChildren(h('h2', { class: 'display6 section-title' }, 'Tasks'), h('div', { class: 'muted body2' }, e.message)); }
    try {
      let more = true;
      while (more) {
        const page = await api(`/runs/${r.id}/logs?offset=${logOffset}&limit=1000`, { quiet });
        if (!logLoaded) { logBox.textContent = ''; logLoaded = true; }
        logBox.append(page.messages.map((m) => m.message).join('\n') + (page.messages.length ? '\n' : ''));
        if (page.next == null) { more = false; logOffset += page.messages.length; } else logOffset = page.next;
      }
      if (!logBox.textContent.trim()) logBox.textContent = terminal ? '(no log available)' : 'Waiting for Nextflow to start…';
    } catch (e) { logBox.textContent = e.message; }
    if (terminal) clearInterval(state.timer);
  };
  await refresh();
  state.timer = setInterval(() => refresh(true), 5000);
}

async function taskLogs(runId, row) {
  flyover.open(`${row.name} logs`);
  flyover.set(h('div', { class: 'muted', style: 'margin-top:16px' }, 'Loading…'));
  try {
    const d = await api(`/runs/${runId}/tasks/${encodeURIComponent(row.task_id)}/logs`);
    flyover.set([h('h3', { class: 'body2em', style: 'margin:16px 0 8px' }, 'stdout (.command.log)'), h('div', { class: 'logbox' }, d.stdout || '(empty)'),
      h('h3', { class: 'body2em', style: 'margin:16px 0 8px' }, 'stderr (.command.err)'), h('div', { class: 'logbox' }, d.stderr || '(empty)')], [btn('Close', { variant: 'text', onclick: closeOverlay })]);
  } catch (e) { flyover.set(h('div', { class: 'err' }, e.message)); }
}

init();
