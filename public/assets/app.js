'use strict';
const $ = (id) => document.getElementById(id);
let current = null;
let groups = [];
let busy = false;
let syncing = false;
let loadingGroups = false;
let wasConnected = false;
let manualPhone = false;
const activeStatuses = new Set(['reserved', 'waiting_open', 'waiting_block']);
const statusNames = {reserved:'Preparando',waiting_open:'Aguardando abertura',waiting_block:'Aguardando novo bloqueio',confirmed:'Enviado',simulated:'Simulação concluída',expired:'Janela encerrada',cancelled:'Cancelado',disconnected:'Conexão perdida',interrupted:'Interrompido',uncertain:'Confira o histórico',failed:'Não preparado'};
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function notify(message, success = false) {
  $('notice').textContent = message;
  $('notice').classList.toggle('success', success);
  $('notice').hidden = !message;
}

async function api(path, {method='GET', data} = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch('/api' + path, {method, credentials:'same-origin',
      cache:'no-store', signal:controller.signal,
      headers: {'Content-Type':'application/json', 'X-Queuebot-Action':'1'},
      body: data === undefined ? undefined : JSON.stringify(data)});
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(typeof body.detail === 'string' ? body.detail : 'Não foi possível concluir. Tente novamente.');
      error.status = response.status;
      throw error;
    }
    return body;
  } catch (error) {
    if (error.name === 'AbortError') throw new Error('A resposta demorou. Confira o estado do envio antes de tentar novamente.');
    throw error;
  } finally { clearTimeout(timer); }
}

function lockUI(value) {
  busy = value;
  $('busyStatus').hidden = !value;
  document.querySelectorAll('button').forEach((button) => {button.disabled = value;});
  if (!value && current) renderState();
}

async function action(fn) {
  if (busy) return;
  notify('');
  lockUI(true);
  try { await fn(); }
  catch (error) { notify(error.message || 'Não foi possível concluir. Tente novamente.'); }
  finally { lockUI(false); }
}

async function command(kind, data = {}) {
  const queued = await api('/commands', {method:'POST', data:{kind, data}});
  for (let attempt = 0; attempt < 90; attempt++) {
    await wait(700);
    const result = await api('/commands/' + encodeURIComponent(queued.id));
    if (result.status === 'done') { await sync(); return result.result || {}; }
    if (result.status === 'failed') { await sync(); throw new Error(result.error || 'A solicitação não foi concluída.'); }
  }
  await sync();
  throw new Error('Ainda não houve confirmação. Confira o estado atual antes de preparar outro envio.');
}

async function sync() {
  if (syncing) return;
  syncing = true;
  try {
    current = await api('/state');
    $('accessView').hidden = true;
    $('memberView').hidden = false;
    $('logout').hidden = false;
    $('serviceBadge').hidden = false;
    renderState();
    const connected = current.telegram.status === 'connected';
    if (connected && !wasConnected && !loadingGroups) {
      wasConnected = true;
      void loadGroups().catch((error) => notify(error.message));
    }
    if (!connected) wasConnected = false;
  } catch (error) {
    if (error.status === 401) {
      current = null;
      wasConnected = false;
      $('accessView').hidden = false;
      $('memberView').hidden = true;
      $('logout').hidden = true;
      $('serviceBadge').hidden = true;
    } else { notify(error.message); }
  } finally { syncing = false; }
}

function loginPanels(show) {
  ['loginIdle','qrArea','phoneForm','codeForm','passwordForm'].forEach((id) => {$(id).hidden = id !== show;});
}

