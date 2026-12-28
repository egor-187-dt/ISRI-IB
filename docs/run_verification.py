"""Полная регрессия с привязкой к SHA-256 исходников и сохранением попыток."""
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'.artifacts/acceptance'


def manifest():
    result={}
    for folder in ('config','desk','templates','docs'):
        for path in (ROOT/folder).rglob('*'):
            if path.is_file() and path.suffix in {'.py','.html','.css','.sql','.mmd','.puml'}:
                result[path.relative_to(ROOT).as_posix()]=hashlib.sha256(path.read_bytes()).hexdigest()
    for name in ('manage.py','configure_postgres.py','setup_local.py','start.bat','requirements.txt','.env.example'):
        result[name]=hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
    return dict(sorted(result.items()))


def main(output_directory=None):
    global OUT
    if output_directory:
        OUT=Path(output_directory)
    OUT.mkdir(exist_ok=True)
    attempt=1+len(list(OUT.glob('verified_run_*.json')))
    before=manifest();env=os.environ.copy();env['PYTHONIOENCODING']='utf-8'
    start=time.monotonic();stamp=datetime.now(timezone.utc).isoformat()
    result=subprocess.run([sys.executable,'manage.py','test','desk','--noinput','-v','2'],cwd=ROOT,env=env,capture_output=True)
    log=result.stdout+result.stderr
    (OUT/f'verified_tests_{attempt}.log').write_bytes(log)
    text=log.decode('utf-8',errors='replace')
    ran=int(re.search(r'Ran (\d+) tests',text)[1])
    # A test docstring can split a verbose result across lines. The unittest
    # summary remains authoritative, including failures/errors/skips.
    summary=re.search(r'^(?:FAILED|OK)(?: \(([^)]*)\))?\s*$',text,re.M)
    if not summary:
        raise RuntimeError('Test runner did not produce a final summary; see log')
    statistics={key:int(value) for key,value in re.findall(r'(failures|errors|skipped)=(\d+)',summary.group(1) or '')}
    counts={'FAILED':statistics.get('failures',0),'ERROR':statistics.get('errors',0),'SKIPPED':statistics.get('skipped',0)}
    counts['PASSED']=ran-sum(counts.values())
    after=manifest()
    import django,psycopg
    from dotenv import dotenv_values
    config=dotenv_values(ROOT/'.env')
    with psycopg.connect(dbname=config['POSTGRES_DB'],user=config['POSTGRES_USER'],password=config['POSTGRES_PASSWORD'],
                         host=config['POSTGRES_HOST'],port=config['POSTGRES_PORT']) as connection:
        pg=connection.execute('SELECT version()').fetchone()[0]
    report={'started_utc':stamp,'seconds_wall':round(time.monotonic()-start,3),'test_runner_seconds':float(re.search(r'Ran \d+ tests in ([\d.]+)s',text)[1]),
            'exit_code':result.returncode,'ran':ran,'counts':counts,'python':sys.version,'platform':platform.platform(),
            'django':django.get_version(),'psycopg':psycopg.__version__,'postgresql':pg,
            'configuration':{'settings':'config.test_settings','runner':'config.test_runner.PrivilegeTestRunner','db_role':'incidents_test',
                             'runtime_probe_role':'incidents_app','database_pattern':'test_helpdesk_<random>','debug':False,
                             'timezone':'Europe/Moscow','password_hashers':'Django default; no fast test hasher'},
            'source_unchanged_during_tests':before==after,'source_sha256':before}
    (OUT/f'verified_run_{attempt}.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    assert before==after and result.returncode==0 and sum(counts.values())==ran,report['counts']
    print(json.dumps({k:v for k,v in report.items() if k not in ('source_sha256','configuration')},ensure_ascii=False,indent=2))


if __name__=='__main__':main()
