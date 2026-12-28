"""Приёмочные проверки: история, HTTP-полномочия и границы графика."""
from datetime import datetime, time, timedelta, timezone as utc
from unittest.mock import patch

from django.db import connection
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Incident, IncidentHistory, Status, SystemPolicy, User, WorkSchedule
from .services import TRANSITIONS, validate_processing
from . import tests as existing_tests


@override_settings(DEBUG=False)
class AcceptanceTests(TestCase):
    setUpTestData = classmethod(existing_tests.IncidentTests.setUpTestData.__func__)
    login = existing_tests.IncidentTests.login
    create_data = existing_tests.IncidentTests.create_data
    processing_data = existing_tests.IncidentTests.processing_data

    def test_assignment_between_identical_display_names_is_audited(self):
        User.objects.filter(pk__in=[self.operator.pk, self.other.pk]).update(first_name='Тест', last_name='Оператор')
        self.incident.assignee = User.objects.get(pk=self.operator.pk)
        self.incident.save()
        self.login(self.security)
        response = self.client.post(reverse('incident_process', args=[self.incident.pk]),
                                    self.processing_data('registered', assignee=self.other.pk))
        self.assertEqual(response.status_code, 302)
        event = self.incident.history.get(action_type='assigned')
        self.assertIn(self.operator.username, event.old_value)
        self.assertIn(self.other.username, event.new_value)
        self.assertEqual(event.status.code, 'registered')

    def test_http_role_matrix_get_and_post(self):
        routes = [
            ('incidents', [], {'operator', 'security_admin'}),
            ('incident_create', [], {'operator', 'security_admin'}),
            ('incident_detail', [self.incident.pk], {'operator', 'security_admin'}),
            ('incident_edit', [self.incident.pk], {'operator', 'security_admin'}),
            ('incident_process', [self.incident.pk], {'operator', 'security_admin'}),
            ('accounts', [], {'security_admin'}),
            ('account_create', [], {'security_admin'}),
            ('account_edit', [self.other.pk], {'security_admin'}),
            ('account_password', [self.other.pk], {'security_admin'}),
        ]
        for user in (self.admin, self.operator, self.security):
            self.login(user)
            for name, args, allowed in routes:
                for method in ('get', 'post'):
                    with self.subTest(role=user.role_code, route=name, method=method):
                        response = getattr(self.client, method)(reverse(name, args=args))
                        self.assertEqual(response.status_code, 200 if user.role_code in allowed else 403)

    def test_schedule_microsecond_boundaries_all_weekdays(self):
        self.login()
        monday = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        monday -= timedelta(days=monday.weekday())
        WorkSchedule.objects.update(opens_at=time(12), closes_at=time(13))
        for day in range(7):
            for offset, expected in [(-1, 503), (0, 200), (3600000000, 200), (3600000001, 503)]:
                instant = monday + timedelta(days=day, microseconds=offset)
                with self.subTest(day=day, offset=offset), patch('desk.middleware.timezone.localtime', return_value=instant):
                    self.assertEqual(self.client.get(reverse('incidents')).status_code, expected)
                    self.assertEqual(self.client.post(reverse('incident_process', args=[self.incident.pk]), {}).status_code, expected)

    def test_round_the_clock_covers_both_ends_of_every_day(self):
        self.login()
        for day in range(7):
            for clock in (time.min, time.max):
                local = timezone.localtime().replace(hour=clock.hour, minute=clock.minute,
                    second=clock.second, microsecond=clock.microsecond)
                local += timedelta(days=(day-local.weekday()) % 7)
                with self.subTest(day=day, clock=clock), patch('desk.middleware.timezone.localtime', return_value=local):
                    self.assertEqual(self.client.get(reverse('incidents')).status_code, 200)

    def test_utc_instant_uses_moscow_weekday(self):
        WorkSchedule.objects.update(enabled=False)
        WorkSchedule.objects.filter(weekday=0).update(enabled=True, opens_at=time(0), closes_at=time(1))
        self.login()
        # 21:00 UTC on Sunday is Monday 00:00 in Moscow.
        instant = datetime(2026, 12, 6, 21, tzinfo=utc.utc)
        with patch('django.utils.timezone.now', return_value=instant):
            self.assertEqual(self.client.get(reverse('incidents')).status_code, 200)

    def test_return_from_containment_to_analysis_preserves_old_events(self):
        self.login()
        for code in ('analysis', 'contained', 'analysis'):
            response = self.client.post(reverse('incident_process', args=[self.incident.pk]),
                                       self.processing_data(code, response_actions='Узел изолирован'))
            self.assertEqual(response.status_code, 302)
        self.assertEqual(list(self.incident.history.filter(action_type='status_changed').order_by('id')
                              .values_list('status__code', flat=True)), ['analysis', 'contained', 'analysis'])

    def test_posted_confidentiality_does_not_elevate_operator(self):
        self.login()
        self.client.post(reverse('incident_edit', args=[self.incident.pk]), self.create_data(confidentiality='restricted'))
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.confidentiality, 'internal')

    def test_history_all_tracked_fields_in_single_transaction(self):
        self.login(self.security)
        self.client.post(reverse('incident_edit', args=[self.incident.pk]),
                         self.create_data(title='Новое название', description='Новые признаки', confidentiality='restricted'))
        old = list(self.incident.history.values_list('pk', 'status_id', 'old_value', 'new_value'))
        self.client.post(reverse('incident_process', args=[self.incident.pk]),
                         self.processing_data(response_actions='Приняты меры'))
        self.assertEqual(list(IncidentHistory.objects.filter(pk__in=[x[0] for x in old])
                              .values_list('pk', 'status_id', 'old_value', 'new_value')), old)
        self.assertFalse(self.incident.history.filter(status__isnull=True).exists())

    def test_sql_lifecycle_snapshot_is_historical(self):
        self.login()
        self.client.post(reverse('incident_create'), self.create_data())
        record = Incident.objects.get(title=self.create_data()['title'])
        for code in ('analysis', 'contained', 'closed'):
            self.client.post(reverse('incident_process', args=[record.pk]),
                             self.processing_data(code, response_actions='Изоляция', resolution='Устранено'))
        with connection.cursor() as cursor:
            cursor.execute('''SELECT current.code, historic.code FROM incidents i
                JOIN statuses current ON current.id=i.status_id
                JOIN incident_history h ON h.incident_id=i.id JOIN statuses historic ON historic.id=h.status_id
                WHERE i.id=%s AND h.action_type='created' ''', [record.pk])
            self.assertEqual(cursor.fetchone(), ('closed', 'registered'))

    def test_maintenance_cannot_be_bypassed_on_any_operator_route(self):
        SystemPolicy.objects.filter(pk=1).update(mode='maintenance')
        self.login()
        for name, args in [('dashboard', []), ('incidents', []), ('incident_create', []),
                           ('incident_detail', [self.incident.pk]), ('incident_edit', [self.incident.pk]),
                           ('incident_process', [self.incident.pk]), ('accounts', [])]:
            for method in ('get', 'post'):
                with self.subTest(route=name, method=method):
                    self.assertEqual(getattr(self.client, method)(reverse(name, args=args)).status_code, 503)

    def test_dashboard_totals_and_category_counts_obey_scope(self):
        Incident.objects.create(title='Секрет', description='Закрыто для оператора', author=self.security,
            category=self.category, asset=self.asset, status=self.registered, severity='critical', confidentiality='restricted')
        for user, total, critical in [(self.operator,1,0),(self.security,2,1),(self.admin,0,0)]:
            self.login(user)
            response=self.client.get(reverse('dashboard'))
            self.assertEqual(response.context['total'],total)
            self.assertEqual(response.context['critical'],critical)
            self.assertEqual(response.context['active'],total)
            self.assertEqual(sum(row['total'] for row in response.context['by_category']),total)

    def test_date_search_includes_moscow_midnight_and_last_microsecond(self):
        self.login()
        day=timezone.localtime().replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=2)
        for moment,expected in [(day-timedelta(microseconds=1),0),(day,1),
                                (day+timedelta(days=1,microseconds=-1),1),(day+timedelta(days=1),0)]:
            Incident.objects.filter(pk=self.incident.pk).update(detected_at=moment)
            response=self.client.get(reverse('incidents'),{'date_from':day.date().isoformat(),'date_to':day.date().isoformat()})
            self.assertEqual(response.context['count'],expected)

    def test_all_transition_pairs_follow_state_machine(self):
        for previous in TRANSITIONS:
            for target in TRANSITIONS:
                candidate=Incident(status=Status.objects.get(code=target),assignee=self.operator,
                                   response_actions='Меры',resolution='Результат')
                with self.subTest(previous=previous,target=target):
                    if previous==target or target in TRANSITIONS[previous]:
                        validate_processing(candidate,previous)
                    else:
                        with self.assertRaises(ValidationError):validate_processing(candidate,previous)

    def test_inactive_and_roleless_users_cannot_use_direct_routes(self):
        for changes in [{'is_active':False},{'role':None}]:
            user=User.objects.create_user(username='denied_'+str(len(changes))+str(User.objects.count()),
                                          password=self.password,**changes)
            self.login(user)
            response=self.client.post(reverse('incident_create'),self.create_data())
            self.assertIn(response.status_code,(302,403))
            self.assertEqual(Incident.objects.count(),1)

    def test_stage5_combined_filters_respect_scope(self):
        """Все фильтры вместе не расширяют область доступа оператора."""
        self.incident.assignee=self.operator
        self.incident.save()
        hidden=Incident.objects.create(title=self.incident.title,description=self.incident.description,
            detected_at=self.incident.detected_at,author=self.security,assignee=self.other,
            category=self.category,asset=self.asset,status=self.registered,severity='normal',confidentiality='restricted')
        self.login()
        day=timezone.localdate(self.incident.detected_at).isoformat()
        filters={'q':'письмо','category':self.category.pk,'asset':self.asset.pk,'status':self.registered.pk,
                 'severity':'normal','assignee':self.operator.pk,'date_from':day,'date_to':day}
        response=self.client.get(reverse('incidents'),filters)
        self.assertEqual([record.pk for record in response.context['incidents']],[self.incident.pk])
        filters['assignee']=self.other.pk
        self.assertEqual(self.client.get(reverse('incidents'),filters).context['count'],0)
        filters['q']='#'+str(hidden.pk)
        self.assertEqual(self.client.get(reverse('incidents'),filters).context['count'],0)
