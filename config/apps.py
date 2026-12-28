from django.contrib.admin.apps import AdminConfig


class HelpDeskAdminConfig(AdminConfig):
    default_site = 'config.admin.HelpDeskAdminSite'
