'use strict';

const MACHINE_NAMES = ['cpu1', 'cpu2', 'cpu3', 'cpu4', 'cpu5', 'cpu6'];
const LOCAL_MODEL_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._/-]{0,63}:[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const LOCAL_RESOURCE_LABELS = { t4: 'T4', l4: 'L4', v6e1: 'TPU V6E1' };
const LOCAL_RESOURCE_LIMITS = { t4: 2, l4: 2, v6e1: 3 };

function defaultLocalConfig() {
  return {
    agentModel: 'qwen3.5:4b',
    plannerModel: 'gpt-oss:20b',
    planner: { machine: 'cpu3', resource: 'l4' },
    executors: [
      { machine: 'cpu1', resource: 't4' },
      { machine: 'cpu2', resource: 't4' },
    ],
  };
}
const TERMINAL_STATES = new Set(['COMPLETED', 'FAILED', 'CANCELLED']);
const MAX_LOGS = 300;

function emptyMachines() {
  return MACHINE_NAMES.map((name) => ({
    name,
    isPlanner: name === 'cpu6',
    state: 'IDLE',
    task: null,
    taskState: null,
    attempt: null,
    lastMessage: null,
    logs: [],
  }));
}

const state = {
  token: '',
  sessionGeneration: 0,
  trembolona: false,
  timer: null,
  pollBusy: false,
  actionBusy: false,
  runs: [],
  selected: null,
  lastEventSeq: 0,
  machines: emptyMachines(),
  generalLogs: [],
  artifacts: null,
  artifactsRunId: null,
  artifactsLoading: false,
  captureUrls: [],
};

const dom = {};

window.addEventListener('DOMContentLoaded', () => {
  const ids = [
    'login-view', 'dashboard-view', 'login-form', 'login-button', 'login-error',
    'token', 'logout-button', 'refresh-button', 'mission-form', 'mission',
    'browser-enabled', 'create-button', 'action-error', 'poll-error', 'poll-retry',
    'trembolona-toggle', 'trembolona-status', 'trembolona-logs-section',
    'trembolona-grid', 'machines-section', 'local-run-summary', 'local-config-error',
    'local-agent-model', 'local-planner-model',
    'loading', 'runs-select', 'run-section', 'run-state', 'run-mode', 'run-id', 'run-request',
    'run-result', 'run-error', 'plan-content', 'confirm-button', 'cancel-button',
    'machines-grid', 'general-logs-section', 'general-logs', 'artifacts-section',
    'artifacts-retry', 'artifacts-error', 'artifacts-summary', 'artifacts-results',
    'run-captures', 'captures-count', 'captures-empty', 'captures-error', 'browser-captures',
  ];
  for (const id of ids) dom[id] = document.getElementById(id);

  dom['login-form'].addEventListener('submit', login);
  dom['logout-button'].addEventListener('click', () => logout());
  dom['refresh-button'].addEventListener('click', () => refresh(true));
  dom['poll-retry'].addEventListener('click', () => refresh(true));
  dom['mission-form'].addEventListener('submit', createRun);
  dom['trembolona-toggle'].addEventListener('click', toggleTrembolona);
  document.querySelectorAll('.local-role').forEach((select) => {
    select.addEventListener('change', () => {
      if (select.value === 'planner') {
        document.querySelectorAll('.local-role').forEach((other) => {
          if (other !== select && other.value === 'planner') other.value = 'off';
        });
      }
      renderTrembolona();
    });
  });
  document.querySelectorAll('.local-resource, #local-agent-model, #local-planner-model')
    .forEach((input) => {
      input.addEventListener(input.tagName === 'INPUT' ? 'input' : 'change', renderTrembolona);
    });
  dom['runs-select'].addEventListener('change', (event) => selectRun(event.target.value));
  dom['confirm-button'].addEventListener('click', confirmRun);
  dom['cancel-button'].addEventListener('click', cancelRun);
  dom['artifacts-retry'].addEventListener('click', () => loadArtifacts(true));
  renderMachines();
  renderTrembolona();
});

window.addEventListener('beforeunload', () => {
  if (state.timer) clearInterval(state.timer);
  clearCaptureUrls();
  state.token = '';
});

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function showMessage(node, message) {
  node.textContent = message || '';
  node.hidden = !message;
}

function setActionBusy(busy) {
  state.actionBusy = busy;
  dom['create-button'].disabled = busy;
  dom['trembolona-toggle'].disabled = busy;
  renderTrembolona();
  renderRun();
}

function showPollError(message) {
  dom['poll-error'].querySelector('span').textContent = message || '';
  dom['poll-error'].hidden = !message;
}

function toggleTrembolona() {
  if (state.actionBusy) return;
  state.trembolona = !state.trembolona;
  renderTrembolona();
  renderMachines();
}

function readLocalConfigFromForm() {
  const config = {
    agentModel: dom['local-agent-model'].value.trim(),
    plannerModel: dom['local-planner-model'].value.trim(),
    planner: null,
    executors: [],
  };
  for (const machine of MACHINE_NAMES) {
    const role = document.getElementById(`local-${machine}-role`).value;
    const resource = document.getElementById(`local-${machine}-resource`).value;
    if (role === 'planner') {
      if (config.planner) throw new Error('Escolha somente um planner.');
      config.planner = { machine, resource };
    } else if (role === 'executor') {
      config.executors.push({ machine, resource });
    }
  }
  validateLocalConfig(config);
  return config;
}

function validateLocalConfig(config) {
  if (!LOCAL_MODEL_PATTERN.test(config.agentModel)) {
    throw new Error('Modelo dos agentes inválido; use um ID como qwen3.5:4b.');
  }
  if (!LOCAL_MODEL_PATTERN.test(config.plannerModel)) {
    throw new Error('Modelo do planner inválido; use um ID como gpt-oss:20b.');
  }
  if (!config.planner) throw new Error('Escolha uma máquina para o planner.');
  if (!config.executors.length) throw new Error('Ative pelo menos uma máquina como agente.');
  const roles = [config.planner, ...config.executors];
  for (const [resource, limit] of Object.entries(LOCAL_RESOURCE_LIMITS)) {
    const count = roles.filter((role) => role.resource === resource).length;
    if (count > limit) {
      throw new Error(`Limite de ${LOCAL_RESOURCE_LABELS[resource]} excedido: ${count}/${limit}.`);
    }
  }
}

function localConfigSummary(config) {
  const agents = config.executors
    .map((role) => `${role.machine}/${LOCAL_RESOURCE_LABELS[role.resource]}`)
    .join(', ');
  return `Planner ${config.planner.machine}/${LOCAL_RESOURCE_LABELS[config.planner.resource]} · ${config.plannerModel} | Agentes ${agents} · ${config.agentModel}`;
}

function renderLocalConsoles(config) {
  const grid = dom['trembolona-grid'];
  const scrollPositions = new Map();
  grid.querySelectorAll('.console-log').forEach((node) => {
    scrollPositions.set(node.dataset.machine, node.scrollTop);
  });
  grid.replaceChildren();
  const roles = [
    { ...config.planner, role: 'PLANNER', model: config.plannerModel },
    ...config.executors.map((role) => ({ ...role, role: 'AGENTE', model: config.agentModel })),
  ];
  for (const role of roles) {
    const machine = state.machines.find((item) => item.name === role.machine);
    const card = element('article', 'card trembolona-console');
    card.dataset.machine = role.machine;
    const heading = element('div', 'section-heading');
    heading.append(
      element('h3', '', `${role.machine} · ${LOCAL_RESOURCE_LABELS[role.resource]} · ${role.role}`),
      element('span', 'badge', machine?.state || 'IDLE'),
    );
    const metaText = machine?.task
      ? `Tarefa ${machine.task} · ${machine.taskState || 'aguardando'} · tentativa ${machine.attempt ?? '—'}`
      : `${role.model} · aguardando ${role.role === 'PLANNER' ? 'planejamento' : 'confirmação'}.`;
    const logs = element('div', 'log-box console-log');
    logs.dataset.machine = role.machine;
    logs.setAttribute('role', 'log');
    logs.setAttribute('aria-label', `Logs da ${role.machine}`);
    const entries = machine?.logs || [];
    if (!entries.length) {
      logs.append(element('span', 'muted', 'Aguardando logs da máquina...'));
    } else {
      for (const log of entries.slice(-150)) {
        logs.append(element('div', 'log-line', `#${log.seq} ${log.message}`));
      }
    }
    card.append(heading, element('div', 'machine-meta', metaText), logs);
    grid.append(card);
    logs.scrollTop = scrollPositions.has(role.machine)
      ? scrollPositions.get(role.machine)
      : logs.scrollHeight;
  }
  dom['local-run-summary'].textContent = localConfigSummary(config);
}

function renderTrembolona() {
  const enabledForNextRun = state.trembolona;
  const toggle = dom['trembolona-toggle'];
  toggle.setAttribute('aria-pressed', String(enabledForNextRun));
  toggle.querySelector('span').textContent = enabledForNextRun ? 'ATIVA' : 'DESATIVADA';
  dom['trembolona-status'].hidden = !enabledForNextRun;

  let formConfig = null;
  let configError = null;
  if (enabledForNextRun) {
    try {
      formConfig = readLocalConfigFromForm();
    } catch (error) {
      configError = error.message;
    }
  }
  showMessage(dom['local-config-error'], configError || '');
  dom['create-button'].disabled = state.actionBusy || Boolean(configError);
  dom['create-button'].textContent = state.actionBusy
    ? 'Processando...'
    : (enabledForNextRun ? 'Gerar plano IA LOCAL' : 'Gerar plano');

  const showConsoles = state.selected
    ? state.selected.trembolona === true
    : enabledForNextRun;
  dom['trembolona-logs-section'].hidden = !showConsoles;
  dom['machines-section'].hidden = showConsoles;
  if (!showConsoles) return;
  const config = state.selected?.trembolona
    ? (state.selected.localConfig || defaultLocalConfig())
    : formConfig;
  if (config) {
    renderLocalConsoles(config);
  } else {
    dom['trembolona-grid'].replaceChildren();
    dom['local-run-summary'].textContent = 'Corrija a configuração para visualizar as máquinas.';
  }
}

async function api(path, options = {}) {
  const headers = { Accept: 'application/json' };
  if (options.auth !== false) headers.Authorization = `Bearer ${state.token}`;
  if (options.body !== undefined) headers['Content-Type'] = 'application/json';
  const response = await fetch(path, {
    method: options.method || 'GET',
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const raw = await response.text();
  let data = null;
  if (raw) {
    try { data = JSON.parse(raw); } catch { data = { detail: raw }; }
  }
  if (!response.ok) {
    let detail = data?.detail || data?.error || `HTTP ${response.status}`;
    detail = String(detail).split('\n')[0].replaceAll(state.token, '[token]');
    const error = new Error(detail);
    error.status = response.status;
    if (response.status === 401 && options.auth !== false && state.token) {
      logout('Sessão expirada ou token inválido. Entre novamente.');
    }
    throw error;
  }
  return data;
}

async function apiBlob(path) {
  const target = new URL(path, window.location.origin);
  if (target.origin !== window.location.origin || !target.pathname.startsWith('/api/runs/')) {
    throw new Error('Endereço de captura inválido.');
  }
  const response = await fetch(target.pathname + target.search, {
    headers: { Accept: 'image/*', Authorization: `Bearer ${state.token}` },
  });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const data = await response.json();
      detail = data?.detail || data?.error || detail;
    } catch {
      // A resposta de erro pode não ser JSON; o status HTTP já é suficiente.
    }
    if (response.status === 401 && state.token) {
      logout('Sessão expirada ou token inválido. Entre novamente.');
    }
    throw new Error(String(detail).split('\n')[0].replaceAll(state.token, '[token]'));
  }
  const blob = await response.blob();
  if (!blob.type.startsWith('image/') || blob.size === 0 || blob.size > 15_000_000) {
    throw new Error('A captura retornada não é uma imagem válida ou excede 15 MB.');
  }
  return blob;
}

async function login(event) {
  event.preventDefault();
  const candidate = dom.token.value.trim();
  if (!candidate) return;
  dom['login-button'].disabled = true;
  dom['login-button'].textContent = 'Validando...';
  showMessage(dom['login-error'], '');
  state.sessionGeneration += 1;
  state.token = candidate;
  try {
    await api('/api/health', { auth: false });
    state.runs = await api('/api/runs');
    dom.token.value = '';
    dom['login-view'].hidden = true;
    dom['dashboard-view'].hidden = false;
    renderRuns();
    renderMachines();
    state.timer = setInterval(() => refresh(false), 1000);
    await refresh(true);
  } catch (error) {
    state.token = '';
    showMessage(dom['login-error'], `Não foi possível entrar: ${error.message}`);
  } finally {
    dom['login-button'].disabled = false;
    dom['login-button'].textContent = 'Entrar';
  }
}

function logout(message = '') {
  if (state.timer) clearInterval(state.timer);
  state.sessionGeneration += 1;
  state.timer = null;
  state.token = '';
  state.trembolona = false;
  state.actionBusy = false;
  state.pollBusy = false;
  dom.loading.hidden = true;
  state.runs = [];
  state.selected = null;
  state.machines = emptyMachines();
  state.generalLogs = [];
  state.artifactsLoading = false;
  resetRunTracking();
  dom['run-section'].hidden = true;
  dom['plan-content'].replaceChildren();
  dom['run-request'].textContent = '';
  dom['run-id'].textContent = '';
  dom['run-state'].textContent = '';
  showMessage(dom['run-result'], '');
  showMessage(dom['run-error'], '');
  dom['artifacts-summary'].textContent = '';
  dom['artifacts-results'].replaceChildren();
  showMessage(dom['artifacts-error'], '');
  showMessage(dom['action-error'], '');
  showPollError('');
  dom.token.value = '';
  dom['dashboard-view'].hidden = true;
  dom['login-view'].hidden = false;
  showMessage(dom['login-error'], message);
  renderRuns();
  renderRun();
  renderMachines();
}

function upsertRun(run) {
  const index = state.runs.findIndex((item) => item.id === run.id);
  if (index < 0) state.runs.unshift(run);
  else state.runs[index] = { ...state.runs[index], ...run };
}

function mergeSelected(detail) {
  if (!state.selected || !detail || detail.id !== state.selected.id) return;
  state.selected = {
    ...state.selected,
    ...detail,
    plan: detail.plan ?? state.selected.plan ?? null,
    result: detail.result ?? state.selected.result ?? null,
  };
  upsertRun(state.selected);
  renderRun();
}

async function refresh(manual) {
  if (!state.token || state.pollBusy) return;
  const generation = state.sessionGeneration;
  state.pollBusy = true;
  if (manual) dom.loading.hidden = false;
  showPollError('');
  try {
    const runs = await api('/api/runs');
    if (generation !== state.sessionGeneration || !state.token) return;
    state.runs = runs;
    renderRuns();
    if (state.selected) {
      const selectedId = state.selected.id;
      const current = state.runs.find((run) => run.id === selectedId);
      if (current) mergeSelected(current);
      if (!TERMINAL_STATES.has(state.selected.state)) {
        const detail = await api(`/api/runs/${encodeURIComponent(selectedId)}`);
        if (generation !== state.sessionGeneration || !state.token) return;
        mergeSelected(detail);
      }
      await loadEvents();
    }
  } catch (error) {
    if (generation === state.sessionGeneration && state.token) {
      showPollError(`Falha ao atualizar: ${error.message}`);
    }
  } finally {
    if (generation === state.sessionGeneration) {
      state.pollBusy = false;
      dom.loading.hidden = true;
    }
  }
}

function renderRuns() {
  const select = dom['runs-select'];
  const selectedId = state.selected?.id || '';
  select.replaceChildren();
  if (!state.runs.length) {
    select.append(element('option', '', 'Nenhuma run neste processo do backend'));
    select.options[0].value = '';
    select.disabled = true;
    return;
  }
  select.disabled = false;
  select.append(element('option', '', 'Selecionar run'));
  select.options[0].value = '';
  for (const run of state.runs) {
    const request = String(run.request || 'sem descrição').replace(/\s+/g, ' ');
    const option = element('option', '', `${run.state || 'DESCONHECIDO'} · ${request.slice(0, 70)}`);
    option.value = run.id;
    select.append(option);
  }
  select.value = selectedId;
}

async function selectRun(id) {
  if (!id) return;
  const generation = state.sessionGeneration;
  const previousId = state.selected?.id;
  state.selected = state.runs.find((run) => run.id === id) || { id, state: 'DESCONHECIDO' };
  if (previousId !== id) resetRunTracking();
  renderRun();
  renderMachines();
  try {
    const detail = await api(`/api/runs/${encodeURIComponent(id)}`);
    if (generation !== state.sessionGeneration || state.selected?.id !== id) return;
    mergeSelected(detail);
    await loadEvents();
    if (generation === state.sessionGeneration && state.selected?.id === id
        && (TERMINAL_STATES.has(state.selected.state) || state.selected.result)) {
      await loadArtifacts();
    }
  } catch (error) {
    if (generation === state.sessionGeneration && state.token) {
      showMessage(dom['action-error'], `Falha ao abrir a run: ${error.message}`);
    }
  }
}

function resetRunTracking() {
  state.lastEventSeq = 0;
  state.machines = emptyMachines();
  state.generalLogs = [];
  state.artifacts = null;
  state.artifactsRunId = null;
  clearCaptureUrls();
  dom['artifacts-section'].hidden = true;
  dom['run-captures'].hidden = true;
  dom['browser-captures'].replaceChildren();
  showMessage(dom['captures-error'], '');
  renderGeneralLogs();
}

async function createRun(event) {
  event.preventDefault();
  const request = dom.mission.value.trim();
  if (!request || state.actionBusy) return;
  let localConfig = null;
  if (state.trembolona) {
    try {
      localConfig = readLocalConfigFromForm();
    } catch (error) {
      showMessage(dom['action-error'], error.message);
      return;
    }
  }
  setActionBusy(true);
  showMessage(dom['action-error'], '');
  const generation = state.sessionGeneration;
  try {
    const run = await api('/api/runs', {
      method: 'POST',
      body: {
        request,
        browserEnabled: dom['browser-enabled'].checked,
        trembolona: state.trembolona,
        localConfig,
      },
    });
    if (generation !== state.sessionGeneration || !state.token) return;
    state.selected = run;
    upsertRun(run);
    resetRunTracking();
    dom.mission.value = '';
    renderRuns();
    renderRun();
    renderMachines();
    await loadEvents();
  } catch (error) {
    if (generation === state.sessionGeneration && state.token) {
      showMessage(dom['action-error'], `Não foi possível criar a run: ${error.message}`);
    }
  } finally {
    if (generation === state.sessionGeneration) setActionBusy(false);
  }
}

async function confirmRun() {
  const run = state.selected;
  if (!run || run.state !== 'WAITING_CONFIRMATION' || !run.plan?.tasks?.length) return;
  const localConfig = run.localConfig || defaultLocalConfig();
  const approved = window.confirm(
    run.trembolona
      ? `Confirmar IA LOCAL com ${run.plan.tasks.length} tarefa(s)? ${localConfigSummary(localConfig)}`
      : `Confirmar a execução de ${run.plan.tasks.length} tarefa(s) nas máquinas cpu1–cpu5?`,
  );
  if (!approved) return;
  const generation = state.sessionGeneration;
  setActionBusy(true);
  showMessage(dom['action-error'], '');
  try {
    const detail = await api(`/api/runs/${encodeURIComponent(run.id)}/confirm`, { method: 'POST' });
    if (generation !== state.sessionGeneration || state.selected?.id !== run.id) return;
    mergeSelected(detail);
    await loadEvents();
  } catch (error) {
    if (generation === state.sessionGeneration && state.token) {
      showMessage(dom['action-error'], `Falha ao confirmar: ${error.message}`);
    }
  } finally {
    if (generation === state.sessionGeneration) setActionBusy(false);
  }
}

async function cancelRun() {
  const run = state.selected;
  if (!run || TERMINAL_STATES.has(run.state)) return;
  const approved = window.confirm(
    'Cancelar esta run? A limpeza remota é de melhor esforço; verifique as sessões Colab depois.',
  );
  if (!approved) return;
  const generation = state.sessionGeneration;
  setActionBusy(true);
  showMessage(dom['action-error'], '');
  try {
    const detail = await api(`/api/runs/${encodeURIComponent(run.id)}/cancel`, { method: 'POST' });
    if (generation !== state.sessionGeneration || state.selected?.id !== run.id) return;
    mergeSelected(detail);
    await loadEvents();
  } catch (error) {
    if (generation === state.sessionGeneration && state.token) {
      showMessage(dom['action-error'], `Falha ao cancelar: ${error.message}`);
    }
  } finally {
    if (generation === state.sessionGeneration) setActionBusy(false);
  }
}

function renderRun() {
  const run = state.selected;
  renderTrembolona();
  dom['run-section'].hidden = !run;
  if (!run || !TERMINAL_STATES.has(run.state)) dom['run-captures'].hidden = true;
  if (!run) return;
  dom['run-state'].textContent = run.state || 'DESCONHECIDO';
  dom['run-mode'].hidden = run.trembolona !== true;
  dom['run-mode'].textContent = run.trembolona === true ? '🧠 IA LOCAL' : '';
  dom['run-id'].textContent = `Run ${run.id}`;
  dom['run-request'].textContent = run.request || '';
  showMessage(dom['run-error'], run.error || '');

  const result = run.result;
  showMessage(
    dom['run-result'],
    result
      ? `Resultado: ${result.completedTasks || 0}/${result.totalTasks || 0} concluída(s), ` +
        `${result.successful || 0} com sucesso. Gate: ` +
        `${result.gatePass === true ? 'aprovado' : result.gatePass === false ? 'reprovado' : '—'}.`
      : '',
  );

  const plan = dom['plan-content'];
  plan.replaceChildren();
  if (!run.plan) {
    plan.append(element('p', 'muted', run.state === 'PLANNING' ? 'O planner ainda está trabalhando...' : 'Nenhum plano disponível.'));
  } else {
    plan.append(element('p', '', run.plan.request || ''));
    for (const task of run.plan.tasks || []) {
      const item = element('div', 'plan-task');
      item.append(element('strong', '', `${task.cpu || 'cpu?'} · tarefa ${task.task || '?'}`));
      item.append(element('p', '', task.prompt || ''));
      plan.append(item);
    }
  }

  dom['confirm-button'].hidden = !(
    run.state === 'WAITING_CONFIRMATION' && run.plan?.tasks?.length
  );
  dom['confirm-button'].disabled = state.actionBusy;
  dom['cancel-button'].hidden = TERMINAL_STATES.has(run.state) || run.state === 'CANCELLING';
  dom['cancel-button'].disabled = state.actionBusy;
}

async function loadEvents() {
  const run = state.selected;
  if (!run) return;
  const generation = state.sessionGeneration;
  const events = await api(
    `/api/runs/${encodeURIComponent(run.id)}/events?after=${state.lastEventSeq}&limit=500`,
  );
  if (generation !== state.sessionGeneration || state.selected?.id !== run.id) return;
  let changed = false;
  for (const event of events) {
    const seq = Number(event.seq || 0);
    if (seq <= state.lastEventSeq) continue;
    state.lastEventSeq = seq;
    applyEvent(event);
    changed = true;
  }
  if (changed) {
    renderMachines();
    renderGeneralLogs();
    renderRun();
  }
  if (state.selected && (TERMINAL_STATES.has(state.selected.state) || state.selected.result)) {
    await loadArtifacts();
  }
}

function applyEvent(event) {
  const machine = state.machines.find((item) => item.name === event.machine);
  if (event.type === 'machine.state' && machine) {
    machine.state = event.state || machine.state;
    machine.lastMessage = event.message || machine.lastMessage;
  } else if (event.type === 'task.state' && machine) {
    machine.task = event.task || machine.task;
    machine.taskState = event.state || machine.taskState;
    machine.attempt = event.attempt ?? machine.attempt;
    machine.lastMessage = event.message || machine.lastMessage;
  } else if (event.type === 'log') {
    const entry = { seq: Number(event.seq || 0), message: String(event.message || '') };
    if (machine) {
      machine.logs.push(entry);
      if (machine.logs.length > MAX_LOGS) machine.logs.splice(0, machine.logs.length - MAX_LOGS);
      machine.lastMessage = entry.message;
    } else {
      state.generalLogs.push(entry);
      if (state.generalLogs.length > MAX_LOGS) state.generalLogs.splice(0, state.generalLogs.length - MAX_LOGS);
    }
  } else if (event.type === 'run.state' && state.selected) {
    if (!TERMINAL_STATES.has(state.selected.state)) {
      state.selected.state = event.state || state.selected.state;
      state.selected.error = event.error ?? state.selected.error;
    }
  } else if (event.type === 'result' && state.selected) {
    state.selected.result = {
      totalTasks: Number(event.totalTasks || 0),
      completedTasks: Number(event.completedTasks || 0),
      successful: Number(event.successful || 0),
      gatePass: event.gatePass ?? null,
    };
  }
}

function renderMachines() {
  const grid = dom['machines-grid'];
  grid.replaceChildren();
  const trembolona = state.selected
    ? state.selected.trembolona === true
    : state.trembolona;
  const machines = trembolona
    ? state.machines.filter((machine) => ['cpu1', 'cpu2', 'cpu3'].includes(machine.name))
    : state.machines;
  for (const machine of machines) {
    const isPlanner = machine.name === (trembolona ? 'cpu3' : 'cpu6');
    const role = isPlanner ? 'Planejador' : 'Executor';
    const gpu = trembolona ? (isPlanner ? 'L4' : 'T4') : '';
    const card = element('article', 'card machine');
    const heading = element('div', 'section-heading');
    heading.append(element('h3', '', `${role} · ${machine.name}${gpu ? ` · ${gpu}` : ''}`));
    heading.append(element('span', 'badge', machine.state));
    card.append(heading);
    const meta = element('div', 'machine-meta');
    meta.textContent = `Tarefa: ${machine.task || '—'} · Estado: ${machine.taskState || '—'} · Tentativa: ${machine.attempt ?? '—'}`;
    card.append(meta);
    const logs = element('div', 'log-box');
    if (!machine.logs.length) logs.append(element('span', 'muted', 'Sem logs.'));
    for (const log of machine.logs.slice(-100).reverse()) {
      logs.append(element('div', 'log-line', `#${log.seq} ${log.message}`));
    }
    card.append(logs);
    grid.append(card);
  }
}

function renderGeneralLogs() {
  dom['general-logs-section'].hidden = !state.generalLogs.length;
  const box = dom['general-logs'];
  box.replaceChildren();
  for (const log of state.generalLogs.slice(-100).reverse()) {
    box.append(element('div', 'log-line', `#${log.seq} ${log.message}`));
  }
}

function clearCaptureUrls() {
  for (const url of state.captureUrls) URL.revokeObjectURL(url);
  state.captureUrls = [];
}

function renderCapturePlaceholders() {
  const captures = Array.isArray(state.artifacts?.captures) ? state.artifacts.captures : [];
  dom['run-captures'].hidden = false;
  dom['captures-count'].textContent = `${captures.length} ${captures.length === 1 ? 'imagem' : 'imagens'}`;
  dom['captures-empty'].hidden = captures.length > 0;
  showMessage(dom['captures-error'], '');
  const gallery = dom['browser-captures'];
  gallery.replaceChildren();

  captures.forEach((capture, index) => {
    const figure = element('figure');
    const frame = element('div', 'browser-capture-frame');
    frame.append(element('span', 'capture-placeholder', '[ baixando imagem... ]'));
    const caption = element('figcaption');
    caption.append(
      element('span', '', `${capture.machine || 'cpu?'} · captura ${index + 1}`),
      element('span', 'capture-status muted', 'aguardando'),
    );
    figure.append(frame, caption);
    gallery.append(figure);
  });
}

async function loadBrowserCaptures(runId, generation) {
  const captures = Array.isArray(state.artifacts?.captures) ? state.artifacts.captures : [];
  const figures = Array.from(dom['browser-captures'].children);
  let nextIndex = 0;
  let failures = 0;

  async function loadNext() {
    while (nextIndex < captures.length) {
      const index = nextIndex;
      nextIndex += 1;
      const capture = captures[index];
      const figure = figures[index];
      try {
        const blob = await apiBlob(capture.url);
        const objectUrl = URL.createObjectURL(blob);
        if (generation !== state.sessionGeneration
            || state.selected?.id !== runId || state.artifactsRunId !== runId || !figure) {
          URL.revokeObjectURL(objectUrl);
          continue;
        }
        state.captureUrls.push(objectUrl);
        const link = element('a');
        link.href = objectUrl;
        link.target = '_blank';
        link.rel = 'noopener';
        link.setAttribute('aria-label', `Abrir captura ${index + 1} da ${capture.machine || 'CPU'} em tamanho original`);
        const image = element('img');
        image.src = objectUrl;
        image.alt = `Captura ${index + 1} registrada pelo browser da ${capture.machine || 'CPU'}`;
        image.decoding = 'async';
        link.append(image);
        figure.querySelector('.browser-capture-frame').replaceChildren(link);
        const open = element('a', '', 'Abrir original');
        open.href = objectUrl;
        open.target = '_blank';
        open.rel = 'noopener';
        figure.querySelector('.capture-status').replaceWith(open);
      } catch (error) {
        if (generation !== state.sessionGeneration || state.selected?.id !== runId || !figure) continue;
        failures += 1;
        const frame = figure.querySelector('.browser-capture-frame');
        frame.replaceChildren(element('span', 'capture-placeholder capture-error-text', '[ falha ao carregar ]'));
        figure.querySelector('.capture-status').textContent = 'indisponível';
      }
    }
  }

  await Promise.all(Array.from(
    { length: Math.min(4, captures.length) },
    () => loadNext(),
  ));
  if (generation === state.sessionGeneration && state.selected?.id === runId && failures > 0) {
    showMessage(dom['captures-error'], `${failures} captura(s) não puderam ser carregadas.`);
  }
}

async function loadArtifacts(force = false) {
  const run = state.selected;
  if (!run || state.artifactsLoading) return;
  if (!force && state.artifactsRunId === run.id) return;
  const generation = state.sessionGeneration;
  state.artifactsLoading = true;
  dom['artifacts-section'].hidden = false;
  dom['artifacts-retry'].hidden = true;
  showMessage(dom['artifacts-error'], '');
  dom['artifacts-summary'].textContent = 'Carregando artefatos...';
  try {
    const artifacts = await api(`/api/runs/${encodeURIComponent(run.id)}/artifacts`);
    if (generation !== state.sessionGeneration || state.selected?.id !== run.id) return;
    state.artifacts = artifacts;
    state.artifactsRunId = run.id;
    clearCaptureUrls();
    renderArtifacts();
    renderCapturePlaceholders();
    await loadBrowserCaptures(run.id, generation);
  } catch (error) {
    if (generation !== state.sessionGeneration || state.selected?.id !== run.id) return;
    state.artifactsRunId = run.id;
    dom['run-captures'].hidden = true;
    clearCaptureUrls();
    showMessage(dom['artifacts-error'], `Falha ao carregar artefatos: ${error.message}`);
    dom['artifacts-summary'].textContent = '';
    dom['artifacts-retry'].hidden = false;
  } finally {
    if (generation === state.sessionGeneration) state.artifactsLoading = false;
  }
}

function renderArtifacts() {
  const artifacts = state.artifacts;
  if (!artifacts) return;
  dom['artifacts-summary'].textContent = artifacts.summary || 'Resumo não disponível.';
  const container = dom['artifacts-results'];
  container.replaceChildren();
  const results = Array.isArray(artifacts.results) ? artifacts.results : [];
  if (!results.length) {
    container.append(element('p', 'muted', 'Nenhum resultado individual disponível.'));
    return;
  }
  for (const result of results) {
    const details = element('details');
    const success = result.sucesso ?? result.success;
    details.append(element(
      'summary',
      '',
      `${success === true ? '✓' : success === false ? '✗' : '?'} ${result.maquina || result.machine || 'cpu?'} · tarefa ${result.task || '?'} · tentativas ${result.attempts ?? '—'}`,
    ));
    details.append(element('p', '', `Prompt:\n${result.prompt || ''}`));
    if (result.error || result.erro) {
      details.append(element('p', 'message error', result.error || result.erro));
    }
    const output = result.saida_completa || result.saida_bruta || result.output || 'Saída não disponível.';
    details.append(element('pre', 'result-output', output));
    container.append(details);
  }
}
