import json
from pathlib import Path
from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, DatabaseError


class Command(BaseCommand):
    help = 'Проверить фактическую схему PostgreSQL, ключи, ограничения и индексы'

    def add_arguments(self, parser):
        parser.add_argument('--output', help='Сохранить техническую структуру в JSON без секретов и содержимого записей')

    def handle(self, *args, **options):
        try:
            if connection.vendor != 'postgresql':
                raise CommandError('Необходим PostgreSQL.')
            models = list(apps.get_app_config('desk').get_models())
            with connection.cursor() as cursor:
                cursor.execute('SELECT current_database(), current_schema(), version()')
                database, schema, version = cursor.fetchone()
                cursor.execute('SHOW server_encoding')
                encoding = cursor.fetchone()[0]
                cursor.execute('SELECT %s::text', ['Проверка русского языка'])
                if cursor.fetchone()[0] != 'Проверка русского языка' or encoding != 'UTF8':
                    raise CommandError('Ошибка кодировки русского текста.')
                tables = connection.introspection.table_names(cursor)
                details = {}
                for model in models:
                    table = model._meta.db_table
                    if table not in tables:
                        raise CommandError(f'Отсутствует таблица: {table}')
                    constraints = connection.introspection.get_constraints(cursor, table)
                    if not any(item['primary_key'] for item in constraints.values()):
                        raise CommandError(f'Нет PK: {table}')
                    for field in model._meta.fields:
                        if field.many_to_one and not any(item['foreign_key'] and field.column in item['columns'] for item in constraints.values()):
                            raise CommandError(f'Нет FK: {table}.{field.column}')
                        if field.unique and not any((item['unique'] or item['primary_key']) and item['columns'] == [field.column] for item in constraints.values()):
                            raise CommandError(f'Нет UNIQUE: {table}.{field.column}')
                    for constraint in model._meta.constraints:
                        if constraint.name not in constraints:
                            raise CommandError(f'Нет CHECK: {constraint.name}')
                    for index in model._meta.indexes:
                        if index.name not in constraints:
                            raise CommandError(f'Нет индекса: {index.name}')
                    details[table] = {'purpose': str(model._meta.verbose_name), 'columns': [
                        {'column': field.column, 'type': field.db_type(connection), 'nullable': field.null} for field in model._meta.fields],
                        'constraints': constraints}
            report = {'database': database, 'schema': schema, 'server_version': version, 'encoding': encoding,
                      'table_count': len(tables), 'domain_count': len(models), 'service_count': len(tables) - len(models),
                      'tables': sorted(tables), 'domain_tables': details}
            if options['output']:
                path = Path(options['output'])
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
            self.stdout.write(f'База: {database}; схема: {schema}; UTF8. Таблиц: {len(tables)}, предметных: {len(models)}, служебных: {len(tables) - len(models)}.')
            self.stdout.write(', '.join(sorted(tables)))
            self.stdout.write(self.style.SUCCESS('PK, FK, UNIQUE, CHECK, индексы и передача русского текста проверены.'))
        except DatabaseError:
            raise CommandError('Нет доступа к PostgreSQL или схема не готова. Проверьте настройки и миграции.') from None
