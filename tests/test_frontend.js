'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function loginPage() {
  const nodes = new Map();
  const storage = new Map();
  const document = {activeElement:null, getElementById: node, querySelectorAll: () => [],
    createDocumentFragment: () => ({append() {}})};
  function node(id) {
    if (!nodes.has(id)) nodes.set(id, {
      hidden: true, value: '', type: 'password', textContent: '', handlers: {}, attributes: {}, children: {}, options: [], selectionStart:0, selectionEnd:0, moves:0, replacements:0,
      classList: {toggle() {}},
      addEventListener(event, fn) {this.handlers[event] = fn;},
      focus() {document.activeElement = this;},
      showModal() {this.open = true; this.opens = (this.opens || 0) + 1;},
      close() {this.open = false;},
      setSelectionRange(start,end) {this.selectionStart = start; this.selectionEnd = end;},
      append(child) {child.parentElement = this; child.moves++; document.activeElement = null;},
      replaceChildren(...items) {this.options = items; this.replacements++;},
      querySelectorAll() {return [];},
      closest() {return node("live-state");},
      removeAttribute(name) {delete this.attributes[name];},
      setAttribute(name, value) {this.attributes[name] = value;},
      querySelector(selector) {return this.children[selector] ||= {textContent:''};},
    });
    return nodes.get(id);
  }
  const context = vm.createContext({
    document,
    localStorage:{getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value)},
    Option: class {constructor(text,value) {this.text=text; this.value=value;}},
    setTimeout, clearTimeout, URLSearchParams, location:{search:'',pathname:'/'}, history:{replaceState() {}},
  });
  const source = fs.readFileSync(path.join(__dirname, '../public/assets/app.js'), 'utf8');
  vm.runInContext(source.replace('void boot();', ''), context);
  return {node, document, run: (code) => vm.runInContext(code, context)};
}

test('switching to phone survives repeated QR status updates without losing typed input', () => {
  const page = loginPage();
  page.run("renderLogin({status:'qr_ready', qr_image:'data:image/png;base64,test'})");
  assert.equal(page.node('qrArea').hidden, false);
  page.node('showPhone').handlers.click();
  page.node('phone').value = '+55 31 99999-9999';
  for (const status of ['qr_ready', 'qr_expired', 'password_required']) {
    page.run(`renderLogin({status:'${status}'})`);
    assert.equal(page.node('phoneForm').hidden, false);
    assert.equal(page.node('qrArea').hidden, true);
    assert.equal(page.node('phone').value, '+55 31 99999-9999');
  }
});

test('submitting phone releases the form so polling can show the confirmation code', async () => {
  const page = loginPage();
  page.node('showPhone').handlers.click();
  page.node('phone').value = '+55 (31) 99999-9999';
  page.run(`telegramCommand = async (kind, data) => {
    if (kind !== 'phone' || data.phone !== '+5531999999999') throw new Error('Wrong request');
    if (manualPhone) throw new Error('Phone editing still blocks the next step');
    renderLogin({status:'code_required'});
  }; sync = async () => {};`);
  page.node('phoneForm').handlers.submit({preventDefault() {}});
  await new Promise(setImmediate);
  assert.equal(page.node('codeForm').hidden, false);
  assert.equal(page.node('phoneForm').hidden, true);
  assert.equal(page.node('notice').textContent, '');
});

test('choosing QR again clears the phone selection', async () => {
  const page = loginPage();
  page.node('showPhone').handlers.click();
  page.run("telegramCommand = async () => renderLogin({status:'qr_ready', qr_image:'data:image/png;base64,test'});");
  await page.node('showQr').handlers.click();
  assert.equal(page.node('qrArea').hidden, false);
  assert.equal(page.node('phoneForm').hidden, true);
});


test('password failure is inline, marks the field and preserves input for correction', async () => {
  const page = loginPage();
  page.run("loginPanels('passwordForm'); telegramCommand = async () => {throw new Error('Senha de duas etapas incorreta. Tente novamente.');};");
  page.node('twoFactor').value = 'test-only-password';
  page.node('passwordForm').handlers.submit({preventDefault() {}});
  await new Promise(setImmediate);
  assert.equal(page.node('passwordError').hidden, false);
  assert.match(page.node('passwordError').textContent, /Senha de duas etapas incorreta/);
  assert.equal(page.node('twoFactor').attributes['aria-invalid'], 'true');
  assert.equal(page.node('twoFactor').value, 'test-only-password');
  assert.equal(page.node('notice').textContent, '');
});

