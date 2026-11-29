"""Coverage is derived from live counts, identity and retained history, never flags."""
import hashlib
import plistlib
import sys
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from firebase_adapter import normalize_live, verify_records, collect_platform, issue_fingerprint
from release_run import write_private_json


class FirebaseAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name)
        self.identity = dict(project='prod-app', app_id='1:123:android:abc', identity='com.test.app')
        self.live = dict(identity=self.identity, project_created_at=time.time()-86400,
                         window_start=time.time()-89*86400, window_end=time.time(),
                         total_users=10, total_events=0, listed_events=0, truncated=False,
                         missing_symbols=False, issues=[])

    def test_clean_active_app_is_covered_when_project_lifetime_fits(self):
        result = normalize_live(self.identity, 'android', self.live, None)
        self.assertTrue(result['complete'])
        self.assertTrue(result['reporting'])
        self.assertTrue(result['supported_versions_complete'])

    def test_empty_inactive_app_is_not_reporting_proof(self):
        self.live['total_users'] = 0
        result = normalize_live(self.identity, 'android', self.live, None)
        self.assertFalse(result['reporting'])

    def test_truncated_counts_and_wrong_app_cannot_authorize_publication(self):
        self.live.update(total_events=12, listed_events=10)
        self.assertFalse(normalize_live(self.identity, 'android', self.live, None)['complete'])
        self.live['identity']['identity'] = 'com.other.app'
        with self.assertRaises(ValueError):
            normalize_live(dict(self.identity, identity='com.test.app'), 'android', self.live, None)

    def test_unknown_older_history_remains_blocking(self):
        self.live['project_created_at'] = time.time()-400*86400
        self.assertFalse(normalize_live(self.identity, 'android', self.live, None)['supported_versions_complete'])

    def test_forged_fix_record_without_current_files_and_tests_is_unresolved(self):
        request = dict(source='candidate', nonce='nonce', crashlytics=dict(apps={
            'android': dict(issues=[dict(id='issue-1', kind='fatal')]), 'ios':dict(issues=[])}))
        (self.app/'mobile-publish.crashlytics-fixes.json').write_text(json.dumps(dict(
            schema_version=1, fixes=[dict(platform='android', issue_id='issue-1', disposition='fixed', tests_passed=True)])))
        data=verify_records(self.app, request, {})
        self.assertEqual(data['results'][0]['disposition'], 'unresolved')

    def test_private_json_does_not_follow_predictable_temporary_symlink(self):
        outside=self.app/'outside.txt';outside.write_text('preserve')
        target=self.app/'record.json'
        target.with_suffix('.json.tmp').symlink_to(outside)
        write_private_json(target,dict(safe=True))
        self.assertEqual(outside.read_text(),'preserve')
        self.assertEqual(target.stat().st_mode & 0o777,0o600)

    def test_incomplete_report_retains_observed_issues_without_claiming_coverage(self):
        self.live.update(total_events=2,listed_events=1,issues=[dict(id='new-issue',kind='fatal',frames=[])])
        with patch('firebase_adapter.state_root',return_value=self.app), patch('firebase_adapter.live_query',return_value=self.live):
            result=collect_platform(self.identity,'android')
        self.assertFalse(result['complete'])
        records=list((self.app/'firebase').glob('*.json'))
        self.assertEqual(len(records),1)
        saved=json.loads(records[0].read_text())
        self.assertEqual(saved['issues'][0]['id'],'new-issue')
        self.assertIsNone(saved.get('coverage_start'))

    def test_verified_report_still_requires_candidate_instrumentation_regression(self):
        from crashlytics_gate import verified
        request=dict(source='source')
        self.assertFalse(verified(dict(source='source',nonce='nonce',results=[]),set(),request,'nonce'))

    def test_real_regression_command_and_current_file_hashes_are_required(self):
        from firebase_binding import BINDING
        (self.app/'android/app').mkdir(parents=True)
        (self.app/'ios/Runner').mkdir(parents=True)
        (self.app/'android/app/google-services.json').write_text(json.dumps(dict(
            project_info=dict(project_id='prod-app'), client=[dict(client_info=dict(
                mobilesdk_app_id='1:123:android:abc', android_client_info=dict(package_name='com.test.app')))])))
        (self.app/'ios/Runner/GoogleService-Info.plist').write_bytes(plistlib.dumps(dict(
            PROJECT_ID='prod-app', GOOGLE_APP_ID='1:123:ios:def', BUNDLE_ID='com.test.ios')))
        apps=dict(android=self.identity, ios=dict(project='prod-app',app_id='1:123:ios:def',identity='com.test.ios'))
        (self.app/BINDING).write_text(json.dumps(dict(schema_version=1,environment='production',apps=apps)))
        (self.app/'lib').mkdir()
        (self.app/'test').mkdir()
        (self.app/'lib/fixed.dart').write_text('real source fix')
        (self.app/'test/fixed_test.dart').write_text('regression for root cause')
        (self.app/'sdk.py').write_text("import json,pathlib,sys\n"
            "if '--version' in sys.argv: print(json.dumps(dict(frameworkVersion='3.47.7')))\n"
            "else: pathlib.Path("+repr(str(self.app.parent/'ran-regression'))+").write_text('ran')\n")
        profile=dict(sdk=dict(version='3.47.7',command=[sys.executable,'sdk.py']))
        files={name:hashlib.sha256((self.app/name).read_bytes()).hexdigest()
               for name in ['lib/fixed.dart','test/fixed_test.dart']}
        record=dict(platform='android',issue_id='issue-1',disposition='fixed',files=files,tests=['test/fixed_test.dart'],
                    issue_fingerprint=issue_fingerprint(dict(id='issue-1',kind='fatal')))
        (self.app/'mobile-publish.crashlytics-fixes.json').write_text(json.dumps(dict(
            schema_version=1, apps={p:x['app_id'] for p,x in apps.items()}, fixes=[record],instrumentation=record)))
        request=dict(source='current',nonce='nonce',crashlytics=dict(apps={
            'android':dict(issues=[dict(id='issue-1',kind='fatal')]), 'ios':dict(issues=[])}))
        proof=verify_records(self.app,request,profile)
        self.assertTrue(proof['results'][0]['tests_passed'])
        self.assertTrue(proof['candidate_instrumentation_verified'])
        changed=json.loads(json.dumps(request))
        changed['crashlytics']['apps']['android']['issues'][0]['frames']=[dict(file='new_variant.dart',symbol='newVariant')]
        self.assertFalse(verify_records(self.app,changed,profile)['results'][0]['tests_passed'])
        self.assertTrue((self.app.parent/'ran-regression').exists())
        (self.app/'lib/fixed.dart').write_text('regressed source')
        proof=verify_records(self.app,request,profile)
        self.assertFalse(proof['results'][0]['tests_passed'])
        self.assertFalse(proof['candidate_instrumentation_verified'])
        (self.app.parent/'ran-regression').unlink()


if __name__ == '__main__':
    unittest.main()
