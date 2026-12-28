"""Проверить существующие ERD по актуальному JSON без перезаписи диаграмм."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT=Path(__file__).resolve().parents[1]


def main(output_directory=None):
    out=Path(output_directory) if output_directory else ROOT/'.artifacts/acceptance'
    with TemporaryDirectory(prefix='isri_erd_') as directory:
        target=Path(directory)
        for name in ('generate_erd.py','schema_relationships.json'):
            shutil.copy2(ROOT/'docs'/name,target/name)
        result=subprocess.run([sys.executable,str(target/'generate_erd.py')],capture_output=True)
        (out/'erd_geometry.log').write_bytes(result.stdout+result.stderr)
        assert result.returncode==0
        report={'geometry':json.loads((target/'diagram_validation.json').read_text(encoding='utf-8')),'files':{}}
        for name in ('erd_domain.svg','erd_full.svg','erd_domain.drawio','erd_full.drawio'):
            original=(ROOT/'docs'/name).read_bytes();generated=(target/name).read_bytes()
            report['files'][name]={'identical':original==generated,'sha256':hashlib.sha256(original).hexdigest()}
        (out/'erd_validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        assert all(item['identical'] for item in report['files'].values())
        print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
