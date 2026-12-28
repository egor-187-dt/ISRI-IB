"""Чтение реальной схемы PostgreSQL без изменения данных. Запуск: python docs/audit_relationships.py."""
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
import django
django.setup()
from django.apps import apps
from django.db import connection
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder
from psycopg import sql

DOMAIN = ['roles', 'users', 'categories', 'statuses', 'assets', 'incidents', 'incident_history', 'work_schedule', 'system_policy']


def normalized_type(value):
    return value.replace('character varying', 'varchar').replace('time without time zone', 'time')


def main():
    output = {'domain': DOMAIN, 'tables': {}, 'foreign_keys': [], 'junctions': {}}
    with connection.cursor() as cursor:
        cursor.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
        cursor.execute('SELECT current_database(), current_schema(), current_user, version(), CURRENT_TIMESTAMP')
        output['database'], output['schema'], output['role'], output['version'], stamp = cursor.fetchone()
        output['checked_at'] = str(stamp)
        assert output['database'] == 'helpdesk_app' and output['schema'] == 'public'
        cursor.execute("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY table_name")
        tables = [row[0] for row in cursor.fetchall()]
        for table in tables:
            cursor.execute("""SELECT a.attname,format_type(a.atttypid,a.atttypmod),NOT a.attnotnull
                FROM pg_attribute a JOIN pg_class t ON t.oid=a.attrelid JOIN pg_namespace n ON n.oid=t.relnamespace
                WHERE n.nspname='public' AND t.relname=%s AND a.attnum>0 AND NOT a.attisdropped ORDER BY a.attnum""", [table])
            columns = [{'name': name, 'type': datatype, 'nullable': nullable} for name, datatype, nullable in cursor.fetchall()]
            constraints = connection.introspection.get_constraints(cursor, table)
            cursor.execute("""SELECT conname,contype,pg_get_constraintdef(c.oid),convalidated FROM pg_constraint c
                JOIN pg_class t ON t.oid=c.conrelid JOIN pg_namespace n ON n.oid=t.relnamespace
                WHERE n.nspname='public' AND t.relname=%s ORDER BY conname""", [table])
            definitions = [dict(zip(['name', 'kind', 'definition', 'validated'], row)) for row in cursor.fetchall()]
            cursor.execute(sql.SQL('SELECT row_to_json(t)::text FROM public.{} t ORDER BY row_to_json(t)::text').format(sql.Identifier(table)))
            rows = cursor.fetchall()
            output['tables'][table] = {'columns': columns, 'constraints': constraints, 'definitions': definitions, 'row_count': len(rows),
                'sha256': hashlib.sha256(('\n'.join(row[0] for row in rows)).encode()).hexdigest()}
        cursor.execute("""SELECT c.conname,child.relname,a.attname,parent.relname,p.attname,NOT a.attnotnull,
                   c.condeferrable,c.condeferred,c.convalidated,pg_get_constraintdef(c.oid)
            FROM pg_constraint c JOIN pg_class child ON child.oid=c.conrelid
            JOIN pg_namespace n ON n.oid=child.relnamespace JOIN pg_class parent ON parent.oid=c.confrelid
            JOIN LATERAL unnest(c.conkey,c.confkey) WITH ORDINALITY k(child_col,parent_col,position) ON TRUE
            JOIN pg_attribute a ON a.attrelid=child.oid AND a.attnum=k.child_col
            JOIN pg_attribute p ON p.attrelid=parent.oid AND p.attnum=k.parent_col
            WHERE c.contype='f' AND n.nspname='public' ORDER BY child.relname,a.attname""")
        for row in cursor.fetchall():
            item = dict(zip(['name','child','fk','parent','pk','nullable','deferrable','initially_deferred','validated','definition'], row))
            constraints = output['tables'][item['child']]['constraints'].values()
            item['unique_fk'] = any((value['unique'] or value['primary_key']) and value['columns'] == [item['fk']] for value in constraints)
            cursor.execute(sql.SQL('SELECT count(*) FROM public.{} c LEFT JOIN public.{} p ON c.{}=p.{} WHERE c.{} IS NOT NULL AND p.{} IS NULL').format(
                sql.Identifier(item['child']), sql.Identifier(item['parent']), sql.Identifier(item['fk']), sql.Identifier(item['pk']), sql.Identifier(item['fk']), sql.Identifier(item['pk'])))
            item['orphan_count'] = cursor.fetchone()[0]
            cursor.execute(sql.SQL('SELECT count(*) FROM public.{} WHERE {} IS NULL').format(sql.Identifier(item['child']),sql.Identifier(item['fk'])))
            item['null_count'] = cursor.fetchone()[0]
            item['group'] = 'domain' if item['child'] in DOMAIN and item['parent'] in DOMAIN else 'django'
            output['foreign_keys'].append(item)
        for table, columns in {'users_groups':['user_id','group_id'], 'auth_group_permissions':['group_id','permission_id'],
                               'users_user_permissions':['user_id','permission_id']}.items():
            constraints = output['tables'][table]['constraints']
            unique = [name for name,value in constraints.items() if value['unique'] and set(value['columns']) == set(columns)]
            cursor.execute(sql.SQL('SELECT count(*) FROM (SELECT {} FROM public.{} GROUP BY {} HAVING count(*)>1) duplicates').format(
                sql.SQL(',').join(map(sql.Identifier,columns)),sql.Identifier(table),sql.SQL(',').join(map(sql.Identifier,columns))))
            output['junctions'][table] = {'columns':columns,'unique_constraints':unique,'duplicate_pairs':cursor.fetchone()[0]}
        models = {model._meta.db_table:model for model in apps.get_models(include_auto_created=True)}
        models['django_migrations'] = MigrationRecorder.Migration
        model_errors = []
        output['runtime_type_notes'] = []
        expected_fks = set()
        for table in tables:
            model = models[table]
            actual = {column['name']:column for column in output['tables'][table]['columns']}
            if set(actual) != {field.column for field in model._meta.local_fields}:
                model_errors.append(table + ': column set')
            for field in model._meta.local_fields:
                column = actual[field.column]
                if table == 'auth_group_permissions' and field.column == 'id' and column['type'] == 'bigint' and field.db_type(connection) == 'integer':
                    output['runtime_type_notes'].append('auth_group_permissions.id: PostgreSQL/migration bigint; runtime auto-created Django model integer. Compatible wider surrogate PK; FK endpoints unchanged.')
                elif column['nullable'] != field.null or normalized_type(column['type']) != normalized_type(field.db_type(connection)):
                    model_errors.append(table + '.' + field.column + ': type/null')
                if field.many_to_one:
                    expected_fks.add((table,field.column,field.related_model._meta.db_table,field.target_field.column))
        actual_fks = {(item['child'],item['fk'],item['parent'],item['pk']) for item in output['foreign_keys']}
        assert expected_fks == actual_fks, 'Model/DB foreign keys differ'
        assert not model_errors, model_errors
        loader = MigrationLoader(connection)
        pending = [node for node in loader.graph.leaf_nodes() if node not in loader.applied_migrations]
        assert not pending, pending
        historical = {model._meta.db_table:model for model in loader.project_state().apps.get_models(include_auto_created=True)}
        for table, model in models.items():
            if table not in tables or table == 'django_migrations':
                continue
            actual = {col['name']:(normalized_type(col['type']),col['nullable']) for col in output['tables'][table]['columns']}
            assert actual == {f.column:(normalized_type(f.db_type(connection)),f.null) for f in historical[table]._meta.local_fields}, table
        output['database_matches_migration_state'] = True
        output['runtime_fk_and_nullability_match'] = True
        output['runtime_types_exact'] = not output['runtime_type_notes']
        cursor.execute('ROLLBACK')
    output['tables_without_outgoing_fk'] = [table for table in tables if not any(item['child']==table for item in output['foreign_keys'])]
    output['isolated_tables'] = [table for table in tables if not any(table in (item['child'],item['parent']) for item in output['foreign_keys'])]
    output['counts'] = {'tables':len(tables),'domain':len(DOMAIN),'service':len(tables)-len(DOMAIN),
                        'fk':len(output['foreign_keys']),'domain_fk':sum(item['group']=='domain' for item in output['foreign_keys']),
                        'pk':sum(value['primary_key'] for table in output['tables'].values() for value in table['constraints'].values()),
                        'unique':sum(definition['kind']=='u' for table in output['tables'].values() for definition in table['definitions']),
                        'check':sum(definition['kind']=='c' for table in output['tables'].values() for definition in table['definitions'])}
    assert output['counts']['tables']==18 and output['counts']['fk']==18 and output['counts']['domain_fk']==9
    assert all(item['orphan_count']==0 and item['validated'] and not item['unique_fk'] for item in output['foreign_keys'])
    assert all(definition['validated'] for table in output['tables'].values() for definition in table['definitions'])
    assert all(item['unique_constraints'] and item['duplicate_pairs']==0 for item in output['junctions'].values())
    destination = ROOT / 'docs' / 'schema_relationships.json'
    destination.write_text(json.dumps(output,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps(output['counts'],ensure_ascii=False))
    for number,item in enumerate(output['foreign_keys'],1):
        print(number,item['parent']+'.'+item['pk'],'->',item['child']+'.'+item['fk'],'NULL='+str(item['nullable']),'orphans='+str(item['orphan_count']))
    print('Database matches migration state; runtime FK and nullability match. Runtime type notes:',len(output['runtime_type_notes']))


if __name__ == '__main__':
    main()
