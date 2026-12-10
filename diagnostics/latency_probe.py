"""Read-only comparison of transport ping, Telegram state and group permission RPCs."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import secrets
import time
import uuid

from telethon import functions
from local_config import private_home, cloud_config_path
from .benchmark import TelegramAdapter, SessionLocks, config_read
from .queue_probe import private_path, session_path
from .benchmark_engine import RateLimited
from .benchmark_report import lossless


async def probe(cfg, credentials, output, samples=5):
    if not 1 <= samples <= 10:
        raise ValueError('Use de 1 a 10 amostras por operacao.')
    adapter=TelegramAdapter(cfg,credentials)
    result=dict(schema_version=1,started_utc=datetime.now(timezone.utc).isoformat(),
        status='running',transport=cfg['transport'],samples=samples,observations=[])
    folder=private_path(output)/('rpc-probe-'+uuid.uuid4().hex)
    try:
        await adapter.preflight()
        for sample in range(samples):
            for session,operation,request in (
                ('participant','ping',functions.PingRequest(secrets.randbits(63))),
                ('participant','get_state',functions.updates.GetStateRequest()),
                ('participant','get_channels',functions.channels.GetChannelsRequest([adapter.peers['participant']])),
                ('admin','ping',functions.PingRequest(secrets.randbits(63)))):
                start=time.perf_counter_ns()
                _, end=await adapter.rpc(session,'latency_probe',request)
                result['observations'].append(dict(sample=sample,session=session,operation=operation,
                    request_ns=start,response_ns=end,rpc_ms=(end-start)/1e6))
            if sample+1 < samples:
                await asyncio.sleep(2)
        result['status']='complete'
    except Exception as exc:
        result['status']='error'
        result['error_type']=type(exc).__name__
        if isinstance(exc,RateLimited):
            result['required_wait_seconds']=exc.seconds
    finally:
        await adapter.disconnect()
        result['calls']=dict(adapter.calls)
        result['flood_events']=adapter.floods
        result['group_changes']=0
        result['messages_sent']=0
        folder.mkdir(parents=True,exist_ok=True)
        (folder/'rpc-probe.json').write_text(json.dumps(lossless(result),indent=2),encoding='utf-8')
    return (0 if result['status']=='complete' else 1),folder


def main():
    parser=argparse.ArgumentParser(description='Mede ping e RPCs de leitura, sem mensagens ou mudancas no grupo.')
    parser.add_argument('--config',required=True)
    parser.add_argument('--credentials',default=str(cloud_config_path()))
    parser.add_argument('--samples',type=int,default=5)
    parser.add_argument('--output',default=str(private_home()/'diagnostics'/'benchmark-results'))
    args=parser.parse_args()
    logging.disable(logging.CRITICAL)
    cfg=config_read(args.config)
    with SessionLocks([session_path(cfg['controller']),session_path(cfg['participant'])]):
        code,folder=asyncio.run(probe(cfg,args.credentials,args.output,args.samples))
    print(f'Relatorio privado de RPCs: {folder}')
    return code


if __name__=='__main__':
    raise SystemExit(main())
