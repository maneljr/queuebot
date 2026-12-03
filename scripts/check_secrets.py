"""Revisa candidatos ao Git sem imprimir credenciais. Nao substitui revisao humana."""
import fnmatch
import re
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from local_config import private_home, cloud_config_path

TEMPLATES = {'.env.example', '.env.cloud.example'}
LOCAL_DOCS = {'doc/supabase.md', 'doc/validation.md', 'doc/product.md', 'doc/design.md'}
PRIVATE_DIRS = {'data', 'versions', 'work', 'outputs', 'sessions', '.sessions',
                'runtime', 'storage', 'private', '.private', 'secrets', '.secrets',
                'logs', 'backup', 'backups', 'exports', '.vercel', '.supabase', '.terraform'}
PRIVATE_NAMES = {'runtime.env', 'deploy.env', '.env', '.envrc', '.flaskenv', '.netrc', '_netrc', '.npmrc', '.pypirc',
                 '.pgpass', '.pg_service.conf', 'session.txt', 'string_session.txt'}
PRIVATE_GLOBS = ('*.session*', '*.sqlite*', '*.db', '*.db-*', '*.pem', '*.key',
                 '*.p12', '*.pfx', '*.jks', '*.keystore', 'id_rsa*', 'id_ed25519*',
                 'credentials*.json', 'service-account*.json', 'service_account*.json',
                 'secrets.json', 'secrets.*', '*.tfstate*', '*.tfvars', '*.tfvars.json',
                 '*.zip', '*.7z', '*.rar', '*.bak', '*.backup', '*.log', '*.log.*')
TOKEN_PATTERNS = {
    'chave privada': re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----'),
    'token GitHub': re.compile(rb'\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})\b'),
    'token Supabase privilegiado': re.compile(rb'\b(?:sbp_[A-Za-z0-9]{25,}|sb_secret_[A-Za-z0-9_-]{20,})\b'),
    'token Telegram bot': re.compile(rb'\b[0-9]{6,12}:[A-Za-z0-9_-]{30,}\b'),
    'chave de acesso AWS': re.compile(rb'\b(?:AKIA|ASIA)[A-Z0-9]{16}\b'),
    'token de servico': re.compile(rb'\b(?:sk-proj-|sk-live-|sk_live_|vcp_)[A-Za-z0-9_-]{24,}\b'),
}
DATABASE_URI = re.compile(rb'postgres(?:ql)?(?:\+psycopg)?://[^\s:\x22\x27]+:([^\s@\x22\x27]+)@[^\s\x22\x27]+', re.I)
ASSIGNMENT = re.compile(rb'''(?:TELEGRAM_API_HASH|SESSION_ENCRYPTION_KEY|BOOTSTRAP_INVITE_CODE|SUPABASE_SERVICE_ROLE_KEY|VERCEL_TOKEN|GH_TOKEN|GITHUB_TOKEN)[\x22\x27]?\s*[:=]\s*[\x22\x27]([^\x22\x27\r\n]{16,})[\x22\x27]''', re.I)


def placeholder(value):
    value = value.decode('utf-8', errors='ignore').lower()
    return any(marker in value for marker in ('placeholder', 'your-password', 'your_password',
        'senha', 'preencha', 'gerar_com', 'change_me', 'changeme', 'example',
        'unit-test', 'test-only', 'referencia')) or value in ('password', 'postgres')


def private_path(relative):
    path = Path(relative.replace('\\', '/'))
    name = path.name.lower()
    normalized = path.as_posix().lower()
    if normalized in LOCAL_DOCS or normalized.startswith('doc/versions/'):
        return True
    if any(part.lower() in PRIVATE_DIRS for part in path.parts[:-1]):
        return True
    if normalized == 'doc/secrets.md' or (name in TEMPLATES and len(path.parts) == 1):
        return False
    return (name in PRIVATE_NAMES or name.startswith('.env.')
            or any(fnmatch.fnmatchcase(name, pattern) for pattern in PRIVATE_GLOBS))


def scan_content(content, known):
    findings = []
    for label, value in known.items():
        if value and value in content:
            findings.append('contem credencial conhecida: ' + label)
    for label, pattern in TOKEN_PATTERNS.items():
        if pattern.search(content):
            findings.append('possivel ' + label)
    if any(not placeholder(match.group(1)) for match in DATABASE_URI.finditer(content)):
        findings.append('URI PostgreSQL com senha literal')
    if any(not placeholder(match.group(1)) for match in ASSIGNMENT.finditer(content)):
        findings.append('possivel segredo atribuido literalmente')
    return findings


def candidates(root):
    result = subprocess.run(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                            cwd=root, capture_output=True)
    if result.returncode:
        raise RuntimeError('Inicialize o repositorio com git init antes desta verificacao.')
    return sorted(set(part.decode('utf-8', 'surrogateescape') for part in result.stdout.split(b'\0') if part))


def known_values():
    values = {}
    for path in (ROOT/'.env', ROOT/'.env.cloud', private_home()/'cli.env', cloud_config_path()):
        if not path.is_file():
            continue
        for label, value in dotenv_values(path).items():
            if label in ('TELEGRAM_API_HASH', 'SESSION_ENCRYPTION_KEY', 'DATABASE_URL',
                         'WORKER_DATABASE_URL', 'BOOTSTRAP_INVITE_CODE') and value and len(value) >= 16:
                if value != 'preencha_aqui':
                    values[label] = value.encode()
    return values


def main():
    try:
        paths, known = candidates(ROOT), known_values()
    except (RuntimeError, ValueError) as exc:
        print(str(exc))
        return 1
    failures = []
    for relative in paths:
        path = ROOT / relative
        if private_path(relative):
            failures.append(relative + ': arquivo privado ou artefato local')
        elif path.is_symlink():
            failures.append(relative + ': link simbolico exige revisao manual')
        elif path.is_file():
            failures.extend(relative + ': ' + label for label in scan_content(path.read_bytes(), known))
    if failures:
        print('Publicacao bloqueada. Revise os arquivos abaixo (valores ocultos):')
        print('\n'.join(failures))
        return 1
    print(f'{len(paths)} candidatos ao Git revisados: sem arquivos privados ou padroes de credenciais detectados.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
