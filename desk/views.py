from datetime import datetime, time
from functools import wraps

from django.contrib import messages
from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import SetPasswordForm
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import AccountCreateForm, AccountUpdateForm, IncidentForm, IncidentSearchForm, LoginForm, ProcessingForm
from .models import Incident, IncidentHistory, Status, SystemPolicy, User, WorkSchedule
from .permissions import can_edit, is_security, role_code, scoped_incidents
from .services import save_with_history, snapshot


def roles_required(*roles):
    def decorate(view):
        @login_required
        @wraps(view)
        def guarded(request, *args, **kwargs):
            if role_code(request.user) not in roles:
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return guarded
    return decorate


class RussianLoginView(LoginView):
    template_name = 'desk/login.html'
    authentication_form = LoginForm
    redirect_authenticated_user = True


@roles_required('admin', 'operator', 'security_admin')
def dashboard(request):
    records = scoped_incidents(request.user)
    return render(request, 'desk/dashboard.html', {
        'total': records.count(), 'active': records.exclude(status__code='closed').count(),
        'critical': records.filter(severity='critical').exclude(status__code='closed').count(),
        'closed': records.filter(status__code='closed').count(),
        'recent': records[:6], 'by_category': records.values('category__name').annotate(total=Count('pk')).order_by('-total'),
        'policy': SystemPolicy.objects.first(), 'schedule': WorkSchedule.objects.all(),
    })


@roles_required('operator', 'security_admin')
def incident_list(request):
    records = scoped_incidents(request.user)
    form = IncidentSearchForm(request.GET)
    if form.is_valid():
        values = form.cleaned_data
        search = values['q']
        if search:
            lookup = Q(title__icontains=search) | Q(description__icontains=search)
            number = search.removeprefix('#').strip()
            if number.isascii() and number.isdecimal() and len(number) <= 19 and int(number) <= 9223372036854775807:
                lookup |= Q(pk=int(number))
            records = records.filter(lookup)
        for field in ('status', 'category', 'asset', 'severity', 'assignee'):
            if values[field]:
                records = records.filter(**{field: values[field]})
        if values['date_from']:
            records = records.filter(detected_at__gte=timezone.make_aware(datetime.combine(values['date_from'], time.min)))
        if values['date_to']:
            records = records.filter(detected_at__lte=timezone.make_aware(datetime.combine(values['date_to'], time.max)))
    else:
        records = records.none()
    page = Paginator(records, 25).get_page(request.GET.get('page'))
    params = request.GET.copy()
    params.pop('page', None)
    return render(request, 'desk/incident_list.html', {
        'incidents': page, 'page_obj': page, 'count': page.paginator.count,
        'filter_form': form, 'filter_query': params.urlencode(),
    })


@roles_required('operator', 'security_admin')
def incident_detail(request, pk):
    incident = get_object_or_404(scoped_incidents(request.user), pk=pk)
    return render(request, 'desk/incident_detail.html', {
        'incident': incident, 'events': incident.history.select_related('actor', 'status'),
        'can_edit': can_edit(request.user, incident),
    })


@roles_required('operator', 'security_admin')
@transaction.atomic
def incident_create(request):
    form = IncidentForm(request.POST if request.method == 'POST' else None, security=is_security(request.user))
    if request.method == 'POST' and form.is_valid():
        status = Status.objects.filter(code='registered').first()
        if not status:
            form.add_error(None, 'Справочники не настроены. Обратитесь к администратору.')
        else:
            incident = form.save(commit=False)
            incident.author = request.user
            incident.status = status
            incident.full_clean()
            incident.save()
            IncidentHistory.objects.create(incident=incident, actor=request.user, status=incident.status, action_type='created', new_value='Инцидент зарегистрирован')
            messages.success(request, f'Инцидент №{incident.pk} зарегистрирован.')
            return redirect('incident_detail', pk=incident.pk)
    return render(request, 'desk/incident_form.html', {'form': form, 'heading': 'Регистрация инцидента'})