function renderState() {
  if (!current) return;
  const online = current.worker_online;
  const telegram = current.telegram;
  const connected = telegram.status === 'connected';
  const latest = current.rounds[0];
  const active = Boolean(latest && activeStatuses.has(latest.status));
  $('greeting').textContent = 'Olá, ' + current.user.name + '.';
  $('pageLabel').textContent = 'Seu painel de envio';
  $('serviceBadge').classList.toggle('online', online);
  $('serviceBadge').classList.toggle('offline', !online);
  $('serviceBadge').querySelector('span').textContent = online ? 'Serviço disponível' : 'Serviço offline';
  $('connectView').hidden = connected;
  $('prepare').hidden = !connected;
  $('disconnect').hidden = !connected;
  $('accountName').hidden = !connected;
  $('accountName').textContent = connected ? 'Telegram · ' + (telegram.name || 'Conectado') : '';
  $('inviteSection').hidden = !current.user.is_admin;
  $('reconnect').hidden = !current.has_session || connected;
  $('showQr').disabled = busy || !online;
  $('showPhone').disabled = busy || !online;
  $('reconnect').disabled = busy || !online;
  $('refreshQr').hidden = telegram.status !== 'qr_expired';
  $('loginStatus').textContent = '';
  if (!connected) {
    if (manualPhone) loginPanels('phoneForm');
    else if (telegram.status === 'qr_ready') {
      loginPanels('qrArea');
      if (typeof telegram.qr_image === 'string' && telegram.qr_image.startsWith('data:image/png;base64,')) {
        $('qrImage').src = telegram.qr_image;
        $('qrImage').hidden = false;
      }
      $('loginStatus').textContent = 'Escaneie e confirme no seu celular.';
    } else if (telegram.status === 'qr_expired') {
      loginPanels('qrArea');
      $('qrImage').hidden = true;
      $('qrImage').removeAttribute('src');
      $('loginStatus').textContent = 'Este QR Code expirou. Gere um novo para continuar.';
    } else if (telegram.status === 'code_required') loginPanels('codeForm');
    else if (telegram.status === 'password_required') loginPanels('passwordForm');
    else if (telegram.status === 'service_offline') {
      loginPanels('loginIdle');
      $('loginStatus').textContent = 'O serviço de envio está offline. Aguarde para conectar ou preparar uma mensagem.';
    }
  } else {
    manualPhone = false;
    $('qrImage').removeAttribute('src');
    $('twoFactor').value = '';
    $('loginCode').value = '';
    renderRound(latest, active);
  }
  renderHistory();
}

function renderRound(round, active) {
  $('prepareForm').querySelectorAll('input,textarea,select').forEach((input) => {input.disabled = busy || active;});
  $('armButton').disabled = busy || active || !current.worker_online || !groups.some((group) => group.can_arm);
  $('refreshGroups').disabled = busy || active;
  $('stopButton').hidden = !active;
  $('stopButton').disabled = busy || !current.worker_online;
  const panel = $('roundStatus').closest('.live-state');
  panel.classList.toggle('active', active);
  panel.classList.toggle('confirmed', Boolean(round && round.status === 'confirmed'));
  $('expires').hidden = !active;
  if (!round) {
    $('roundStatus').textContent = 'Tudo pronto para começar';
    $('roundExplanation').textContent = 'Escolha o grupo e prepare uma mensagem. Depois de confirmar o preparo, você pode fechar esta página.';
    updatePreview();
    return;
  }
  $('roundStatus').textContent = statusNames[round.status] || 'Confira o estado do envio';
  const explanations = {
    reserved:'O preparo está sendo confirmado. Aguarde antes de liberar o grupo.',
    waiting_open:'O grupo está bloqueado. Assim que liberar texto para sua conta, a mensagem será enviada uma única vez.',
    waiting_block:'O grupo está aberto. O envio aguardará um bloqueio e uma nova liberação para disparar.',
    confirmed:'O Telegram confirmou seu envio. Este preparo terminou e não enviará outra mensagem.',
    simulated:'A abertura foi detectada. Como era uma simulação, nenhuma mensagem foi enviada.',
    expired:'O tempo de espera terminou. Abrir o grupo agora não causará um envio.',
    cancelled:'O preparo foi cancelado. Para enviar depois, prepare uma nova mensagem.',
    disconnected:'A conexão caiu e este preparo foi encerrado. Confira o histórico antes de tentar novamente.',
    interrupted:'O serviço reiniciou. Este preparo não será retomado. Confira o histórico do grupo antes de preparar outro.',
    uncertain:'Não conseguimos confirmar o resultado. Confira as mensagens no grupo antes de preparar outro envio.',
    failed:'Não foi possível preparar. Confira o grupo e a conexão e tente novamente.'};
  $('roundExplanation').textContent = round.error || explanations[round.status] || '';
  if (active) {
    $('expires').textContent = 'Aguardando até ' + new Date(round.expires_at * 1000).toLocaleTimeString('pt-BR', {hour:'2-digit',minute:'2-digit'}) + ' · ' + round.group_name;
    $('messagePreview').textContent = round.message;
  } else updatePreview();
  $('armButton').querySelector('span').textContent = active ? 'Envio preparado' : 'Preparar envio';
}

