from datetime import time

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class Role(models.Model):
    code = models.CharField('Код', max_length=32, unique=True)
    name = models.CharField('Наименование', max_length=100, unique=True)
    description = models.TextField('Описание', blank=True)

    class Meta:
        db_table = 'roles'
        verbose_name = 'Роль'
        verbose_name_plural = 'Роли'
        ordering = ['id']
        constraints = [models.CheckConstraint(condition=models.Q(code__in=['admin', 'operator', 'security_admin']), name='role_valid_code')]

    def __str__(self):
        return self.name


class User(AbstractUser):
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name='users', verbose_name='Роль', null=True, blank=True)

    class Meta:
        db_table = 'users'
        verbose_name = 'Пользователь'
        verbose_name_plural = 'Пользователи'

    def __str__(self):
        return self.get_full_name() or self.username

    @property
    def role_code(self):
        return self.role.code if self.role_id else ('admin' if self.is_superuser else '')


class Category(models.Model):
    name = models.CharField('Наименование', max_length=100, unique=True)
    description = models.TextField('Описание', blank=True)

    class Meta:
        db_table = 'categories'
        verbose_name = 'Категория инцидента'
        verbose_name_plural = 'Категории инцидентов'
        ordering = ['name']

    def __str__(self):
        return self.name


class Status(models.Model):
    code = models.CharField('Код', max_length=32, unique=True)
    name = models.CharField('Название', max_length=80, unique=True)
    is_final = models.BooleanField('Конечный статус', default=False)

    class Meta:
        db_table = 'statuses'
        verbose_name = 'Статус инцидента'
        verbose_name_plural = 'Статусы инцидентов'
        ordering = ['id']
        constraints = [models.CheckConstraint(condition=models.Q(code__in=['registered', 'analysis', 'contained', 'closed']), name='status_valid_code')]

    def __str__(self):
        return self.name


class Asset(models.Model):
    name = models.CharField('Название актива', max_length=120)
    inventory_code = models.CharField('Учётный номер', max_length=50, unique=True)
    description = models.TextField('Назначение', blank=True)
    is_active = models.BooleanField('Используется', default=True)

    class Meta:
        db_table = 'assets'
        verbose_name = 'Информационный актив'
        verbose_name_plural = 'Информационные активы'
        ordering = ['name']

    def __str__(self):
        return f'{self.inventory_code} — {self.name}'


class Incident(models.Model):
    SEVERITIES = [('low', 'Низкая'), ('normal', 'Средняя'), ('high', 'Высокая'), ('critical', 'Критическая')]
    CONFIDENTIALITIES = [('internal', 'Для внутреннего использования'), ('restricted', 'Конфиденциально')]
    title = models.CharField('Название инцидента', max_length=200)
    description = models.TextField('Признаки и обстоятельства')
    detected_at = models.DateTimeField('Обнаружен', default=timezone.now)
    author = models.ForeignKey(User, on_delete=models.PROTECT, related_name='reported_incidents', verbose_name='Зарегистрировал')
    assignee = models.ForeignKey(User, on_delete=models.PROTECT, related_name='assigned_incidents', null=True, blank=True, verbose_name='Ответственный оператор')
    category = models.ForeignKey(Category, on_delete=models.PROTECT, verbose_name='Категория')
    asset = models.ForeignKey(Asset, on_delete=models.PROTECT, verbose_name='Затронутый актив')
    status = models.ForeignKey(Status, on_delete=models.PROTECT, verbose_name='Статус')
    severity = models.CharField('Критичность', max_length=16, choices=SEVERITIES, default='normal')
    confidentiality = models.CharField('Доступ', max_length=16, choices=CONFIDENTIALITIES, default='internal')
    impact = models.TextField('Последствия и оценка ущерба', blank=True)
    response_actions = models.TextField('Принятые меры реагирования', blank=True)
    resolution = models.TextField('Результат расследования', blank=True)
    created_at = models.DateTimeField('Зарегистрирован', auto_now_add=True)
    updated_at = models.DateTimeField('Изменён', auto_now=True)

    class Meta:
        db_table = 'incidents'
        verbose_name = 'Инцидент ИБ'
        verbose_name_plural = 'Инциденты ИБ'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['status', 'created_at']), models.Index(fields=['detected_at']), models.Index(fields=['confidentiality', 'assignee'])]
        constraints = [
            models.CheckConstraint(condition=models.Q(severity__in=['low', 'normal', 'high', 'critical']), name='incident_valid_severity'),
            models.CheckConstraint(condition=models.Q(confidentiality__in=['internal', 'restricted']), name='incident_valid_confidentiality'),
            models.CheckConstraint(condition=~models.Q(title=''), name='incident_nonempty_title'),
            models.CheckConstraint(condition=~models.Q(description=''), name='incident_nonempty_description'),
        ]

    def __str__(self):
        return f'Инцидент №{self.pk}: {self.title}'

    def clean(self):
        errors = {}
        if not self.title.strip():
            errors['title'] = 'Укажите название инцидента.'
        if not self.description.strip():
            errors['description'] = 'Опишите признаки инцидента.'
        if self.detected_at and self.detected_at > timezone.now():
            errors['detected_at'] = 'Время обнаружения не может быть в будущем.'
        if self.assignee_id and (not self.assignee.is_active or self.assignee.role_code != 'operator'):
            raise ValidationError('Ответственным может быть только активный оператор.')
        if errors:
            raise ValidationError(errors)