test('password visibility toggle preserves value and resets when leaving the form', () => {
  const page = loginPage();
  page.run("loginPanels('passwordForm')");
  page.node('twoFactor').value = 'test-only-password';
  page.node('togglePassword').handlers.click();
  assert.equal(page.node('twoFactor').type, 'text');
  assert.equal(page.node('togglePassword').attributes['aria-pressed'], 'true');
  assert.equal(page.node('togglePassword').textContent, 'Ocultar');
  page.node('togglePassword').handlers.click();
  assert.equal(page.node('twoFactor').type, 'password');
  assert.equal(page.node('twoFactor').value, 'test-only-password');
  page.run("loginPanels('phoneForm')");
  assert.equal(page.node('twoFactor').value, '');
  assert.equal(page.node('togglePassword').attributes['aria-pressed'], 'false');
});

test('zero credits explains the real-send block while free simulation stays available', () => {
  const page = loginPage();
  page.run("current = {worker_online:true, customer:{credits_available:0}}; groups = [{can_arm:true}];");
  page.node('simulate').checked = false;
  page.run('renderPrepareAvailability(false)');
  assert.equal(page.node('armButton').disabled, true);
  assert.match(page.node('prepareHint').textContent, /Sem créditos disponíveis/);
  assert.equal(page.node('armButton').querySelector('span').textContent, 'Créditos insuficientes');
  page.node('simulate').checked = true;
  page.run('renderPrepareAvailability(false)');
  assert.equal(page.node('armButton').disabled, false);
  assert.equal(page.node('armButton').querySelector('span').textContent, 'Preparar simulação');
  page.node('simulate').checked = false;
  page.run('current.customer.credits_available = 2; renderPrepareAvailability(false)');
  assert.equal(page.node('armButton').disabled, false);
  assert.match(page.node('prepareHint').textContent, /1 crédito será reservado/);
});


function memberState(status) {
  return {worker_online:true, telegram:{status}, user:{id:'customer-1',name:'Ana',is_admin:false},
    customer:{credits_available:2,credits_reserved:0}, has_session:true, rounds:[]};
}

test('repeated authenticated polling keeps focus, text and caret in every login input', async () => {
  for (const [status, input] of [['password_required','twoFactor'],['code_required','loginCode'],['disconnected','phone']]) {
    const page = loginPage();
    page.run(`api = async () => (${JSON.stringify(memberState(status))}); manualPhone = ${input === 'phone'};`);
    await page.run('sync()');
    page.node(input).value = 'typed-test-input';
    page.node(input).selectionStart = 3;
    page.node(input).selectionEnd = 3;
    page.node(input).focus();
    const moves = page.node('connectView').moves;
    await page.run('sync()');
    await page.run('sync()');
    assert.equal(page.node('connectView').moves,moves);
    assert.equal(page.document.activeElement,page.node(input));
    assert.equal(page.node(input).value,'typed-test-input');
    assert.equal(page.node(input).selectionStart,3);
  }
});

test('polling preserves draft message, selected group, duration and simulation choice', async () => {
  const page = loginPage();
  page.run(`api = async () => (${JSON.stringify(memberState('connected'))}); wasConnected = true; groups = [{id:-1001,can_arm:true}];`);
  await page.run('sync()');
  page.node('message').value = 'Minha mensagem em edicao';
  page.node('group').value = '-1001';
  page.node('duration').value = '7200';
  page.node('simulate').checked = true;
  page.node('message').focus();
  await page.run('sync()');
  await page.run('sync()');
  assert.equal(page.document.activeElement,page.node('message'));
  assert.equal(page.node('message').value,'Minha mensagem em edicao');
  assert.equal(page.node('group').value,'-1001');
  assert.equal(page.node('duration').value,'7200');
  assert.equal(page.node('simulate').checked,true);
});

test('a response from before logout cannot restore the previous customer', async () => {
  const page = loginPage();
  page.run('var pending; api = () => new Promise(resolve => {pending = resolve;});');
  const syncing = page.run('sync()');
  page.run(`authVersion++; current = null; pending(${JSON.stringify(memberState('connected'))});`);
  await syncing;
  assert.equal(page.run('current'),null);
  assert.equal(page.node('connectView').moves,0);
});

test('refresh groups preserves a selection changed while the request was pending', async () => {
  const page = loginPage();
  page.run(`current = ${JSON.stringify(memberState('connected'))}; command = async () => {
    $('group').value = '-1002';
    return {groups:[{id:-1001,name:'Grupo A',can_arm:true},{id:-1002,name:'Grupo B',can_arm:true}]};
  };`);
  page.node('group').value = '-1001';
  await page.run('loadGroups()');
  assert.equal(page.node('group').value,'-1002');
});

