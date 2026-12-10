"""Friendly one-shot Windows console, with the production RoundRunner hot path."""
import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sys
import uuid

if __package__ in (None, ''):
    # The portable launcher uses isolated Python; import only our bundled app.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from telethon import TelegramClient, errors, functions, types
import telethon
from telethon.crypto import aes
from cloud.runner import RoundRunner
from core import text_allowed
from local_client.scheduled import (ScheduledSender,ProtectedClient,parse_schedule,format_time,
    check_hold,persist_wait,WAIT_ERRORS,MAX_ATTEMPTS)


def local_home():
    base = Path(os.environ.get('LOCALAPPDATA', Path.home()/'.local'/'share'))
    return base/'QueuebotLocal'


class InstanceLock:
    def __init__(self, home):
        self.path, self.file = Path(home)/'queuebot.lock', None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open('a+b')
        try:
            if os.name == 'nt':
                import msvcrt
                self.file.seek(0)
                if not self.file.read(1):
                    self.file.write(b'0')
                    self.file.flush()
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            self.file = None
            raise ValueError('O Queuebot já está aberto. Use a outra janela ou feche-a primeiro.') from None
        return self

    def __exit__(self, *args):
        if self.file:
            self.file.close()


def app_credentials(path):
    try:
        config = json.loads(Path(path).read_text(encoding='utf-8-sig'))
        api_id, api_hash = config['api_id'], config['api_hash']
        if type(api_id) is not int or api_id <= 0 or not re.fullmatch(r'[a-fA-F0-9]{32}', api_hash):
            raise ValueError()
        return api_id, api_hash
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError('A configuração do aplicativo está ausente ou inválida. Peça um novo pacote ao responsável.') from None


def normalize_phone(value):
    raw = value.strip()
    if not re.fullmatch(r'\+?[\d\s().-]+', raw):
        raise ValueError('Informe seu telefone, com DDD. Exemplo: +55 DDD número.')
    digits = re.sub(r'\D', '', raw)
    if not raw.startswith('+') and len(digits) in (10, 11):
        digits = '55'+digits
    if not 10 <= len(digits) <= 15:
        raise ValueError('Confira o telefone e o DDD. Para outro país, informe + e o código do país.')
    return '+'+digits


async def ask(prompt):
    # Never freeze Telethon's event loop while someone types.
    return await asyncio.to_thread(input, prompt)


async def authorize(client):
    await asyncio.wait_for(client.connect(), 20)
    if not await asyncio.wait_for(client.is_user_authorized(), 20):
        print('\nConecte sua própria conta Telegram. Não compartilhe código ou senha.')
        phone = normalize_phone(await ask('Seu telefone (DDD + número; Brasil): '))
        await asyncio.wait_for(client.send_code_request(phone), 30)
        print('Abra o Telegram para consultar o código de acesso mais recente.')
        for attempt in range(3):
            code = (await ask('Código recebido no Telegram: ')).strip().replace(' ', '')
            try:
                await asyncio.wait_for(client.sign_in(phone=phone, code=code), 30)
                break
            except errors.PhoneCodeInvalidError:
                print('CÓDIGO INCORRETO. Confira o código mais recente e tente novamente.')
            except errors.SessionPasswordNeededError:
                for _ in range(3):
                    print('Sua conta tem uma senha adicional. É a senha definida por você no Telegram.')
                    password = await ask('Sua senha do Telegram (visível ao digitar): ')
                    try:
                        await asyncio.wait_for(client.sign_in(password=password), 30)
                        break
                    except errors.PasswordHashInvalidError:
                        print('SENHA INCORRETA. Essa senha não é o código que chegou por mensagem.')
                    finally:
                        password = None
                else:
                    raise ValueError('Senha não confirmada. Abra novamente quando tiver a senha correta.')
                break
        else:
            raise ValueError('Código não confirmado. Abra novamente para iniciar outro login.')
    me = await asyncio.wait_for(client.get_me(), 20)
    if not isinstance(me, types.User) or me.bot:
        raise ValueError('Conecte uma conta pessoal do Telegram.')
    # Login follows DC migration; the measured sender never retries the RPC.
    client._request_retries = 0
    print(f'\nConectado como {me.first_name or "participante"}.')
    return me


