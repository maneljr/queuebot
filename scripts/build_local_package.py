"""Build a private Windows ZIP from this machine's pinned, working interpreter."""
import argparse
from datetime import datetime
from importlib.metadata import distribution
import json
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from dotenv import dotenv_values
from local_config import cloud_config_path, private_home


PACKAGES = dict(telethon='telethon', cryptg='cryptg', pyaes='pyaes', rsa='rsa', pyasn1='pyasn1', tzdata='tzdata')
PINS = dict(telethon='1.45.0', cryptg='0.6.1', pyaes='1.6.1', rsa='4.9.1', pyasn1='0.6.5', tzdata='2026.6')
SOURCE_FILES = ('core.py', 'permissions.py', 'cloud/__init__.py', 'cloud/runner.py', 'cloud/telegram_hold.py', 'cloud/scheduled_engine.py',
                'local_client/__init__.py', 'local_client/console.py', 'local_client/scheduled.py')


def application_config(credentials):
    values = dotenv_values(credentials)
    api_id = int(os.environ.get('TELEGRAM_API_ID') or values.get('TELEGRAM_API_ID') or 0)
    api_hash = os.environ.get('TELEGRAM_API_HASH') or values.get('TELEGRAM_API_HASH') or ''
    if api_id <= 0 or not re.fullmatch('[a-fA-F0-9]{32}', api_hash):
        raise ValueError('Configure TELEGRAM_API_ID e TELEGRAM_API_HASH no arquivo privado antes de gerar o pacote.')
    # Whitelist: never copy the original .env or any hosted service credentials.
    return dict(api_id=api_id, api_hash=api_hash)


def runtime_ignore(folder, names):
    ignored = {'__pycache__', 'site-packages', 'test', 'tests', 'idlelib', 'tkinter', 'turtledemo',
               'ensurepip', 'venv', 'config-3.12', '__phello__'}
    return [name for name in names if name in ignored or name.endswith(('.pyc', '.pyo'))]


