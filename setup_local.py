"""Настройка приложения через раздельные технические полномочия PostgreSQL."""
import argparse
import getpass
import os
from pathlib import Path
import secrets
import subprocess
import sys
import warnings

from dotenv import dotenv_values, set_key
import psycopg

from config.db_privileges import APP_ROLE, MIGRATION_ROLE, apply_runtime_grants

BASE_DIR = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Только обычное подключение; файлы миграций и тестов не читаются')
    parser.add_argument('--password', action='store_true', help='Скрыто запросить пароль incidents_app')
    parser.add_argument('--credentials-only', action='store_true')
    options = parser.parse_args()
    path = BASE_DIR / '.env'
    if not path.exists():
        print('Нет .env. Выполните configure_postgres.py: он создаст технические роли.')
        return 1
    values = dotenv_values(path)
    user = os.getenv('POSTGRES_USER', values.get('POSTGRES_USER', APP_ROLE))
    if user != APP_ROLE:
        print('Обычное подключение должно использовать incidents_app. Выполните configure_postgres.py.')
        return 1
    password = os.getenv('POSTGRES_PASSWORD', values.get('POSTGRES_PASSWORD') or '')
    if options.password or password in ('', 'CHANGE_ME'):
        if options.check:
            print('Пароль incidents_app не настроен. Выполните configure_postgres.py.')
            return 1
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', getpass.GetPassWarning)
                password = getpass.getpass('Пароль incidents_app (ввод скрыт): ')
        except (getpass.GetPassWarning, EOFError):
            print('Скрытый ввод недоступен. Используйте локальный терминал.')
            return 1
    arguments = {key: os.getenv(env, values.get(env) or default) for key, env, default in (
        ('dbname', 'POSTGRES_DB', 'helpdesk_app'), ('host', 'POSTGRES_HOST', '127.0.0.1'), ('port', 'POSTGRES_PORT', '5432'))}
    try:
        with psycopg.connect(**arguments, user=APP_ROLE, password=password, connect_timeout=5) as connection:
            if connection.execute('SHOW server_encoding').fetchone()[0] != 'UTF8':
                raise ValueError('Кодировка')
            flags = connection.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=current_user').fetchone()
            if any(flags):
                raise ValueError('Привилегированная роль')
            if connection.execute("SELECT has_schema_privilege('public','CREATE') OR has_database_privilege(current_database(),'CREATE') OR has_database_privilege(current_database(),'TEMP')").fetchone()[0]:
                raise ValueError('Избыточные права')
    except (psycopg.Error, ValueError):
        print('Подключение incidents_app не подтверждено или права избыточны. Проверьте configure_postgres.py.')
        return 1
    print('Подключение incidents_app успешно: UTF8, без административных прав.')
    if options.check:
        return 0
    set_key(str(path), 'POSTGRES_PASSWORD', password)
    if len(values.get('DJANGO_SECRET_KEY') or '') < 50:
        set_key(str(path), 'DJANGO_SECRET_KEY', secrets.token_urlsafe(64))
    if options.credentials_only:
        return 0
    migration = dotenv_values(BASE_DIR / '.env.migrate')
    if migration.get('POSTGRES_USER') != MIGRATION_ROLE or not migration.get('POSTGRES_PASSWORD'):
        print('Нет учётной записи миграций. Выполните configure_postgres.py.')
        return 1
    child_env = os.environ.copy()
    child_env.pop('DJANGO_SETTINGS_MODULE', None)
    child_env['POSTGRES_USER'] = APP_ROLE
    child_env['POSTGRES_PASSWORD'] = password
    for command in (['check'], ['migrate', '--noinput'], ['init_data']):
        result = subprocess.run([sys.executable, 'manage.py', *command, '--settings=config.migration_settings'], cwd=BASE_DIR, env=child_env)
        if result.returncode:
            return result.returncode
    try:
        with psycopg.connect(**arguments, user=MIGRATION_ROLE, password=migration['POSTGRES_PASSWORD'], connect_timeout=5) as connection:
            apply_runtime_grants(connection)
    except psycopg.Error:
        print('Не удалось обновить права после миграций.')
        return 1
    for command in (['verify_db'], ['verify_privileges']):
        result = subprocess.run([sys.executable, 'manage.py', *command], cwd=BASE_DIR, env=child_env)
        if result.returncode:
            return result.returncode
    print('Настройка завершена: миграции выполнены владельцем схемы, приложение использует ограниченные права.')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print('\nНастройка отменена.')
        raise SystemExit(1)