class MemoryStore:
    def __init__(self):
        self.values = {}

    def update_round(self, round_id, **values):
        self.values.update({k:v for k,v in values.items() if k != 'only_active'})


def save_record(path, record):
    # Atomic replace; only before arming or after the sender has settled.
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


async def acknowledge_interrupted(home):
    pending = []
    folder = Path(home)/'results'
    for path in folder.glob('round-*.json'):
        try:
            record = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if record.get('status') in ('prepared', 'uncertain', 'interrupted', 'duplicate_detected'):
            pending.append((path, record))
    if not pending:
        return
    print('\nATENÇÃO: há uma execução anterior sem conclusão confirmada.')
    print('Confira o histórico do grupo no Telegram antes de preparar outro envio.')
    if (await ask('Depois de conferir, digite CONFERI para continuar (ou Enter para sair): ')).strip().upper() != 'CONFERI':
        raise ValueError('Encerrado. Nenhuma nova mensagem foi preparada.')
    for path, record in pending:
        record['reviewed_status'] = record['status']
        record['status'] = 'reviewed_manually'
        save_record(path, record)


async def choose_group(client):
    print('\nCarregando seus grupos...')
    groups = []
    async for dialog in client.iter_dialogs(limit=500):
        entity = dialog.entity
        if (isinstance(entity, types.Channel) and entity.megagroup and not entity.left
                and not entity.creator and not entity.admin_rights):
            groups.append(entity)
    groups.sort(key=lambda item:(item.title.casefold(), item.id))
    if not groups:
        raise ValueError('Não encontrei supergrupos em que você seja participante comum. Entre no grupo pelo Telegram e tente novamente.')
    print('Escolha o grupo em que você vai participar da fila:')
    for index, group in enumerate(groups, 1):
        print(f'  {index}. {group.title}')
    while True:
        choice = (await ask('Número do grupo (0 para sair): ')).strip()
        if choice == '0':
            return None
        if choice.isdigit() and 1 <= int(choice) <= len(groups):
            group = await asyncio.wait_for(client.get_entity(groups[int(choice)-1]), 20)
            if text_allowed(group):
                raise ValueError('Esse grupo já está aberto. Aguarde ele ser bloqueado e abra o Queuebot novamente. Nenhuma mensagem foi enviada.')
            member = await asyncio.wait_for(client(functions.channels.GetParticipantRequest(group, 'me')), 20)
            if type(member.participant) not in (types.ChannelParticipant, types.ChannelParticipantSelf):
                raise ValueError('Sua conta tem uma restrição individual ou não é participante comum desse grupo.')
            return group
        print('Digite um dos números da lista.')


async def prepare_and_wait(client, group, me, message, home, timeout):
    round_id = uuid.uuid4().hex
    folder = Path(home)/'results'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder/('round-'+round_id+'.json')
    record = dict(version=1, round_id=round_id, group=group.title, group_id=group.id,
        status='prepared', created_utc=datetime.now(timezone.utc).isoformat(),
        message_sha256=hashlib.sha256(message.encode()).hexdigest(), mode='local_reactive',
        request_retries=0, python=sys.version.split()[0], telethon=telethon.__version__,
        native_crypto=getattr(aes, 'cryptg', None) is not None)
    save_record(path, record)
    store = MemoryStore()
    peer = await client.get_input_entity(group)
    runner = RoundRunner(client, store, round_id, peer, group.id, me.id, message, True, timeout)
    interrupted = False
    try:
        await runner.start()
        # start() reads fresh rights. Never leave a local friend waiting for a new close.
        if runner.status == 'waiting_block' and not runner.gate.claimed:
            await runner.stop()
            raise ValueError('O grupo abriu antes de terminar a preparação. Nada foi enviado; confira o grupo.')
        if not runner.done.is_set():
            print('\nPREPARADO — aguardando o administrador liberar as mensagens.', flush=True)
            print('Deixe esta janela aberta e o computador ligado, sem suspender e com internet.')
            duration = f'{timeout//60} minutos' if timeout < 3600 else f'{timeout//3600} horas'
            print(f'A espera termina em até {duration}. Ctrl+C cancela.')
        await runner.done.wait()
    except asyncio.CancelledError:
        interrupted = True
        await asyncio.shield(runner.stop('cancelled'))
    finally:
        if not runner.done.is_set():
            await runner.stop('cancelled')
        if runner.task:
            await asyncio.shield(runner.task)
        record.update(runner.terminal or dict(status=runner.status))
        save_record(path, record)
    if record['status'] == 'confirmed':
        print('\nMENSAGEM ENVIADA E CONFIRMADA. Esta execução terminou; não haverá outro envio.')
        if record.get('event_to_send_ms') is not None:
            print(f"Evento -> início do envio: {record['event_to_send_ms']:.3f} ms")
            print(f"Envio -> retorno da API: {record['send_to_ack_ms']:.3f} ms")
    elif record['status'] == 'uncertain':
        print('\nNÃO FOI POSSÍVEL CONFIRMAR O ENVIO. Confira o grupo. O programa não tentará enviar novamente.')
    elif record['status'] == 'disconnected':
        print('\nA conexão caiu. A execução terminou. Confira o grupo antes de abrir novamente.')
    elif record['status'] == 'expired':
        print('\nO tempo de espera terminou sem enviar mensagem.')
    else:
        print('\nExecução encerrada: '+record['status']+'.')
    print(f'Resultado salvo em: {path}')
    if interrupted:
        raise asyncio.CancelledError()
    return record


