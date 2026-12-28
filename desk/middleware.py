from django.shortcuts import render
from django.utils import timezone

from .models import SystemPolicy, WorkSchedule
from .permissions import role_code


class WorkModeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        exempt = request.path.startswith('/static/') or request.path in ('/вход/', '/выход/')
        if not exempt and role_code(request.user) == 'operator':
            policy = SystemPolicy.objects.first()
            reason = ''
            if not policy:
                reason = 'Режим работы ещё не настроен администратором.'
            elif policy.mode == 'maintenance':
                reason = 'Система находится в режиме обслуживания.'
            elif policy.enforce_schedule:
                local = timezone.localtime()
                day = WorkSchedule.objects.filter(weekday=local.weekday(), enabled=True).first()
                if day is None or not (day.opens_at <= local.time() <= day.closes_at):
                    reason = 'Доступ оператора закрыт вне установленного графика работы.'
            if reason:
                return render(request, 'desk/unavailable.html', {'reason': reason}, status=503)
        return self.get_response(request)
