import asyncio
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from .admin import AdminService, period
from .settings import ROOT


class Operation(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    confirmed: StrictBool
    reference: str=Field(pattern=r'^[a-zA-Z0-9:_-]{8,120}$')
    reason: str=Field(min_length=3,max_length=240)


class Grant(Operation):
    amount: int=Field(strict=True,ge=1,le=10000)


class Access(Operation):
    blocked: StrictBool


class Resolution(Operation):
    sent: StrictBool


def install_admin(app,environment,current_user,administrator):
    router=APIRouter(prefix='/api/admin',dependencies=[Depends(administrator)])

    def service():
        _,db=environment()
        return AdminService(db)

    async def run(fn,*args,**kwargs):
        try: return await asyncio.to_thread(fn,*args,**kwargs)
        except ValueError as exc: raise HTTPException(409,str(exc)) from None

    def dates(start,end):
        try: return period(start,end)
        except ValueError as exc: raise HTTPException(422,str(exc)) from None

    @app.get('/painel',include_in_schema=False)
    async def page(request: Request):
        try: user=await current_user(request)
        except HTTPException as exc:
            if exc.status_code==401: return RedirectResponse('/?next=painel',status_code=303,headers={'Cache-Control':'no-store, private'})
            raise
        if not user['is_admin']:
            return HTMLResponse('<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Acesso restrito</title><h1>Acesso restrito</h1><p>Esta área é exclusiva de administradores.</p><a href="/">Voltar ao painel</a></html>',status_code=403,headers={'Cache-Control':'no-store, private'})
        return FileResponse(ROOT/'cloud'/'templates'/'admin.html',headers={'Cache-Control':'no-store, private'})

    @router.get('/me')
    async def me(user=Depends(administrator)):
        return {'id':user['id'],'name':user['name'],'is_admin':True}

    @router.get('/overview')
    async def overview(start:date|None=None,end:date|None=None):
        return await run(service().overview,dates(start,end))

    @router.get('/customers')
    async def customers(q:str=Query('',max_length=120),status:Literal['all','enabled','blocked','unlinked']='all',
            credit:Literal['all','zero','positive','reserved']='all',order:Literal['newest','oldest','credits','participations']='newest',
            page:int=Query(1,ge=1,le=100000),size:int=Query(20,ge=1,le=100),start:date|None=None,end:date|None=None,new_only:bool=False):
        return await run(service().customer_list,q.strip(),status,credit,order,page,size,dates(start,end) if new_only else None)

    @router.get('/customers/{user_id}')
    async def customer(user_id:str):
        return await run(service().customer_detail,user_id)

    async def mutation(user,fn,*args):
        _,db=environment()
        if not await asyncio.to_thread(db.rate_limit,'admin-action:'+user['id'],30):
            raise HTTPException(429,'Aguarde um minuto antes de fazer mais alterações.')
        return await run(fn,user['id'],*args)

    @router.post('/customers/{user_id}/credits')
    async def grant(user_id:str,payload:Grant,user=Depends(administrator)):
        if not payload.confirmed:
            raise HTTPException(422,'Confirme a operação após conferir os dados.')
        return await mutation(user,service().grant,user_id,payload.amount,payload.reference,payload.reason)

    @router.post('/customers/{user_id}/access')
    async def access(user_id:str,payload:Access,user=Depends(administrator)):
        if not payload.confirmed:
            raise HTTPException(422,'Confirme a operação após conferir os dados.')
        return await mutation(user,service().access,user_id,payload.blocked,payload.reference,payload.reason)

    @router.get('/rounds')
    async def rounds(q:str=Query('',max_length=120),status:Literal['all','active','review','confirmed','uncertain','interrupted','cancelled','expired','failed','simulated','disconnected']='all',
            mode:Literal['all','real','simulation']='all',start:date|None=None,end:date|None=None,
            page:int=Query(1,ge=1,le=100000),size:int=Query(20,ge=1,le=100)):
        return await run(service().round_list,dates(start,end),q.strip(),status,mode,page,size)

    @router.get('/rounds/{round_id}')
    async def round_detail(round_id:str):
        return await run(service().round_detail,round_id)

    @router.post('/rounds/{round_id}/resolve')
    async def resolve(round_id:str,payload:Resolution,user=Depends(administrator)):
        if not payload.confirmed:
            raise HTTPException(422,'Confirme a operação após conferir os dados.')
        return await mutation(user,service().resolve,round_id,payload.sent,payload.reference,payload.reason)

    @router.get('/credits')
    async def credits(q:str=Query('',max_length=120),kind:Literal['all','grant','welcome','reserve','consumed','released','review']='all',
            start:date|None=None,end:date|None=None,page:int=Query(1,ge=1,le=100000),size:int=Query(20,ge=1,le=100)):
        return await run(service().ledger,dates(start,end),q.strip(),kind,page,size)

    @router.get('/audit')
    async def audit(page:int=Query(1,ge=1,le=100000),size:int=Query(20,ge=1,le=100)):
        return await run(service().audit,page,size)

    app.include_router(router)