async def delivery_mode():
    print('\nComo deseja enviar?')
    print('1. Esperar o evento de abertura do grupo')
    print('2. Tentativas agendadas para um horário')
    while True:
        choice=(await ask('Modo (Enter para 1): ')).strip()
        if choice in ('','1'):
            return 'reactive',None
        if choice=='2':
            while True:
                raw=await ask('Horário de abertura em Brasília (20:00 ou 10/12/2026 20:00; 0 cancela): ')
                if raw.strip()=='0':
                    return 'cancelled',None
                try:
                    return 'scheduled',parse_schedule(raw)
                except ValueError as exc:
                    print(str(exc))
        print('Digite 1 ou 2.')


async def verify_scheduled(client,group,me,message,baseline,home,result):
    matches=[]
    seen=0
    try:
        async for item in client.iter_messages(group,min_id=baseline,limit=1001):
            seen+=1
            if (isinstance(item,types.Message) and item.id>baseline
                    and item.sender_id==me.id and item.message==message):
                matches.append(item.id)
        if seen>=1001:
            result['duplicate_check']='history_incomplete'
            return
        result['duplicate_message_count']=max(0,len(matches)-1)
        if len(matches)==1:
            result['duplicate_check']='one_message_verified'
            result['message_id']=matches[0]
        elif len(matches)>1:
            result['duplicate_check']='duplicates_detected'
            result['status']='duplicate_detected'
        else:
            result['duplicate_check']='message_not_seen'
    except (*WAIT_ERRORS,errors.PeerFloodError) as exc:
        persist_wait(home,me.id,exc)
        result['duplicate_check']='unavailable_rate_limit'
    except Exception as exc:
        result['duplicate_check']='unavailable_'+type(exc).__name__


