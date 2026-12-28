"""Проверки полномочий реальным отдельным соединением incidents_app."""
from uuid import uuid4

import psycopg
from psycopg import sql

from .db_privileges import APP_ROLE, MIGRATION_ROLE, TABLE_PRIVILEGES


def verify_runtime(connection):
    checks = []

    def require(condition, label):
        if not condition:
            raise ValueError(label)
        checks.append(label)

    row = connection.execute("""SELECT current_user, session_user, rolsuper, rolcreatedb, rolcreaterole,
        rolreplication, rolbypassrls FROM pg_roles WHERE rolname=current_user""").fetchone()
    require(row[0] == APP_ROLE and row[1] == APP_ROLE, 'Отдельное соединение приложения')
    require(not any(row[2:]), 'Нет SUPERUSER/CREATEDB/CREATEROLE/REPLICATION/BYPASSRLS')
    require(not connection.execute('SELECT EXISTS(SELECT 1 FROM pg_auth_members WHERE member=(SELECT oid FROM pg_roles WHERE rolname=current_user))').fetchone()[0], 'Нет членства в привилегированных ролях')
    require(not connection.execute('SELECT datdba=(SELECT oid FROM pg_roles WHERE rolname=current_user) FROM pg_database WHERE datname=current_database()').fetchone()[0], 'Приложение не владеет базой')
    require(not connection.execute("SELECT has_database_privilege(current_database(),'CREATE'),has_database_privilege(current_database(),'TEMP')").fetchone()[0], 'Нет CREATE в базе')
    require(not connection.execute("SELECT has_database_privilege(current_database(),'TEMP')").fetchone()[0], 'Нет TEMP в базе')
    require(connection.execute("SELECT has_schema_privilege('public','USAGE') AND NOT has_schema_privilege('public','CREATE')").fetchone()[0], 'USAGE без CREATE в public')
    require(not connection.execute("SELECT EXISTS(SELECT 1 FROM pg_tables WHERE schemaname='public' AND tableowner=current_user)").fetchone()[0], 'Приложение не владеет таблицами')

    for table, expected in TABLE_PRIVILEGES.items():
        for privilege in ('SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'):
            actual = connection.execute('SELECT has_table_privilege(%s,%s)', ('public.' + table, privilege)).fetchone()[0]
            require(actual == (privilege in expected), f'{table}: {privilege} соответствует матрице')

    sequence_rows = connection.execute("""
        SELECT sequence.relname, parent.relname FROM pg_class sequence
        JOIN pg_namespace ns ON ns.oid=sequence.relnamespace
        JOIN pg_depend d ON d.objid=sequence.oid AND d.deptype IN ('a','i')
        JOIN pg_class parent ON parent.oid=d.refobjid
        WHERE sequence.relkind='S' AND ns.nspname='public'
    """).fetchall()
    for sequence, table in sequence_rows:
        privileges = connection.execute('SELECT has_sequence_privilege(%s,\'USAGE\'),has_sequence_privilege(%s,\'SELECT\'),has_sequence_privilege(%s,\'UPDATE\')',
            ('public.' + sequence,) * 3).fetchone()
        require(privileges == ('INSERT' in TABLE_PRIVILEGES.get(table, ()), False, False), f'{sequence}: только необходимый USAGE')

    def denied(statement, label):
        try:
            with connection.transaction(force_rollback=True):
                connection.execute("SET LOCAL lock_timeout='2s'")
                connection.execute(statement)
        except psycopg.errors.InsufficientPrivilege:
            checks.append(label)
        else:
            raise ValueError('Не запрещено: ' + label)

    identifier = sql.Identifier('privilege_probe_' + uuid4().hex[:12])
    for statement, label in [
        (sql.SQL('CREATE TABLE public.{} (id integer)').format(identifier), 'CREATE TABLE запрещён'),
        (sql.SQL('CREATE SCHEMA {}').format(identifier), 'CREATE SCHEMA запрещён'),
        (sql.SQL('CREATE TEMP TABLE {} (id integer)').format(identifier), 'CREATE TEMP TABLE запрещён'),
        (sql.SQL('ALTER TABLE public.incidents ADD COLUMN {} integer').format(identifier), 'ALTER TABLE запрещён'),
        (sql.SQL('CREATE INDEX {} ON public.incidents(title)').format(identifier), 'CREATE INDEX запрещён'),
        ('DROP TABLE public.django_session', 'DROP TABLE запрещён'),
        ('TRUNCATE public.django_session', 'TRUNCATE запрещён'),
        (sql.SQL('CREATE ROLE {} NOLOGIN').format(identifier), 'CREATE ROLE запрещён'),
        (sql.SQL('ALTER ROLE {} SUPERUSER').format(sql.Identifier(APP_ROLE)), 'Повышение до SUPERUSER запрещено'),
        (sql.SQL('SET ROLE {}').format(sql.Identifier(MIGRATION_ROLE)), 'SET ROLE владельца запрещён'),
        (sql.SQL('GRANT {} TO {}').format(sql.Identifier(MIGRATION_ROLE), sql.Identifier(APP_ROLE)), 'Самостоятельная выдача членства запрещена'),
        ("SELECT pg_read_file('postgresql.conf',0,1)", 'Чтение серверных файлов запрещено'),
        ('UPDATE public.incident_history SET new_value=new_value WHERE FALSE', 'UPDATE истории запрещён'),
        ('DELETE FROM public.incident_history WHERE FALSE', 'DELETE истории запрещён'),
        ('DELETE FROM public.incidents WHERE FALSE', 'DELETE инцидентов запрещён'),
        ('UPDATE public.roles SET name=name WHERE FALSE', 'UPDATE ролей запрещён'),
        ('UPDATE public.statuses SET name=name WHERE FALSE', 'UPDATE статусов запрещён'),
        ('UPDATE public.django_migrations SET name=name WHERE FALSE', 'Изменение журнала миграций запрещено'),
    ]:
        denied(statement, label)

    # CREATE DATABASE не разрешён внутри транзакции: отдельная проверка в autocommit.
    name = 'privilege_probe_' + uuid4().hex[:12]
    try:
        connection.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    except psycopg.errors.InsufficientPrivilege:
        checks.append('CREATE DATABASE запрещён')
    else:
        connection.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))
        raise ValueError('Приложение смогло создать базу данных.')

    # Реальные связанные INSERT/UPDATE/DELETE. Все строки откатываются.
    with connection.transaction(force_rollback=True):
        token = uuid4().hex
        role = connection.execute("SELECT id FROM roles WHERE code='operator'").fetchone()[0]
        user = connection.execute("""INSERT INTO users(password,is_superuser,username,first_name,last_name,email,is_staff,is_active,date_joined,role_id)
            VALUES('!',FALSE,%s,'','','',FALSE,FALSE,CURRENT_TIMESTAMP,%s) RETURNING id""", ('probe_' + token, role)).fetchone()[0]
        asset = connection.execute("INSERT INTO assets(inventory_code,name,description,is_active) VALUES(%s,'Учебный актив','',TRUE) RETURNING id", ('PROBE-' + token,)).fetchone()[0]
        category = connection.execute("INSERT INTO categories(name,description) VALUES(%s,'') RETURNING id", ('Проверка ' + token,)).fetchone()[0]
        status = connection.execute("SELECT id FROM statuses WHERE code='registered'").fetchone()[0]
        incident = connection.execute("""INSERT INTO incidents(title,description,detected_at,author_id,category_id,asset_id,status_id,severity,confidentiality,
            impact,response_actions,resolution,created_at,updated_at)
            VALUES('Проверка прав','Синтетическая запись',CURRENT_TIMESTAMP,%s,%s,%s,%s,'normal','internal','','','',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
            RETURNING id""", (user, category, asset, status)).fetchone()[0]
        connection.execute("UPDATE incidents SET severity='high' WHERE id=%s", (incident,))
        connection.execute("INSERT INTO incident_history(incident_id,actor_id,status_id,action_type,old_value,new_value,created_at) VALUES(%s,%s,%s,'created','','Проверка',CURRENT_TIMESTAMP)", (incident, user, status))
        connection.execute('UPDATE work_schedule SET opens_at=opens_at')
        connection.execute('UPDATE system_policy SET enforce_schedule=enforce_schedule')
        connection.execute('UPDATE users SET is_active=FALSE WHERE id=%s', (user,))
        connection.execute("INSERT INTO django_session(session_key,session_data,expire_date) VALUES(%s,'',CURRENT_TIMESTAMP + INTERVAL '1 day')", (token,))
        connection.execute("UPDATE django_session SET session_data='' WHERE session_key=%s", (token,))
        connection.execute('DELETE FROM django_session WHERE session_key=%s', (token,))
        content_type = connection.execute("SELECT id FROM django_content_type WHERE app_label='desk' AND model='user'").fetchone()[0]
        connection.execute("""INSERT INTO django_admin_log(action_time,object_id,object_repr,action_flag,change_message,content_type_id,user_id)
            VALUES(CURRENT_TIMESTAMP,%s,'Проверка',1,'Проверка',%s,%s)""", (str(user), content_type, user))
        removable = connection.execute("INSERT INTO assets(inventory_code,name,description,is_active) VALUES(%s,'Удаляемая проверка','',TRUE) RETURNING id", ('REMOVE-' + token,)).fetchone()[0]
        connection.execute("UPDATE assets SET name='Проверка обновления' WHERE id=%s", (removable,))
        connection.execute('DELETE FROM assets WHERE id=%s', (removable,))
        temporary_category = connection.execute("INSERT INTO categories(name,description) VALUES(%s,'') RETURNING id", ('Удаляемая ' + token,)).fetchone()[0]
        connection.execute("UPDATE categories SET description='Проверка' WHERE id=%s", (temporary_category,))
        connection.execute('DELETE FROM categories WHERE id=%s', (temporary_category,))
        require(connection.execute('SELECT severity FROM incidents WHERE id=%s', (incident,)).fetchone()[0] == 'high', 'Связанные DML, сессии, журнал и график работают; строки откатываются')
    return {'database': connection.info.dbname, 'role': APP_ROLE, 'checks_passed': len(checks), 'checks': checks,
            'table_privileges': TABLE_PRIVILEGES}