test('unchanged group options are not replaced while the user is selecting', async () => {
  const page = loginPage();
  page.run(`current = ${JSON.stringify(memberState('connected'))};
    groups = [{id:-1001,name:'Grupo A',can_arm:true}]; command = async () => ({groups});`);
  page.node('group').options = [{value:''},{value:'-1001'}];
  await page.run('loadGroups()');
  assert.equal(page.node('group').replacements,0);
});

test('show password returns focus and preserves the insertion point', () => {
  const page = loginPage();
  page.node('twoFactor').value = 'test-only-password';
  page.node('twoFactor').selectionStart = 4;
  page.node('twoFactor').selectionEnd = 4;
  page.node('togglePassword').handlers.click();
  assert.equal(page.document.activeElement,page.node('twoFactor'));
  assert.equal(page.node('twoFactor').selectionStart,4);
  assert.equal(page.node('twoFactor').value,'test-only-password');
});

test('busy state locks preparation inputs and restores server restrictions afterwards', () => {
  const page = loginPage();
  page.run(`current = ${JSON.stringify(memberState('connected'))}; current.worker_online = false;`);
  page.run('lockUI(true); lockUI(false)');
  assert.equal(page.node('showQr').disabled,true);
  assert.equal(page.node('armButton').disabled,true);
  assert.match(page.node('prepareHint').textContent,/offline/);
});


test('signup offer reflects the campaign and supports disabling it', () => {
  const page = loginPage();
  page.run('signupCredits = 15; renderSignupOffer();');
  assert.match(page.node('signupOffer').textContent, /15 créditos grátis no primeiro cadastro/);
  assert.match(page.node('connectLead').textContent, /15 créditos grátis/);
  page.run('signupCredits = 0; renderSignupOffer();');
  assert.doesNotMatch(page.node('signupOffer').textContent, /15 créditos/);
  assert.match(page.node('signupOffer').textContent, /Cadastro gratuito/);
});


test('contact checkbox draft survives state polling and withdrawal stays available offline', () => {
  const page=loginPage();
  page.run(`current = ${JSON.stringify(memberState('connected'))}; current.contact_preferences={consent:true,phone_available:true}; renderContactPreferences();`);
  assert.equal(page.node('contactMarketing').checked,true);
  page.node('contactMarketing').checked=false;
  page.node('contactMarketing').handlers.change();
  page.run("current.worker_online=false; current.telegram.status='service_offline'; renderContactPreferences();");
  assert.equal(page.node('contactMarketing').checked,false);
  assert.equal(page.node('saveContactPrefs').disabled,false);
  page.node('contactMarketing').checked=true;
  page.node('contactMarketing').handlers.change();
  assert.equal(page.node('saveContactPrefs').disabled,true);
  assert.match(page.node('contactStatus').textContent,/Conecte seu Telegram/);
});

test('withdrawing contact clears the stored preference without waiting for Telegram', async () => {
  const page=loginPage();
  page.run(`current = ${JSON.stringify(memberState('connected'))}; current.contact_preferences={consent:true,phone_available:true}; renderContactPreferences();
    api = async (route, options) => {
      if (route !== '/contact-preferences' || options.data.consent !== false) throw new Error('Wrong route');
      return {contact_preferences:{consent:false,phone_available:false}};
    };`);
  page.node('contactMarketing').checked=false;
  page.node('contactMarketing').handlers.change();
  page.node('contactForm').handlers.submit({preventDefault() {}});
  await new Promise(setImmediate);
  assert.equal(page.node('contactMarketing').checked,false);
  assert.match(page.node('notice').textContent,/Autorização cancelada/);
  assert.equal(page.run('current.contact_preferences.phone_available'),false);
});


test('administration link is visible only for administrator accounts', () => {
  const page=loginPage();
  page.run(`current=${JSON.stringify(memberState('disconnected'))}; renderState();`);
  assert.equal(page.node('adminLink').hidden,true);
  page.run('current.user.is_admin=true; renderState();');
  assert.equal(page.node('adminLink').hidden,false);
  page.run('showAccess();');
  assert.equal(page.node('adminLink').hidden,true);
});

