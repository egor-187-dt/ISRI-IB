from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.core.exceptions import ValidationError
from django.db.models import Q

from .models import Asset, Category, Incident, Role, Status, User
from .services import validate_processing


class LoginForm(AuthenticationForm):
    username = forms.CharField(label='Логин', widget=forms.TextInput(attrs={'autofocus': True}))
    password = forms.CharField(label='Пароль', widget=forms.PasswordInput)


class IncidentForm(forms.ModelForm):
    class Meta:
        model = Incident
        fields = ['title', 'description', 'detected_at', 'category', 'asset', 'severity', 'impact']
        widgets = {'description': forms.Textarea(attrs={'rows': 4}), 'impact': forms.Textarea(attrs={'rows': 3}),
                   'detected_at': forms.DateTimeInput(format='%Y-%m-%dT%H:%M', attrs={'type': 'datetime-local'})}

    def __init__(self, *args, security=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['asset'].queryset = Asset.objects.filter(is_active=True)
        if self.instance.pk:
            self.fields['asset'].queryset = Asset.objects.filter(Q(is_active=True) | Q(pk=self.instance.asset_id))
        if security:
            self.fields['confidentiality'] = forms.ChoiceField(label='Уровень доступа', choices=Incident.CONFIDENTIALITIES, initial=self.instance.confidentiality)

    def save(self, commit=True):
        if 'confidentiality' in self.cleaned_data:
            self.instance.confidentiality = self.cleaned_data['confidentiality']
        return super().save(commit=commit)


class ProcessingForm(forms.ModelForm):
    class Meta:
        model = Incident
        fields = ['status', 'assignee', 'severity', 'impact', 'response_actions', 'resolution']
        widgets = {field: forms.Textarea(attrs={'rows': 3}) for field in ('impact', 'response_actions', 'resolution')}

    def __init__(self, *args, actor, **kwargs):
        self.actor = actor
        super().__init__(*args, **kwargs)
        self.previous_status = self.instance.status.code
        self.fields['assignee'].queryset = User.objects.filter(is_active=True, role__code='operator').order_by('username')
        if actor.role_code == 'operator':
            self.fields['assignee'].queryset = self.fields['assignee'].queryset.filter(pk=actor.pk)
        self.fields['assignee'].empty_label = 'Не назначен'

    def clean(self):
        cleaned = super().clean()
        if all(field in cleaned for field in ('status', 'assignee', 'response_actions', 'resolution')):
            candidate = Incident(status=cleaned['status'], assignee=cleaned['assignee'],
                response_actions=cleaned['response_actions'], resolution=cleaned['resolution'])
            validate_processing(candidate, self.previous_status)
        return cleaned


class IncidentSearchForm(forms.Form):
    q = forms.CharField(label='Номер, название или признаки', required=False, max_length=200)
    category = forms.ModelChoiceField(label='Категория', queryset=Category.objects.all(), required=False, empty_label='Все категории')
    status = forms.ModelChoiceField(label='Статус', queryset=Status.objects.all(), required=False, empty_label='Все статусы')
    asset = forms.ModelChoiceField(label='Актив', queryset=Asset.objects.all(), required=False, empty_label='Все активы')
    severity = forms.ChoiceField(label='Критичность', choices=[('', 'Любая')] + Incident.SEVERITIES, required=False)
    assignee = forms.ModelChoiceField(label='Ответственный', queryset=User.objects.filter(is_active=True, role__code='operator'), required=False, empty_label='Любой')
    date_from = forms.DateField(label='Обнаружен с', required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    date_to = forms.DateField(label='Обнаружен по', required=False, widget=forms.DateInput(attrs={'type': 'date'}))

    def clean(self):
        values = super().clean()
        if values.get('date_from') and values.get('date_to') and values['date_from'] > values['date_to']:
            raise ValidationError('Начальная дата должна быть не позже конечной.')
        return values


class AccountCreateForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ['username', 'first_name', 'last_name', 'role']

    role = forms.ModelChoiceField(label='Роль', queryset=Role.objects.all(), required=True)


class AccountUpdateForm(forms.ModelForm):
    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'role', 'is_active']

    role = forms.ModelChoiceField(label='Роль', queryset=Role.objects.all(), required=True)

    def __init__(self, *args, actor, **kwargs):
        self.actor = actor
        super().__init__(*args, **kwargs)

    def clean(self):
        values = super().clean()
        if self.instance.pk == self.actor.pk and (not values.get('is_active') or getattr(values.get('role'), 'code', '') != 'security_admin'):
            raise ValidationError('Нельзя отключить собственную учётную запись или снять свою роль администратора безопасности.')
        return values
