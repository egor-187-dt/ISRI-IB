from django.contrib.auth.models import AnonymousUser
from .permissions import role_code


def navigation(request):
    role = role_code(getattr(request, 'user', AnonymousUser()))
    return {'app_role': role, 'can_incidents': role in {'operator', 'security_admin'}}