async def prepare_scheduled(client,group,me,message,home,plan):
    if datetime.now(timezone.utc)>=plan.ends_at:
        raise ValueError('A janela desse horário já terminou. Prepare novamente com um horário futuro.')
    round_id=uuid.uuid4().hex
    folder=Path(home)/'results'
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/('round-'+round_id+'.json')
    record=dict(version=2,round_id=round_id,status='prepared',mode='local_scheduled_direct',
        group=group.title,group_id=group.id,telegram_user_id=me.id,
        created_utc=datetime.now(timezone.utc).isoformat(),message_sha256=hashlib.sha256(message.encode()).hexdigest(),
        scheduled_open_utc=plan.opens_at.isoformat(),window_start_utc=plan.starts_at.isoformat(),
        window_end_utc=plan.ends_at.isoformat(),timezone='America/Sao_Paulo',request_retries=0,interval_ms=0,max_attempts=MAX_ATTEMPTS,
        python=sys.version.split()[0],telethon=telethon.__version__,native_crypto=getattr(aes,'cryptg',None) is not None)
    save_record(path,record)
    peer=await client.get_input_entity(group)
    sender=ScheduledSender(client,peer,group.id,me.id,message,plan)
    print('\nAGENDADO — aguardando o início da janela de tentativas.',flush=True)
    print('Abertura prevista: '+format_time(plan.opens_at))
    print('Início das tentativas: '+format_time(plan.starts_at))
    print('Fim de novas tentativas: '+format_time(plan.ends_at))
    print('Deixe a janela aberta, o computador sem suspender e a internet conectada. Ctrl+C cancela.')
    task=asyncio.create_task(sender.run())
    interrupted=False
    try:
        result=await asyncio.shield(task)
    except asyncio.CancelledError:
        interrupted=True
        sender.cancel()
        # If a call is in flight, allow its bounded response before closing the connection.
        result=await asyncio.shield(task)
    finally:
        record.update(sender.result)
        save_record(path,record)
    if result['status']=='confirmed':
        await verify_scheduled(client,group,me,message,sender.baseline_id,home,record)
        save_record(path,record)
        if record['status']=='duplicate_detected':
            print('ATENÇÃO: há mais de uma mensagem correspondente no histórico. Não faça novo envio; confira o grupo.')
        else:
            print('\nMENSAGEM ENVIADA E CONFIRMADA. Esta preparação terminou.')
            if record.get('duplicate_check')=='one_message_verified':
                print('Histórico conferido: uma mensagem desta conta, sem duplicatas nesta janela.')
            else:
                print('Não foi possível concluir a conferência do histórico. Confira no Telegram; não haverá reenvio.')
    elif result['status']=='rate_limited':
        seconds=result.get('flood_wait_seconds')
        print(f'O Telegram limitou as tentativas. Pausa exigida: {seconds} segundos.' if seconds is not None
              else 'O Telegram restringiu os envios sem informar prazo. Verifique a conta no Telegram.')
    elif result['status']=='uncertain':
        print('NÃO FOI POSSÍVEL CONFIRMAR O ENVIO. Confira o grupo; não haverá outra tentativa.')
    else:
        messages=dict(expired='A janela terminou sem envio confirmado.',attempt_limit='O limite de tentativas foi atingido.',
            disconnected='A conexão caiu. Prepare novamente após conferir o grupo.',
            clock_changed='O relógio do computador mudou. Confira data e hora e prepare novamente.',
            suspended='A espera foi interrompida ou o computador suspendeu. Prepare novamente.',
            cancelled='Agendamento cancelado.',failed_preflight='Não foi possível validar o grupo antes do horário. Confira sua participação e a internet.')
        print(messages.get(result['status'],'Execução encerrada: '+result['status']))
    print(f"Tentativas: {result['attempt_count']}; recusas por bloqueio: {result['refusal_count']}.")
    print(f'Resultado salvo em: {path}')
    if interrupted:
        raise asyncio.CancelledError()
    return record


async def consume_disconnect(client):
    try:
        await asyncio.shield(client.disconnected)
    except (Exception, asyncio.CancelledError):
        pass


async def account_menu():
    print('\n1. Continuar com esta conta')
    print('2. Desconectar e conectar outra conta')
    print('3. Desconectar e sair')
    print('0. Sair mantendo o login salvo')
    while True:
        choice = (await ask('Sua escolha (Enter para continuar): ')).strip()
        if choice in ('', '1'):
            return 'continue'
        if choice == '2':
            return 'switch'
        if choice == '3':
            return 'logout_exit'
        if choice == '0':
            return 'exit'
        print('Digite 1, 2, 3 ou 0.')


