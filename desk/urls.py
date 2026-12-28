from django.urls import path
from . import views

urlpatterns = [
    path('вход/', views.RussianLoginView.as_view(), name='login'),
    path('выход/', views.sign_out, name='logout'),
    path('', views.dashboard, name='dashboard'),
    path('инциденты/', views.incident_list, name='incidents'),
    path('инциденты/создать/', views.incident_create, name='incident_create'),
    path('инциденты/<int:pk>/', views.incident_detail, name='incident_detail'),
    path('инциденты/<int:pk>/изменить/', views.incident_edit, name='incident_edit'),
    path('инциденты/<int:pk>/обработка/', views.incident_process, name='incident_process'),
    path('пользователи/', views.account_list, name='accounts'),
    path('пользователи/создать/', views.account_create, name='account_create'),
    path('пользователи/<int:pk>/', views.account_edit, name='account_edit'),
    path('пользователи/<int:pk>/пароль/', views.account_password, name='account_password'),
]
