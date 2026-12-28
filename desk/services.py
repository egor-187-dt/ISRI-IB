from django.core.exceptions import ValidationError
from .models import IncidentHistory

TRANSITIONS = {'registered': {'analysis'}, 'analysis': {'contained'}, 'contained': {'analysis', 'closed'}, 'closed': set()}
TRACKED_FIELDS = ['title', 'description', 'detected_at', 'category', 'asset', 'severity', 'confidentiality', 'status', 'assignee', 'impact', 'response_actions', 'resolution']


def validate_processing(incident, previous_status):
    if incident.status.code != previous_status and incident.status.code not in TRANSITIONS.get(previous_status, set()):
        raise ValidationError('Недопустимый переход статуса. Порядок: зарегистрирован → анализ → локализован → закрыт.')
    if incident.status.code != 'registered' and not incident.assignee_id:
        raise ValidationError('Для обработки назначьте ответственного оператора.')
    if incident.status.code in {'contained', 'closed'} and not incident.response_actions.strip():
        raise ValidationError('Для локализации опишите принятые меры реагирования.')
    if incident.status.code == 'closed' and not incident.resolution.strip():
        raise ValidationError('Для закрытия укажите результат расследования.')


def snapshot(incident):
    values = {}
    for field in TRACKED_FIELDS:
        value = getattr(incident, field)
        if field in {'severity', 'confidentiality'}:
            value = getattr(incident, f'get_{field}_display')()
        elif value is not None and incident._meta.get_field(field).many_to_one:
            # ФИО не уникально: разные операторы могут иметь одинаковый __str__.
            # Снимок сохраняет идентификатор связи и читаемое имя на момент события.
            identity = f'{value.username}, id={value.pk}' if hasattr(value, 'username') else f'id={value.pk}'
            value = f'{value} [{identity}]'
        values[field] = str(value if value is not None else 'Не назначен')
    return values


def save_with_history(form, actor, previous):
    incident = form.save()
    current = snapshot(incident)
    for field in TRACKED_FIELDS:
        if previous[field] != current[field]:
            action = {'status': 'status_changed', 'assignee': 'assigned'}.get(field, 'edited')
            label = str(incident._meta.get_field(field).verbose_name)
            IncidentHistory.objects.create(incident=incident, actor=actor, status=incident.status, action_type=action,
                old_value=f'{label}: {previous[field]}', new_value=f'{label}: {current[field]}')
    return incident
