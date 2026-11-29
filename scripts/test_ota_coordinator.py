"""Real coordinator subprocesses with isolated reviewed tools and remote state."""
import json
import os
from pathlib import Path
import sys
import unittest

import test_release_coordinator as release_tests
import test_publish_readiness as readiness_tests


class OTATests(unittest.TestCase):
    write_profile = release_tests.CoordinatorTests.write_profile
    run_release = release_tests.CoordinatorTests.run_release
    calls = release_tests.CoordinatorTests.calls

    def setUp(self):
        release_tests.CoordinatorTests.setUp(self)
        # Reuse the independently exercised read-only Shorebird CLI fixture.
        ready = readiness_tests.ReadinessTests()
        ready.setUp()
        self.addCleanup(ready.doCleanups)
        self.env.update(PATH=ready.env['PATH'], CALLS=str(ready.calls), ROLE='developer',
                        APP_ROLE='', AUTH_FAIL='', WRONG_APP='', USERS='0',
                        PATCH_STATE=str(self.root / 'patches.json'))
        (self.app / 'shorebird.yaml').write_text('app_id: fixture-app\n')
        (self.app / 'mobile-publish.config.json').write_text(json.dumps(
            dict(schema_version=1, runtime='shorebird', stores=['play', 'asc'])))
        command = [sys.executable, 'adapter.py']
        self.profile['ota'] = dict(
            baselines=dict(android='1.2.0+42', ios='1.2.0+42'), track='stable',
            history=command + ['history', '{request}'],
            dry_run={p: command + ['dry', '{request}', p] for p in ['android', 'ios']},
            publish={p: command + ['patch', '{request}', p] for p in ['android', 'ios']},
            rollover_check=command + ['rollover_check', '{request}'],
            allocate_release=command + ['allocate', '{request}'])
        adapter = self.app / 'adapter.py'
        s = adapter.read_text()
        insertion = '''
if action in {'history','dry','patch','rollover_check','allocate'}:
 patches=pathlib.Path(os.environ['PATCH_STATE'])
 histories=json.loads(patches.read_text()) if patches.exists() else {'android':[],'ios':[]}
 common=dict(source=request['source'],nonce=request['nonce'],environment=request['environment'],
             app_id=request['shorebird_app_id'],baselines=request['baselines'],track=request['patch_track'])
 if action=='history':
  print(json.dumps(dict(common,complete=True,platforms=histories)));sys.exit()
 if action=='rollover_check':
  print(json.dumps(dict(common,publish_authorized=os.environ.get('NO_STORE_ACCESS')!='1',
   signing_ready=True,stores=['play','asc'])));sys.exit()
 if action=='allocate':
  pathlib.Path('pubspec.yaml').write_text('name: test\\nversion: 1.2.1+43\\n')
  if os.environ.get('KILL_AFTER_ALLOCATION'):os.kill(os.getppid(),9)
  sys.exit()
 platform=sys.argv[3]
 if action=='dry':
  print(json.dumps(dict(common,platform=platform,compatible=os.environ.get('BAD_DRY')!=platform,
   native_changes=False,asset_changes=False,tests_passed=True,runtime_passed=True)));sys.exit()
 if platform==os.environ.get('FAIL_PATCH'):sys.exit(1)
 histories[platform].append(dict(id=str(len(histories[platform])+1),state='published',track='stable',source=request['source']))
 patches.write_text(json.dumps(histories))
 if os.environ.get('KILL_AFTER_PATCH')==platform:os.kill(os.getppid(),9)
 sys.exit()
'''
        s = s.replace("remote=pathlib.Path(os.environ['TEST_STATE'])", insertion + "\nremote=pathlib.Path(os.environ['TEST_STATE'])")
        adapter.write_text(s)
        self.write_profile()

    def history(self, count):
        Path(self.env['PATCH_STATE']).write_text(json.dumps({p: [
            dict(id=str(n), state='published', track='stable', source='0'*64)
            for n in range(1, count + 1)] for p in ['android', 'ios']}))

    def publish(self, *args):
        return self.run_release('--operation', 'ota_patch', '--publish-patch', *args)

    def test_second_patch_automatically_builds_and_uploads_both_stores(self):
        self.history(1)
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls().count('patch'), 2)
        self.assertEqual(self.calls().count('allocate'), 1)
        self.assertEqual(self.calls().count('build'), 1)
        self.assertEqual(json.loads(Path(self.env['TEST_STATE']).read_text()),
                         {'play': 'accepted', 'asc': 'accepted'})
        self.assertEqual(self.publish().returncode, 0)
        self.assertEqual(self.calls().count('patch'), 2)
        self.assertEqual(self.calls().count('upload'), 2)

    def test_concurrent_unknown_ios_patch_blocks_android_publication(self):
        self.history(1)
        adapter = self.app / 'adapter.py'
        source = adapter.read_text().replace("if action=='dry':", """if action=='dry' and platform=='ios':
  histories['ios'].append(dict(id='other-worker',state='published',track='stable',source='1'*64))
  patches.write_text(json.dumps(histories))
 if action=='dry':""")
        adapter.write_text(source)
        self.assertNotEqual(self.publish().returncode, 0)
        self.assertNotIn('patch', self.calls())

    def test_corrected_source_can_retry_failed_dry_run_before_any_mutation(self):
        self.history(1)
        self.env['BAD_DRY'] = 'ios'
        self.assertNotEqual(self.publish().returncode, 0)
        self.env.pop('BAD_DRY')
        (self.app / 'fixed.dart').write_text('corrected before publication')
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls().count('patch'), 2)

    def test_existing_two_patches_rolls_over_without_publishing_third(self):
        self.history(2)
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('patch', self.calls())
        self.assertEqual(self.calls().count('upload'), 2)

    def test_outstanding_crash_blocks_both_patches(self):
        self.history(1)
        self.env['OPEN_CRASH'] = '1'
        self.assertNotEqual(self.publish().returncode, 0)
        self.assertNotIn('dry', self.calls())
        self.assertNotIn('patch', self.calls())

    def test_first_patch_does_not_allocate_or_upload_store_release(self):
        self.history(0)
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls().count('patch'), 2)
        self.assertNotIn('allocate', self.calls())
        self.assertNotIn('upload', self.calls())

    def test_ios_dry_failure_blocks_both_patches(self):
        self.history(1)
        self.env['BAD_DRY'] = 'ios'
        self.assertNotEqual(self.publish().returncode, 0)
        self.assertNotIn('patch', self.calls())
        self.assertNotIn('upload', self.calls())

    def test_missing_store_access_blocks_second_patch(self):
        self.history(1)
        self.env['NO_STORE_ACCESS'] = '1'
        self.assertNotEqual(self.publish().returncode, 0)
        self.assertNotIn('patch', self.calls())

    def test_partial_patch_recovers_only_missing_platform_then_releases(self):
        self.history(1)
        self.env['FAIL_PATCH'] = 'ios'
        self.assertNotEqual(self.publish().returncode, 0)
        self.env.pop('FAIL_PATCH')
        # A non-transient failed mutation needs an explicit inspected retry.
        self.assertNotEqual(self.publish().returncode, 0)
        result = self.publish('--retry-corrected')
        self.assertEqual(result.returncode, 0, result.stderr)
        histories = json.loads(Path(self.env['PATCH_STATE']).read_text())
        self.assertEqual([len(histories[p]) for p in ['android', 'ios']], [2, 2])
        self.assertEqual(self.calls().count('upload'), 2)

    def test_failed_followup_resumes_store_without_another_patch_or_build(self):
        self.history(1)
        self.env['FAIL_STORE'] = 'asc'
        self.assertNotEqual(self.publish().returncode, 0)
        self.env.pop('FAIL_STORE')
        result = self.publish('--retry-corrected')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls().count('patch'), 2)
        self.assertEqual(self.calls().count('allocate'), 1)
        self.assertEqual(self.calls().count('build'), 1)
        self.assertEqual(self.calls().count('upload'), 3)

    def test_new_store_fix_can_resume_rollover_after_patches_without_repatching(self):
        self.history(1)
        self.env['CRASH_AFTER_PLAY'] = '1'
        # Make a late issue appear after the iOS patch, before version allocation.
        adapter = self.app / 'adapter.py'
        adapter.write_text(adapter.read_text().replace(
            "if os.environ.get('KILL_AFTER_PATCH')==platform:os.kill(os.getppid(),9)",
            "if platform=='ios':pathlib.Path(os.environ['TEST_STATE']).write_text('{}')"))
        self.assertNotEqual(self.publish().returncode, 0)
        self.assertEqual(self.calls().count('patch'), 2)
        (self.app / 'fixed.dart').write_text('new verified fix for store followup')
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls().count('patch'), 2)
        self.assertEqual(self.calls().count('allocate'), 1)

    def test_restart_after_remote_patch_acceptance_never_republishes_it(self):
        self.history(1)
        self.env['KILL_AFTER_PATCH'] = 'android'
        self.assertEqual(self.publish().returncode, -9)
        self.env.pop('KILL_AFTER_PATCH')
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls().count('patch'), 2)
        self.assertEqual(self.calls().count('upload'), 2)

    def test_restart_after_version_allocation_adopts_it_without_allocating_twice(self):
        self.history(1)
        self.env['KILL_AFTER_ALLOCATION'] = '1'
        self.assertEqual(self.publish().returncode, -9)
        self.env.pop('KILL_AFTER_ALLOCATION')
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls().count('allocate'), 1)
        self.assertEqual(self.calls().count('patch'), 2)
        self.assertEqual(self.calls().count('upload'), 2)

    def test_explicit_patch_only_holds_release_without_store_access(self):
        self.history(1)
        self.env['NO_STORE_ACCESS'] = '1'
        result = self.publish('--patch-only')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls().count('patch'), 2)
        self.assertNotIn('allocate', self.calls())
        self.assertNotIn('upload', self.calls())
        self.assertNotEqual(self.publish('--patch-only').returncode, 0)


if __name__ == '__main__':
    unittest.main()
