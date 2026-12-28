from django.db.models import Q


def role_code(user):
    return user.role_code if user.is_authenticated and user.is_active else ''


def is_security(user):
    return role_code(user) == 'security_admin'


def can_process(user):
    return role_code(user) in {'operator', 'security_admin'}


def scoped_incidents(user):
    from .models import Incident
    records = Incident.objects.select_related('author', 'assignee', 'category', 'status', 'asset')
    if is_security(user):
        return records
    if role_code(user) == 'operator':
        return records.filter(Q(assignee=user) | (Q(confidentiality='internal') & (Q(author=user) | Q(assignee__isnull=True))))
    return records.none()


def can_edit(user, incident):
    return is_security(user) or (
        role_code(user) == 'operator' and (incident.confidentiality == 'internal' or incident.assignee_id == user.pk)
        and incident.assignee_id in (None, user.pk) and incident.status.code != 'closed'
    )
