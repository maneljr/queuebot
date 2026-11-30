import argparse
import secrets
from pathlib import Path

from cryptography.fernet import Fernet

from .database import Database
from .settings import Settings


def main():
    parser = argparse.ArgumentParser(description='Configuração do Queuebot (não conecta ao Telegram).')
    parser.add_argument('command', choices=['generate-key', 'generate-invite', 'init', 'check', 'invite', 'customers', 'grant-credits'])
    parser.add_argument('--name', default='Amigo')
    parser.add_argument('--customer-id')
    parser.add_argument('--credits', type=int)
    parser.add_argument('--reference')
    args = parser.parse_args()
    if args.command == 'grant-credits' and (not args.customer_id or not args.credits or args.credits < 1 or not args.reference):
        parser.error('Use --customer-id, --credits positivo e --reference unica.')
    if args.command == 'generate-key':
        print(Fernet.generate_key().decode())
        return
    if args.command == 'generate-invite':
        print(secrets.token_urlsafe(32))
        return
    settings = Settings.load(worker=True)
    db = Database(settings.database_url, settings.encryption_key, signup_credits=settings.signup_credits)
    try:
        if args.command == 'init':
            db.initialize()
            db.bootstrap(settings.bootstrap_code)
            print('Tabelas inicializadas com RLS. Nenhuma sessão foi conectada.')
        elif args.command == 'check':
            print('Configuração válida. Worker online: ' + str(db.worker_online()))
        elif args.command == 'customers':
            for user in db.list_users():
                if user['telegram_id']:
                    print(user['id'], user['name'], '@' + (user['username'] or '-'),
                          'disponiveis=' + str(user['credits_available']),
                          'reservados=' + str(user['credits_reserved']))
        elif args.command == 'grant-credits':
            db.grant_credits(args.customer_id, args.credits, args.reference)
            print('Recarga registrada. Saldo disponivel: ' + str(db.customer(args.customer_id)['credits_available']))
        elif args.command == 'invite':
            result = db.invite(args.name)
            print(settings.app_url + '/#invite=' + result['code'])
    finally:
        db.engine.dispose()


if __name__ == '__main__':
    main()
