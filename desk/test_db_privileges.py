from dotenv import dotenv_values
import psycopg

from django.conf import settings
from django.db import connection
from django.test import TestCase

from config.db_privileges import APP_ROLE, MIGRATION_ROLE, TEST_ROLE
from config.privilege_verification import verify_runtime


class DatabasePrivilegeTests(TestCase):
    def test_runtime_permissions_in_separate_postgresql_connection(self):
        config = settings.DATABASES['default']
        self.assertTrue(config['NAME'].startswith('test_helpdesk_'))
        runtime = dotenv_values(settings.BASE_DIR / '.env')
        with psycopg.connect(dbname=config['NAME'], user=APP_ROLE, password=runtime['POSTGRES_PASSWORD'],
                            host=config['HOST'], port=config['PORT'], autocommit=True) as client:
            result = verify_runtime(client)
        self.assertEqual(result['role'], APP_ROLE)
        self.assertIn('CREATE DATABASE запрещён', result['checks'])
        self.assertIn('ALTER TABLE запрещён', result['checks'])
        self.assertIn('UPDATE истории запрещён', result['checks'])

    def test_test_account_has_createdb_without_cluster_administration(self):
        with connection.cursor() as cursor:
            cursor.execute('SELECT current_user,rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=current_user')
            role, superuser, createdb, createrole, replication, bypassrls = cursor.fetchone()
            self.assertEqual(role, TEST_ROLE)
            self.assertTrue(createdb)
            self.assertFalse(any((superuser, createrole, replication, bypassrls)))

    def test_test_account_cannot_connect_to_working_database(self):
        config = settings.DATABASES['default']
        with connection.cursor() as cursor:
            cursor.execute("SELECT has_database_privilege(current_user,'helpdesk_app','CONNECT')")
            self.assertFalse(cursor.fetchone()[0])
        with self.assertRaises(psycopg.OperationalError):
            with psycopg.connect(dbname='helpdesk_app', user=config['USER'], password=config['PASSWORD'],
                                 host=config['HOST'], port=config['PORT'], connect_timeout=5):
                self.fail('Тестовая роль получила доступ к рабочей базе.')

    def test_migration_owner_is_not_cluster_administrator(self):
        with connection.cursor() as cursor:
            cursor.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=%s', [MIGRATION_ROLE])
            self.assertFalse(any(cursor.fetchone()))
            cursor.execute("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname='helpdesk_app'")
            self.assertEqual(cursor.fetchone()[0], MIGRATION_ROLE)
