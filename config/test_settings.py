"""Профиль тестового стенда; рабочая база этим пользователем недоступна."""
import sys
from dotenv import dotenv_values
from django.core.exceptions import ImproperlyConfigured
from .settings import *  # noqa: F403
from .db_privileges import TEST_ROLE

if 'runserver' in sys.argv:
    raise ImproperlyConfigured('Тестовый профиль не предназначен для запуска приложения.')
credentials = dotenv_values(BASE_DIR / '.env.test')
if credentials.get('POSTGRES_USER') != TEST_ROLE or not credentials.get('POSTGRES_PASSWORD'):
    raise ImproperlyConfigured('Выполните configure_postgres.py для настройки .env.test.')
DATABASES['default'].update(USER=TEST_ROLE, PASSWORD=credentials['POSTGRES_PASSWORD'])
TEST_RUNNER = 'config.test_runner.PrivilegeTestRunner'
