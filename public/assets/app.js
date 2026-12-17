'use strict';
const $ = (id) => document.getElementById(id);
let current = null;
let groups = [];
let busy = false;
let syncing = false;
let loadingGroups = false;
let wasConnected = false;
let manualPhone = false;
let loginAttempt = false;
let loginSyncing = false;
let authVersion = 0;
let signupCredits = null;
let signupChoiceSaving = false;
let contactOwner = null;
let contactDirty = false;
let contactVersion = 0;
const activeStatuses = new Set(['reserved', 'waiting_open', 'waiting_block', 'waiting_schedule']);
const statusNames = {waiting_schedule:'Horário agendado',rate_limited:'Pausa solicitada pelo Telegram',reserved:'Preparando',waiting_open:'Aguardando abertura',waiting_block:'Aguardando novo bloqueio',confirmed:'Enviado',simulated:'Simulação concluída',expired:'Janela encerrada',cancelled:'Cancelado',disconnected:'Conexão perdida',interrupted:'Interrompido',uncertain:'Confira o histórico',failed:'Não preparado'};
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
  if (current) renderState();
}

async function action(fn) {
  if (busy) return;
  notify('');
  lockUI(true);
  try { await fn(); }
  catch (error) { if (!error.inline) notify(error.message || 'Não foi possível concluir. Tente novamente.'); }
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

function moveConnectionTo(mountId) {
  const mount = $(mountId);
  const view = $('connectView');
  // Re-appending the same subtree blurs its focused input in the browser.
  if (view.parentElement !== mount) mount.append(view);
}

function clearPrivateInputs() {
  $('phone').value = '+55 ';
  $('loginCode').value = '';
  $('twoFactor').value = '';
  $('message').value = '';
  $('customerId').value = '';
  $('inviteCode').value = '';
  $('inviteList').replaceChildren();
  $('group').replaceChildren(new Option('Atualize seus grupos para começar', ''));
  $('simulate').checked = false;
  $('signupMarketing').checked = false;
  $('contactMarketing').checked = false;
  contactDirty = false;
  contactOwner = null;
  hidePassword();
  showPasswordError('');
}

function renderSignupOffer() {
  const bonus = Number.isInteger(signupCredits) && signupCredits > 0;
  $('signupOffer').textContent = bonus
    ? 'Ganhe ' + signupCredits + ' créditos grátis no primeiro cadastro para testar. Compartilhe este site com seus amigos: cada conta Telegram nova recebe seu próprio bônus.'
    : signupCredits === 0 ? 'Cadastro gratuito. Após entrar, informe seu ID ao responsável para receber créditos.'
    : 'Crie sua conta pelo Telegram para começar a testar.';
  if (!current) $('connectLead').textContent = bonus
    ? 'Entre por QR Code ou telefone e receba ' + signupCredits + ' créditos grátis no seu primeiro cadastro.'
    : 'Use QR Code ou telefone. No primeiro acesso, criamos seu cadastro automaticamente.';
}

async function loadSignupOffer() {
  try {
    const offer = await api('/signup');
    if (Number.isInteger(offer.trial_credits) && offer.trial_credits >= 0) {
      signupCredits = offer.trial_credits;
      renderSignupOffer();
    }
  } catch { /* The login remains available if the informational request fails. */ }
}

function showAccess() {
  if ($('roundFeedback').open) $('roundFeedback').close();
  $('accessView').hidden = false;
  $('memberView').hidden = true;
  $('logout').hidden = true;
  $('adminLink').hidden = true;
  $('serviceBadge').hidden = true;
  moveConnectionTo('loginMount');
  $('connectView').hidden = false;
  $('connectTitle').textContent = 'Entre com seu Telegram';
  renderSignupOffer();
  $('showQr').textContent = 'Entrar por QR Code';
  $('reconnect').hidden = true;
  $('signupContactChoice').hidden = false;
}

function renderLogin(state) {
  // Polling must preserve the user's choice while they type their phone number.
  if (manualPhone) {
    loginPanels('phoneForm');
    return;
  }
  const status = state.status;
  $('loginStatus').classList.toggle('error', status === 'error');
  if (status === 'qr_ready') {
    loginPanels('qrArea');
    if (typeof state.qr_image === 'string' && state.qr_image.startsWith('data:image/png;base64,')) {
      $('qrImage').src = state.qr_image;
      $('qrImage').hidden = false;
    }
    $('loginStatus').textContent = 'Confirme a conexão no aplicativo Telegram.';
  } else if (status === 'code_required') {
    loginPanels('codeForm');
    $('loginStatus').textContent = 'Digite o código recebido no Telegram.';
  } else if (status === 'password_required') {
    loginPanels('passwordForm');
    $('loginStatus').textContent = 'Digite a senha que você criou no Telegram.';
  } else if (status === 'qr_expired') {
    loginPanels('qrArea');
    $('qrImage').hidden = true;
    $('qrImage').removeAttribute('src');
    $('loginStatus').textContent = 'O QR Code expirou. Gere um novo para entrar.';
  } else if (status === 'error') {
    if (!$('passwordForm').hidden) {
      showPasswordError(state.error || 'Não foi possível confirmar a senha. Tente novamente.');
      $('loginStatus').textContent = '';
    } else $('loginStatus').textContent = state.error || 'Não foi possível entrar. Tente novamente.';
  }
  $('refreshQr').hidden = status !== 'qr_expired';
}

async function syncLogin({silent=false} = {}) {
  if (loginSyncing || current) return;
  loginSyncing = true;
  const version = authVersion;
  try {
    const result = await api('/login/state');
    if (version !== authVersion) return;
    if (!signupChoiceSaving && typeof result.contact_consent === 'boolean') $('signupMarketing').checked = result.contact_consent;
    loginAttempt = true;
    if (result.completed) {
      loginAttempt = false;
      $('qrImage').removeAttribute('src');
      $('twoFactor').value = '';
      hidePassword();
      showPasswordError('');
      $('loginCode').value = '';
      notify('');
      await sync();
    } else renderLogin(result.state);
    return result;
  } catch (error) {
    if (error.status === 401) loginAttempt = false;
    if (version === authVersion && !silent) notify(error.message);
  } finally { loginSyncing = false; }
}

async function loginCommand(kind, data = {}) {
  const starting = !loginAttempt || kind === 'qr' || kind === 'phone';
  if (starting && kind !== 'qr' && kind !== 'phone') throw new Error('Inicie o login novamente.');
  const request = {kind, data};
  if (starting) request.marketing_consent = $('signupMarketing').checked;
  await api(starting ? '/login/start' : '/login/action', {method:'POST', data:request});
  loginAttempt = true;
  $('loginStatus').textContent = 'Aguardando o Telegram…';
  for (let attempt = 0; attempt < 45; attempt++) {
    await wait(700);
    const result = await syncLogin();
    if (!result) {
      if (current) return;
      if (!loginAttempt) throw new Error('O login expirou. Entre com Telegram novamente.');
      continue;
    }
    if (result.completed) return;
    if (result.command_status === 'failed') throw new Error(result.state.error || 'Não foi possível entrar. Tente novamente.');
    if (result.command_status === 'done') return;
  }
  throw new Error('O Telegram demorou a responder. Aguarde ou inicie o login novamente.');
}

function telegramCommand(kind, data = {}) {
  return current ? command(kind, data) : loginCommand(kind, data);
}

async function sync() {
  if (syncing) return;
  syncing = true;
  const version = authVersion;
  const contactSnapshotVersion = contactVersion;
  try {
    const state = await api('/state');
    if (version !== authVersion) return;
    if (contactSnapshotVersion !== contactVersion && current?.user.id === state.user.id) state.contact_preferences = current.contact_preferences;
    current = state;
    if (new URLSearchParams(location.search).get('next') === 'painel') {
      history.replaceState(null, '', location.pathname);
      if (current.user.is_admin) {location.replace('/painel'); return;}
      notify('Sua conta não tem acesso à administração.');
    }
    $('signupContactChoice').hidden = true;
    moveConnectionTo('memberLoginMount');
    $('connectTitle').textContent = 'Conecte seu Telegram';
    $('connectLead').textContent = 'Use a mesma conta Telegram do seu cadastro para autorizar os envios.';
    $('showQr').textContent = 'Conectar por QR Code';
    $('accessView').hidden = true;
    $('memberView').hidden = false;
    $('logout').hidden = false;
    $('serviceBadge').hidden = false;
    renderState();
    maybePromptRoundFeedback();
    const connected = current.telegram.status === 'connected';
    if (connected && !wasConnected && !loadingGroups) {
      wasConnected = true;
      void loadGroups().catch((error) => notify(error.message));
    }
    if (!connected) wasConnected = false;
  } catch (error) {
    if (version !== authVersion) return;
    if (error.status === 401) {
      if (current) {
        authVersion++;
        groups = [];
        clearPrivateInputs();
        manualPhone = false;
        loginPanels('loginIdle');
      }
      current = null;
      wasConnected = false;
      showAccess();
    } else { notify(error.message); }
  } finally { syncing = false; }
}

function showPasswordError(message) {
  $('passwordError').textContent = message;
  $('passwordError').hidden = !message;
  $('twoFactor').setAttribute('aria-invalid', message ? 'true' : 'false');
}

function hidePassword() {
  $('twoFactor').type = 'password';
  $('togglePassword').textContent = 'Mostrar';
  $('togglePassword').setAttribute('aria-pressed', 'false');
}

function loginPanels(show) {
  if (show !== 'passwordForm') {
    $('twoFactor').value = '';
    hidePassword();
    showPasswordError('');
  }
  ['loginIdle','qrArea','phoneForm','codeForm','passwordForm'].forEach((id) => {$(id).hidden = id !== show;});
}

function renderContactPreferences() {
  $('contactSettings').hidden = !current.customer;
  const preference = current.contact_preferences || {consent:false, phone_available:false};
  if (contactOwner !== current.user.id) {
    contactOwner = current.user.id;
    contactDirty = false;
  }
  if (!contactDirty) $('contactMarketing').checked = preference.consent;
  const enabling = $('contactMarketing').checked;
  const needsConnection = enabling && (!current.worker_online || current.telegram.status !== 'connected');
  $('contactMarketing').disabled = busy;
  $('saveContactPrefs').disabled = busy || !contactDirty || needsConnection;
  $('contactStatus').textContent = contactDirty && needsConnection
    ? 'Conecte seu Telegram para autorizar e guardar o número. Você pode cancelar uma autorização mesmo com o serviço offline.'
    : preference.consent
      ? preference.phone_available ? 'Você autorizou o contato futuro. Seu número está guardado com criptografia.' : 'Você autorizou, mas o Telegram não informou seu número. Nenhum telefone foi guardado.'
      : 'Você não autorizou ofertas. Nenhum número está guardado para essa finalidade.';
}

function renderState() {
  if (!current) return;
  $('adminLink').hidden = !current.user.is_admin;
  const online = current.worker_online;
  const telegram = current.telegram;
  const connected = telegram.status === 'connected';
  const connectionMessage = telegram.notice || (['reconnecting', 'disconnected'].includes(telegram.status) ? telegram.error : '') || '';
  $('connectionNotice').textContent = connectionMessage;
  $('connectionNotice').hidden = !connectionMessage;
  $('connectionNotice').classList.toggle('success', connected);
  const latest = current.rounds[0];
  const active = Boolean(latest && activeStatuses.has(latest.status));
  const customer = current.customer;
  renderContactPreferences();
  $('creditPanel').hidden = !customer;
  if (customer) {
    $('customerId').value = current.user.id;
    $('creditBalance').textContent = customer.credits_available + (customer.credits_available === 1 ? ' crédito disponível' : ' créditos disponíveis');
    $('creditReserved').textContent = customer.credits_reserved ? customer.credits_reserved + ' reservado(s) para participações ou conferência' : 'Nenhum crédito reservado';
    $('creditHelp').textContent = customer.credits_available > 0 ? 'Cada envio confirmado consome 1 crédito. Cancelamentos e janelas sem envio devolvem a reserva. Simulações são gratuitas.' : 'Você ainda não possui créditos disponíveis. Informe seu ID ao responsável. Você pode simular sem gastar créditos.';
  }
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
  $('inviteSection').hidden = true;  // Management now lives in the protected /painel area.
  $('reconnect').hidden = !current.has_session || connected;
  $('showQr').disabled = busy || !online;
  $('showPhone').disabled = busy || !online;
  $('reconnect').disabled = busy || !online;
  $('refreshQr').hidden = telegram.status !== 'qr_expired';
  $('loginStatus').textContent = '';
  if (!connected) {
    if (telegram.status === 'reconnecting') {
      loginPanels('loginIdle');
      $('loginStatus').textContent = 'Reconectando ao Telegram. O preparo anterior não será retomado.';
    } else if (manualPhone) loginPanels('phoneForm');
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
    else if (telegram.status === 'wrong_account') {
      loginPanels('loginIdle');
      $('loginStatus').textContent = 'Conecte a mesma conta Telegram usada para entrar no painel.';
    } else if (telegram.status === 'service_offline') {
      loginPanels('loginIdle');
      $('loginStatus').textContent = 'O serviço de envio está offline. Aguarde para conectar ou preparar uma mensagem.';
    }
  } else {
    manualPhone = false;
    $('qrImage').removeAttribute('src');
    $('twoFactor').value = '';
    hidePassword();
    showPasswordError('');
    $('loginCode').value = '';
    renderRound(latest, active);
  }
  renderHistory();
}

function renderPrepareAvailability(active) {
  const simulation = $('simulate').checked;
  const noCredits = !simulation && current.customer && current.customer.credits_available < 1;
  const hasGroups = groups.some((group) => group.can_arm);
  $('armButton').disabled = Boolean(busy || active || !current.worker_online || !hasGroups || noCredits);
  let reason;
  if (busy) reason = 'Aguarde a solicitação atual terminar.';
  else if (active) reason = 'Você já tem uma participação preparada. Cancele antes de preparar outra.';
  else if (!current.worker_online) reason = 'O serviço de envio está offline. Aguarde a reconexão.';
  else if (!hasGroups) reason = 'Atualize seus grupos para escolher um grupo disponível.';
  else if (noCredits) reason = 'Sem créditos disponíveis para envio real. Solicite uma recarga usando seu ID de cliente. Simular é gratuito.';
  else if (simulation) reason = 'Simulação gratuita: nenhuma mensagem será enviada.';
  else reason = 'Ao preparar, 1 crédito será reservado. Ele será consumido quando o Telegram confirmar o envio.';
  $('prepareHint').textContent = reason;
  $('prepareHint').classList.toggle('needs-credits', Boolean(noCredits && !active));
  $('armButton').querySelector('span').textContent = active ? 'Envio preparado' : noCredits ? 'Créditos insuficientes' : simulation ? 'Preparar simulação' : 'Preparar envio';
}

function brasiliaTime(epoch) {
  return new Date(epoch * 1000).toLocaleString('pt-BR', {timeZone:'America/Sao_Paulo', day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'});
}

function scheduleValue() {
  const value = $('scheduledFor').value;
  // The input is labelled Brasilia. Never interpret it as the computer's own time zone.
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$/.test(value)) return null;
  return Date.parse(value + '-03:00') / 1000;
}

function renderScheduleFields() {
  const scheduled = $('deliveryMode').value === 'scheduled';
  $('scheduleFields').hidden = !scheduled;
  $('eventFields').hidden = scheduled;
  $('scheduledFor').required = scheduled;
  const target = scheduleValue();
  $('scheduleWindow').textContent = scheduled && Number.isFinite(target) && target !== null
    ? 'Janela: ' + brasiliaTime(target - 10) + ' até ' + brasiliaTime(target + 120) + ' (Brasília). Até 10.000 tentativas, sem intervalo adicional. Uma participação custa 1 crédito; simular é gratuito.'
    : 'Informe a data e o horário de Brasília. Na simulação, apenas conferimos o grupo no horário; nenhuma mensagem é enviada.';
}

function renderRound(round, active) {
  renderScheduleFields();
  $('roundFootnote').textContent = round?.scheduled_for || $('deliveryMode').value === 'scheduled'
    ? 'O agendamento roda no servidor. Para na primeira confirmação, no fim da janela ou se houver uma pausa do Telegram. Não é retomado após uma desconexão.'
    : 'Se o grupo estiver aberto ao preparar, o envio aguardará um novo bloqueio e uma nova liberação.';
  $('prepareForm').querySelectorAll('input,textarea,select').forEach((input) => {input.disabled = busy || active;});
  renderPrepareAvailability(active);
  $('refreshGroups').disabled = busy || active;
  $('stopButton').hidden = !active;
  $('stopButton').disabled = busy || !current.worker_online;
  const panel = $('roundStatus').closest('.live-state');
  panel.classList.toggle('active', active);
  panel.classList.toggle('confirmed', Boolean(round && round.status === 'confirmed'));
  $('expires').hidden = !active;
  $('latestFeedback').hidden = !(round?.send && round.status === 'confirmed' && round.position == null);
  if (!round) {
    $('roundStatus').textContent = 'Tudo pronto para começar';
    $('roundExplanation').textContent = 'Escolha o grupo e prepare uma mensagem. Depois de confirmar o preparo, você pode fechar esta página.';
    updatePreview();
    return;
  }
  $('roundStatus').textContent = statusNames[round.status] || 'Confira o estado do envio';
  const explanations = {
    waiting_schedule:round.send ? 'O servidor está aguardando a janela agendada. As tentativas serão sequenciais; o primeiro envio aceito encerra o preparo.' : 'O servidor vai conferir o grupo no horário combinado, sem enviar mensagens.',
    rate_limited:'O Telegram pediu uma pausa. Este preparo terminou e nenhuma tentativa adicional será feita.',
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
  $('roundExplanation').textContent = round.error || (round.scheduled_for && round.status === 'simulated' ? 'O grupo foi conferido no horário combinado. Nenhuma mensagem foi enviada.' : explanations[round.status]) || '';
  if (active) {
    $('expires').textContent = round.scheduled_for ? 'Abertura: ' + brasiliaTime(round.scheduled_for) + ' · fim das tentativas: ' + brasiliaTime(round.expires_at) + ' (Brasília) · ' + round.group_name : 'Aguardando até ' + new Date(round.expires_at * 1000).toLocaleTimeString('pt-BR', {hour:'2-digit',minute:'2-digit'}) + ' · ' + round.group_name;
    $('messagePreview').textContent = round.message;
  } else updatePreview();

}

function updatePreview() {
  const value = $('message').value;
  $('charCount').textContent = value.length + ' / 4096';
  const active = current && current.rounds[0] && activeStatuses.has(current.rounds[0].status);
  if (!active) $('messagePreview').textContent = value || 'Sua mensagem aparecerá aqui.';
}

let feedbackRound = null;
let feedbackSaving = false;
const promptedFeedback = new Map();

function maybePromptRoundFeedback() {
  if (document.hidden || busy || feedbackSaving || $('roundFeedback').open) return;
  const round = current?.rounds.find(item => item.send);
  if (!round || round.status !== 'confirmed' || round.position != null) return;

  const userId = current.user.id;
  const key = 'queuebot:feedback-prompt:' + userId;
  if (promptedFeedback.get(userId) === round.id) return;
  try {
    if (localStorage.getItem(key) === round.id) return;
  } catch { /* The in-memory record still prevents repeat prompts. */ }

  openRoundFeedback(round, true);
  promptedFeedback.set(userId, round.id);
  try { localStorage.setItem(key, round.id); } catch { /* Storage may be unavailable. */ }
}

$('latestFeedback').addEventListener('click', () => {
  const round = current?.rounds[0];
  if (round?.send && round.status === 'confirmed') openRoundFeedback(round);
});

function openRoundFeedback(round, confirmedNow = false) {
  if ($('roundFeedback').open || feedbackSaving) return;
  feedbackRound = round.id;
  $('feedbackTitle').textContent = confirmedNow ? 'Mensagem enviada!' : 'Como foi sua participação?';
  $('feedbackCancel').textContent = round.position == null ? 'Fechar sem responder' : 'Cancelar';
  $('feedbackGroup').textContent = round.group_name + (round.scheduled_for ? ' · ' + brasiliaTime(round.scheduled_for) : '');
  $('feedbackPosition').value = round.position ?? '';
  $('feedbackGroupSize').value = round.group_size ?? '';
  $('feedbackError').hidden = true;
  $('roundFeedback').showModal();
  $('feedbackTitle').focus();
}

$('feedbackCancel').addEventListener('click', () => $('roundFeedback').close());
$('roundFeedback').addEventListener('cancel', event => {
  if (feedbackSaving) event.preventDefault();
});
$('feedbackForm').addEventListener('submit', async event => {
  event.preventDefault();
  if (feedbackSaving) return;
  const id = feedbackRound;
  const version = authVersion;
  const position = $('feedbackPosition').valueAsNumber;
  const groupSize = $('feedbackGroupSize').valueAsNumber;
  const errorBox = $('feedbackError');
  errorBox.hidden = true;
  feedbackSaving = true;
  $('feedbackSave').disabled = $('feedbackCancel').disabled = true;
  try {
    await api('/rounds/' + encodeURIComponent(id) + '/feedback', {
      method:'POST', data:{position, group_size:Number.isNaN(groupSize) ? null : groupSize}
    });
    if (version !== authVersion) return;
    const round = current?.rounds.find(item => item.id === id);
    if (round) {
      round.position = position;
      round.group_size = Number.isNaN(groupSize) ? null : groupSize;
      $('latestFeedback').hidden = true;
      renderHistory();
    }
    $('roundFeedback').close();
    $('historyBody').querySelector('[data-feedback-id="' + CSS.escape(id) + '"]')?.focus();
    notify('Resultado salvo.', true);
  } catch (error) {
    if (version !== authVersion) return;
    errorBox.textContent = error.message;
    errorBox.hidden = false;
  } finally {
    feedbackSaving = false;
    $('feedbackSave').disabled = $('feedbackCancel').disabled = false;
  }
});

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
    if (round.scheduled_for) {
      const detail = document.createElement('small');
      detail.textContent = 'Agendado: ' + brasiliaTime(round.scheduled_for) + ' (Brasília) · ' + (round.attempt_count || 0) + ' tentativa(s) · ' + (round.refusal_count || 0) + ' recusa(s) por grupo fechado';
      result.append(detail);
    }
    const latency = document.createElement('td');
    latency.textContent = round.event_to_send_ms == null ? '—' : new Intl.NumberFormat('pt-BR', {maximumFractionDigits:2}).format(round.event_to_send_ms) + ' ms';
    if (round.error) {
      const note = document.createElement('small');
      note.textContent = round.error;
      result.append(note);
    }
    if (round.send && round.status === 'confirmed') {
      const report = document.createElement('button');
      report.type = 'button';
      report.className = 'text-button round-feedback-button';
      report.dataset.feedbackId = round.id;
      report.textContent = round.position == null ? 'Informar posição na fila' : 'Editar posição (' + round.position + 'º)';
      report.addEventListener('click', () => openRoundFeedback(round));
      result.append(report);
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
    const version = authVersion;
    const owner = current?.user.id;
    const result = await command('groups');
    if (version !== authVersion || current?.user.id !== owner) return;
    const previous = $('group').value;
    const nextGroups = result.groups || [];
    const changed = JSON.stringify(groups) !== JSON.stringify(nextGroups);
    groups = nextGroups;
    const options = [new Option(groups.length ? 'Selecione um grupo' : 'Nenhum grupo compatível encontrado', '')];
    for (const group of groups) {
      const option = new Option(group.name + (group.can_arm ? '' : ' · conta administradora'), String(group.id));
      option.disabled = !group.can_arm;
      options.push(option);
    }
    if (changed || $('group').options.length === 1) {
      $('group').replaceChildren(...options);
      if (groups.some((group) => String(group.id) === previous && group.can_arm)) $('group').value = previous;
    }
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
    name.textContent = user.name + (user.is_admin ? ' · administrador' : user.disabled ? ' · revogado' : ' · ativo') + (user.telegram_id ? ' · @' + (user.username || 'sem username') + ' · ' + user.credits_available + ' créditos · ID: ' + user.id : '');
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

$('signupMarketing').addEventListener('change', async () => {
  if (current || !loginAttempt || signupChoiceSaving) return;
  signupChoiceSaving = true;
  $('signupMarketing').disabled = true;
  try {
    await api('/login/contact-choice', {method:'POST', data:{consent:$('signupMarketing').checked}});
  } catch (error) {
    notify(error.message || 'Não foi possível alterar a preferência. Confira no painel após entrar.');
  } finally {
    signupChoiceSaving = false;
    $('signupMarketing').disabled = false;
    await syncLogin({silent:true});
  }
});
$('contactMarketing').addEventListener('change', () => {
  contactDirty = true;
  if (current) renderContactPreferences();
});
$('contactForm').addEventListener('submit', (event) => {
  event.preventDefault();
  if (!current || !contactDirty) return;
  const consent = $('contactMarketing').checked;
  void action(async () => {
    const result = consent
      ? await command('contact', {consent:true})
      : await api('/contact-preferences', {method:'POST', data:{consent:false}});
    contactVersion++;
    current.contact_preferences = result.contact_preferences;
    contactDirty = false;
    renderContactPreferences();
    notify(consent ? 'Autorização registrada. Nenhuma oferta será enviada agora.' : 'Autorização cancelada. O número foi removido da base de contatos.', true);
  });
});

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
  authVersion++;
  clearPrivateInputs();
  current = null;
  groups = [];
  $('message').value = '';
  $('customerId').value = '';
  loginAttempt = false;
  manualPhone = false;
  loginPanels('loginIdle');
  await sync();
}));
$('showQr').addEventListener('click', () => action(async () => {manualPhone = false;await telegramCommand('qr');}));
$('refreshQr').addEventListener('click', () => action(async () => {manualPhone = false;await telegramCommand('qr');}));
$('showPhone').addEventListener('click', () => {manualPhone = true;loginPanels('phoneForm');$('loginStatus').textContent = '';$('phone').focus();});
$('phoneForm').addEventListener('submit', (event) => {
  event.preventDefault();
  void action(async () => {manualPhone = false;await telegramCommand('phone', {phone:$('phone').value.replace(/[\s()\-]/g, '')});await sync();});
});
$('codeForm').addEventListener('submit', (event) => {
  event.preventDefault();
  const code = $('loginCode').value.trim();
  $('loginCode').value = '';
  void action(async () => {await telegramCommand('code', {code});});
});
$('passwordForm').addEventListener('submit', (event) => {
  event.preventDefault();
  const password = $('twoFactor').value;
  void action(async () => {
    showPasswordError('');
    try {
      await telegramCommand('password', {password});
      $('twoFactor').value = '';
      hidePassword();
    } catch (error) {
      showPasswordError(error.message || 'Não foi possível confirmar a senha. Tente novamente.');
      $('twoFactor').focus({preventScroll:true});
      error.inline = true;
      throw error;
    }
  });
});
$('togglePassword').addEventListener('click', () => {
  const start = $('twoFactor').selectionStart;
  const end = $('twoFactor').selectionEnd;
  const visible = $('twoFactor').type === 'password';
  $('twoFactor').type = visible ? 'text' : 'password';
  $('togglePassword').textContent = visible ? 'Ocultar' : 'Mostrar';
  $('togglePassword').setAttribute('aria-pressed', String(visible));
  $('twoFactor').focus({preventScroll:true});
  if (start !== null && end !== null) $('twoFactor').setSelectionRange(start, end);
});
$('reconnect').addEventListener('click', () => action(async () => {await command('reconnect');}));
$('refreshGroups').addEventListener('click', () => action(loadGroups));
$('refreshHistory').addEventListener('click', () => action(sync));
$('message').addEventListener('input', updatePreview);
$('deliveryMode').addEventListener('change', renderScheduleFields);
$('scheduledFor').addEventListener('input', renderScheduleFields);
$('prepareForm').addEventListener('submit', (event) => {
  event.preventDefault();
  void action(async () => {
    const groupId = Number($('group').value);
    if (!groups.some((group) => group.id === groupId && group.can_arm)) throw new Error('Escolha um grupo disponível na lista.');
    const simulation = $('simulate').checked;
    const mode = $('deliveryMode').value === 'scheduled' ? 'scheduled' : 'event';
    const scheduledFor = mode === 'scheduled' ? $('scheduledFor').value : null;
    if (mode === 'scheduled') {
      const target = scheduleValue();
      const now = Date.now() / 1000;
      if (target === null || !Number.isFinite(target) || target <= now || target > now + 86400) throw new Error('Escolha uma abertura futura, nas próximas 24 horas (Brasília).');
      if (!simulation && !confirm('Preparar tentativas de ' + brasiliaTime(target - 10) + ' até ' + brasiliaTime(target + 120) + ' (Brasília)?\nSe o grupo já estiver aberto, o envio poderá acontecer antes do horário. O preparo custa 1 crédito quando confirmado.')) return;
    }
    await command('arm', {group_id:groupId, message:$('message').value, seconds:Number($('duration').value), send:!simulation, mode, scheduled_for:scheduledFor});
    notify(simulation ? 'Simulação preparada. Nenhuma mensagem será enviada.' : 'Envio preparado. Você pode fechar esta página; o serviço continuará aguardando.', true);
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
$('simulate').addEventListener('change', () => {if (current) renderState();});
$('copyCustomerId').addEventListener('click', () => action(async () => {
  try { await navigator.clipboard.writeText(current.user.id); notify('ID de cliente copiado.', true); }
  catch { $('customerId').focus(); $('customerId').select(); notify('Selecione e copie seu ID de cliente.'); }
}));

async function boot() {
  void loadSignupOffer();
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
  if (!current) await syncLogin({silent:true});
  setInterval(() => {if (!document.hidden && !busy) {if (current) void sync(); else if (loginAttempt) void syncLogin();}}, 2000);
  document.addEventListener('visibilitychange', () => {if (!document.hidden) {if (current) void sync(); else if (loginAttempt) void syncLogin();}});
}
void boot();