test('connection recovery hides preparation and explains that previous sends are not rearmed', () => {
  const page=loginPage();
  page.run(`current=${JSON.stringify(memberState('reconnecting'))}; current.telegram.error='A conexão caiu. Tentando reconectar (1/3).'; renderState();`);
  assert.equal(page.node('prepare').hidden,true);
  assert.equal(page.node('connectionNotice').hidden,false);
  assert.match(page.node('connectionNotice').textContent,/Tentando reconectar/);
  assert.match(page.node('loginStatus').textContent,/não será retomado/);
  page.run("current.telegram={status:'connected',name:'Teste',notice:'Conexão restabelecida. O preparo anterior não foi retomado.'}; renderState();");
  assert.equal(page.node('prepare').hidden,false);
  assert.match(page.node('connectionNotice').textContent,/não foi retomado/);
  page.run("current.telegram={status:'disconnected',error:'Use Retomar conexão.'}; renderState();");
  assert.equal(page.node('prepare').hidden,true);
  assert.match(page.node('connectionNotice').textContent,/Retomar conexão/);
});


test('scheduled time is Brasilia and survives repeated polling with focus intact', () => {
  const page = loginPage();
  page.run(`current = ${JSON.stringify(memberState('connected'))}; groups = [{id:-100123,can_arm:true}];`);
  page.node('deliveryMode').value = 'scheduled';
  page.node('scheduledFor').value = '2026-12-09T20:00:00';
  page.node('scheduledFor').focus();
  for (let i = 0; i < 4; i++) page.run('renderState()');
  assert.equal(page.document.activeElement, page.node('scheduledFor'));
  assert.equal(page.node('scheduledFor').value, '2026-12-09T20:00:00');
  assert.equal(page.node('scheduleFields').hidden, false);
  assert.equal(page.node('eventFields').hidden, true);
  assert.equal(page.node('scheduledFor').required, true);
  assert.equal(page.run('scheduleValue()'), Date.parse('2026-12-09T23:00:00Z') / 1000);
  assert.match(page.node('scheduleWindow').textContent, /19:59:50/);
  assert.match(page.node('scheduleWindow').textContent, /20:02:00/);
  page.node('deliveryMode').value = 'event';
  page.node('deliveryMode').handlers.change();
  assert.equal(page.node('scheduledFor').required, false);
  assert.equal(page.node('scheduleFields').hidden, true);
});

test('active server schedule locks preparation and can be cancelled', () => {
  const page = loginPage();
  page.run(`current = ${JSON.stringify(memberState('connected'))}; groups = [{id:-100123,can_arm:true}];
    current.rounds = [{status:'waiting_schedule', send:true, scheduled_for:1796857200, expires_at:1796857320, group_name:'Controlled test',message:'Test'}];
    renderHistory = () => {}; renderState();`);
  assert.equal(page.node('armButton').disabled, true);
  assert.equal(page.node('stopButton').hidden, false);
  assert.equal(page.node('roundStatus').textContent, 'Horário agendado');
  assert.match(page.node('expires').textContent, /Brasília/);
});

test('confirmed real send prompts once and stays editable after dismissal', () => {
  const page = loginPage();
  page.run(`current = {user:{id:'customer'}, rounds:[
    {id:'round',send:true,status:'waiting_schedule',position:null,group_name:'Testes'}
  ]}; maybePromptRoundFeedback();`);
  const dialog = page.node('roundFeedback');
  assert.equal(dialog.open, undefined);
  page.run("current.rounds[0].status = 'confirmed'; maybePromptRoundFeedback();");
  assert.equal(dialog.open, true);
  assert.equal(page.node('feedbackTitle').textContent, 'Mensagem enviada!');
  assert.equal(page.node('feedbackCancel').textContent, 'Fechar sem responder');
  page.node('feedbackPosition').value = 31;
  page.run("maybePromptRoundFeedback();");
  assert.equal(page.node('feedbackPosition').value, 31);
  page.node('feedbackCancel').handlers.click();
  page.run("promptedFeedback.clear(); maybePromptRoundFeedback();");
  assert.equal(dialog.open, false);
  assert.equal(dialog.opens, 1);
  page.node('latestFeedback').handlers.click();
  assert.equal(dialog.open, true);
  assert.equal(dialog.opens, 2);
});

test('automatic feedback waits for a visible page and skips simulated and reported sends', () => {
  const page = loginPage();
  page.run(`current = {user:{id:'customer'}, rounds:[
    {id:'simulation',send:false,status:'simulated',group_name:'Testes'},
    {id:'reported',send:true,status:'confirmed',position:3,group_name:'Testes'}
  ]}; maybePromptRoundFeedback();`);
  const dialog = page.node('roundFeedback');
  assert.equal(dialog.open, undefined);
  page.document.hidden = true;
  page.run("current.rounds[1].position = null; maybePromptRoundFeedback();");
  assert.equal(dialog.open, undefined);
  page.document.hidden = false;
  page.run("maybePromptRoundFeedback();");
  assert.equal(dialog.open, true);
});
