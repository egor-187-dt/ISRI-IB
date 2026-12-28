import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
import psycopg

from config.privilege_verification import verify_runtime


class Command(BaseCommand):
    help = 'Проверить реальные разрешения и запреты incidents_app; проверочные строки откатываются'

    def add_arguments(self, parser):
        parser.add_argument('--output')

    def handle(self, *args, **options):
        config = settings.DATABASES['default']
        try:
            with psycopg.connect(dbname=config['NAME'], user=config['USER'], password=config['PASSWORD'],
                                host=config['HOST'], port=config['PORT'], connect_timeout=5, autocommit=True) as connection:
                report = verify_runtime(connection)
        except (psycopg.Error, ValueError):
            raise CommandError('Проверка прав не пройдена. Используйте обычный профиль incidents_app; проверьте configure_postgres.py и setup_local.py.') from None
        if options['output']:
            path = Path(options['output'])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        self.stdout.write(self.style.SUCCESS(f"Роль {report['role']}; база {report['database']}; проверок пройдено: {report['checks_passed']}. DML разрешены, административные действия запрещены."))
