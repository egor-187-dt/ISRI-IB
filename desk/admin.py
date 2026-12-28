from django.contrib import admin
from django.contrib.auth.models import Group

from .models import Asset, Category, SystemPolicy, WorkSchedule
from .permissions import role_code


class ReferenceAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):
        return role_code(request.user) == 'admin'

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return self.has_module_permission(request)


@admin.register(Category)
class CategoryAdmin(ReferenceAdmin):
    list_display = ('name', 'description')
    search_fields = ('name',)


@admin.register(Asset)
class AssetAdmin(ReferenceAdmin):
    list_display = ('inventory_code', 'name', 'is_active')
    search_fields = ('inventory_code', 'name')
    list_filter = ('is_active',)


@admin.register(WorkSchedule)
class ScheduleAdmin(ReferenceAdmin):
    list_display = ('weekday', 'enabled', 'opens_at', 'closes_at')

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SystemPolicy)
class PolicyAdmin(ReferenceAdmin):
    list_display = ('mode', 'enforce_schedule', 'reason')

    def has_add_permission(self, request):
        return super().has_add_permission(request) and not SystemPolicy.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        obj.pk = 1
        super().save_model(request, obj, form, change)


admin.site.unregister(Group)
