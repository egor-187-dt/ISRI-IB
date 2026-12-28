r"""Изолированное восстановление и чистое развёртывание на Windows.

Запуск: .venv\Scripts\python.exe docs/final_acceptance.py
Требует PostgreSQL 17 tools, .env/.env.migrate и созданной до аудита копии.
Не меняет рабочую БД, роли рабочего кластера и рабочие конфигурационные файлы.
"""
import hashlib
import json
import os
import re
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time

import psycopg
from psycopg import sql
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from config.db_privileges import apply_runtime_grants
from config.privilege_verification import verify_runtime
from configure_postgres import fingerprint

OUT = ROOT / '.artifacts' / 'acceptance'
BIN = Path('C:/Program Files/PostgreSQL/17/bin')
RESULT = json.loads((OUT/'isolated_commands.json').read_text(encoding='utf-8')) if (OUT/'isolated_commands.json').exists() else []


def run(name, args, cwd=ROOT, env=None):
    start = time.monotonic()
    attempt = 1 + sum(item['name']==name for item in RESULT)
    logfile = f'{name}_attempt{attempt}.log'
    # pg_ctl's server children inherit Windows handles; a PIPE would keep
    # communicate() waiting after pg_ctl itself had already exited.
    with (OUT / logfile).open('wb') as output:
        result = subprocess.run([str(x) for x in args], cwd=cwd, env=env,
                                stdout=output, stderr=subprocess.STDOUT)
    item = {'name': name, 'attempt':attempt, 'log':logfile, 'exit_code': result.returncode, 'seconds': round(time.monotonic()-start, 3)}
    RESULT.append(item)
    (OUT / 'isolated_commands.json').write_text(json.dumps(RESULT, indent=2), encoding='utf-8')
    print(json.dumps(item), flush=True)
    if result.returncode:
        raise RuntimeError(f'{name}: см. протокол, код {result.returncode}')
    return result


def snapshot(c):
    result = {'rows': fingerprint(c)}
    queries = {
        'columns': """SELECT table_name,column_name,row_number() OVER (PARTITION BY table_name ORDER BY ordinal_position),data_type,is_nullable,
            column_default,is_identity,identity_generation,character_maximum_length
            FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name,ordinal_position""",
        'constraints': """SELECT t.relname,c.conname,c.contype,pg_get_constraintdef(c.oid),c.convalidated,
            c.condeferrable,c.condeferred FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
            JOIN pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='public' ORDER BY 1,2""",
        'indexes': "SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public' ORDER BY 1,2",
        'sequences': "SELECT sequencename,sequenceowner,data_type,start_value,min_value,max_value,increment_by,cycle,cache_size,last_value FROM pg_sequences WHERE schemaname='public' ORDER BY 1",
        'owners_acl': "SELECT relname,pg_get_userbyid(relowner),relacl::text,relrowsecurity,relforcerowsecurity FROM pg_class WHERE relnamespace='public'::regnamespace AND relkind IN ('r','S') ORDER BY 1",
        'schema_acl': "SELECT nspname,pg_get_userbyid(nspowner),nspacl::text FROM pg_namespace WHERE nspname='public'",
    }
    for key, query in queries.items():
        # Source cluster may use a Russian collation; isolated cluster uses C.
        # Compare catalogue rows in a locale-independent order.
        result[key] = sorted(c.execute(query).fetchall(), key=repr)
        if key == 'constraints':
            canonical = []
            for row in result[key]:
                if row[2] == 'c':
                    # pg_dump reparses CHECK expressions. The only observed change
                    # is distribution of text casts across constant varchar arrays.
                    expr = re.sub(r'::(?:text|character varying)(?:\[\])?', '', row[3])
                    expr = re.sub(r'[\s()]', '', expr)
                    row = (*row[:3], expr, *row[4:])
                canonical.append(row)
            result[key] = canonical
    result['sequence_state'] = {}
    for row in result['sequences']:
        result['sequence_state'][row[0]] = c.execute(sql.SQL('SELECT last_value,is_called FROM public.{}').format(sql.Identifier(row[0]))).fetchone()
    return result


