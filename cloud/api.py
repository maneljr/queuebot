import asyncio
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy.exc import SQLAlchemyError

from .database import Database
from .settings import ROOT, Settings
from .contact import CONSENT_TEXT, CONSENT_VERSION
from .admin_routes import install_admin
from .send_schedule import schedule_plan

COOKIE = 'queuebot_access'
# Also enforce these when hosted outside Vercel.
SECURITY_HEADERS = {'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'DENY', 'Permissions-Policy': 'camera=(), microphone=(), geolocation=()', 'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"}


class RoundFeedbackIn(BaseModel):
    position: int = Field(strict=True, ge=1, le=2147483647)
    group_size: int | None = Field(default=None, strict=True, ge=1, le=2147483647)


class AccessIn(BaseModel):
    code: str = Field(min_length=20, max_length=256)


class InviteIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class CommandIn(BaseModel):
    kind: Literal['qr', 'phone', 'code', 'password', 'groups', 'arm', 'stop', 'disconnect', 'reconnect', 'contact']
    data: dict = Field(default_factory=dict)


class LoginIn(BaseModel):
    marketing_consent: StrictBool = False
    kind: Literal['qr', 'phone', 'code', 'password']
    data: dict = Field(default_factory=dict)


class ContactIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    consent: StrictBool


class PhoneIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    phone: str = Field(pattern=r'^\+[1-9][0-9]{7,14}$')


class CodeIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    code: str = Field(pattern=r'^[0-9]{4,8}$')


class PasswordIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    password: str = Field(min_length=1, max_length=256)


class ArmIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    group_id: int = Field(lt=0)
    message: str = Field(min_length=1, max_length=4096)
    seconds: int = Field(default=3600, ge=60, le=21600)
    send: StrictBool = True
    mode: Literal['event', 'scheduled'] = 'event'
    scheduled_for: str | None = Field(default=None, max_length=64)


def validate_command(command):
    models = {'phone': PhoneIn, 'code': CodeIn, 'password': PasswordIn, 'arm': ArmIn, 'contact': ContactIn}
    if command.kind in models:
        try:
            result = models[command.kind].model_validate(command.data).model_dump()
        except Exception:
            raise HTTPException(422, 'Revise os campos e tente novamente.') from None
        if command.kind == 'arm':
            try:
                schedule_plan(result['mode'], result['scheduled_for'])
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from None
        if command.kind == 'arm' and not result['message'].strip():
            raise HTTPException(422, 'Digite a mensagem que será enviada.')
        return result
    if command.data:
        raise HTTPException(422, 'Esta ação não recebe campos adicionais.')
    return {}


@lru_cache(maxsize=1)
def runtime():
    settings = Settings.load()
    return settings, Database(settings.database_url, settings.encryption_key, signup_credits=settings.signup_credits)


def create_app(settings=None, database=None):
    app = FastAPI(title='Queuebot', docs_url=None, redoc_url=None, openapi_url=None)

    def environment():
        try:
            return (settings, database) if settings and database else runtime()
        except (ValueError, TypeError):
            raise HTTPException(503, 'O serviço ainda está sendo configurado. Tente novamente mais tarde.') from None

    async def current_user(request: Request):
        _, db = environment()
        user = await asyncio.to_thread(db.authenticate, request.cookies.get(COOKIE, ''))
        if not user:
            raise HTTPException(401, 'Entre com seu convite para continuar.')
        return user

    async def administrator(user=Depends(current_user)):
        if not user['is_admin']:
            raise HTTPException(403, 'Esta área é exclusiva de administradores.')
        return user

    @app.middleware('http')
    async def boundaries(request, call_next):
        if request.url.path.startswith('/api/') and request.method not in ('GET', 'HEAD', 'OPTIONS'):
            # Header nao simples impede formularios e fetch cross-site sem preflight.
            if request.headers.get('x-queuebot-action') != '1':
                return JSONResponse({'detail': 'Solicitação não autorizada.'}, status_code=403)
            try:
                config, _ = environment()
            except HTTPException as exc:
                return JSONResponse({'detail': exc.detail}, status_code=exc.status_code)
            origin = request.headers.get('origin')
            if origin and not config.allows_origin(origin):
                return JSONResponse({'detail': 'Origem não autorizada.'}, status_code=403)
            if int(request.headers.get('content-length', '0') or '0') > 20000:
                return JSONResponse({'detail': 'Solicitação muito grande.'}, status_code=413)
        response = await call_next(request)
        if request.url.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store, private'
        for name, value in SECURITY_HEADERS.items():
            response.headers[name] = value
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, exc):
        # Erros de validacao padrao podem incluir senha/codigo no campo input.
        return JSONResponse({'detail': 'Revise os campos e tente novamente.'}, status_code=422)

    @app.exception_handler(SQLAlchemyError)
    async def unavailable(request, exc):
        return JSONResponse({'detail': 'O serviço está temporariamente indisponível. Tente novamente.'}, status_code=503)

    @app.get('/api/signup')
    async def signup_offer():
        config, _ = environment()
        return {'trial_credits': config.signup_credits}

    @app.get('/api/health')
    async def health():
        _, db = environment()
        return {'ok': True, 'worker_online': await asyncio.to_thread(db.worker_online)}

    def set_access(response, token, config):
        response.set_cookie(COOKIE, token, max_age=7 * 86400, secure=config.production,
                            httponly=True, samesite='lax', path='/')

    @app.post('/api/login/start')
    async def login_start(payload: LoginIn, request: Request, response: Response):
        config, db = environment()
        if payload.kind not in ('qr','phone'):
            raise HTTPException(422, 'Escolha QR Code ou telefone para entrar.')
        data = validate_command(payload)
        if not await asyncio.to_thread(db.worker_online):
            raise HTTPException(503, 'O serviço está offline. Aguarde para entrar com Telegram.')
        ip = request.client.host if request.client else 'unknown'
        if not await asyncio.to_thread(db.rate_limit, 'login-start:' + ip, 5):
            raise HTTPException(429, 'Aguarde um minuto para iniciar outro login.')
        old = request.cookies.get('queuebot_login', '')
        if old:
            await asyncio.to_thread(db.cancel_login, old)
        try:
            token = await asyncio.to_thread(db.start_login, payload.kind, data, marketing_consent=payload.marketing_consent)
        except ValueError as exc:
            raise HTTPException(429, str(exc)) from None
        response.set_cookie('queuebot_login', token, max_age=600, secure=config.production,
                            httponly=True, samesite='lax', path='/api/login')
        return {'ok': True}

    @app.post('/api/login/contact-choice')
    async def login_contact_choice(payload: ContactIn, request: Request):
        _, db = environment()
        try:
            await asyncio.to_thread(db.set_login_contact_choice, request.cookies.get('queuebot_login', ''), payload.consent)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {'ok': True}

    @app.post('/api/contact-preferences')
    async def withdraw_contact(payload: ContactIn, user=Depends(current_user)):
        _, db = environment()
        if payload.consent:
            raise HTTPException(422, 'Conecte seu Telegram e confirme a autorização pelo painel.')
        try:
            preference = await asyncio.to_thread(db.set_contact_preference, user['id'], False)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {'contact_preferences': preference}

    @app.post('/api/login/action')
    async def login_action(payload: LoginIn, request: Request):
        _, db = environment()
        token = request.cookies.get('queuebot_login', '')
        if not token:
            raise HTTPException(401, 'Inicie o login novamente.')
        if not await asyncio.to_thread(db.rate_limit, 'login-action:' + token, 10):
            raise HTTPException(429, 'Aguarde um minuto antes de tentar novamente.')
        data = validate_command(payload)
        try:
            await asyncio.to_thread(db.enqueue_login, token, payload.kind, data)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return {'ok': True}

    @app.get('/api/login/state')
    async def login_state(request: Request, response: Response):
        config, db = environment()
        token = request.cookies.get('queuebot_login', '')
        result = await asyncio.to_thread(db.login_state, token)
        if not result:
            raise HTTPException(401, 'O login expirou. Comece novamente.')
        if result['completed']:
            access = await asyncio.to_thread(db.take_login_access, token)
            if access:
                set_access(response, access, config)
                response.delete_cookie('queuebot_login', path='/api/login')
            else:
                # A lost response cannot leak/replay a completed login to another browser.
                raise HTTPException(401, 'Entre com Telegram novamente.')
        return result

    @app.post('/api/access')
    async def access(payload: AccessIn, request: Request, response: Response):
        config, db = environment()
        ip = request.client.host if request.client else 'unknown'
        if not await asyncio.to_thread(db.rate_limit, 'access:' + ip, 10):
            raise HTTPException(429, 'Muitas tentativas. Aguarde um minuto.')
        token = await asyncio.to_thread(db.access, payload.code.strip())
        if not token:
            raise HTTPException(401, 'Convite inválido ou revogado. Peça um novo ao administrador.')
        response.set_cookie(COOKIE, token, max_age=7 * 86400, secure=config.production,
                            httponly=True, samesite='lax', path='/')
        return {'ok': True}

    @app.post('/api/logout')
    async def logout(request: Request, response: Response, user=Depends(current_user)):
        _, db = environment()
        await asyncio.to_thread(db.logout, request.cookies.get(COOKIE, ''))
        response.delete_cookie(COOKIE, path='/')
        return {'ok': True}

    @app.post('/api/rounds/{round_id}/feedback')
    async def round_feedback(round_id: str, payload: RoundFeedbackIn, user=Depends(current_user)):
        if payload.group_size is not None and payload.group_size < payload.position:
            raise HTTPException(422, 'O total de pessoas deve ser pelo menos igual à posição.')
        _, db = environment()
        saved = await asyncio.to_thread(db.save_round_feedback, user['id'], round_id,
                                        payload.position, payload.group_size)
        if not saved:
            raise HTTPException(404, 'Envio confirmado não encontrado.')
        return {'ok': True}

    @app.get('/api/state')
    async def state(user=Depends(current_user)):
        _, db = environment()
        account, history, online = await asyncio.gather(
            asyncio.to_thread(db.account, user['id']),
            asyncio.to_thread(db.history, user['id']),
            asyncio.to_thread(db.worker_online))
        status = db.unseal(account['state_cipher']) or {'status': 'disconnected'}
        # Um QR so e utilizavel no processo atual; nao mostre login antigo com worker offline.
        if not online:
            status = {'status': 'service_offline'}
        customer = await asyncio.to_thread(db.customer, user['id'])
        return {'user': {'id': user['id'], 'name': user['name'], 'is_admin': user['is_admin']},
                'customer': customer,
                'contact_preferences': await asyncio.to_thread(db.contact_preference, user['id']),
                'has_session': bool(account['session_cipher']),
                'telegram': status, 'rounds': history, 'worker_online': online}

    @app.post('/api/commands', status_code=202)
    async def command(payload: CommandIn, user=Depends(current_user)):
        _, db = environment()
        if not await asyncio.to_thread(db.worker_online):
            raise HTTPException(503, 'O serviço de envio está offline. Aguarde a reconexão antes de preparar.')
        if not await asyncio.to_thread(db.rate_limit, 'actions:' + user['id'], 30):
            raise HTTPException(429, 'Muitas solicitações. Aguarde um minuto.')
        data = validate_command(payload)
        if payload.kind == 'contact':
            data.update(consent_version=CONSENT_VERSION, consent_text=CONSENT_TEXT)
        if payload.kind == 'arm' and data.get('send'):
            customer = await asyncio.to_thread(db.customer, user['id'])
            if (customer and customer['credits_available'] < 1) or (not customer and not user['is_admin']):
                raise HTTPException(402, 'Você ainda não possui créditos disponíveis. Informe seu ID ao responsável.')
        try:
            command_id = await asyncio.to_thread(db.enqueue, user['id'], payload.kind, data)
        except ValueError:
            raise HTTPException(409, 'Aguarde a solicitação atual terminar.') from None
        return {'id': command_id}

    @app.get('/api/commands/{command_id}')
    async def command_result(command_id: str, user=Depends(current_user)):
        _, db = environment()
        result = await asyncio.to_thread(db.command, command_id, user['id'])
        if not result:
            raise HTTPException(404, 'Solicitação não encontrada.')
        return result

    @app.get('/api/invites')
    async def invites(user=Depends(administrator)):
        _, db = environment()
        return await asyncio.to_thread(db.list_users)

    @app.post('/api/invites')
    async def invite(payload: InviteIn, user=Depends(administrator)):
        config, db = environment()
        if not payload.name.strip():
            raise HTTPException(422, 'Digite o nome da pessoa convidada.')
        if not await asyncio.to_thread(db.rate_limit, 'invite:' + user['id'], 10):
            raise HTTPException(429, 'Aguarde um minuto para criar mais convites.')
        result = await asyncio.to_thread(db.invite, payload.name.strip())
        return {'id': result['id'], 'name': result['name'],
                'url': config.app_url + '/#invite=' + result['code']}

    @app.delete('/api/invites/{user_id}')
    async def revoke(user_id: str, user=Depends(administrator)):
        _, db = environment()
        if user_id == user['id']:
            raise HTTPException(409, 'Você não pode revogar o próprio acesso.')
        target = await asyncio.to_thread(db.user, user_id)
        if target and target['is_admin']:
            raise HTTPException(409, 'Administradores não podem ser bloqueados por esta área.')
        await asyncio.to_thread(db.revoke, user_id)
        return {'ok': True}

    install_admin(app, environment, current_user, administrator)

    public = ROOT / 'public'
    if public.is_dir() and not os.getenv('VERCEL'):
        app.mount('/assets', StaticFiles(directory=public / 'assets'), name='assets')

        @app.get('/')
        async def home():
            return FileResponse(public / 'index.html')

    return app
