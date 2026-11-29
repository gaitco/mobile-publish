"""End-to-end tests using isolated project tools, never a live store or SDK."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).with_name('release_coordinator.py')


class CoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = self.root / 'app'
        self.app.mkdir()
        self.home = self.root / 'home'
        self.home.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), TEST_STATE=str(self.root / 'remote.json'),
                        TEST_LOG=str(self.root / 'calls'))
        (self.app / 'pubspec.yaml').write_text('name: test\nversion: 1.2.0+42\n')
        (self.app / '.gitignore').write_text('build/\n')
        (self.app / 'mobile-publish.config.json').write_text(json.dumps(
            dict(schema_version=1, runtime='flutter', stores=['play', 'asc'])))
        subprocess.run(['git', 'init', '-q', str(self.app)], check=True)
        adapter = self.app / 'adapter.py'
        adapter.write_text('''import hashlib,json,os,pathlib,sys,time
action=sys.argv[1]
log=pathlib.Path(os.environ['TEST_LOG'])
with log.open('a') as f:f.write(action+'\\n')
if action=='sdk':
 print(json.dumps({'frameworkVersion':'3.47.7'}));sys.exit()
if action=='build':
 p=pathlib.Path('build');p.mkdir(exist_ok=True)
 (p/'app.aab').write_bytes(b'android signed')
 (p/'app.ipa').write_bytes(b'ios signed')
 sys.exit()
request=json.loads(pathlib.Path(sys.argv[2]).read_text())
if action=='crashes':
 apps={}
 for platform,identity in request['firebase_apps'].items():
  apps[platform]=dict(identity,complete=os.environ.get('INCOMPLETE_CRASH')!='1',
   reporting=True,symbolicated=True,supported_versions_complete=True,
   categories=['fatal','nonfatal','anr'] if platform=='android' else ['fatal','nonfatal'],
   issues=[{'id':'issue-1','kind':'nonfatal'}] if (os.environ.get('OPEN_CRASH') or
    (os.environ.get('CRASH_AFTER_PLAY') and pathlib.Path(os.environ['TEST_STATE']).exists())) else [])
 print(json.dumps(dict(source='wrong' if os.environ.get('WRONG_CRASH_SOURCE') else request['source'],nonce=request['nonce'],
  environment=request['environment'],checked_at=time.time()-3600 if os.environ.get('STALE_CRASH') else time.time(),apps=apps)));sys.exit()
if action=='crash_verify':
 results=[]
 for platform,app in request['crashlytics']['apps'].items():
  for issue in app['issues']:
   results.append(dict(platform=platform,issue_id=issue['id'],
    disposition='fixed' if pathlib.Path('fixed.dart').exists() else 'unresolved',
    root_cause_ref='cause-1',evidence_ref='test-1',tests_passed=True))
 print(json.dumps(dict(source=request['source'],nonce=request['nonce'],results=results,candidate_instrumentation_verified=True)));sys.exit()
if action=='repair':

 if not os.environ.get('UNFIXABLE_REPAIR'):pathlib.Path('fixed.dart').write_text('fixed and tested')
 sys.exit()
remote=pathlib.Path(os.environ['TEST_STATE'])
states=json.loads(remote.read_text()) if remote.exists() else {}
if action=='qa':
 print(json.dumps({'artifacts':request['artifacts'],'launched':True,
                   'platforms':['android','ios'],'dedicated':True}));sys.exit()
store=sys.argv[3]
if action=='verify':
 artifact=pathlib.Path(sys.argv[4])
 print(json.dumps({'app':request['identities'][store],'version':request['version'],
 'build':request['build'],'platform':'ios' if store=='asc' else 'android',
 'sha256':hashlib.sha256(artifact.read_bytes()).hexdigest(),
 'signature_valid':os.environ.get('BAD_SIGNING')!='1',
 'distribution':True,'certificate_sha256':'A'*64}));sys.exit()
if action=='status':
 state=states.get(store,'absent')
 print(json.dumps({'app':request['identities'][store],'version':request['version'],
 'build':request['build'],'platform':'ios' if store=='asc' else 'android',
 'track':'testflight' if store=='asc' else request['track'], 'state':state,
 'reference':'build-42' if state!='absent' else None,
 'complete':True,'version_available':True,
 'publish_authorized':os.environ.get('READ_ONLY')!='1'}));sys.exit()
if action=='upload':
 if store==os.environ.get('FAIL_STORE'):
  print('https://signed.invalid?token=SECRET',file=sys.stderr);sys.exit(int(os.environ.get('FAIL_CODE','1')))
 states[store]='processing' if os.environ.get('PROCESSING') else 'accepted'
 remote.write_text(json.dumps(states))
''')
        command = [sys.executable, 'adapter.py']
        self.profile = dict(schema_version=1, environment='production',
                            identities=dict(play='com.test.app', asc='com.test.ios'),
                            sdk=dict(version='3.47.7', command=command + ['sdk']),
                            build=[command + ['build']],
                            artifacts=dict(play='build/app.aab', asc='build/app.ipa'),
                            qa=command + ['qa', '{request}'], stores={})
        for store in ['play', 'asc']:
            self.profile['stores'][store] = dict(
                status=command + ['status', '{request}', store],
                upload=command + ['upload', '{request}', store, '{artifact}'],
                verify=command + ['verify', '{request}', store, '{artifact}'],
                certificate_sha256='A' * 64)
        self.profile['crashlytics'] = dict(
            apps={p: dict(project='firebase-prod', app_id='firebase-' + p, identity=i)
                  for p, i in [('android', 'com.test.app'), ('ios', 'com.test.ios')]},
            inspect=command + ['crashes', '{request}'],
            verify=command + ['crash_verify', '{request}'])
        self.write_profile()

    def write_profile(self):
        (self.app / 'mobile-publish.release.json').write_text(json.dumps(self.profile))

    def run_release(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.app,
                              env=self.env, capture_output=True, text=True, timeout=20)

    def calls(self):
        log = self.root / 'calls'
        return log.read_text().splitlines() if log.exists() else []

    def test_missing_crashlytics_adapter_blocks_before_build(self):
        del self.profile['crashlytics']
        self.write_profile()
        result = self.run_release('--prepare')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('build', self.calls())

    def test_active_and_incomplete_crashes_block_build_and_upload(self):
        for flag in ('OPEN_CRASH', 'INCOMPLETE_CRASH'):
            with self.subTest(flag=flag):
                self.env[flag] = '1'
                result = self.run_release('--prepare')
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertNotIn('build', self.calls())
                self.assertNotIn('upload', self.calls())
                self.env.pop(flag)

    def test_reviewed_repair_runs_once_then_rechecks_candidate(self):
        self.env['OPEN_CRASH'] = '1'
        self.profile['crashlytics']['repair'] = [sys.executable, 'adapter.py', 'repair', '{request}']
        self.write_profile()
        result = self.run_release('--prepare')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls().count('repair'), 1)
        self.assertEqual(self.calls().count('crashes'), 2)
        self.assertTrue((self.app / 'fixed.dart').exists())
        self.assertEqual(self.calls().count('build'), 1)

    def test_new_crash_on_resume_blocks_upload_without_mutating_prepared_source(self):
        self.profile['crashlytics']['repair'] = [sys.executable, 'adapter.py', 'repair', '{request}']
        self.write_profile()
        self.assertEqual(self.run_release('--prepare').returncode, 0)
        self.env['OPEN_CRASH'] = '1'
        result = self.run_release('--upload-prepared')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('upload', self.calls())
        self.assertNotIn('repair', self.calls())

    def test_stale_or_wrong_candidate_evidence_cannot_authorize_publication(self):
        for flag in ('STALE_CRASH', 'WRONG_CRASH_SOURCE'):
            with self.subTest(flag=flag):
                self.env[flag] = '1'
                self.assertNotEqual(self.run_release('--prepare').returncode, 0)
                self.assertNotIn('build', self.calls())
                self.env.pop(flag)

    def test_unverified_repair_stops_after_one_attempt(self):
        self.env.update(OPEN_CRASH='1', UNFIXABLE_REPAIR='1')
        self.profile['crashlytics']['repair'] = [sys.executable, 'adapter.py', 'repair', '{request}']
        self.write_profile()
        self.assertNotEqual(self.run_release('--prepare').returncode, 0)
        self.assertEqual(self.calls().count('repair'), 1)
        self.assertNotIn('build', self.calls())

    def test_new_issue_between_store_uploads_blocks_second_store(self):
        self.assertEqual(self.run_release('--prepare').returncode, 0)
        self.env['CRASH_AFTER_PLAY'] = '1'
        result = self.run_release('--upload-prepared')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(json.loads(Path(self.env['TEST_STATE']).read_text()), {'play': 'accepted'})
        self.assertEqual(self.calls().count('upload'), 1)

    def test_check_is_offline_and_does_not_execute_project_commands(self):
        result = self.run_release('--check')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls(), [])

    def test_online_check_does_not_create_a_pending_release(self):
        result = self.run_release('--check-online')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.home.glob('.local/state/mobile-publish/*/*/run.json')), [])

    def test_actual_sdk_mismatch_prevents_build_and_upload(self):
        self.profile['sdk']['version'] = '3.44.0'
        self.write_profile()
        result = self.run_release('--prepare')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('build', self.calls())
        self.assertNotIn('upload', self.calls())

    def test_prepare_then_resume_after_clean_and_skip_accepted_store(self):
        self.assertEqual(self.run_release('--prepare').returncode, 0)
        (self.app / 'build/app.aab').unlink()
        (self.app / 'build/app.ipa').unlink()
        self.env['FAIL_STORE'] = 'asc'
        first = self.run_release('--upload-prepared')
        self.assertNotEqual(first.returncode, 0)
        self.assertNotIn('SECRET', first.stdout + first.stderr)
        self.env.pop('FAIL_STORE')
        final = self.run_release('--upload-prepared', '--retry-corrected')
        self.assertEqual(final.returncode, 0, final.stderr)
        self.assertEqual(self.calls().count('build'), 1)
        self.assertEqual(self.calls().count('upload'), 3)
        journals = list(self.home.glob('.local/state/mobile-publish/*/*/run.json'))
        self.assertEqual(len(journals), 1)
        state = json.loads(journals[0].read_text())
        self.assertEqual({s['state'] for s in state['stores'].values()}, {'accepted'})

    def test_bad_signing_or_missing_publish_role_stops_all_uploads(self):
        self.env['READ_ONLY'] = '1'
        self.assertNotEqual(self.run_release('--prepare').returncode, 0)
        self.assertNotIn('build', self.calls())
        self.env.pop('READ_ONLY')
        self.env['BAD_SIGNING'] = '1'
        self.assertNotEqual(self.run_release('--prepare').returncode, 0)
        self.assertNotIn('upload', self.calls())

    def test_processing_does_not_reupload_or_report_acceptance(self):
        self.assertEqual(self.run_release('--prepare').returncode, 0)
        self.env['PROCESSING'] = '1'
        self.assertNotEqual(self.run_release('--upload-prepared').returncode, 0)
        count = self.calls().count('upload')
        self.assertNotEqual(self.run_release('--upload-prepared').returncode, 0)
        self.assertEqual(self.calls().count('upload'), count)

    def test_source_change_sdk_mismatch_and_non_upload_operation_block(self):
        self.assertEqual(self.run_release('--prepare').returncode, 0)
        (self.app / 'pubspec.yaml').write_text('name: changed\nversion: 1.2.0+42\n')
        self.assertNotEqual(self.run_release('--upload-prepared').returncode, 0)
        self.assertNotIn('upload', self.calls())
        self.assertNotEqual(self.run_release('--operation', 'ota_patch').returncode, 0)

    def test_duplicate_remote_version_blocks_before_build(self):
        Path(self.env['TEST_STATE']).write_text('{"play":"accepted"}')
        self.assertNotEqual(self.run_release('--prepare').returncode, 0)
        self.assertNotIn('build', self.calls())

    def test_retry_budget_survives_multiple_resumes(self):
        self.assertEqual(self.run_release('--prepare').returncode, 0)
        self.env.update(FAIL_STORE='asc', FAIL_CODE='75')
        for _ in range(3):
            self.assertNotEqual(self.run_release('--upload-prepared').returncode, 0)
        self.assertEqual(self.calls().count('upload'), 3)  # Play once, ASC at most twice.

    def test_rejected_transport_can_be_reconciled_for_corrected_source(self):
        self.assertEqual(self.run_release('--prepare').returncode, 0)
        self.env['FAIL_STORE'] = 'asc'
        self.assertNotEqual(self.run_release('--upload-prepared').returncode, 0)
        journal = next(self.home.glob('.local/state/mobile-publish/*/*/run.json'))
        run_id = json.loads(journal.read_text())['id']
        Path(self.env['TEST_STATE']).write_text('{"play":"accepted","asc":"rejected"}')
        result = self.run_release('--reconcile-run', run_id)
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(journal.read_text())
        self.assertEqual(state['stage'], 'closed_reconciled')
        self.assertEqual(state['stores']['play']['state'], 'accepted')
        self.assertEqual(state['stores']['asc']['state'], 'rejected')
        (self.app / 'pubspec.yaml').write_text('name: corrected\nversion: 1.2.1+43\n')
        Path(self.env['TEST_STATE']).write_text('{}')
        self.env.pop('FAIL_STORE')
        self.assertEqual(self.run_release('--prepare').returncode, 0)

    def test_unknown_or_processing_cannot_be_closed_by_reconciliation(self):
        self.assertEqual(self.run_release('--prepare').returncode, 0)
        journal = next(self.home.glob('.local/state/mobile-publish/*/*/run.json'))
        run_id = json.loads(journal.read_text())['id']
        Path(self.env['TEST_STATE']).write_text('{"play":"processing"}')
        self.assertNotEqual(self.run_release('--reconcile-run', run_id).returncode, 0)
        self.assertNotEqual(json.loads(journal.read_text())['stage'], 'closed_reconciled')


if __name__ == '__main__':
    unittest.main()
