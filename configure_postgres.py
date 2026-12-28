"""Однократное разделение технических полномочий PostgreSQL без удаления данных."""
import argparse
from datetime import datetime
import getpass
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import warnings

from dotenv import dotenv_values, set_key
import psycopg
from psycopg import sql

from config.db_privileges import APP_ROLE, MIGRATION_ROLE, TEST_ROLE, TABLE_PRIVILEGES, apply_runtime_grants

BASE_DIR = Path(__file__).resolve().parent


def fingerprint(connection):
    result = {}
    for table in TABLE_PRIVILEGES:
        rows = connection.execute(sql.SQL('SELECT row_to_json(row)::text FROM public.{} row ORDER BY row_to_json(row)::text').format(sql.Identifier(table))).fetchall()
        digest = hashlib.sha256()
        for row in rows:
            digest.update(row[0].encode('utf-8') + b'\n')
        result[table] = {'count': len(rows), 'sha256': digest.hexdigest()}
    return result


def hidden_password():
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        return getpass.getpass('Пароль администратора PostgreSQL (ввод скрыт): ')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--admin-user', default='postgres', help='Технический администратор PostgreSQL')
    options = parser.parse_args()
    if not (BASE_DIR / '.env').exists():
        (BASE_DIR / '.env').write_text((BASE_DIR / '.env.example').read_text(encoding='utf-8'), encoding='utf-8')
    values = dotenv_values(BASE_DIR / '.env')
    database = values.get('POSTGRES_DB', 'helpdesk_app')
    if database != 'helpdesk_app':
        raise ValueError('Эта настройка разрешена только для проверенной базы helpdesk_app.')
    password = values.get('POSTGRES_PASSWORD') if values.get('POSTGRES_USER') == options.admin_user else hidden_password()
    if not password:
        raise ValueError('Нужен пароль администратора.')
    arguments = {'dbname': database, 'host': values.get('POSTGRES_HOST', '127.0.0.1'),
                 'port': values.get('POSTGRES_PORT', '5432'), 'user': options.admin_user, 'password': password}
    with psycopg.connect(**arguments) as connection:
        if not connection.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0]:
            raise ValueError('Настройка требует администратора PostgreSQL, не прикладной роли.')
        tables = {row[0] for row in connection.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")}
        if tables and tables != set(TABLE_PRIVILEGES):
            raise ValueError('Состав базы отличается от проверенных 18 таблиц. Изменения не выполнены.')
        before = fingerprint(connection) if tables else {}
        technical = {}
        for role, path in [(APP_ROLE, '.env'), (MIGRATION_ROLE, '.env.migrate'), (TEST_ROLE, '.env.test')]:
            stored = dotenv_values(BASE_DIR / path) if (BASE_DIR / path).exists() else {}
            exists = connection.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (role,)).fetchone()
            if exists and (stored.get('POSTGRES_USER') != role or not stored.get('POSTGRES_PASSWORD')):
                raise ValueError('Имя технической роли уже занято без подтверждённых локальных настроек.')
            technical[role] = stored['POSTGRES_PASSWORD'] if exists else secrets.token_urlsafe(40)
        binary_dir = Path(os.getenv('ProgramFiles', 'C:/Program Files')) / 'PostgreSQL' / '17' / 'bin'
        dump_tool = shutil.which('pg_dump') or str(binary_dir / 'pg_dump.exe')
        restore_tool = shutil.which('pg_restore') or str(binary_dir / 'pg_restore.exe')
        backup_dir = BASE_DIR / '.backups'
        backup_dir.mkdir(exist_ok=True)
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S') + '_' + secrets.token_hex(3)
        backup = backup_dir / ('before_privileges_' + stamp + '.dump')
        env = os.environ.copy()
        env['PGPASSWORD'] = password
        dumped = subprocess.run([dump_tool, '-h', arguments['host'], '-p', arguments['port'], '-U', options.admin_user,
            '-d', database, '-Fc', '-f', str(backup)], env=env, capture_output=True)
        if dumped.returncode or subprocess.run([restore_tool, '--list', str(backup)], capture_output=True).returncode:
            raise ValueError('Резервная копия не подтверждена; изменения не начаты.')
        metadata = {'database': database, 'backup': str(backup.relative_to(BASE_DIR)), 'rows': before,
                    'owners': connection.execute("SELECT tablename,tableowner FROM pg_tables WHERE schemaname='public'").fetchall(),
                    'schema_acl': connection.execute("SELECT nspname,nspacl::text FROM pg_namespace WHERE nspname='public'").fetchall(),
                    'database_acl': connection.execute('SELECT datacl::text FROM pg_database WHERE datname=current_database()').fetchone()[0]}
        (backup_dir / ('before_privileges_' + stamp + '.json')).write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
        # Файлы с новыми паролями создаются до изменения ролей; основной .env переключается последним.
        for role, filename in [(MIGRATION_ROLE, '.env.migrate'), (TEST_ROLE, '.env.test')]:
            path = BASE_DIR / filename
            path.touch(exist_ok=True)
            set_key(str(path), 'POSTGRES_USER', role)
            set_key(str(path), 'POSTGRES_PASSWORD', technical[role])
        for role, role_password in technical.items():
            exists = connection.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (role,)).fetchone()
            encrypted = connection.pgconn.encrypt_password(role_password.encode(), role.encode(), b'scram-sha-256').decode()
            privileges = 'CREATEDB' if role == TEST_ROLE else 'NOCREATEDB'
            statement = 'ALTER ROLE' if exists else 'CREATE ROLE'
            connection.execute(sql.SQL('{} {} LOGIN NOSUPERUSER NOCREATEROLE {} NOREPLICATION NOBYPASSRLS PASSWORD {}').format(
                sql.SQL(statement), sql.Identifier(role), sql.SQL(privileges), sql.Literal(encrypted)))
            memberships = connection.execute('SELECT parent.rolname FROM pg_auth_members m JOIN pg_roles parent ON parent.oid=m.roleid JOIN pg_roles member ON member.oid=m.member WHERE member.rolname=%s', (role,)).fetchall()
            if memberships:
                raise ValueError('У технической роли обнаружено постороннее членство. Изменения отменены.')
        connection.execute(sql.SQL('ALTER DATABASE {} OWNER TO {}').format(sql.Identifier(database), sql.Identifier(MIGRATION_ROLE)))
        connection.execute(sql.SQL('ALTER SCHEMA public OWNER TO {}').format(sql.Identifier(MIGRATION_ROLE)))
        for table in TABLE_PRIVILEGES:
            if table not in tables:
                continue
            connection.execute(sql.SQL('ALTER TABLE public.{} OWNER TO {}').format(sql.Identifier(table), sql.Identifier(MIGRATION_ROLE)))
        connection.execute(sql.SQL('REVOKE ALL ON DATABASE {} FROM {}').format(sql.Identifier(database), sql.Identifier(TEST_ROLE)))
        # Только владелец схемы предоставляет права текущим и будущим объектам.
        connection.execute(sql.SQL('SET LOCAL ROLE {}').format(sql.Identifier(MIGRATION_ROLE)))
        apply_runtime_grants(connection)
        connection.execute('RESET ROLE')
        after = fingerprint(connection) if tables else {}
        if before != after:
            raise ValueError('Содержимое таблиц изменилось. Транзакция отменена.')
        connection.commit()
    set_key(str(BASE_DIR / '.env'), 'POSTGRES_USER', APP_ROLE)
    set_key(str(BASE_DIR / '.env'), 'POSTGRES_PASSWORD', technical[APP_ROLE])
    if len(values.get('DJANGO_SECRET_KEY') or '') < 50:
        set_key(str(BASE_DIR / '.env'), 'DJANGO_SECRET_KEY', secrets.token_urlsafe(64))
    artifact = BASE_DIR / '.artifacts'
    artifact.mkdir(exist_ok=True)
    (artifact / 'privilege_data_preservation.json').write_text(json.dumps({'before': before, 'after': after, 'identical': before == after}, indent=2), encoding='utf-8')
    print('Роли PostgreSQL созданы, владельцы отделены, права приложения ограничены.')
    print('Все 18 таблиц: количество строк и SHA256 содержимого совпадают до/после.')
    print('Резервная копия:', backup.relative_to(BASE_DIR))
    print('Обычное подключение переключено на', APP_ROLE, '; пароли не выводились.')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (psycopg.Error, ValueError, OSError, getpass.GetPassWarning, EOFError):
        print('Настройка PostgreSQL не завершена. Проверьте доступ администратора, состав БД и локальные файлы. Секреты не выводятся.')
        raise SystemExit(1)
