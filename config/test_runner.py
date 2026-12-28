from django.core.management import call_command
from django.db import connections
from django.test.runner import DiscoverRunner

from .db_privileges import apply_runtime_grants


class PrivilegeTestRunner(DiscoverRunner):
    def setup_databases(self, **kwargs):
        old_config = super().setup_databases(**kwargs)
        connection = connections['default']
        try:
            if not connection.settings_dict['NAME'].startswith('test_helpdesk_'):
                raise ValueError('Проверочные права разрешены только во временной тестовой базе.')
            # Справочники и данные стенда подготавливает его владелец.
            call_command('init_data', verbosity=0)
            with connection.connection.transaction():
                apply_runtime_grants(connection.connection)
        except Exception:
            super().teardown_databases(old_config)
            raise
        return old_config
