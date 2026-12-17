'use strict';
const $ = id => document.getElementById(id);
const labels = {overview:'Visão geral',customers:'Clientes',rounds:'Participações',review:'Conferência',credits:'Créditos',audit:'Auditoria'};
const statuses={waiting_schedule:'Horário agendado',rate_limited:'Pausa do Telegram',reserved:'Preparando',waiting_open:'Aguardando abertura',waiting_block:'Aguardando bloqueio',confirmed:'Enviado',simulated:'Simulação concluída',expired:'Tempo encerrado',cancelled:'Cancelado',disconnected:'Conexão perdida',interrupted:'Interrompido',uncertain:'Resultado incerto',failed:'Falha'};
const kinds={grant:'Recarga manual',welcome:'Boas-vindas',reserve:'Reserva',consumed:'Consumido',released:'Devolvido',review:'Em conferência'};
const creditStates={reserved:'Reservado',review:'Conferir reserva',consumed:'Consumido',released:'Devolvido'};
const state={view:'overview',start:'',end:'',page:1,size:20,total:0,q:'',status:'all',extra:'all',order:'newest',newOnly:false};
let pageVersion=0, detailVersion=0, loading=0, operation=null, operationBusy=false, latestOverview=null;
const nf=new Intl.NumberFormat('pt-BR');
const number=value=>value==null?'—':nf.format(value);
const ms=value=>value==null?'Sem amostra':new Intl.NumberFormat('pt-BR',{maximumFractionDigits:2}).format(value)+' ms';
function dateTime(value){if(!value)return '—';const d=new Date(typeof value==='number'?value*1000:value);return Number.isNaN(d.valueOf())?'—':d.toLocaleString('pt-BR',{timeZone:'America/Sao_Paulo',day:'2-digit',month:'2-digit',year:'numeric',hour:'2-digit',minute:'2-digit'});}
function dayLabel(value){return value.slice(8,10)+'/'+value.slice(5,7);}
function el(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=String(text);if(cls)n.className=cls;return n;}
function notice(text,success=false){$('adminNotice').textContent=text;$('adminNotice').hidden=!text;$('adminNotice').classList.toggle('success',success);}
function pending(delta){loading+=delta;$('loadingAdmin').hidden=loading<=0;$('refreshAdmin').disabled=loading>0;}
function denied(){const box=el('main',null,'admin-denied');box.append(el('h1','Acesso restrito'),el('p','Sua conta não tem permissão para acessar a administração.'));const link=el('a','Voltar ao painel');link.href='/';box.append(link);document.body.replaceChildren(box);}
async function api(path,{method='GET',data}={}){
  const controller=new AbortController();const timer=setTimeout(()=>controller.abort(),20000);
  try{
    const r=await fetch('/api/admin'+path,{method,credentials:'same-origin',cache:'no-store',signal:controller.signal,headers:{'Content-Type':'application/json','X-Queuebot-Action':'1'},body:data===undefined?undefined:JSON.stringify(data)});
    const body=await r.json().catch(()=>({}));
    if(r.status===401){location.replace('/?next=painel');throw new Error('Entre novamente para continuar.');}
    if(r.status===403){location.replace('/painel');throw new Error('Acesso administrativo não autorizado.');}
    if(!r.ok)throw new Error(typeof body.detail==='string'?body.detail:'Não foi possível consultar. Tente novamente.');
    return body;
  }catch(error){if(error.name==='AbortError')throw new Error('A resposta demorou. Se fez uma alteração, mantenha a mesma referência e confira o histórico antes de repetir.');throw error;}
  finally{clearTimeout(timer);}
}
function rangeQuery(){return {start:state.start,end:state.end};}
function query(data){return new URLSearchParams(Object.entries(data).filter(([,v])=>v!==undefined&&v!==null)).toString();}
function today(){const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'America/Sao_Paulo',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());const d=Object.fromEntries(parts.map(x=>[x.type,x.value]));return `${d.year}-${d.month}-${d.day}`;}
function shiftDay(day,delta){const d=new Date(day+'T12:00:00Z');d.setUTCDate(d.getUTCDate()+delta);return d.toISOString().slice(0,10);}
function preset(days){$('endDate').value=today();$('startDate').value=shiftDay($('endDate').value,1-days);}
function readPeriod(){const start=$('startDate').value,end=$('endDate').value;const count=(Date.parse(end)-Date.parse(start))/86400000;if(!start||!end||!Number.isFinite(count)||count<0||count>89)throw new Error('Selecione um período de até 90 dias, com início anterior ao fim.');state.start=start;state.end=end;}
function summaryItem(value,label){const n=el('span');n.append(el('strong',number(value)+' '),document.createTextNode(label));return n;}
const svgNS='http://www.w3.org/2000/svg';
function svgNode(tag,attrs={},text){const n=document.createElementNS(svgNS,tag);for(const [key,val] of Object.entries(attrs))n.setAttribute(key,String(val));if(text!==undefined)n.textContent=text;return n;}
function plot(target,series,type){
  target.replaceChildren();const keys=type==='signup'?['signups']:['real','simulation','confirmed'];
  const max=Math.max(0,...series.flatMap(d=>keys.map(k=>d[k])));
  if(!max){target.append(el('p','Sem registros neste período. Amplie as datas para ver a evolução.','empty-chart'));return;}
  const w=560,h=250,left=36,right=12,top=18,bottom=35,pw=w-left-right,ph=h-top-bottom;
  const ceil=Math.max(1,Math.ceil(max/4)*4);const svg=svgNode('svg',{viewBox:`0 0 ${w} ${h}`,role:'img','aria-label':type==='signup'?'Novos cadastros por dia':'Preparos reais, simulações e envios confirmados por dia'});
  for(let i=0;i<=4;i++){const y=top+ph*(1-i/4);svg.append(svgNode('line',{x1:left,y1:y,x2:w-right,y2:y,class:'chart-grid-line'}),svgNode('text',{x:left-8,y:y+4,'text-anchor':'end'},String(ceil*i/4)));}
  const gap=pw/series.length;
  const x=i=>left+gap*(i+.5),y=v=>top+ph*(1-v/ceil);
  series.forEach((d,i)=>{if(i===0||i===series.length-1||i%Math.max(1,Math.floor(series.length/5))===0)svg.append(svgNode('text',{x:x(i),y:h-9,'text-anchor':'middle'},dayLabel(d.date)));});
  if(type==='signup'){
    svg.append(svgNode('path',{d:series.map((d,i)=>(i?'L':'M')+x(i).toFixed(2)+','+y(d.signups).toFixed(2)).join(' '),class:'chart-line'}));
    series.forEach((d,i)=>{const point=svgNode('circle',{cx:x(i),cy:y(d.signups),r:3.5,class:'chart-dot',tabindex:0,'aria-label':`${dayLabel(d.date)}: ${d.signups} cadastros`});point.append(svgNode('title',{},`${d.date}: ${d.signups} cadastros`));svg.append(point);});
  }else{
    const width=Math.min(12,gap*.24);const names=['Preparos reais','Simulações','Confirmados'];
    series.forEach((d,i)=>keys.forEach((key,j)=>{const rect=svgNode('rect',{x:x(i)+(j-1.5)*width,y:y(d[key]),width:Math.max(1,width-1),height:Math.max(0,top+ph-y(d[key])),rx:1,class:'chart-'+key,tabindex:0,'aria-label':`${dayLabel(d.date)}, ${names[j]}: ${d[key]}`});rect.append(svgNode('title',{},`${d.date} · ${names[j]}: ${d[key]}`));svg.append(rect);}));
  }
  target.append(svg);
}
async function loadOverview(){
  pending(1);const selectedStart=state.start,selectedEnd=state.end;
  try{
    const data=await api('/overview?'+query(rangeQuery()));if(state.start!==selectedStart||state.end!==selectedEnd)return;
    latestOverview=data;const p=data.period_metrics,t=data.totals,s=data.service;
    for(const [id,value] of Object.entries({metricSignups:p.signups,metricParticipants:p.participants,metricConfirmed:p.confirmed,metricReview:t.review}))$(id).textContent=number(value);
    $('reviewBadge').hidden=!t.review;$('reviewBadge').textContent=number(t.review);
    $('asOf').textContent='Atualizado em '+dateTime(data.as_of);
    $('workerStatus').classList.toggle('online',s.online);$('workerStatus').classList.toggle('offline',!s.online);$('workerStatus').querySelector('span').textContent=s.online?'Serviço disponível':'Serviço offline';
    $('population').replaceChildren(summaryItem(t.accounts,'contas na base'),summaryItem(t.enabled,'acessos não bloqueados'),summaryItem(t.blocked,'bloqueados'),summaryItem(t.verified,'vinculados ao Telegram'),summaryItem(t.unlinked,'sem vínculo'),summaryItem(t.consented,'autorizaram contato futuro'));
    $('serviceSnapshot').replaceChildren(summaryItem(t.available,'créditos disponíveis'),summaryItem(t.reserved,'créditos reservados'),summaryItem(t.active_rounds,'preparos em espera'),summaryItem(t.sessions_saved,'sessões salvas'),summaryItem(s.pending_commands,'comandos na fila'),summaryItem(s.running_commands,'comandos em execução'),summaryItem(s.pending_logins,'logins pendentes'));
    plot($('signupChart'),data.series,'signup');plot($('roundChart'),data.series,'rounds');
    $('chartData').replaceChildren(...data.series.map(d=>{const row=el('tr');for(const value of [dayLabel(d.date),d.signups,d.real,d.simulation,d.confirmed])row.append(el('td',value));return row;}));
    $('outcomeBars').replaceChildren();const outcomes=Object.entries(data.outcomes).sort((a,b)=>b[1]-a[1]);
    if(!outcomes.length)$('outcomeBars').append(el('p','Nenhum preparo criado neste período.','muted'));
    for(const [status,count] of outcomes){const row=el('div',null,'outcome-row');const bar=el('progress');bar.max=Math.max(1,p.prepared);bar.value=count;bar.setAttribute('aria-label',`${statuses[status]||status}: ${count}`);row.append(el('span',statuses[status]||status),bar,el('strong',count));$('outcomeBars').append(row);}
    $('latencyP50').textContent=ms(data.latency.event_to_send.p50);$('latencyP95').textContent=ms(data.latency.event_to_send.p95);$('ackP50').textContent=ms(data.latency.send_to_ack.p50);$('ackP95').textContent=ms(data.latency.send_to_ack.p95);
    $('latencyNote').textContent=number(data.latency.event_to_send.samples)+' amostras de evento → envio. Até 20 mil confirmações mais recentes do período; sem amostra, não estimamos o tempo.';
  }finally{pending(-1);}
}
function options(id,values){$(id).replaceChildren(...values.map(([value,text])=>new Option(text,value)));}
function changeView(view){
  if(!labels[view])view='overview';state.view=view;state.page=1;state.q='';state.status='all';state.extra='all';state.order='newest';state.newOnly=false;pageVersion++;detailVersion++;
  $('viewTitle').textContent=labels[view];$('viewDescription').textContent={overview:'Entenda o uso, acompanhe os envios e confira o que precisa de atenção.',customers:'Consulte acessos, saldos e participações. Administradores ficam fora desta lista.',rounds:'Acompanhe os preparos criados no período e abra os detalhes de cada resultado.',review:'Confira o histórico no Telegram antes de consumir ou devolver um crédito reservado.',credits:'Acompanhe as movimentações de créditos. Créditos não representam receita financeira.',audit:'Histórico das alterações feitas nesta área, com administrador, motivo e referência.'}[view];
  document.querySelectorAll('[data-view]').forEach(a=>{if(a.dataset.view===view)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});
  $('overviewView').hidden=view!=='overview';$('listView').hidden=view==='overview';$('recordDetail').hidden=true;$('listFilters').hidden=view==='audit';$('adminSearch').value='';$('newOnly').checked=false;$('orderFilter').value='newest';
  $('statusFilterWrap').hidden=!['customers','rounds','credits'].includes(view);$('extraFilterWrap').hidden=!['customers','rounds'].includes(view);$('orderFilterWrap').hidden=view!=='customers';$('newOnlyWrap').hidden=view!=='customers';
  if(view==='customers'){
    options('statusFilter',[['all','Todos os acessos'],['enabled','Não bloqueados'],['blocked','Bloqueados'],['unlinked','Sem vínculo Telegram']]);options('extraFilter',[['all','Qualquer saldo'],['zero','Sem créditos disponíveis'],['positive','Com créditos disponíveis'],['reserved','Com créditos reservados']]);$('extraFilterLabel').textContent='Créditos';$('adminSearch').placeholder='Nome, @username, ID de cliente ou Telegram';
  }else if(view==='rounds'){
    options('statusFilter',[['all','Todos os resultados'],['active','Em espera'],['confirmed','Confirmados'],['uncertain','Resultado incerto'],['interrupted','Interrompidos'],['cancelled','Cancelados'],['expired','Tempo encerrado'],['failed','Falha'],['disconnected','Conexão perdida'],['simulated','Simulação concluída']]);options('extraFilter',[['all','Reais e simulações'],['real','Somente reais'],['simulation','Somente simulações']]);$('extraFilterLabel').textContent='Modo';$('adminSearch').placeholder='Nome, ID de cliente ou grupo';
  }else if(view==='credits'){options('statusFilter',[['all','Todas as movimentações'],...Object.entries(kinds)]);$('adminSearch').placeholder='Nome, ID de cliente ou referência';}
  $('listScope').textContent=view==='review'?'Esta fila inclui todos os dias, independentemente do período acima. Uma decisão exige conferir o grupo no Telegram.':view==='customers'?'A lista mostra toda a base. Marque “Cadastros do período” para aplicar as datas. “Último preparo” não é o último acesso ao site.':view==='audit'?'Mostra todas as datas; o período acima não se aplica. Apenas ações registradas após a implantação desta área. Operações antigas feitas diretamente no banco não têm autor identificado aqui.':'Filtro por data de criação. As datas usam o horário de Brasília.';
  if(view==='overview')void loadOverview().catch(e=>notice(e.message));else void loadList().catch(e=>notice(e.message));
}
function cell(text,sub){const td=el('td',text);if(sub)td.append(el('small',sub));return td;}
function tag(text,status){return el('span',text,'status-tag '+(status||''));}
function actionButton(label,action,id){const b=el('button',label,'text-button');b.type='button';b.dataset.action=action;b.dataset.id=id;return b;}
function tableActions(...buttons){const td=el('td');const wrap=el('div',null,'table-actions');wrap.append(...buttons);td.append(wrap);return td;}
function renderRows(items){
  const view=state.view;const headers={customers:['Cliente','Créditos','Uso','Acesso','Ações'],rounds:['Cliente e grupo','Preparo','Resultado','Tempos','Ações'],review:['Cliente e grupo','Preparo','Resultado','Tempos','Ações'],credits:['Cliente','Movimentação','Disponíveis / reservados','Referência','Data'],audit:['Administrador','Operação','Cliente','Motivo / referência','Data']}[view];
  const head=el('tr');for(const name of headers)head.append(el('th',name));$('adminTableHead').replaceChildren(head);
  $('adminTableBody').replaceChildren(...items.map(item=>{
    const row=el('tr');
    if(view==='customers'){
      const identity=cell(item.name,(item.username?'@'+item.username+' · ':'')+item.id);identity.append(el('small',item.telegram_id?'Telegram: '+item.telegram_id:'Ainda sem vínculo Telegram'));
      const credits=cell(item.credits_available==null?'Sem carteira':number(item.credits_available)+' disponíveis',item.credits_reserved==null?'':number(item.credits_reserved)+' reservados');
      const usage=cell(number(item.participations)+' preparos','Último: '+dateTime(item.last_round));usage.append(el('small',item.session_saved?'Sessão salva':'Sem sessão salva'));
      const access=el('td');access.append(tag(item.disabled?'Bloqueado':'Não bloqueado',item.disabled?'failed':''),el('small','Cadastro: '+dateTime(item.created_at)));
      const buttons=[actionButton('Detalhes','customer',item.id)];if(item.telegram_id)buttons.push(actionButton('Adicionar créditos','grant',item.id));buttons.push(actionButton(item.disabled?'Desbloquear':'Bloquear','access',item.id));row.append(identity,credits,usage,access,tableActions(...buttons));
    }else if(view==='rounds'||view==='review'){
      const result=el('td');result.append(tag(statuses[item.status]||item.status,item.status));if(item.credit_status)result.append(el('small',creditStates[item.credit_status]||item.credit_status));
      const buttons=[actionButton('Detalhes','round',item.id)];if(item.credit_status==='review')buttons.push(actionButton('Conferir reserva','resolve',item.id));
      row.append(cell(item.name,item.group_name),cell(dateTime(item.created_at),item.send?'Envio real':'Simulação'),result,cell(item.scheduled_for ? (item.attempt_count || 0) + ' tentativa(s)' : ms(item.event_to_send_ms),'Confirmação: '+ms(item.send_to_ack_ms)),tableActions(...buttons));
    }else if(view==='credits'){
      const signed=n=>(n>0?'+':'')+number(n);row.append(cell(item.name,item.user_id),cell(kinds[item.kind]||item.kind),cell(signed(item.available_delta)+' disponíveis',signed(item.reserved_delta)+' reservados'),cell(item.reference),cell(dateTime(item.created_at)));
    }else{
      const detail=item.details;const label=item.action==='grant'?'Recarga de '+detail.amount+' créditos':item.action==='access'?(detail.blocked?'Bloqueio':'Desbloqueio'):(detail.sent?'Consumiu reserva':'Devolveu reserva');row.append(cell(item.actor_name),cell(label),cell(item.target_id),cell(detail.reason,item.reference),cell(dateTime(item.created_at)));
    }return row;
  }));
  $('listEmpty').hidden=items.length>0;$('adminTableWrap').hidden=!items.length;
}
async function loadList(){
  const version=++pageVersion;const view=state.view;if(view==='overview')return;pending(1);
  const data={...rangeQuery(),q:state.q,page:state.page,size:state.size};let path;
  if(view==='customers'){path='/customers';Object.assign(data,{status:state.status,credit:state.extra,order:state.order,new_only:state.newOnly});}
  else if(view==='rounds'||view==='review'){path='/rounds';Object.assign(data,{status:view==='review'?'review':state.status,mode:view==='review'?'all':state.extra});}
  else if(view==='credits'){path='/credits';data.kind=state.status;}else path='/audit';
  try{const result=await api(path+'?'+query(data));if(version!==pageVersion||view!==state.view)return;state.total=result.total;
    const pages=Math.max(1,Math.ceil(state.total/state.size));if(state.page>pages){state.page=pages;return await loadList();}
    renderRows(result.items);$('pageInfo').textContent=number(state.total)+' registros · página '+state.page+' de '+pages;$('previousPage').disabled=state.page<=1;$('nextPage').disabled=state.page>=pages;
  }finally{pending(-1);}
}
function facts(values){const dl=el('dl',null,'detail-facts');for(const [name,value] of values){const wrap=el('div');wrap.append(el('dt',name),el('dd',value??'—'));dl.append(wrap);}return dl;}
function miniTable(headers,rows){const wrap=el('div',null,'table-scroll');const table=el('table');const thead=el('thead'),heading=el('tr');headers.forEach(x=>heading.append(el('th',x)));thead.append(heading);const tbody=el('tbody');for(const values of rows){const tr=el('tr');values.forEach(v=>tr.append(el('td',v)));tbody.append(tr);}table.append(thead,tbody);wrap.append(table);return wrap;}
function renderAttempts(body, result) {
  const data = result.telemetry;
  if (!data?.attempts?.length) return;
  const format = n => n == null ? '—' : n.toLocaleString('pt-BR',{maximumFractionDigits:4})+' ms';
  const outcomes = {accepted:'Aceita',refused_closed:'Recusada',rate_limited:'Pausa',unknown:'Incerta',in_flight:'Sem resposta'};
  body.append(el('h3','Tentativas agendadas'),
    el('p','Tempos relativos ao horário combinado. Valores negativos indicam antecipação. A abertura real pode ter ocorrido em outro momento.','muted'),
    facts([['Primeira tentativa',format(data.first_offset_ms)],['Início da chamada aceita',format(data.accepted_offset_ms)],
           ['Atraso no início da janela',format(data.window_delay_ms)],['Envio até confirmação',format(result.send_to_ack_ms)]]));
  const stats = [['Resposta de recusa',data.refusal],['Recusa até nova tentativa',data.gap]].filter(x=>x[1]);
  if (stats.length) body.append(miniTable(['Etapa','Amostras','Mediana','P95','Máximo','Último'],
    stats.map(([label,s])=>[label,s.count,format(s.median_ms),format(s.p95_ms),format(s.max_ms),format(s.last_ms)])));
  const rows=data.attempts, table=el('div'), controls=el('div');
  const back=el('button','Anteriores'), next=el('button','Próximas'), info=el('span');
  let start=Math.floor((rows.length-1)/25)*25;
  function show() {
    const end=Math.min(rows.length,start+25);
    table.replaceChildren(miniTable(['Nº','Desde a primeira','Duração','Pausa local','Resultado'],
      rows.slice(start,end).map((r,i)=>[start+i+1,format(r.elapsed_ms),format(r.duration_ms),format(r.gap_ms),
        (outcomes[r.outcome]||'Indefinida')+(r.error?' · '+r.error:'')])));
    info.textContent=' '+(start+1)+'–'+end+' de '+rows.length+' ';
    back.disabled=start===0;
    next.disabled=end===rows.length;
  }
  back.type=next.type='button';
  back.addEventListener('click',()=>{start=Math.max(0,start-25);show();});
  next.addEventListener('click',()=>{start+=25;show();});
  controls.append(back,info,next);
  controls.hidden=rows.length<=25;
  body.append(el('h3','Registro das tentativas'),table,controls);
  show();
}
async function detail(kind,id){
  const version=++detailVersion;pending(1);
  try{const result=await api(kind==='customer'?'/customers/'+encodeURIComponent(id):'/rounds/'+encodeURIComponent(id));if(version!==detailVersion)return;
    const body=$('recordBody');body.replaceChildren();$('recordTitle').textContent=kind==='customer'?'Cliente · '+result.customer.name:'Participação · '+result.group_name;
    if(kind==='customer'){
      const c=result.customer;body.append(facts([['ID do cliente',c.id],['Nome',c.name],['Telegram',c.username?'@'+c.username:c.telegram_id],['Disponíveis',c.credits_available],['Reservados',c.credits_reserved],['Contato futuro',c.contact_consent?'Autorizado':'Não autorizado']]));
      const actions=el('div',null,'table-actions');if(c.telegram_id)actions.append(actionButton('Adicionar créditos','grant',c.id));if(!c.is_admin)actions.append(actionButton(c.disabled?'Desbloquear acesso':'Bloquear acesso','access',c.id));body.append(actions,el('h3','Últimas movimentações de créditos'));
      body.append(result.credits.length?miniTable(['Data','Movimentação','Disponíveis','Reservados','Referência'],result.credits.map(x=>[dateTime(x.created_at),kinds[x.kind]||x.kind,x.available_delta,x.reserved_delta,x.reference])):el('p','Sem movimentações registradas.','muted'));
      body.append(el('h3','Últimas participações'));body.append(result.rounds.length?miniTable(['Data','Grupo','Resultado'],result.rounds.map(x=>[dateTime(x.created_at),x.group_name,(x.send?'':'Simulação · ')+(statuses[x.status]||x.status)])):el('p','Este cliente ainda não preparou participações.','muted'));
    }else{
      body.append(facts([['Cliente',result.name],['ID da participação',result.id],['Grupo',result.group_name],['Preparado em',dateTime(result.created_at)],['Evento em',dateTime(result.event_at)],['Resultado',statuses[result.status]||result.status],['Crédito',creditStates[result.credit_status]||'Sem reserva'],['ID da mensagem',result.message_id],['Evento → envio',ms(result.event_to_send_ms)]]),el('h3','Mensagem preparada'),el('p',result.message,'detail-message'));
      if (result.feedback) {
        body.append(facts([['Posição informada',number(result.feedback.position)],
          ['Pessoas no grupo (informado)',result.feedback.group_size == null ? '—' : number(result.feedback.group_size)]]));
      }
      renderAttempts(body,result);
      if(result.error)body.append(el('p',result.error,'admin-explanation'));if(result.credit_status==='review')body.append(actionButton('Conferir e resolver reserva','resolve',result.id));
    }
    $('recordDetail').hidden=false;$('recordDetail').scrollIntoView({behavior:'smooth',block:'start'});
  }finally{pending(-1);}
}
async function openOperation(kind,id){
  if(operationBusy)return;
  pending(1);try{
    const value=await api(kind==='resolve'?'/rounds/'+encodeURIComponent(id):'/customers/'+encodeURIComponent(id));
    operation={kind,id,value};$('operationForm').reset();$('operationError').hidden=true;$('amountWrap').hidden=kind!=='grant';$('decisionWrap').hidden=kind!=='resolve';$('creditAmount').required=kind==='grant';$('resolutionDecision').required=kind==='resolve';$('creditAmount').value=5;$('operationReference').value='admin:'+crypto.randomUUID();
    if(kind==='grant'){
      $('operationTitle').textContent='Adicionar créditos';$('operationContext').textContent=value.customer.name+' · ID '+id+' · Saldo atual: '+number(value.customer.credits_available)+'. Esta operação adiciona créditos; não registra um pagamento financeiro.';
    }else if(kind==='access'){
      operation.blocked=!value.customer.disabled;$('operationTitle').textContent=operation.blocked?'Bloquear acesso':'Desbloquear acesso';$('operationContext').textContent=value.customer.name+' · ID '+id+'. '+(operation.blocked?'O acesso ao painel será revogado. O serviço encerrará a conexão e os preparos em seguida; uma mensagem já enviada não pode ser desfeita.':'O cliente poderá entrar novamente. As sessões antigas do navegador não são reativadas.');
    }else{
      $('operationTitle').textContent='Conferir reserva';$('operationContext').textContent=value.name+' · '+value.group_name+' · '+dateTime(value.created_at)+'. Confira no Telegram a mensagem: “'+value.message+'”. A ausência de confirmação no robô não prova que o envio falhou.';
    }
    $('operationConfirmationText').textContent=kind==='resolve'?'Conferi o histórico do grupo no Telegram e confirmo esta decisão.':'Conferi o cliente e confirmo esta alteração.';$('confirmOperation').textContent=kind==='grant'?'Adicionar créditos':kind==='access'?operation.blocked?'Bloquear acesso':'Desbloquear acesso':'Registrar decisão';
    $('operationDialog').showModal();
  }finally{pending(-1);}
}
async function submitOperation(event){
  event.preventDefault();if(operationBusy||!operation)return;const op=operation;const payload={reference:$('operationReference').value.trim(),reason:$('operationReason').value.trim(),confirmed:$('operationConfirmed').checked};let path;
  if(op.kind==='grant'){payload.amount=Number($('creditAmount').value);path='/customers/'+encodeURIComponent(op.id)+'/credits';}
  else if(op.kind==='access'){payload.blocked=op.blocked;path='/customers/'+encodeURIComponent(op.id)+'/access';}
  else{payload.sent=$('resolutionDecision').value==='sent';path='/rounds/'+encodeURIComponent(op.id)+'/resolve';}
  operationBusy=true;$('operationError').hidden=true;$('operationForm').querySelectorAll('input,textarea,select,button').forEach(x=>{x.disabled=true;});
  try{
    const result=await api(path,{method:'POST',data:payload});$('operationDialog').close();operation=null;$('recordDetail').hidden=true;notice(result.already_applied?'Esta operação já havia sido aplicada. Nenhuma alteração foi duplicada.':'Operação registrada com sucesso.',true);
    await Promise.all([loadOverview(),state.view!=='overview'?loadList():Promise.resolve()]).catch(error=>notice('Operação registrada, mas não foi possível atualizar a consulta. '+error.message));
  }catch(error){$('operationError').textContent=error.message;$('operationError').hidden=false;}
  finally{operationBusy=false;$('operationForm').querySelectorAll('input,textarea,select,button').forEach(x=>{x.disabled=false;});}
}
$('periodForm').addEventListener('submit',event=>{event.preventDefault();try{readPeriod();state.page=1;notice('');void Promise.all([loadOverview(),state.view!=='overview'?loadList():Promise.resolve()]).catch(e=>notice(e.message));}catch(e){notice(e.message);}});
$('preset').addEventListener('change',()=>{if($('preset').value!=='custom')preset(Number($('preset').value));});
for(const id of ['startDate','endDate'])$(id).addEventListener('change',()=>{$('preset').value='custom';});
$('refreshAdmin').addEventListener('click',()=>{notice('');void Promise.all([loadOverview(),state.view!=='overview'?loadList():Promise.resolve()]).catch(e=>notice(e.message));});
$('listFilters').addEventListener('submit',event=>{event.preventDefault();state.q=$('adminSearch').value.trim();state.status=$('statusFilter').value||'all';state.extra=$('extraFilter').value||'all';state.order=$('orderFilter').value;state.newOnly=$('newOnly').checked;state.page=1;void loadList().catch(e=>notice(e.message));});
$('clearFilters').addEventListener('click',()=>changeView(state.view));
$('previousPage').addEventListener('click',()=>{if(state.page>1){state.page--;void loadList().catch(e=>notice(e.message));}});
$('nextPage').addEventListener('click',()=>{if(state.page*state.size<state.total){state.page++;void loadList().catch(e=>notice(e.message));}});
$('closeDetail').addEventListener('click',()=>{detailVersion++;$('recordDetail').hidden=true;});
$('openReview').addEventListener('click',()=>{location.hash='review';});
$('cancelOperation').addEventListener('click',()=>{if(!operationBusy){$('operationDialog').close();operation=null;}});
$('operationDialog').addEventListener('cancel',event=>{if(operationBusy)event.preventDefault();else operation=null;});
$('operationForm').addEventListener('submit',submitOperation);
document.addEventListener('click',event=>{const button=event.target.closest('button[data-action]');if(!button)return;const action=button.dataset.action;void (['customer','round'].includes(action)?detail(action,button.dataset.id):openOperation(action,button.dataset.id)).catch(e=>notice(e.message));});
window.addEventListener('hashchange',()=>changeView(location.hash.slice(1)));
async function bootAdmin(){
  try{const me=await api('/me');$('operatorName').textContent=me.name;preset(7);readPeriod();const initial=location.hash.slice(1)||'overview';if(initial!=='overview')await loadOverview();changeView(initial);
    setInterval(()=>{if(!document.hidden&&state.view==='overview'&&$('autoRefresh').checked&&!loading&&!$('operationDialog').open&&!document.activeElement?.closest('svg'))void loadOverview().catch(e=>notice(e.message));},30000);
  }catch(error){notice(error.message);}
}
void bootAdmin();