def make_package(output_root, credentials):
    if os.name != 'nt' or sys.version_info[:2] != (3, 12):
        raise ValueError('Gere este pacote com CPython 3.12 no Windows x64.')
    if sys.maxsize <= 2**32:
        raise ValueError('Use Python de 64 bits.')
    output_root = Path(output_root).expanduser().resolve()
    if output_root == ROOT or ROOT in output_root.parents:
        raise ValueError('O pacote contém configuração privada e deve ser gerado fora do repositório.')
    config = application_config(credentials)
    for package, version in PINS.items():
        if distribution(package).version != version:
            raise ValueError('Atualize o ambiente conforme requirements.txt antes de empacotar: '+package)
    name = 'Queuebot-Local-Windows-'+datetime.now().strftime('%Y%m%d-%H%M%S')
    folder = output_root/name
    folder.mkdir(parents=True, exist_ok=False)
    runtime = folder/'_runtime'
    runtime.mkdir()
    base = Path(sys.base_prefix)
    # Explicit runtime layout: no venv activation or original absolute paths.
    for name in ('python.exe', 'python3.dll', 'python312.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'LICENSE.txt'):
        shutil.copy2(base/name, runtime/name)
    shutil.copytree(base/'DLLs', runtime/'DLLs', ignore=runtime_ignore)
    shutil.copytree(base/'Lib', runtime/'Lib', ignore=runtime_ignore)
    site = runtime/'Lib'/'site-packages'
    site.mkdir(exist_ok=True)
    for package, module in PACKAGES.items():
        dist = distribution(package)
        source = Path(dist.locate_file(module))
        if not source.is_dir():
            raise ValueError('Layout de pacote não suportado: '+package)
        shutil.copytree(source, site/module, ignore=runtime_ignore)
        # Keep package metadata and third-party licenses.
        metadata = Path(dist._path)
        shutil.copytree(metadata, site/metadata.name, ignore=runtime_ignore)
    app = folder/'app'
    for relative in SOURCE_FILES:
        target = app/relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT/relative, target)
    for name in ('Iniciar Queuebot.cmd', 'Queuebot.ps1'):
        shutil.copy2(ROOT/'local_client'/name, folder/name)
    (folder/'aplicativo.json').write_text(json.dumps(config), encoding='utf-8')
    (folder/'LEIA-ME.txt').write_text(
        'QUEUEBOT LOCAL — WINDOWS 10/11, 64 bits\n\n'
        '1. Clique com o botão direito no ZIP e escolha Extrair tudo.\n'
        '2. Abra a pasta extraída e dê dois cliques em Iniciar Queuebot.\n'
        '3. Conecte sua própria conta, escolha o grupo pelo número e digite sua mensagem.\n'
        '4. Escolha modo 1 (evento) ou modo 2 (horario agendado, em Brasilia).\n'
        '   No agendamento, use 20:00 para hoje ou data completa como 10/12/2026 20:00.\n'
        '   Confira a data, o horario, o grupo e a mensagem e aperte Enter para preparar.\n'
        '   As tentativas comecam 10 segundos antes e terminam 2 minutos depois.\n'
        '   Sem pausa extra: aguarda cada resposta antes de tentar novamente. Teto: 10000 tentativas.\n'
        '   Confirmação, resposta incerta ou FloodWait encerram a execução imediatamente.\n'
        '5. Mantenha a janela aberta, com internet e o computador sem suspender.\n\n'
        'O grupo precisa estar bloqueado e você precisa ser participante comum.\n'
        'Quando o administrador liberar, será enviada uma única mensagem.\n'
        'Ctrl+C cancela. Modo evento espera ate 12 horas; agendamento aceita as proximas 24 horas.\n'
        'O login fica salvo somente no seu perfil do Windows, em %LOCALAPPDATA%\\QueuebotLocal.\n'
        'Após conectar: Enter continua; 2 troca a conta; 3 desconecta e sai; 0 sai mantendo o login.\n'
        'Código e senha devem ser digitados somente neste terminal.\n'
        'Em caso de envio sem confirmação, confira o histórico antes de abrir novamente.\n\n'
        'Este é um pacote pessoal de testes. Ele não utiliza os créditos nem o banco do painel online.\n'
        'A configuração do aplicativo acompanha o pacote: compartilhe somente com o destinatário, sem publicação pública.\n'
        'Não há atualização automática nem necessidade de instalar Python.\n', encoding='utf-8')
    smoke = subprocess.run([str(runtime/'python.exe'), '-X', 'utf8', '-I', '-u', str(app/'local_client'/'console.py'), '--self-check'],
                           cwd=str(output_root), capture_output=True, text=True, encoding='utf-8', timeout=30)
    if smoke.returncode or not smoke.stdout or 'Queuebot local pronto' not in smoke.stdout:
        raise ValueError('A verificação offline do pacote falhou: '+smoke.stderr[-1000:])
    # Ensure isolated Python resolved packages inside the portable folder itself.
    check = 'import sys,telethon,cryptg,json; print(json.dumps([sys.prefix,telethon.__file__,cryptg.__file__]))'
    process = subprocess.run([str(runtime/'python.exe'), '-X', 'utf8', '-I', '-c', check], cwd=str(output_root),
                             capture_output=True, text=True, encoding='utf-8', timeout=30)
    resolved = json.loads(process.stdout)
    if process.returncode or any(not Path(item).resolve().is_relative_to(runtime.resolve()) for item in resolved):
        raise ValueError('O pacote depende de arquivos fora da pasta portátil.')
    (folder/'version.json').write_text(json.dumps(dict(python=sys.version.split()[0], packages=PINS,
        offline_check=True, architecture='Windows x64',
        source_sha256={relative:hashlib.sha256((app/relative).read_bytes()).hexdigest()
                       for relative in SOURCE_FILES}), indent=2), encoding='utf-8')
    archive = folder.with_suffix('.zip')
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zipped:
        for file in sorted(folder.rglob('*')):
            if file.is_file():
                if '__pycache__' in file.parts or file.suffix in ('.pyc', '.pyo'):
                    continue
                if file.suffix in ('.session', '.env', '.sqlite', '.db'):
                    raise ValueError('Arquivo privado inesperado na distribuição.')
                zipped.write(file, Path(folder.name)/file.relative_to(folder))
    print('Pacote privado criado:', archive)
    print(f'Tamanho: {archive.stat().st_size/1024/1024:.1f} MB. Verificação offline concluída.')
    return archive


def main():
    parser = argparse.ArgumentParser(description='Gera ZIP pessoal portátil; nunca publica ou inclui sessões existentes.')
    parser.add_argument('--credentials', type=Path, default=cloud_config_path())
    parser.add_argument('--output', type=Path, default=private_home()/'packages')
    args = parser.parse_args()
    make_package(args.output, args.credentials)


if __name__ == '__main__':
    main()
