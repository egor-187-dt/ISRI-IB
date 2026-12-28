from datetime import time, timedelta
from io import StringIO
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection, IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .management.commands.init_data import initialize
from .models import Asset, Category, Incident, IncidentHistory, Role, Status, SystemPolicy, User, WorkSchedule


class IncidentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        initialize()
        cls.password = secrets.token_urlsafe(24)
        cls.operator = User.objects.create_user(username='operator_test', password=cls.password, role=Role.objects.get(code='operator'))
        cls.other = User.objects.create_user(username='operator_other', password=cls.password, role=Role.objects.get(code='operator'))
        cls.security = User.objects.create_user(username='security_test', password=cls.password, role=Role.objects.get(code='security_admin'))
        cls.admin = User.objects.create_user(username='admin_test', password=cls.password, role=Role.objects.get(code='admin'))
        cls.asset = Asset.objects.create(inventory_code='TEST-01', name='Учебный сервер')
        cls.category = Category.objects.get(name='Фишинг')
        cls.registered = Status.objects.get(code='registered')
        cls.incident = Incident.objects.create(title='Подозрительное письмо', description='Письмо содержит неизвестную ссылку',
            detected_at=timezone.now() - timedelta(hours=1), category=cls.category, asset=cls.asset,
            author=cls.operator, status=cls.registered)

    def login(self, user=None):
        self.client.force_login(user or self.operator)

    def create_data(self, **changes):
        return {'title': 'Несанкционированный вход', 'description': 'Сработало уведомление об учебном входе',
            'detected_at': timezone.localtime(timezone.now() - timedelta(minutes=5)).strftime('%Y-%m-%dT%H:%M'),
            'category': self.category.pk, 'asset': self.asset.pk, 'severity': 'high', 'impact': 'Учебная запись', **changes}

    def processing_data(self, status='analysis', **changes):
        return {'status': Status.objects.get(code=status).pk, 'assignee': self.operator.pk,
            'severity': 'high', 'impact': 'Возможная компрометация', 'response_actions': '',
            'resolution': '', **changes}

    def test_real_database_is_postgresql(self):
        self.assertEqual(connection.vendor, 'postgresql')

    def test_password_login_and_post_logout(self):
        self.assertNotEqual(self.operator.password, self.password)
        self.assertEqual(self.client.post(reverse('login'), {'username': self.operator.username, 'password': self.password}).status_code, 302)
        self.assertEqual(self.client.get(reverse('dashboard')).status_code, 200)
        self.assertEqual(self.client.get(reverse('logout')).status_code, 405)
        self.assertEqual(self.client.post(reverse('logout')).status_code, 302)
        self.assertEqual(self.client.get(reverse('incidents')).status_code, 302)

    def test_bad_password_and_inactive_account(self):
        response = self.client.post(reverse('login'), {'username': self.operator.username, 'password': secrets.token_urlsafe()})
        self.assertContains(response, 'Неверный логин или пароль')
        self.operator.is_active = False
        self.operator.save()
        self.assertFalse(self.client.login(username=self.operator.username, password=self.password))

    def test_anonymous_pages_require_login(self):
        for name, args in [('dashboard', []), ('incidents', []), ('incident_create', []),
                           ('incident_detail', [self.incident.pk]), ('incident_process', [self.incident.pk]), ('accounts', [])]:
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 302)

    def test_unassigned_internal_queue_is_visible(self):
        self.login(self.other)
        self.assertEqual(self.client.get(reverse('incident_detail', args=[self.incident.pk])).status_code, 200)

    def test_other_operator_assigned_incident_is_hidden(self):
        self.incident.author = self.security
        self.incident.assignee = self.other
        self.incident.save()
        self.login()
        self.assertEqual(self.client.get(reverse('incident_detail', args=[self.incident.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('incidents')).context['count'], 0)
        self.assertEqual(self.client.get(reverse('dashboard')).context['total'], 0)

    def test_confidential_incident_and_history_do_not_leak(self):
        self.incident.confidentiality = 'restricted'
        self.incident.save()
        self.login()
        self.assertEqual(self.client.get(reverse('incident_detail', args=[self.incident.pk])).status_code, 404)
        self.assertNotContains(self.client.get(reverse('incidents')), self.incident.title)
        self.assertEqual(self.client.get(reverse('dashboard')).context['total'], 0)

    def test_assigned_operator_can_access_confidential_incident(self):
        self.incident.confidentiality = 'restricted'
        self.incident.assignee = self.operator
        self.incident.save()
        self.login()
        self.assertEqual(self.client.get(reverse('incident_detail', args=[self.incident.pk])).status_code, 200)

    def test_security_sees_all_incidents(self):
        self.incident.confidentiality = 'restricted'
        self.incident.assignee = self.other
        self.incident.save()
        self.login(self.security)
        self.assertEqual(self.client.get(reverse('incident_detail', args=[self.incident.pk])).status_code, 200)

    def test_admin_cannot_read_or_change_incidents(self):
        self.login(self.admin)
        for name in ('incidents', 'incident_create'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403)
        for name in ('incident_detail', 'incident_edit', 'incident_process'):
            self.assertEqual(self.client.get(reverse(name, args=[self.incident.pk])).status_code, 403)
        self.assertNotContains(self.client.get(reverse('dashboard')), self.incident.title)

    def test_create_persists_incident_and_history(self):
        self.login()
        self.assertEqual(self.client.post(reverse('incident_create'), self.create_data()).status_code, 302)
        incident = Incident.objects.get(title='Несанкционированный вход')
        self.assertEqual(incident.author, self.operator)
        self.assertEqual(incident.status.code, 'registered')
        self.assertEqual(incident.history.get().action_type, 'created')

    def test_operator_cannot_forge_author_status_assignee_or_access(self):
        self.login()
        self.client.post(reverse('incident_create'), self.create_data(author=self.security.pk,
            status=Status.objects.get(code='closed').pk, assignee=self.other.pk, confidentiality='restricted'))
        incident = Incident.objects.get(title='Несанкционированный вход')
        self.assertEqual(incident.author, self.operator)
        self.assertEqual(incident.status.code, 'registered')
        self.assertEqual(incident.confidentiality, 'internal')
        self.assertIsNone(incident.assignee)

    def test_security_can_register_confidential_incident(self):
        self.login(self.security)
        self.assertEqual(self.client.post(reverse('incident_create'), self.create_data(confidentiality='restricted')).status_code, 302)
        self.assertEqual(Incident.objects.get(title='Несанкционированный вход').confidentiality, 'restricted')

    def test_missing_and_invalid_fields_are_rejected(self):
        self.login()
        for changes in [{'title': ''}, {'description': '   '}, {'asset': ''}, {'category': 999999},
                        {'severity': 'unknown'}, {'title': 'x' * 201}, {'detected_at': '2099-01-01T00:00'}]:
            with self.subTest(changes=changes):
                response = self.client.post(reverse('incident_create'), self.create_data(**changes))
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context['form'].errors)
        self.assertEqual(Incident.objects.count(), 1)

    def test_empty_post_shows_required_errors(self):
        self.login()
        self.assertContains(self.client.post(reverse('incident_create'), {}), 'Обязательное поле')

    def test_inactive_asset_cannot_be_used_for_new_incident(self):
        self.asset.is_active = False
        self.asset.save()
        self.login()
        response = self.client.post(reverse('incident_create'), self.create_data())
        self.assertIn('asset', response.context['form'].errors)

    def test_edit_existing_inactive_asset_does_not_crash(self):
        self.asset.is_active = False
        self.asset.save()
        self.login()
        self.assertEqual(self.client.post(reverse('incident_edit', args=[self.incident.pk]), self.create_data()).status_code, 302)

    def test_edit_logs_changes(self):
        self.login()
        self.assertEqual(self.client.post(reverse('incident_edit', args=[self.incident.pk]), self.create_data()).status_code, 302)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.title, 'Несанкционированный вход')
        self.assertGreater(self.incident.history.count(), 0)

    def test_operator_cannot_edit_incident_assigned_to_another(self):
        self.incident.assignee = self.other
        self.incident.save()
        self.login()
        self.assertEqual(self.client.post(reverse('incident_edit', args=[self.incident.pk]), self.create_data()).status_code, 403)

    def test_operator_can_claim_and_start_analysis(self):
        self.login()
        self.assertEqual(self.client.post(reverse('incident_process', args=[self.incident.pk]), self.processing_data()).status_code, 302)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status.code, 'analysis')
        self.assertEqual(self.incident.assignee, self.operator)
        self.assertTrue(self.incident.history.filter(action_type='status_changed').exists())
        self.assertTrue(self.incident.history.filter(action_type='assigned').exists())

    def test_operator_cannot_assign_another_operator(self):
        self.login()
        response = self.client.post(reverse('incident_process', args=[self.incident.pk]), self.processing_data(assignee=self.other.pk))
        self.assertIn('assignee', response.context['form'].errors)

    def test_security_can_assign_operator(self):
        self.login(self.security)
        response = self.client.post(reverse('incident_process', args=[self.incident.pk]), self.processing_data(assignee=self.other.pk))
        self.assertEqual(response.status_code, 302)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.assignee, self.other)

    def test_invalid_assignee_and_missing_assignee_are_rejected(self):
        self.login(self.security)
        for assignee in (self.admin.pk, ''):
            response = self.client.post(reverse('incident_process', args=[self.incident.pk]), self.processing_data(assignee=assignee))
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context['form'].errors)

    def test_inactive_operator_cannot_be_assigned(self):
        self.other.is_active = False
        self.other.save()
        self.login(self.security)
        response = self.client.post(reverse('incident_process', args=[self.incident.pk]), self.processing_data(assignee=self.other.pk))
        self.assertIn('assignee', response.context['form'].errors)

    def test_direct_closure_transition_is_rejected(self):
        self.login()
        response = self.client.post(reverse('incident_process', args=[self.incident.pk]), self.processing_data('closed', response_actions='Изоляция', resolution='Исправлено'))
        self.assertTrue(response.context['form'].non_field_errors())
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status.code, 'registered')

    def test_containment_requires_response_actions(self):
        self.incident.status = Status.objects.get(code='analysis')
        self.incident.assignee = self.operator
        self.incident.save()
        self.login()
        response = self.client.post(reverse('incident_process', args=[self.incident.pk]), self.processing_data('contained'))
        self.assertContains(response, 'опишите принятые меры')

    def test_closure_requires_resolution_and_makes_record_immutable(self):
        self.incident.status = Status.objects.get(code='contained')
        self.incident.assignee = self.operator
        self.incident.response_actions = 'Узел изолирован'
        self.incident.save()
        self.login()
        response = self.client.post(reverse('incident_process', args=[self.incident.pk]), self.processing_data('closed', response_actions='Узел изолирован'))
        self.assertContains(response, 'укажите результат расследования')
        response = self.client.post(reverse('incident_process', args=[self.incident.pk]), self.processing_data('closed', response_actions='Узел изолирован', resolution='Причина устранена'))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get(reverse('incident_edit', args=[self.incident.pk])).status_code, 403)

    def test_security_confidentiality_change_is_logged(self):
        self.login(self.security)
        response = self.client.post(reverse('incident_edit', args=[self.incident.pk]), self.create_data(confidentiality='restricted'))
        self.assertEqual(response.status_code, 302)
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.confidentiality, 'restricted')
        self.assertTrue(self.incident.history.filter(new_value__contains='Конфиденциально').exists())

    def test_atomic_creation_and_history_rollback(self):
        self.login()
        with patch('desk.views.IncidentHistory.objects.create', side_effect=RuntimeError('rollback')):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse('incident_create'), self.create_data())
        self.assertEqual(Incident.objects.count(), 1)

    def test_atomic_processing_and_history_rollback(self):
        self.login()
        with patch('desk.services.IncidentHistory.objects.create', side_effect=RuntimeError('rollback')):
            with self.assertRaises(RuntimeError):
                self.client.post(reverse('incident_process', args=[self.incident.pk]), self.processing_data())
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status.code, 'registered')
        self.assertIsNone(self.incident.assignee)

    def test_attribute_search(self):
        self.incident.assignee = self.operator
        self.incident.save()
        self.login()
        day = timezone.localdate(self.incident.detected_at).isoformat()
        for filters in [{'q': str(self.incident.pk)}, {'q': '#' + str(self.incident.pk)}, {'q': 'письмо'},
                        {'category': self.category.pk}, {'asset': self.asset.pk}, {'status': self.registered.pk},
                        {'assignee': self.operator.pk}, {'severity': 'normal'}, {'date_from': day, 'date_to': day}]:
            with self.subTest(filters=filters):
                self.assertEqual(self.client.get(reverse('incidents'), filters).context['count'], 1)

    def test_invalid_search_and_sql_injection(self):
        self.login()
        for filters in [{'q': "' OR 1=1 --"}, {'q': '9' * 200}, {'category': '9' * 200},
                        {'date_from': 'bad'}, {'date_from': '2026-11-25', 'date_to': '2025-01-01'}]:
            with self.subTest(filters=filters):
                response = self.client.get(reverse('incidents'), filters)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context['count'], 0)

    def test_pagination(self):
        Incident.objects.bulk_create([Incident(title=f'Учебный инцидент {i}', description='Описание', author=self.operator,
            asset=self.asset, category=self.category, status=self.registered) for i in range(26)])
        self.login()
        self.assertEqual(len(self.client.get(reverse('incidents')).context['incidents']), 25)
        self.assertEqual(len(self.client.get(reverse('incidents'), {'page': 2}).context['incidents']), 2)

    def test_maintenance_blocks_operator_get_and_post(self):
        SystemPolicy.objects.filter(pk=1).update(mode='maintenance')
        self.login()
        self.assertContains(self.client.get(reverse('incidents')), 'режиме обслуживания', status_code=503)
        self.assertEqual(self.client.post(reverse('incident_create'), self.create_data()).status_code, 503)
        self.assertEqual(Incident.objects.count(), 1)
        self.assertEqual(self.client.post(reverse('logout')).status_code, 302)

    def test_schedule_blocks_operator_outside_hours(self):
        now = timezone.localtime()
        WorkSchedule.objects.filter(weekday=now.weekday()).update(enabled=False)
        self.login()
        self.assertContains(self.client.get(reverse('incidents')), 'вне установленного графика', status_code=503)

    def test_schedule_exact_boundary_and_disabled_policy(self):
        now = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        WorkSchedule.objects.filter(weekday=now.weekday()).update(opens_at=time(12), closes_at=time(13))
        self.login()
        with patch('desk.middleware.timezone.localtime', return_value=now):
            self.assertEqual(self.client.get(reverse('incidents')).status_code, 200)
        with patch('desk.middleware.timezone.localtime', return_value=now + timedelta(hours=2)):
            self.assertEqual(self.client.get(reverse('incidents')).status_code, 503)
        SystemPolicy.objects.filter(pk=1).update(enforce_schedule=False)
        self.assertEqual(self.client.get(reverse('incidents')).status_code, 200)

    def test_privileged_roles_can_restore_service(self):
        SystemPolicy.objects.filter(pk=1).update(mode='maintenance')
        for user in (self.admin, self.security):
            self.login(user)
            self.assertEqual(self.client.get(reverse('dashboard')).status_code, 200)
        self.login(self.admin)
        self.assertEqual(self.client.get(reverse('admin:desk_systempolicy_changelist')).status_code, 200)

    def test_missing_policy_fails_closed(self):
        SystemPolicy.objects.all().delete()
        self.login()
        self.assertEqual(self.client.get(reverse('incidents')).status_code, 503)

    def test_admin_reference_management_and_security_denial(self):
        self.login(self.admin)
        for name in ['admin:index', 'admin:desk_asset_changelist', 'admin:desk_category_changelist', 'admin:desk_workschedule_changelist']:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        response = self.client.post(reverse('admin:desk_asset_add'), {'name': 'Новый актив', 'inventory_code': 'TEST-02', 'is_active': 'on', 'description': 'Учебный'})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Asset.objects.filter(inventory_code='TEST-02').exists())
        created_asset = Asset.objects.get(inventory_code='TEST-02')
        self.assertEqual(self.client.post(reverse('admin:desk_asset_delete', args=[created_asset.pk]), {'post': 'yes'}).status_code, 302)
        self.assertFalse(Asset.objects.filter(pk=created_asset.pk).exists())
        self.login(self.security)
        self.assertEqual(self.client.get(reverse('admin:index')).status_code, 302)

    def test_admin_forms_change_mode_and_schedule(self):
        self.login(self.admin)
        response = self.client.post(reverse('admin:desk_systempolicy_change', args=[1]),
            {'mode': 'maintenance', 'enforce_schedule': 'on', 'reason': 'Учебное обслуживание'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(SystemPolicy.objects.get(pk=1).mode, 'maintenance')
        self.client.post(reverse('admin:desk_systempolicy_change', args=[1]),
            {'mode': 'normal', 'enforce_schedule': 'on', 'reason': ''})
        day = WorkSchedule.objects.get(weekday=timezone.localtime().weekday())
        response = self.client.post(reverse('admin:desk_workschedule_change', args=[day.pk]),
            {'weekday': day.weekday, 'opens_at': '09:00', 'closes_at': '18:00'})
        self.assertEqual(response.status_code, 302)
        self.login(self.operator)
        self.assertEqual(self.client.get(reverse('incidents')).status_code, 503)

    def test_django_staff_and_permissions_do_not_bypass_role(self):
        self.operator.is_staff = True
        self.operator.save()
        self.operator.user_permissions.add(*Permission.objects.all())
        self.login()
        self.assertEqual(self.client.get(reverse('admin:index')).status_code, 302)
        self.assertEqual(self.client.get(reverse('accounts')).status_code, 403)
        self.assertEqual(self.client.get(reverse('admin:index'), follow=True).status_code, 403)

    def test_only_security_can_manage_accounts(self):
        for user in [self.admin, self.operator]:
            self.login(user)
            self.assertEqual(self.client.get(reverse('accounts')).status_code, 403)
        self.login(self.security)
        self.assertEqual(self.client.get(reverse('accounts')).status_code, 200)

    def test_security_creates_user_without_superuser_privileges(self):
        self.login(self.security)
        password = secrets.token_urlsafe(24)
        response = self.client.post(reverse('account_create'), {'username': 'created_operator',
            'role': self.operator.role_id, 'password1': password, 'password2': password, 'is_superuser': 'on', 'is_staff': 'on'})
        self.assertEqual(response.status_code, 302)
        user = User.objects.get(username='created_operator')
        self.assertTrue(user.check_password(password))
        self.assertFalse(user.is_superuser)
        self.assertFalse(user.is_staff)

    def test_security_can_change_role_and_deactivate_operator(self):
        self.login(self.security)
        response = self.client.post(reverse('account_edit', args=[self.other.pk]), {'role': self.security.role_id, 'is_active': 'on'})
        self.assertEqual(response.status_code, 302)
        self.other.refresh_from_db()
        self.assertEqual(self.other.role_code, 'security_admin')
        response = self.client.post(reverse('account_edit', args=[self.other.pk]), {'role': self.other.role_id})
        self.assertEqual(response.status_code, 302)
        self.other.refresh_from_db()
        self.assertFalse(self.other.is_active)

    def test_cannot_disable_self_or_last_admin(self):
        self.login(self.security)
        response = self.client.post(reverse('account_edit', args=[self.security.pk]), {'role': self.operator.role_id})
        self.assertTrue(response.context['form'].non_field_errors())
        response = self.client.post(reverse('account_edit', args=[self.admin.pk]), {'role': self.operator.role_id, 'is_active': 'on'})
        self.assertTrue(response.context['form'].non_field_errors())

    def test_security_can_reset_password_and_invalidates_old_session(self):
        client = Client()
        client.force_login(self.other)
        self.login(self.security)
        password = secrets.token_urlsafe(24)
        response = self.client.post(reverse('account_password', args=[self.other.pk]), {'new_password1': password, 'new_password2': password})
        self.assertEqual(response.status_code, 302)
        self.other.refresh_from_db()
        self.assertTrue(self.other.check_password(password))
        self.assertEqual(client.get(reverse('incidents')).status_code, 302)

    def test_foreign_keys_and_referenced_deletion(self):
        for obj in [self.asset, self.category, self.operator, self.registered]:
            with self.subTest(obj=str(obj)):
                with self.assertRaises(ProtectedError):
                    obj.delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Incident.objects.filter(pk=self.incident.pk).update(asset_id=999999)
            connection.check_constraints()

    def test_database_check_and_unique_constraints(self):
        for changes in [{'severity': 'invalid'}, {'confidentiality': 'invalid'}, {'title': ''}, {'description': ''}]:
            with self.subTest(changes=changes):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    Incident.objects.filter(pk=self.incident.pk).update(**changes)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Asset.objects.create(inventory_code=self.asset.inventory_code, name='Дубликат')
        with self.assertRaises(IntegrityError), transaction.atomic():
            WorkSchedule.objects.filter(weekday=0).update(opens_at=time(20), closes_at=time(8))

    def test_no_incident_admin_bypass_or_delete_route(self):
        self.login(self.admin)
        self.assertEqual(self.client.get('/admin/desk/incident/').status_code, 404)
        self.login(self.security)
        self.assertEqual(self.client.post(f'/инциденты/{self.incident.pk}/удалить/').status_code, 404)
        self.assertTrue(Incident.objects.filter(pk=self.incident.pk).exists())

    def test_csrf_and_html_escaping(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.operator)
        self.assertContains(client.post(reverse('incident_create'), self.create_data()), 'Не удалось отправить форму', status_code=403)
        self.incident.title = '<script>alert(1)</script>'
        self.incident.save()
        self.login()
        response = self.client.get(reverse('incident_detail', args=[self.incident.pk]))
        self.assertContains(response, '&lt;script&gt;')
        self.assertNotContains(response, '<script>alert(1)</script>')

    @override_settings(DEBUG=False)
    def test_russian_error_pages_without_exception_details(self):
        self.login()
        self.assertContains(self.client.get('/missing/'), 'Страница не найдена', status_code=404)
        client = Client(raise_request_exception=False)
        client.force_login(self.operator)
        with patch('desk.views.save_with_history', side_effect=RuntimeError('INTERNAL_DETAIL')):
            with self.assertLogs('django.request', level='ERROR'):
                response = client.post(reverse('incident_process', args=[self.incident.pk]), self.processing_data())
        self.assertContains(response, 'Не удалось выполнить действие', status_code=500)
        self.assertNotContains(response, 'INTERNAL_DETAIL', status_code=500)

    def test_schema_verification_matches_actual_tables(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'schema.json'
            call_command('verify_db', output=str(path), stdout=StringIO())
            import json
            result = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(result['table_count'], 18)
            self.assertEqual(result['domain_count'], 9)
            self.assertEqual(result['service_count'], 9)

    def test_demo_data_repeatable_and_passwords_not_printed(self):
        with TemporaryDirectory() as directory, override_settings(BASE_DIR=Path(directory)):
            output = StringIO()
            call_command('demo_data', stdout=output)
            before = (Incident.objects.count(), IncidentHistory.objects.count(), User.objects.count())
            user = User.objects.get(username='operator_demo_ib')
            password_hash = user.password
            self.assertTrue(user.has_usable_password())
            files = list((Path(directory) / '.artifacts').glob('demo_credentials_*.txt'))
            self.assertEqual(len(files), 1)
            passwords = files[0].read_text(encoding='utf-8')
            self.assertIn('security_demo:', passwords)
            call_command('demo_data', stdout=output)
            self.assertEqual(before, (Incident.objects.count(), IncidentHistory.objects.count(), User.objects.count()))
            user.refresh_from_db()
            self.assertEqual(user.password, password_hash)
            self.assertNotIn(passwords, output.getvalue())

    def test_full_lifecycle_with_actual_login_and_database(self):
        self.assertTrue(self.client.login(username=self.operator.username, password=self.password))
        response = self.client.post(reverse('incident_create'), self.create_data())
        incident = Incident.objects.get(title='Несанкционированный вход')
        self.assertEqual(response.status_code, 302)
        self.assertContains(self.client.get(reverse('incidents'), {'q': str(incident.pk)}), incident.title)
        for status in ['analysis', 'contained', 'closed']:
            response = self.client.post(reverse('incident_process', args=[incident.pk]), self.processing_data(status,
                response_actions='Узел изолирован', resolution='Причина устранена' if status == 'closed' else ''))
            self.assertEqual(response.status_code, 302)
        incident.refresh_from_db()
        self.assertEqual(incident.status.code, 'closed')
        self.assertEqual(incident.history.filter(action_type='status_changed').count(), 3)

    def test_history_records_status_at_creation_and_each_change(self):
        self.login()
        self.client.post(reverse('incident_create'), self.create_data())
        incident = Incident.objects.get(title='Несанкционированный вход')
        created = incident.history.get(action_type='created')
        self.assertEqual(created.status.code, 'registered')
        for code in ('analysis', 'contained', 'closed'):
            self.client.post(reverse('incident_process', args=[incident.pk]), self.processing_data(code,
                response_actions='Узел изолирован', resolution='Причина установлена' if code == 'closed' else ''))
        self.assertEqual(list(incident.history.filter(action_type='status_changed').order_by('created_at', 'id').values_list('status__code', flat=True)),
                         ['analysis', 'contained', 'closed'])
        created.refresh_from_db()
        self.assertEqual(created.status.code, 'registered')
        self.assertFalse(incident.history.filter(status__isnull=True).exists())
        self.assertContains(self.client.get(reverse('incident_detail', args=[incident.pk])), 'Статус на момент события')

    def test_history_status_is_protected_and_real_foreign_key(self):
        status = Status.objects.get(code='analysis')
        event = IncidentHistory.objects.create(incident=self.incident, actor=self.operator, status=status, action_type='edited')
        with self.assertRaises(ProtectedError):
            status.delete()
        with self.assertRaises(IntegrityError), transaction.atomic():
            IncidentHistory.objects.filter(pk=event.pk).update(status_id=999999)
            connection.check_constraints()

    def test_backfill_preserves_unknown_events_and_ignores_current_status(self):
        from importlib import import_module
        from django.apps import apps
        history = import_module('desk.migrations.0003_history_status')
        before = IncidentHistory.objects.create(incident=self.incident, actor=self.operator, action_type='edited')
        created = IncidentHistory.objects.create(incident=self.incident, actor=self.operator, action_type='created')
        analysis = IncidentHistory.objects.create(incident=self.incident, actor=self.operator,
            action_type='status_changed', old_value='Статус: Зарегистрирован', new_value='Статус: Анализ')
        unknown = IncidentHistory.objects.create(incident=self.incident, actor=self.operator,
            action_type='status_changed', new_value='Неизвестное прежнее значение')
        edited = IncidentHistory.objects.create(incident=self.incident, actor=self.operator, action_type='edited')
        self.incident.status = Status.objects.get(code='closed')
        self.incident.save()
        with connection.schema_editor() as schema_editor:
            history.restore_status_snapshots(apps, schema_editor)
        for event in (before, created, analysis, unknown, edited):
            event.refresh_from_db()
        self.assertIsNone(before.status_id)
        self.assertEqual(created.status.code, 'registered')
        self.assertEqual(analysis.status.code, 'analysis')
        self.assertIsNone(unknown.status_id)
        self.assertIsNone(edited.status_id)

    def test_django_groups_are_many_to_many_and_do_not_replace_application_roles(self):
        from django.contrib.auth.models import Group
        first = Group.objects.create(name='Учебная группа А')
        second = Group.objects.create(name='Учебная группа Б')
        self.operator.groups.add(first, second)
        self.other.groups.add(first)
        self.assertEqual(set(self.operator.groups.values_list('pk', flat=True)), {first.pk, second.pk})
        self.assertEqual(set(first.user_set.values_list('pk', flat=True)), {self.operator.pk, self.other.pk})
        self.assertEqual(self.operator.role_code, 'operator')
        through = User.groups.through
        with self.assertRaises(IntegrityError), transaction.atomic():
            through.objects.create(user_id=self.operator.pk, group_id=first.pk)

    def test_permission_join_tables_keep_both_parents_and_unique_pairs(self):
        from django.contrib.auth.models import Group
        group = Group.objects.create(name='Учебные права')
        permission = Permission.objects.first()
        group.permissions.add(permission)
        self.operator.user_permissions.add(permission)
        self.assertEqual(group.permissions.get(), permission)
        self.assertEqual(self.operator.user_permissions.get(), permission)
        for through, data in ((Group.permissions.through, {'group_id': group.pk, 'permission_id': permission.pk}),
                              (User.user_permissions.through, {'user_id': self.operator.pk, 'permission_id': permission.pk})):
            with self.subTest(through=through._meta.db_table):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    through.objects.create(**data)