@roles_required('operator', 'security_admin')
@transaction.atomic
def incident_edit(request, pk):
    incident = get_object_or_404(scoped_incidents(request.user).select_for_update(of=('self',)), pk=pk)
    if not can_edit(request.user, incident) or incident.status.code == 'closed':
        raise PermissionDenied
    previous = snapshot(incident)
    form = IncidentForm(request.POST if request.method == 'POST' else None, instance=incident, security=is_security(request.user))
    if request.method == 'POST' and form.is_valid():
        save_with_history(form, request.user, previous)
        messages.success(request, 'Данные инцидента сохранены в базе и истории.')
        return redirect('incident_detail', pk=pk)
    return render(request, 'desk/incident_form.html', {'form': form, 'heading': f'Редактирование инцидента №{pk}', 'incident': incident})


@roles_required('operator', 'security_admin')
@transaction.atomic
def incident_process(request, pk):
    incident = get_object_or_404(scoped_incidents(request.user).select_for_update(of=('self',)), pk=pk)
    if not can_edit(request.user, incident) or incident.status.code == 'closed':
        raise PermissionDenied
    previous = snapshot(incident)
    form = ProcessingForm(request.POST if request.method == 'POST' else None, instance=incident, actor=request.user)
    if request.method == 'POST' and form.is_valid():
        save_with_history(form, request.user, previous)
        messages.success(request, 'Результаты обработки сохранены.')
        return redirect('incident_detail', pk=pk)
    return render(request, 'desk/incident_form.html', {'form': form, 'heading': f'Обработка инцидента №{pk}', 'incident': incident})


def log_account(actor, user, created=False):
    LogEntry.objects.log_actions(user_id=actor.pk, queryset=User.objects.filter(pk=user.pk),
        action_flag=ADDITION if created else CHANGE, change_message='Создание учётной записи' if created else 'Изменение учётной записи или пароля')


@roles_required('security_admin')
def account_list(request):
    return render(request, 'desk/accounts.html', {'accounts': User.objects.select_related('role').order_by('username')})


@roles_required('security_admin')
@transaction.atomic
def account_create(request):
    form = AccountCreateForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        log_account(request.user, user, created=True)
        messages.success(request, 'Учётная запись создана.')
        return redirect('accounts')
    return render(request, 'desk/incident_form.html', {'form': form, 'heading': 'Создание пользователя'})


@roles_required('security_admin')
@transaction.atomic
def account_edit(request, pk):
    list(User.objects.select_for_update().order_by('pk').values_list('pk', flat=True))
    user = get_object_or_404(User, pk=pk)
    previous_role = user.role_code
    form = AccountUpdateForm(request.POST if request.method == 'POST' else None, instance=user, actor=request.user)
    if request.method == 'POST' and form.is_valid():
        next_role = form.cleaned_data['role'].code if form.cleaned_data['is_active'] else ''
        others = User.objects.filter(is_active=True).exclude(pk=pk)
        if previous_role == 'admin' and next_role != 'admin' and not others.filter(Q(role__code='admin') | Q(role__isnull=True, is_superuser=True)).exists():
            form.add_error(None, 'Нельзя отключить последнего администратора.')
        else:
            user = form.save()
            log_account(request.user, user)
            messages.success(request, 'Учётная запись изменена.')
            return redirect('accounts')
    return render(request, 'desk/incident_form.html', {'form': form, 'heading': f'Учётная запись: {user.username}'})


@roles_required('security_admin')
@transaction.atomic
def account_password(request, pk):
    user = get_object_or_404(User.objects.select_for_update(), pk=pk)
    form = SetPasswordForm(user, request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        form.save()
        log_account(request.user, user)
        messages.success(request, 'Новый пароль сохранён.')
        return redirect('accounts')
    return render(request, 'desk/incident_form.html', {'form': form, 'heading': f'Новый пароль: {user.username}'})


@login_required
@require_POST
def sign_out(request):
    logout(request)
    return redirect('login')
