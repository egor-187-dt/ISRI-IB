from datetime import time
from django.contrib.auth.models import Permission
from django.core.management.base import BaseCommand
from django.db import transaction
from desk.models import Category, Role, Status, SystemPolicy, WorkSchedule


def initialize():
    for code, name in [('admin', 'Администратор'), ('operator', 'Оператор'), ('security_admin', 'Администратор безопасности')]:
        Role.objects.get_or_create(code=code, defaults={'name': name})
    for name in ['Фишинг', 'Вредоносное ПО', 'Несанкционированный доступ', 'Утечка информации']:
        Category.objects.get_or_create(name=name)
    for code, name, final in [('registered', 'Зарегистрирован', False), ('analysis', 'Анализ', False), ('contained', 'Локализован', False), ('closed', 'Закрыт', True)]:
        Status.objects.get_or_create(code=code, defaults={'name': name, 'is_final': final})
    SystemPolicy.objects.get_or_create(pk=1)
    for day in range(7):
        WorkSchedule.objects.get_or_create(weekday=day, defaults={'opens_at': time.min, 'closes_at': time.max})
    for permission in Permission.objects.select_related('content_type'):
        action = permission.codename.split('_', 1)[0]
        model = permission.content_type.model_class()
        labels = {'add': 'Добавление', 'change': 'Изменение', 'delete': 'Удаление', 'view': 'Просмотр'}
        if model and action in labels and permission.name.startswith(f'Can {action} '):
            permission.name = f'{labels[action]}: {model._meta.verbose_name}'
            permission.save(update_fields=['name'])


class Command(BaseCommand):
    help = 'Создать справочники ИБ и начальный график 24/7 без перезаписи настроек'

    @transaction.atomic
    def handle(self, *args, **options):
        initialize()
        self.stdout.write(self.style.SUCCESS('Справочники ИБ и режим работы готовы.'))
