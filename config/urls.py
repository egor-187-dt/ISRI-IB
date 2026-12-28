from django.contrib import admin
from django.urls import path, include

admin.site.site_header = 'Управление системой регистрации инцидентов ИБ'
admin.site.site_title = 'Администрирование'
admin.site.index_title = 'Справочники и режим работы'
urlpatterns = [path('admin/', admin.site.urls), path('', include('desk.urls'))]