class IncidentHistory(models.Model):
    ACTIONS = [('created', 'Регистрация'), ('edited', 'Изменение данных'), ('status_changed', 'Переход статуса'), ('assigned', 'Назначение ответственного')]
    incident = models.ForeignKey(Incident, on_delete=models.PROTECT, related_name='history', verbose_name='Инцидент')
    actor = models.ForeignKey(User, on_delete=models.PROTECT, related_name='incident_events', verbose_name='Кто выполнил')
    status = models.ForeignKey(Status, on_delete=models.PROTECT, related_name='history_events',
                               null=True, blank=True, verbose_name='Статус на момент события')
    action_type = models.CharField('Действие', max_length=24, choices=ACTIONS)
    old_value = models.TextField('Было', blank=True)
    new_value = models.TextField('Стало', blank=True)
    created_at = models.DateTimeField('Дата', auto_now_add=True)

    class Meta:
        db_table = 'incident_history'
        verbose_name = 'Событие инцидента'
        verbose_name_plural = 'История инцидентов'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['incident', 'created_at'])]
        constraints = [models.CheckConstraint(condition=models.Q(action_type__in=['created', 'edited', 'status_changed', 'assigned']), name='incident_history_valid_action')]


class WorkSchedule(models.Model):
    DAYS = list(enumerate(['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье']))
    weekday = models.PositiveSmallIntegerField('День недели', choices=DAYS, unique=True)
    enabled = models.BooleanField('Рабочий день', default=True)
    opens_at = models.TimeField('Начало', default=time.min)
    closes_at = models.TimeField('Окончание', default=time.max)

    class Meta:
        db_table = 'work_schedule'
        verbose_name = 'Рабочий день'
        verbose_name_plural = 'График работы'
        ordering = ['weekday']
        constraints = [
            models.CheckConstraint(condition=models.Q(weekday__lte=6), name='schedule_valid_weekday'),
            models.CheckConstraint(condition=models.Q(opens_at__lt=models.F('closes_at')), name='schedule_valid_interval'),
        ]

    def __str__(self):
        return self.get_weekday_display()

    def clean(self):
        if self.opens_at and self.closes_at and self.opens_at >= self.closes_at:
            raise ValidationError('Начало рабочего интервала должно предшествовать окончанию.')


class SystemPolicy(models.Model):
    mode = models.CharField('Режим', max_length=16, choices=[('normal', 'Штатный'), ('maintenance', 'Обслуживание')], default='normal')
    enforce_schedule = models.BooleanField('Соблюдать график работы операторов', default=True)
    reason = models.CharField('Причина ограничения', max_length=200, blank=True)

    class Meta:
        db_table = 'system_policy'
        verbose_name = 'Режим работы'
        verbose_name_plural = 'Режим работы'
        constraints = [
            models.CheckConstraint(condition=models.Q(pk=1), name='policy_singleton'),
            models.CheckConstraint(condition=models.Q(mode__in=['normal', 'maintenance']), name='policy_valid_mode'),
        ]

    def __str__(self):
        return self.get_mode_display()
