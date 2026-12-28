"""Матрица технических прав PostgreSQL. Предметные модели не изменяет."""
from psycopg import sql

APP_ROLE = 'incidents_app'
MIGRATION_ROLE = 'incidents_migrator'
TEST_ROLE = 'incidents_test'

# Только операции, используемые пользовательским интерфейсом и Django-сессиями.
TABLE_PRIVILEGES = {
    'roles': ('SELECT',),
    'statuses': ('SELECT',),
    'users': ('SELECT', 'INSERT', 'UPDATE'),
    'categories': ('SELECT', 'INSERT', 'UPDATE', 'DELETE'),
    'assets': ('SELECT', 'INSERT', 'UPDATE', 'DELETE'),
    'incidents': ('SELECT', 'INSERT', 'UPDATE'),
    'incident_history': ('SELECT', 'INSERT'),
    'work_schedule': ('SELECT', 'UPDATE'),
    'system_policy': ('SELECT', 'UPDATE'),
    'django_session': ('SELECT', 'INSERT', 'UPDATE', 'DELETE'),
    'django_admin_log': ('SELECT', 'INSERT'),
    'django_migrations': ('SELECT',),
    'django_content_type': ('SELECT',),
    'auth_permission': ('SELECT',),
    'auth_group': ('SELECT',),
    'auth_group_permissions': ('SELECT',),
    'users_groups': ('SELECT',),
    'users_user_permissions': ('SELECT',),
}


def apply_runtime_grants(connection):
    """Владелец схемы вызывает после миграций; новые неизвестные таблицы закрыты."""
    database = connection.execute('SELECT current_database()').fetchone()[0]
    connection.execute(sql.SQL('REVOKE ALL ON DATABASE {} FROM PUBLIC, {}').format(sql.Identifier(database), sql.Identifier(APP_ROLE)))
    connection.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO {}').format(sql.Identifier(database), sql.Identifier(APP_ROLE)))
    connection.execute(sql.SQL('REVOKE ALL ON SCHEMA public FROM PUBLIC, {}').format(sql.Identifier(APP_ROLE)))
    connection.execute(sql.SQL('GRANT USAGE ON SCHEMA public TO {}').format(sql.Identifier(APP_ROLE)))
    connection.execute(sql.SQL('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC, {}').format(sql.Identifier(APP_ROLE)))
    connection.execute(sql.SQL('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC, {}').format(sql.Identifier(APP_ROLE)))
    connection.execute('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM PUBLIC')
    connection.execute('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM PUBLIC')
    existing = {row[0] for row in connection.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")}
    for table, permissions in TABLE_PRIVILEGES.items():
        if table not in existing:
            continue
        connection.execute(sql.SQL('GRANT {} ON TABLE public.{} TO {}').format(
            sql.SQL(', ').join(map(sql.SQL, permissions)), sql.Identifier(table), sql.Identifier(APP_ROLE)))
    sequences = connection.execute("""
        SELECT sequence.relname, parent.relname
        FROM pg_class sequence
        JOIN pg_namespace ns ON ns.oid = sequence.relnamespace
        JOIN pg_depend dependency ON dependency.objid = sequence.oid AND dependency.deptype IN ('a', 'i')
        JOIN pg_class parent ON parent.oid = dependency.refobjid
        WHERE sequence.relkind = 'S' AND ns.nspname = 'public'
    """).fetchall()
    for sequence, table in sequences:
        if 'INSERT' in TABLE_PRIVILEGES.get(table, ()):
            connection.execute(sql.SQL('GRANT USAGE ON SEQUENCE public.{} TO {}').format(sql.Identifier(sequence), sql.Identifier(APP_ROLE)))
