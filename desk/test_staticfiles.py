from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.core.management import get_commands, load_command_class
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.template.loader import render_to_string
from django.contrib.auth.models import AnonymousUser
from django.urls import reverse


@override_settings(DEBUG=False)
class StaticFilesTests(SimpleTestCase):
    def handler(self, address='127.0.0.1', use_static=True):
        command = load_command_class(get_commands()['runserver'], 'runserver')
        command.addr = address
        return command.get_handler(use_static_handler=use_static, insecure_serving=False)

    def fetch(self, path):
        environ = RequestFactory().get(path).environ
        environ['wsgi.input'] = BytesIO()
        result = {}

        def start_response(status, headers, exc_info=None):
            result['status'] = int(status.split()[0])
            result['headers'] = dict(headers)

        response = self.handler()(environ, start_response)
        try:
            result['body'] = b''.join(response)
        finally:
            response.close()
        return result

    def test_project_runserver_has_priority(self):
        self.assertEqual(get_commands()['runserver'], 'desk')

    def test_css_returns_200_and_matches_source_with_debug_disabled(self):
        response = self.fetch('/static/desk/style.css')
        self.assertEqual(response['status'], 200)
        self.assertTrue(response['headers']['Content-Type'].startswith('text/css'))
        self.assertEqual(response['body'], Path(finders.find('desk/style.css')).read_bytes())

    def test_admin_css_is_available(self):
        self.assertEqual(self.fetch('/static/admin/css/base.css')['status'], 200)

    def test_missing_static_file_returns_404(self):
        self.assertEqual(self.fetch('/static/desk/missing.css')['status'], 404)

    def test_localhost_and_ipv6_enable_standard_static_handler(self):
        for address in ('127.0.0.1', 'localhost', '::1'):
            with self.subTest(address=address):
                self.assertIsInstance(self.handler(address), StaticFilesHandler)

    def test_nostatic_and_nonlocal_bind_preserve_django_behavior(self):
        self.assertNotIsInstance(self.handler(use_static=False), StaticFilesHandler)
        self.assertNotIsInstance(self.handler('0.0.0.0'), StaticFilesHandler)

    def test_login_and_dashboard_share_existing_stylesheet(self):
        self.assertEqual(settings.STATIC_URL, '/static/')
        user = AnonymousUser()
        for template in ('desk/login.html', 'desk/dashboard.html'):
            with self.subTest(template=template):
                html = render_to_string(template, {'user': user})
                self.assertIn('<link rel="stylesheet" href="/static/desk/style.css">', html)
        self.assertContains(self.client.get(reverse('login')), 'href="/static/desk/style.css"')