async def prepare_selection(client, me, home, timeout):
    await acknowledge_interrupted(home)
    check_hold(home,me.id)
    group = await choose_group(client)
    if group is None:
        return 0
    while True:
        message = (await ask('\nMensagem que você quer enviar (ex.: seu nome): ')).strip()
        if message and len(message) <= 4096:
            break
        print('Digite uma mensagem entre 1 e 4096 caracteres.')
    mode,plan=await delivery_mode()
    if mode=='cancelled':
        print('Agendamento cancelado.')
        return 0
    print(f'\nGrupo: {group.title}\nMensagem: {message}')
    if plan:
        print('Abertura prevista: '+format_time(plan.opens_at))
        print('Janela: '+format_time(plan.starts_at)+' até '+format_time(plan.ends_at))
        print(f'Sem pausa adicional: uma tentativa por vez, aguardando cada resposta. Teto: {MAX_ATTEMPTS} tentativas.')
        print('A janela de horário é o limite principal; confirmação, erro incerto ou limitação encerram antes.')
    choice = (await ask('Enter para preparar esse envio, ou digite CANCELAR: ')).strip()
    if choice:
        print('Cancelado. Nenhuma mensagem foi preparada.')
        return 0
    if mode=='scheduled':
        result=await prepare_scheduled(client,group,me,message,home,plan)
    else:
        result = await prepare_and_wait(client, group, me, message, home, timeout)
    return 0 if result['status'] == 'confirmed' else 1


async def run(config, home, timeout):
    api_id, api_hash = app_credentials(config)
    while True:
        client = TelegramClient(str(Path(home)/'telegram'), api_id, api_hash,
            request_retries=2, connection_retries=0, auto_reconnect=False,
            flood_sleep_threshold=0, sequential_updates=True, raise_last_call_error=True,
            device_model='Queuebot Local', app_version='1.0')
        monitor = None
        try:
            me = await authorize(client)
            monitor = asyncio.create_task(consume_disconnect(client))
            action = await account_menu()
            if action == 'exit':
                print('Encerrado. O login foi mantido para a próxima vez.')
                return 0
            if action in ('switch', 'logout_exit'):
                logged_out = await asyncio.wait_for(client.log_out(), 20)
                if not logged_out:
                    raise ValueError('Não foi possível confirmar a desconexão. Confira Dispositivos no Telegram antes de tentar novamente.')
                if action == 'logout_exit':
                    print('Conta desconectada deste Queuebot local. O login foi removido.')
                    return 0
                print('\nConta desconectada deste Queuebot local. Agora conecte a outra conta.')
                # Telethon clients cannot be reused after log_out; build a fresh one.
                continue
            return await prepare_selection(ProtectedClient(client,home,me.id), me, home, timeout)
        finally:
            # Successful log_out already disconnects, deletes this session and sets it to None.
            if client.session is not None:
                await client.disconnect()
            if monitor:
                monitor.cancel()
                await asyncio.gather(monitor, return_exceptions=True)


def main():
    parser = argparse.ArgumentParser(description='Queuebot local: conectar, escolher grupo e aguardar a abertura.')
    parser.add_argument('--app-config', type=Path, default=Path(__file__).resolve().parents[2]/'aplicativo.json')
    parser.add_argument('--timeout-seconds', type=int, default=43200)
    parser.add_argument('--self-check', action='store_true', help='Verifica o pacote sem login ou rede.')
    args = parser.parse_args()
    if args.self_check:
        import telethon
        import cryptg
        print(f'Queuebot local pronto; Python {sys.version.split()[0]}; Telethon {telethon.__version__}; criptografia nativa disponível.')
        return 0
    logging.disable(logging.CRITICAL)
    print('\nQUEUEBOT LOCAL\nConecte sua conta, escolha o grupo e prepare uma mensagem.\n')
    try:
        if not 60 <= args.timeout_seconds <= 86400:
            raise ValueError('Tempo de espera inválido.')
        home = local_home()
        with InstanceLock(home):
            return asyncio.run(run(args.app_config, home, args.timeout_seconds))
    except (KeyboardInterrupt, EOFError):
        print('\nEncerrado pelo usuário. Se um envio estava em andamento, confira o histórico do grupo.')
        return 130
    except errors.FloodWaitError as exc:
        print(f'O Telegram pediu uma pausa de {exc.seconds} segundos. Aguarde antes de tentar novamente.')
        return 1
    except errors.PhoneNumberInvalidError:
        print('Telefone inválido. Informe DDD + número, ou +55 seguido de DDD e número.')
        return 1
    except errors.PhoneCodeExpiredError:
        print('O código expirou. Abra novamente e use o código mais recente do Telegram.')
        return 1
    except ValueError as exc:
        print(str(exc))
        return 1
    except Exception as exc:
        print('Não foi possível concluir ('+type(exc).__name__+'). Confira sua internet e tente novamente.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