function updatePreview() {
  const value = $('message').value;
  $('charCount').textContent = value.length + ' / 4096';
  const active = current && current.rounds[0] && activeStatuses.has(current.rounds[0].status);
  if (!active) $('messagePreview').textContent = value || 'Sua mensagem aparecerá aqui.';
}

function renderHistory() {
  const rows = current.rounds;
  $('historyEmpty').hidden = rows.length > 0;
  $('historyWrap').hidden = rows.length === 0;
  const fragment = document.createDocumentFragment();
  for (const round of rows) {
    const tr = document.createElement('tr');
    const group = document.createElement('td');
    group.textContent = round.group_name;
    const when = document.createElement('small');
    when.textContent = new Date(round.created_at * 1000).toLocaleString('pt-BR', {day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
    group.append(when);
    const result = document.createElement('td');
    const status = document.createElement('span');
    status.className = 'status-tag ' + round.status;
    status.textContent = (round.send ? '' : 'Simulação · ') + (statusNames[round.status] || round.status);
    result.append(status);
    const latency = document.createElement('td');
    latency.textContent = round.event_to_send_ms == null ? '—' : new Intl.NumberFormat('pt-BR', {maximumFractionDigits:2}).format(round.event_to_send_ms) + ' ms';
    if (round.error) {
      const note = document.createElement('small');
      note.textContent = round.error;
      result.append(note);
    }
    tr.append(group, result, latency);
    fragment.append(tr);
  }
  $('historyBody').replaceChildren(fragment);
}

async function loadGroups() {
  if (loadingGroups) return;
  loadingGroups = true;
  try {
    const previous = $('group').value;
    const result = await command('groups');
    groups = result.groups || [];
    const options = [new Option(groups.length ? 'Selecione um grupo' : 'Nenhum grupo compatível encontrado', '')];
    for (const group of groups) {
      const option = new Option(group.name + (group.can_arm ? '' : ' · conta administradora'), String(group.id));
      option.disabled = !group.can_arm;
      options.push(option);
    }
    $('group').replaceChildren(...options);
    if (groups.some((group) => String(group.id) === previous && group.can_arm)) $('group').value = previous;
    $('groupHint').textContent = groups.length ? 'Escolha pelo nome. Grupos em que você administra ficam indisponíveis.' : 'Entre no grupo pelo Telegram e atualize a lista. Grupos comuns antigos podem precisar ser convertidos em supergrupos.';
    renderState();
  } finally { loadingGroups = false; }
}

async function loadInvites() {
  if (!current?.user.is_admin) return;
  const users = await api('/invites');
  const fragment = document.createDocumentFragment();
  for (const user of users) {
    const item = document.createElement('li');
    const name = document.createElement('span');
    name.textContent = user.name + (user.is_admin ? ' · administrador' : user.disabled ? ' · revogado' : ' · ativo');
    item.append(name);
    if (!user.disabled && user.id !== current.user.id) {
      const button = document.createElement('button');
      button.className = 'text-button';
      button.textContent = 'Revogar acesso';
      button.addEventListener('click', () => action(async () => {
        if (!confirm('Revogar o acesso de ' + user.name + '? O serviço também encerrará os preparos dessa pessoa.')) return;
        await api('/invites/' + encodeURIComponent(user.id), {method:'DELETE'});
        await loadInvites();
        notify('Acesso revogado. O serviço encerrará a conexão dessa pessoa.', true);
      }));
      item.append(button);
    }
    fragment.append(item);
  }
  $('inviteList').replaceChildren(fragment);
}

$('accessForm').addEventListener('submit', (event) => {
  event.preventDefault();
  void action(async () => {
    await api('/access', {method:'POST', data:{code:$('inviteCode').value.trim()}});
    $('inviteCode').value = '';
    await sync();
  });
});
$('logout').addEventListener('click', () => action(async () => {
  await api('/logout', {method:'POST'});
  current = null;
  groups = [];
  $('message').value = '';
  $('inviteUrl').value = '';
  $('inviteResult').hidden = true;
  await sync();
}));
$('showQr').addEventListener('click', () => action(async () => {manualPhone = false;await command('qr');}));
$('refreshQr').addEventListener('click', () => action(async () => {await command('qr');}));
$('showPhone').addEventListener('click', () => {manualPhone = true;loginPanels('phoneForm');$('loginStatus').textContent = '';$('phone').focus();});
$('phoneForm').addEventListener('submit', (event) => {
  event.preventDefault();
  void action(async () => {await command('phone', {phone:$('phone').value.replace(/[\s()\-]/g, '')});manualPhone = false;await sync();});
});
$('codeForm').addEventListener('submit', (event) => {
  event.preventDefault();
  const code = $('loginCode').value.trim();
  $('loginCode').value = '';
  void action(async () => {await command('code', {code});});
});
$('passwordForm').addEventListener('submit', (event) => {
  event.preventDefault();
  const password = $('twoFactor').value;
  $('twoFactor').value = '';
  void action(async () => {await command('password', {password});});
});
$('reconnect').addEventListener('click', () => action(async () => {await command('reconnect');}));
$('refreshGroups').addEventListener('click', () => action(loadGroups));
$('refreshHistory').addEventListener('click', () => action(sync));
$('message').addEventListener('input', updatePreview);
$('prepareForm').addEventListener('submit', (event) => {
  event.preventDefault();
  void action(async () => {
    const groupId = Number($('group').value);
    if (!groups.some((group) => group.id === groupId && group.can_arm)) throw new Error('Escolha um grupo disponível na lista.');
    await command('arm', {group_id:groupId, message:$('message').value, seconds:Number($('duration').value), send:!$('simulate').checked});
    notify($('simulate').checked ? 'Simulação preparada. Nenhuma mensagem será enviada.' : 'Envio preparado. Você pode fechar esta página; o serviço continuará aguardando.', true);
  });
});
$('stopButton').addEventListener('click', () => action(async () => {await command('stop');notify('Preparo encerrado. Confira o resultado no histórico.', true);}));
$('disconnect').addEventListener('click', () => action(async () => {
  if (!confirm('Desconectar sua conta do Telegram? O preparo atual será encerrado. Uma mensagem que já foi enviada não será apagada.')) return;
  await command('disconnect');
  groups = [];
  loginPanels('loginIdle');
  notify('Conta desconectada do Queuebot.', true);
}));
$('inviteSection').addEventListener('toggle', () => {if ($('inviteSection').open) void loadInvites().catch((error) => notify(error.message));});
$('inviteForm').addEventListener('submit', (event) => {
  event.preventDefault();
  void action(async () => {
    const result = await api('/invites', {method:'POST', data:{name:$('friendName').value.trim()}});
    $('inviteUrl').value = result.url;
    $('inviteResult').hidden = false;
    $('friendName').value = '';
    await loadInvites();
  });
});
$('copyInvite').addEventListener('click', () => action(async () => {
  try { await navigator.clipboard.writeText($('inviteUrl').value); notify('Link copiado. Compartilhe somente com a pessoa convidada.', true); }
  catch { $('inviteUrl').focus();$('inviteUrl').select();notify('Selecione e copie o link exibido.'); }
}));

async function boot() {
  const invite = new URLSearchParams(location.hash.slice(1)).get('invite');
  if (invite) {
    history.replaceState(null, '', location.pathname + location.search);
    $('inviteCode').value = invite;
    await action(async () => {
      await api('/access', {method:'POST', data:{code:invite}});
      $('inviteCode').value = '';
      await sync();
    });
  } else await sync();
  setInterval(() => {if (current && !document.hidden) void sync();}, 3000);
  document.addEventListener('visibilitychange', () => {if (!document.hidden && current) void sync();});
}
void boot();
