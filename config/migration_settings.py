"""Явный профиль владельца схемы: только установка и миграции."""
import sys
from dotenv import dotenv_values
from django.core.exceptions import ImproperlyConfigured
from .settings import *  # noqa: F403
from .db_privileges import MIGRATION_ROLE

if 'runserver' in sys.argv:
    raise ImproperlyConfigured('Сервер нельзя запускать с полномочиями миграций.')
credentials = dotenv_values(BASE_DIR / '.env.migrate')
if credentials.get('POSTGRES_USER') != MIGRATION_ROLE or not credentials.get('POSTGRES_PASSWORD'):
    raise ImproperlyConfigured('Выполните configure_postgres.py для настройки .env.migrate.')
DATABASES['default'].update(USER=MIGRATION_ROLE, PASSWORD=credentials['POSTGRES_PASSWORD'])
