from urllib.parse import urlencode
from django.contrib.admin import AdminSite
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse
from desk.permissions import role_code


class HelpDeskAdminSite(AdminSite):
    def has_permission(self, request):
        return role_code(request.user) == 'admin'

    def login(self, request, extra_context=None):
        if request.user.is_authenticated:
            if not self.has_permission(request):
                raise PermissionDenied
            return redirect('admin:index')
        return redirect(reverse('login') + '?' + urlencode({'next': request.GET.get('next', reverse('admin:index'))}))