def main(backup_directory=None, extra_checks=None):
    OUT.mkdir(exist_ok=True)
    backup = Path(backup_directory) if backup_directory else Path((ROOT/'.artifacts/acceptance_backup_path.txt').read_text(encoding='utf-8'))
    values = dotenv_values(ROOT/'.env'); migrator = dotenv_values(ROOT/'.env.migrate')
    working = dict(host=values.get('POSTGRES_HOST','127.0.0.1'), port=values.get('POSTGRES_PORT','5432'),
                   dbname=values.get('POSTGRES_DB','helpdesk_app'), user=migrator['POSTGRES_USER'], password=migrator['POSTGRES_PASSWORD'])
    with psycopg.connect(**working) as c:
        before = snapshot(c)
        roles = c.execute("SELECT rolname,rolsuper,rolinherit,rolcreaterole,rolcreatedb,rolcanlogin,rolreplication,rolbypassrls FROM pg_roles WHERE rolname LIKE 'incidents_%' ORDER BY 1").fetchall()
    # Windows initdb uses a restricted token; tempfile.mkdtemp's private 0700
    # DACL prevents that child from reading pwfile. Inherit the normal temp ACL.
    sandbox = Path(tempfile.gettempdir()) / ('isri_acceptance_' + secrets.token_hex(6))
    sandbox.mkdir()
    (OUT/'sandbox_path.txt').write_text(str(sandbox), encoding='utf-8')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0)); port = str(sock.getsockname()[1])
    password = secrets.token_urlsafe(36)
    pwfile = sandbox/'init_password.txt';pwfile.write_text(password, encoding='utf-8')
    data = sandbox/'pgdata'
    env = os.environ.copy();env.update(PYTHONIOENCODING='utf-8', PYTHONUTF8='1', PGPASSWORD=password)
    for key in list(env):
        if key.startswith(('POSTGRES_', 'DJANGO_')): env.pop(key)
    started = False
    try:
        run('initdb', [BIN/'initdb.exe','-D',data,'-U','postgres','--pwfile',pwfile,'--auth-host=scram-sha-256','--auth-local=scram-sha-256','--encoding=UTF8','--locale=C'],env=env)
        run('pg_start', [BIN/'pg_ctl.exe','-D',data,'-l',sandbox/'postgres.log','-o',f'-p {port} -h 127.0.0.1','-w','start'],env=env)
        started = True
        admin = dict(host='127.0.0.1',port=port,user='postgres',password=password)
        with psycopg.connect(**admin, dbname='postgres',autocommit=True) as c:
            for role in roles:
                attrs = ['SUPERUSER' if role[1] else 'NOSUPERUSER', 'INHERIT' if role[2] else 'NOINHERIT',
                         'CREATEROLE' if role[3] else 'NOCREATEROLE', 'CREATEDB' if role[4] else 'NOCREATEDB',
                         'LOGIN' if role[5] else 'NOLOGIN', 'REPLICATION' if role[6] else 'NOREPLICATION',
                         'BYPASSRLS' if role[7] else 'NOBYPASSRLS']
                c.execute(sql.SQL('CREATE ROLE {} {} PASSWORD {}').format(sql.Identifier(role[0]),sql.SQL(' '.join(attrs)),sql.Literal(password)))
            c.execute('CREATE DATABASE restore_check OWNER incidents_migrator ENCODING \'UTF8\' TEMPLATE template0')
        run('restore', [BIN/'pg_restore.exe','-h','127.0.0.1','-p',port,'-U','postgres','-d','restore_check','--exit-on-error',backup/'database_before.dump'],env=env)
        with psycopg.connect(**admin,dbname='restore_check') as c:
            # pg_dump does not include database-level CONNECT/TEMP grants without --create.
            # Reapply documented grants as the original owner, leaving object ACLs untouched.
            c.execute('SET LOCAL ROLE incidents_migrator'); apply_runtime_grants(c);c.execute('RESET ROLE')
        with psycopg.connect(**admin,dbname='restore_check') as c:
            after = snapshot(c)
            restored_roles = c.execute("SELECT rolname,rolsuper,rolinherit,rolcreaterole,rolcreatedb,rolcanlogin,rolreplication,rolbypassrls FROM pg_roles WHERE rolname LIKE 'incidents_%' ORDER BY 1").fetchall()
        comparison = {key:before[key]==after[key] for key in before}
        comparison['roles'] = roles == restored_roles
        attempt = 1 + len(list(OUT.glob('restore_sections_attempt*.json')))
        (OUT/f'restore_sections_attempt{attempt}.json').write_text(json.dumps(comparison,indent=2),encoding='utf-8')
        assert all(comparison.values()), comparison
        with psycopg.connect(**admin,dbname='restore_check',autocommit=True) as c:
            runtime = dict(admin,user='incidents_app')
        with psycopg.connect(**runtime,dbname='restore_check',autocommit=True) as c:
            privileges = verify_runtime(c)
        (OUT/'restore_privileges.json').write_text(json.dumps(privileges,ensure_ascii=False,indent=2),encoding='utf-8')
        (OUT/'restore_comparison.json').write_text(json.dumps({'comparison':comparison,'rows':before['rows'],
            'roles':roles,'sequences':before['sequence_state'],'backup_sha256':hashlib.sha256((backup/'database_before.dump').read_bytes()).hexdigest(),
            'database':'restore_check','separate_cluster':True,'passwords':'New random passwords; not restored or exported',
            'normalization':'Logical column order (pg_dump omits dropped-column holes); equivalent CHECK text/varchar cast distribution. Raw differences retained in restore_diff_attempt2.json.'},ensure_ascii=False,indent=2),encoding='utf-8')
        print('Restore comparison: all sections identical; privileges:', privileges['checks_passed'],flush=True)
        # A fresh Windows venv and copied source tree; no working credentials copied.
        project = sandbox/'project'; project.mkdir()
        for folder in ('config','desk','templates','docs'):
            shutil.copytree(ROOT/folder,project/folder,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        for filename in ('manage.py','configure_postgres.py','setup_local.py','start.bat','requirements.txt','.env.example'):
            shutil.copy2(ROOT/filename, project/filename)
        # Fresh deployment uses newly created roles in a separate fresh database.
        with psycopg.connect(**admin,dbname='postgres',autocommit=True) as c:
            c.execute('CREATE DATABASE helpdesk_app OWNER postgres ENCODING \'UTF8\' TEMPLATE template0')
        run('venv_create',[sys.executable,'-m','venv',project/'.venv'])
        python = project/'.venv/Scripts/python.exe'
        run('dependencies',[python,'-m','pip','install','-r','requirements.txt'],cwd=project,env=env)
        # Existing isolated roles prove restoration; remove them only after dropping their restore DB.
        with psycopg.connect(**admin,dbname='postgres',autocommit=True) as c:
            c.execute('DROP DATABASE restore_check WITH (FORCE)')
            for role in roles:c.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(role[0])))
        config = project/'.env'
        config.write_text(f'DJANGO_SECRET_KEY={secrets.token_urlsafe(64)}\nDJANGO_DEBUG=0\nPOSTGRES_DB=helpdesk_app\nPOSTGRES_HOST=127.0.0.1\nPOSTGRES_PORT={port}\nPOSTGRES_USER=postgres\nPOSTGRES_PASSWORD={password}\n',encoding='utf-8')
        run('fresh_configure',[python,'configure_postgres.py'],cwd=project,env=env)
        run('fresh_setup',[python,'setup_local.py'],cwd=project,env=env)
        run('fresh_demo',[python,'manage.py','demo_data'],cwd=project,env=env)
        run('fresh_demo_repeat',[python,'manage.py','demo_data'],cwd=project,env=env)
        run('fresh_pip_check',[python,'-m','pip','check'],cwd=project,env=env)
        run('browser_dependencies',[python,'-m','pip','install','playwright'],cwd=project,env=env)
        run('browser_acceptance',[python,ROOT/'docs/browser_acceptance.py',project,OUT],cwd=project,env=env)
        if extra_checks:
            extra_checks(project, OUT, admin)
        with psycopg.connect(**working) as c:
            unchanged = snapshot(c)==before
        assert unchanged, 'Working database changed during isolated checks'
        (OUT/'isolation.json').write_text(json.dumps({'working_database_unchanged':unchanged,'database':working['dbname'],
            'isolated_port':port,'sandbox':str(sandbox),'fresh_deployment':'PASS','restoration':'PASS'},ensure_ascii=False,indent=2),encoding='utf-8')
    finally:
        if started:run('pg_stop',[BIN/'pg_ctl.exe','-D',data,'-m','fast','-w','stop'],env=env)


if __name__ == '__main__':
    main()
