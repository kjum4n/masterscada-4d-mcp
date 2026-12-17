"""Run only synthetic checks in a fresh source-only sandbox, including real MCP stdio."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
SUITES = ('readers', 'store', 'check_unit', 'commit_unit', 'diff_unit', 'doctor_unit',
          'export_unit', 'graph_unit', 'lint_unit', 'preview_unit', 'scenario_unit',
          'screen_unit', 'smoke_unit', 'validate_unit')


def main():
    if not __debug__ or os.environ.get('PYTHONOPTIMIZE'):
        raise RuntimeError('Enable Python assertions before running the tests')
    if sys.platform != 'win32':
        raise RuntimeError('The offline editor uses Windows file locks. Run on Windows x64.')
    with tempfile.TemporaryDirectory(prefix='mcp-synthetic-') as tmp:
        temp = Path(tmp).resolve()
        for folder in ('outputs', 'work/dev8', 'work/dev8/host'):
            source = ROOT / folder
            dest = temp / folder
            dest.mkdir(parents=True)
            for file in source.iterdir():
                if file.suffix != '.py' and file.name not in {
                        'example.json', 'reserve.json', 'validation-errors.json',
                        'Program.cs', 'Probe.csproj', 'setup.ps1'}:
                    continue
                if file.resolve() != file or not file.is_file() or file.stat().st_nlink != 1:
                    raise RuntimeError('Unexpected source entry: ' + file.name)
                shutil.copyfile(file, dest / file.name)
        scripts = temp / 'work/dev8'
        env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1', PYTHONPATH='')
        for name in SUITES:
            print('Testing', name, flush=True)
            subprocess.run([sys.executable, '-B', str(scripts / ('test_' + name + '.py'))],
                           cwd=temp, env=env, check=True, timeout=120)
            assert not (scripts / 'lab').exists()
        print('PASS:', len(SUITES), 'synthetic suites, no installed lab required')


if __name__ == '__main__':
    main()
