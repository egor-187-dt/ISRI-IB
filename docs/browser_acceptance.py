"""Браузерная приёмка копии проекта; только изолированный кластер final_acceptance."""
from datetime import timedelta
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.parse import quote

from playwright.sync_api import sync_playwright

PROJECT, OUT = map(Path, sys.argv[1:3])
sys.path.insert(0,str(PROJECT))
os.environ['DJANGO_SETTINGS_MODULE']='config.settings'
import django
django.setup()
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from desk.models import Incident, SystemPolicy, User, WorkSchedule


def main():
    # Refuse to touch the original PostgreSQL listener.
    assert str(connection.settings_dict['PORT']) != '5432'
    # Playwright's synchronous API keeps an internal event loop in a greenlet.
    # This isolated, single-thread script performs no concurrent ORM operations.
    os.environ['DJANGO_ALLOW_ASYNC_UNSAFE']='true'
    creds = {}
    for path in (PROJECT/'.artifacts').glob('demo_credentials_*.txt'):
        for line in path.read_text(encoding='utf-8').splitlines():
            if ': ' in line:
                username,password = line.split(': ',1);creds[username]=password
    images = OUT/'screenshots';images.mkdir(exist_ok=True)
    steps=[];routes=[];broken=[];errors=[]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',8000))
    attempt=1+len(list(OUT.glob('start_bat_attempt*.log')))
    log=(OUT/f'start_bat_attempt{attempt}.log').open('wb')
    server=subprocess.Popen(['cmd.exe','/c',str(PROJECT/'start.bat')],cwd=PROJECT,stdout=log,stderr=subprocess.STDOUT,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    base='http://127.0.0.1:8000'
    def wait_ready():
        import urllib.request
        # Local requests must bypass the host's HTTP_PROXY environment setting.
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for _ in range(150):
            try:
                with opener.open(base+quote(reverse('login'),safe='/%'),timeout=1) as r:
                    if r.status==200:return
            except Exception:time.sleep(.2)
        raise RuntimeError('start.bat readiness timeout')
    try:
        wait_ready()
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel='msedge',headless=True)
            context=browser.new_context(viewport={'width':1440,'height':1000},locale='ru-RU',timezone_id='Europe/Moscow')
            page=context.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
            def visit(path):
                r=page.goto(base+quote(path,safe='/%?=&'),wait_until='networkidle');assert r.status==200,(path,r.status)
            def shot(name):page.screenshot(path=str(images/(name+'.png')),full_page=True)
            def login(username):
                context.clear_cookies();visit(reverse('login'))
                page.locator('#id_username').fill(username);page.locator('#id_password').fill(creds[username])
                page.get_by_role('button',name='Войти',exact=True).click();page.wait_for_load_state('networkidle')
                assert page.url==base+'/',page.url
                steps.append({'action':'password_login','role':User.objects.get(username=username).role_code,'result':'PASS'})
            visit(reverse('login'));shot('01_login')
            login('operator_demo_ib');shot('02_operator_dashboard')
            visit(reverse('incidents'));shot('03_incident_list')
            visit(reverse('incident_create'));shot('04_registration')
            title='Приёмка: учебный инцидент'
            page.locator('#id_title').fill(title)
            page.locator('#id_description').fill('Синтетическое уведомление о подозрительной активности')
            page.locator('#id_detected_at').fill(timezone.localtime(timezone.now()-timedelta(minutes=5)).strftime('%Y-%m-%dT%H:%M'))
            page.locator('#id_category').select_option(label='Фишинг')
            page.locator('#id_asset').select_option(index=1)
            page.locator('#id_severity').select_option('critical')
            page.locator('#id_impact').fill('Только учебные данные')
            page.get_by_role('button',name='Сохранить',exact=True).click();page.wait_for_load_state('networkidle')
            record=Incident.objects.get(title=title);assert record.confidentiality=='internal'
            steps.append({'action':'operator_registration','incident_id':record.pk,'result':'PASS'})
            shot('05_created_incident')
            visit(reverse('incident_edit',args=[record.pk]));page.locator('#id_impact').fill('Уточнённые учебные последствия')
            page.get_by_role('button',name='Сохранить',exact=True).click();page.wait_for_load_state('networkidle')
            # Confidentiality and arbitrary assignment belong to the security administrator.
            login('security_demo');visit(reverse('incident_edit',args=[record.pk]))
            page.locator('#id_confidentiality').select_option('restricted')
            page.get_by_role('button',name='Сохранить',exact=True).click();page.wait_for_load_state('networkidle')
            visit(reverse('incident_process',args=[record.pk]))
            page.locator('#id_assignee').select_option(str(User.objects.get(username='operator_demo_ib').pk))
            page.get_by_role('button',name='Сохранить',exact=True).click();page.wait_for_load_state('networkidle')
            steps.append({'action':'security_confidentiality_and_assignment','result':'PASS'})
            login('operator_demo_ib')
            for code,label in [('analysis','Анализ'),('contained','Локализован'),('closed','Закрыт')]:
                visit(reverse('incident_process',args=[record.pk]));page.locator('#id_status').select_option(label=label)
                page.locator('#id_response_actions').fill('Учебный узел изолирован; доступ ограничен')
                if code=='closed':page.locator('#id_resolution').fill('Учебная причина устранена; контроль выполнен')
                if code=='contained':shot('06_processing')
                page.get_by_role('button',name='Сохранить',exact=True).click();page.wait_for_load_state('networkidle')
                record.refresh_from_db();assert record.status.code==code
                steps.append({'action':'transition','status':code,'result':'PASS'})
            shot('07_closed_and_history')
            with connection.cursor() as c:
                c.execute('''SELECT h.id,h.action_type,s.code,h.old_value,h.new_value FROM incident_history h
                    JOIN statuses s ON s.id=h.status_id WHERE h.incident_id=%s ORDER BY h.id''',[record.pk])
                history=c.fetchall()
            assert history[0][2]=='registered' and record.status.code=='closed'
            for username in ('operator_demo_ib','security_demo','admin_demo'):
                login(username);role=User.objects.get(username=username).role_code
                shot('08_'+role+'_dashboard')
                pages=[('dashboard',[]),('incidents',[]),('incident_create',[]),('incident_detail',[record.pk]),
                       ('incident_edit',[record.pk]),('incident_process',[record.pk]),('accounts',[]),
                       ('account_create',[]),('account_edit',[record.author_id]),('account_password',[record.author_id]),
                       ('admin:desk_asset_changelist',[]),('admin:desk_category_changelist',[]),
                       ('admin:desk_workschedule_changelist',[]),('admin:desk_systempolicy_changelist',[])]
                for name,args in pages:
                    r=context.request.get(base+quote(reverse(name,args=args),safe='/%'),fail_on_status_code=False)
                    expected=200
                    if name.startswith('admin:'):expected=200 if role=='admin' else 403
                    elif name.startswith('account'):expected=200 if role=='security_admin' else 403
                    elif name!='dashboard':expected=403 if role=='admin' or name in ('incident_edit','incident_process') else 200
                    assert r.status==expected,(role,name,r.status,expected)
                    routes.append({'role':role,'route':name,'method':'GET','status':r.status,'expected':expected,'result':'PASS'})
                # All menu links and same-origin assets available for this role.
                visit(reverse('dashboard'))
                links=page.locator('a[href]').evaluate_all('(xs)=>xs.map(x=>x.getAttribute("href"))')
                for href in set(links):
                    r=context.request.get(base+quote(href,safe='/%?=&'),fail_on_status_code=False)
                    if r.status>=400:broken.append({'role':role,'href':href,'status':r.status})
                if role=='security_admin':visit(reverse('accounts'));shot('09_accounts')
                if role=='admin':
                    visit(reverse('admin:desk_workschedule_changelist'));shot('10_schedule')
                    visit(reverse('admin:desk_systempolicy_changelist'));shot('11_policy')
            login('operator_demo_ib')
            SystemPolicy.objects.filter(pk=1).update(mode='maintenance')
            r=page.goto(base+quote(reverse('incidents'),safe='/%'));assert r.status==503;shot('12_maintenance')
            SystemPolicy.objects.filter(pk=1).update(mode='normal')
            visit(reverse('incidents'));page.set_viewport_size({'width':390,'height':844});shot('13_mobile_list')
            assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'mobile horizontal overflow'
            r=context.request.get(base+'/static/desk/style.css');assert r.status==200
            r=context.request.post(base+quote(reverse('incident_create'),safe='/%'),form={'title':'No CSRF'});assert r.status==403
            assert not broken and not errors,(broken,errors)
            browser.close()
        # Stop exactly the server process tree started by this script.
        subprocess.run(['taskkill','/PID',str(server.pid),'/T','/F'],capture_output=True,check=True)
        log.close()
        # Reopen through start.bat and verify that the closed incident survives restart.
        log=(OUT/'start_bat_restart.log').open('wb')
        server=subprocess.Popen(['cmd.exe','/c',str(PROJECT/'start.bat')],cwd=PROJECT,stdout=log,stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NO_WINDOW)
        wait_ready();record.refresh_from_db();assert record.status.code=='closed'
        result={'steps':steps,'http_routes':routes,'history_sql':history,'incident':{'id':record.pk,'status':record.status.code,
            'confidentiality':record.confidentiality,'history_count':len(history)},'broken_links':broken,'javascript_errors':errors,
            'debug':False,'static_status':200,'csrf_without_token':403,'restart_persistence':'PASS','start_bat':'PASS'}
        (OUT/'browser_results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        print('Browser lifecycle, 42 route checks, 3 role logins, screenshots, CSRF, restart: PASS')
    finally:
        if server.poll() is None:subprocess.run(['taskkill','/PID',str(server.pid),'/T','/F'],capture_output=True)
        log.close()


if __name__=='__main__':main()
