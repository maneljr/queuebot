import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
DOCKER=shutil.which('docker')
BASH=(r'C:/Program Files/Git/bin/bash.exe' if sys.platform=='win32' else shutil.which('bash'))
if BASH and not Path(BASH).exists(): BASH=None


def bash_path(path):
    value=Path(path).resolve().as_posix()
    return '/'+value[0].lower()+value[2:] if sys.platform=='win32' else value


@unittest.skipUnless(DOCKER,'Docker CLI unavailable')
class ComposeConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.tmp=Path(self.folder.name)
        runtime=self.tmp/'runtime.env'
        self.literal='test-only-$DO_NOT_EXPAND#punctuation=kept'
        runtime.write_text('SENTINEL='+self.literal+'\nPUBLIC_APP_URL=https://old.example\nVERCEL=1\n',encoding='utf-8')
        self.config=self.tmp/'deploy.env'
        self.config.write_text('QUEUEBOT_DOMAIN=example.com\nQUEUEBOT_ENV_FILE='+runtime.as_posix()+'\n',encoding='utf-8')
        self.base=[DOCKER,'--config',str(self.tmp/'docker-config'),'compose','--project-directory',str(ROOT),
            '--env-file',str(self.config),'-f',str(ROOT/'compose.yaml')]
        available=subprocess.run([DOCKER,'--config',str(self.tmp/'docker-config'),'compose','version'],capture_output=True)
        if available.returncode:self.skipTest('Docker Compose plugin unavailable')

    def tearDown(self):self.folder.cleanup()

    def test_rendered_config_preserves_raw_values_and_keeps_worker_unpublished(self):
        process=subprocess.run(self.base+['--profile','telegram','config','--format','json'],capture_output=True,text=True)
        self.assertEqual(process.returncode,0,process.stderr)
        services=json.loads(process.stdout)['services']
        # Compose escapes dollars when serializing its resolved model for reuse.
        self.assertEqual(services['web']['environment']['SENTINEL'],self.literal.replace('$','$$'))
        self.assertEqual(services['web']['environment']['PUBLIC_APP_URL'],'https://example.com')
        self.assertEqual(services['web']['environment']['VERCEL'],'')
        self.assertFalse(services['worker'].get('ports'))
        self.assertFalse(services['web'].get('ports'))
        self.assertEqual(services['worker']['stop_grace_period'],'1m30s')
        self.assertEqual(services['worker']['profiles'],['telegram'])

    def test_default_startup_cannot_enable_telegram_worker(self):
        process=subprocess.run(self.base+['config','--services'],capture_output=True,text=True)
        self.assertEqual(process.returncode,0,process.stderr)
        self.assertEqual(set(process.stdout.split()),{'web','proxy'})


@unittest.skipUnless(BASH,'Bash unavailable')
class DeployScriptTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.tmp=Path(self.folder.name)
        self.trace=self.tmp/'commands.txt'
        self.config=self.tmp/'deploy.env'
        self.config.write_text('# no secrets\n',encoding='utf-8')
        (self.tmp/'docker').write_text('''#!/usr/bin/env bash
set -eu
printf '%s\n' "$*" >> "$TRACE_FILE"
if [[ "$*" == *"ps --status running --services"* ]]; then printf '%s\n' "${FAKE_RUNNING:-}"; fi
if [[ "$*" == *"build --pull"* && "${FAIL_BUILD:-0}" == 1 ]]; then exit 1; fi
''',encoding='utf-8')
        (self.tmp/'docker').chmod(0o755)

    def tearDown(self):self.folder.cleanup()

    def run_action(self,action,running='',fail_build=False):
        env={**os.environ,'FAKE_BIN':bash_path(self.tmp),'TRACE_FILE':bash_path(self.trace),
            'QUEUEBOT_DEPLOY_CONFIG':bash_path(self.config),
            'SCRIPT':bash_path(ROOT/'scripts/droplet.sh'),'ACTION':action,
            'FAKE_RUNNING':running,'FAIL_BUILD':'1' if fail_build else '0'}
        result=subprocess.run([BASH,'--noprofile','--norc','-c',
            'export PATH="$FAKE_BIN:$PATH"; exec bash "$SCRIPT" "$ACTION"'],
            env=env,capture_output=True,text=True)
        commands=self.trace.read_text(encoding='utf-8').splitlines() if self.trace.exists() else []
        return result,commands

    def test_web_command_never_starts_worker(self):
        result,commands=self.run_action('web')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertTrue(any(c.endswith('up -d --no-build web proxy') for c in commands))
        self.assertFalse(any('up ' in c and c.endswith('worker') for c in commands))

    def test_failed_build_does_not_stop_running_worker(self):
        result,commands=self.run_action('update','worker\nweb',True)
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(any(' stop worker' in c or ' up ' in c for c in commands))

    def test_update_stops_existing_worker_before_replacing_and_starting_it(self):
        result,commands=self.run_action('update','worker\nweb')
        self.assertEqual(result.returncode,0,result.stderr)
        stop=next(i for i,c in enumerate(commands) if c.endswith('stop worker'))
        start=next(i for i,c in enumerate(commands) if c.endswith('up -d --no-deps --no-build worker'))
        build=next(i for i,c in enumerate(commands) if c.endswith('build --pull web worker'))
        self.assertLess(build,stop)
        self.assertLess(stop,start)

    def test_update_keeps_intentionally_stopped_worker_off(self):
        result,commands=self.run_action('update','web\nproxy')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertFalse(any('stop worker' in c or 'up -d --no-deps --no-build worker' in c for c in commands))


if __name__=='__main__':unittest.main()
