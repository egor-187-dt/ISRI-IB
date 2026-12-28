"""Локальный сервер реестра инцидентов ИБ со статикой при отключённой отладке."""
from django.contrib.staticfiles.management.commands.runserver import Command as StaticRunserverCommand


class Command(StaticRunserverCommand):
    help = 'Запустить сервер реестра инцидентов ИБ со статикой на локальном адресе.'

    def get_handler(self, *args, **options):
        # PyCharm и обычный manage.py runserver должны выдавать CSS при DEBUG=False.
        # Используем стандартный StaticFilesHandler только на loopback-адресах.
        if self.addr in {'127.0.0.1', 'localhost', '::1'}:
            options['insecure_serving'] = True
        return super().get_handler(*args, **options)
