from datetime import timedelta
from pathlib import Path
import secrets

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from desk.forms import ProcessingForm
from desk.models import Asset, Category, Incident, IncidentHistory, Role, Status, User
from desk.services import save_with_history, snapshot


class Command(BaseCommand):
    help = 'Создать синтетические инциденты ИБ и пользователей трёх ролей; пароли сохраняются только локально'

    @transaction.atomic
    def handle(self, *args, **options):
        call_command('init_data', stdout=self.stdout)
        users, credentials = {}, []
        for username, role in [('admin_demo', 'admin'), ('operator_demo_ib', 'operator'), ('security_demo', 'security_admin'), ('operator_second', 'operator')]:
            user, created = User.objects.get_or_create(username=username, defaults={'role': Role.objects.get(code=role)})
            if not created and (user.role_code != role or not user.is_active):
                raise CommandError(f'Имя {username} занято несовместимой учётной записью. Изменения отменены.')
            if created or not user.has_usable_password():
                password = secrets.token_urlsafe(18)
                user.set_password(password)
                user.save(update_fields=['password'])
                credentials.append(f'{username}: {password}')
            users[username] = user
        assets = []
        for code, name in [('DEMO-MAIL', 'Учебная почтовая система'), ('DEMO-PC', 'Учебная рабочая станция')]:
            asset, _ = Asset.objects.get_or_create(inventory_code=code, defaults={'name': name, 'description': 'Синтетический актив для демонстрации'})
            assets.append(asset)
        examples = [
            ('Подозрительное письмо со ссылкой', 'Фишинг', 'internal', 'normal', None, 'registered'),
            ('Запуск неизвестного процесса', 'Вредоносное ПО', 'internal', 'high', users['operator_demo_ib'], 'analysis'),
            ('Выгрузка учебного архива без согласования', 'Утечка информации', 'restricted', 'critical', users['operator_second'], 'contained'),
            ('Подбор пароля учебной учётной записи', 'Несанкционированный доступ', 'internal', 'high', users['operator_demo_ib'], 'closed'),
        ]
        for index, (title, category, access, severity, assignee, target) in enumerate(examples):
            incident, created = Incident.objects.get_or_create(title=title, author=users['security_demo'], defaults={
                'description': 'Синтетический пример. Признаки выявлены при проверке учебного стенда.',
                'detected_at': timezone.now() - timedelta(hours=index + 1), 'category': Category.objects.get(name=category),
                'asset': assets[index % 2], 'status': Status.objects.get(code='registered'),
                'severity': severity, 'confidentiality': access, 'impact': 'Реальные данные не затронуты.',
            })
            if not created:
                continue
            incident.full_clean()
            IncidentHistory.objects.create(incident=incident, actor=users['security_demo'], status=incident.status, action_type='created', new_value='Синтетический инцидент зарегистрирован')
            if target == 'registered':
                continue
            for step in ['analysis', 'contained', 'closed']:
                previous = snapshot(incident)
                form = ProcessingForm({'status': Status.objects.get(code=step).pk, 'assignee': assignee.pk, 'severity': severity,
                    'impact': 'Реальные данные не затронуты.', 'response_actions': 'Учебный узел изолирован; доступ ограничен.',
                    'resolution': 'Причина установлена. Учебные настройки исправлены.' if step == 'closed' else ''},
                    instance=incident, actor=users['security_demo'])
                if not form.is_valid():
                    raise CommandError('Демонстрационная обработка не прошла валидацию.')
                save_with_history(form, users['security_demo'], previous)
                if step == target:
                    break
        if credentials:
            directory = settings.BASE_DIR / '.artifacts'
            directory.mkdir(exist_ok=True)
            path = directory / ('demo_credentials_' + secrets.token_hex(4) + '.txt')
            with path.open('x', encoding='utf-8') as output:
                output.write('Локальные случайные пароли демонстрационных пользователей. Не публиковать.\n' + '\n'.join(credentials) + '\n')
            self.stdout.write(f'Новые случайные пароли сохранены локально: {path.relative_to(settings.BASE_DIR)}. Не включайте файл в отчёт.')
        self.stdout.write(self.style.SUCCESS('Демонстрационные инциденты ИБ готовы. Существующие пароли и записи не перезаписаны.'))
