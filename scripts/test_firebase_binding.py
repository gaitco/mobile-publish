"""Sidecar identity binding must never turn incomplete evidence into readiness."""
import copy
import json
from pathlib import Path
import plistlib
import tempfile
import subprocess
import unittest
from unittest.mock import patch

from release_request import read_profile


class FirebaseBindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name).resolve()
        self.apps = {p: {'project': 'sample-project', 'app_id': '1:123:' + p + ':abc123',
                         'identity': 'com.sample.app'} for p in ('android', 'ios')}
        self.sources = {'android': 'android/app/google-services.json',
                        'ios': 'ios/Runner/GoogleService-Info.plist'}
        android = self.app / self.sources['android']; android.parent.mkdir(parents=True)
        android.write_text(json.dumps({'project_info': {'project_id': 'sample-project'},
            'client': [{'client_info': {'mobilesdk_app_id': self.apps['android']['app_id'],
                'android_client_info': {'package_name': 'com.sample.app'}}, 'api_key': [{'current_key': 'never-return-this'}]}]}))
        ios = self.app / self.sources['ios']; ios.parent.mkdir(parents=True)
        ios.write_bytes(plistlib.dumps({'PROJECT_ID': 'sample-project', 'GOOGLE_APP_ID': self.apps['ios']['app_id'],
                                       'BUNDLE_ID': 'com.sample.app', 'API_KEY': 'never-return-this'}))
        self.binding = dict(schema_version=1, environment='production', apps=self.apps,
                            identity_sources=self.sources)
        self.save()

    def save(self):
        (self.app / 'mobile-publish.firebase.json').write_text(json.dumps(self.binding))

    def test_read_profile_adds_shared_adapters_without_fabricating_release_configuration(self):
        profile = read_profile(self.app)
        self.assertEqual(set(profile), {'crashlytics'})
        self.assertEqual(profile['crashlytics']['apps'], self.apps)
        for mode in ('inspect', 'verify', 'repair'):
            self.assertEqual(profile['crashlytics'][mode], ['python3', '{skill}/scripts/firebase_adapter.py', mode, '{request}'])

    def test_preserves_existing_release_and_custom_crashlytics_adapters(self):
        profile = dict(schema_version=1, sdk={'version': '3.50.1', 'command': ['flutter']},
                       build=[['existing-build']], stores={'play': {'upload': ['existing-upload']}},
                       crashlytics=dict(apps=self.apps, inspect=['custom-inspect'], verify=['custom-verify']))
        (self.app / 'mobile-publish.release.json').write_text(json.dumps(profile))
        self.assertEqual(read_profile(self.app), profile)

    def test_conflicting_custom_binding_cannot_override_native_identity(self):
        profile = dict(schema_version=1, crashlytics=dict(apps=copy.deepcopy(self.apps), inspect=['custom'], verify=['custom']))
        profile['crashlytics']['apps']['ios']['identity'] = 'com.other.app'
        (self.app / 'mobile-publish.release.json').write_text(json.dumps(profile))
        with self.assertRaises(ValueError): read_profile(self.app)

    def test_blockers_and_native_drift_remain_visible_without_leaking_api_keys(self):
        from firebase_binding import load_binding
        self.binding['blockers'] = ['Firebase permission unknown']; self.save()
        binding = load_binding(self.app)
        self.assertIn('Firebase permission unknown', binding['blockers'])
        self.assertNotIn('never-return-this', json.dumps(binding))
        self.apps['ios']['identity'] = 'com.wrong.app'; self.save()
        self.assertTrue(any('ios' in b and 'identity' in b for b in load_binding(self.app)['blockers']))

    def test_missing_native_and_partial_apps_fail_closed_but_can_be_inventoried(self):
        from firebase_binding import load_binding
        (self.app / self.sources['ios']).unlink()
        self.binding['apps'].pop('android'); self.save()
        binding = load_binding(self.app)
        self.assertTrue(binding['blockers'])
        self.assertNotIn('android', read_profile(self.app)['crashlytics']['apps'])

    def test_paths_and_unknown_fields_are_rejected(self):
        from firebase_binding import load_binding
        self.binding['identity_sources']['ios'] = '../outside.plist'; self.save()
        with self.assertRaises(ValueError): load_binding(self.app)
        self.binding['identity_sources']['ios'] = self.sources['android']
        self.binding['credential'] = 'do-not-allow'; self.save()
        with self.assertRaises(ValueError): load_binding(self.app)

    def test_explicit_store_identity_conflict_is_rejected(self):
        (self.app / 'mobile-publish.release.json').write_text(json.dumps(dict(schema_version=1, identities={'asc': 'com.other.app'})))
        with self.assertRaises(ValueError): read_profile(self.app)

    def test_blocked_binding_cannot_be_bypassed_by_existing_custom_adapters(self):
        self.binding['blockers'] = ['Native reporting not verified']; self.save()
        profile = dict(schema_version=1, crashlytics=dict(apps=self.apps, inspect=['custom'], verify=['custom']))
        (self.app / 'mobile-publish.release.json').write_text(json.dumps(profile))
        with self.assertRaises(ValueError): read_profile(self.app)

    def test_source_inputs_cover_binding_native_sources_and_fix_ledger(self):
        from firebase_binding import source_inputs
        ledger = self.app / 'mobile-publish.crashlytics-fixes.json'; ledger.write_text('{}')
        self.assertEqual(set(source_inputs(self.app)), {'mobile-publish.firebase.json',
            'mobile-publish.crashlytics-fixes.json'})

    def test_in_memory_proposal_validates_native_sources_without_writing_sidecar(self):
        from firebase_binding import load_binding
        (self.app / 'mobile-publish.firebase.json').unlink()
        result = load_binding(self.app, data=self.binding)
        self.assertEqual(result['apps'], self.apps)
        self.assertEqual(result['blockers'], [])
        self.assertNotIn('blockers', self.binding)
        self.assertFalse((self.app / 'mobile-publish.firebase.json').exists())
        invalid = copy.deepcopy(self.binding); invalid['apps']['ios']['identity'] = 'com.invalid.app'
        self.assertTrue(load_binding(self.app, data=invalid)['blockers'])

    def test_ignored_binding_native_and_fix_ledger_changes_invalidate_snapshot(self):
        from release_request import source_snapshot
        subprocess.run(['git', 'init', '-q', str(self.app)], check=True)
        (self.app / '.gitignore').write_text('mobile-publish.*.json\nandroid/\nios/\n')
        ledger = self.app / 'mobile-publish.crashlytics-fixes.json'; ledger.write_text('{}')
        before = source_snapshot(self.app, [])
        ledger.write_text('{"reviewed": true}')
        after_ledger = source_snapshot(self.app, [])
        self.assertNotEqual(before, after_ledger)
        self.binding['blockers'] = ['Additional evidence required']; self.save()
        after_binding = source_snapshot(self.app, [])
        self.assertNotEqual(after_ledger, after_binding)
        source = self.app / self.sources['ios']
        data = plistlib.loads(source.read_bytes()); data['BUNDLE_ID'] = 'com.native.changed'
        source.write_bytes(plistlib.dumps(data))
        self.assertNotEqual(after_binding, source_snapshot(self.app, []))

    def trusted_external(self):
        private = tempfile.TemporaryDirectory(); self.addCleanup(private.cleanup)
        external = Path(private.name).resolve()
        target = external / 'firebase.json'
        native = self.app / self.sources['android']
        target.write_bytes(native.read_bytes()); native.unlink(); native.symlink_to(target)
        trust = self.app / 'trust.json'
        trust.write_text(json.dumps({'schema_version': 1, 'roots': [str(external)]}))
        trust.chmod(0o600)
        return native, target, trust

    def test_trusted_external_native_symlink_is_bound_and_target_changes_invalidate_snapshot(self):
        from firebase_binding import load_binding, native_source_path, source_hashes
        from release_request import source_snapshot, project_file
        native, target, trust = self.trusted_external()
        subprocess.run(['git', 'init', '-q', str(self.app)], check=True)
        with patch('firebase_binding.TRUST_ROOTS_FILE', trust):
            self.assertEqual(native_source_path(self.app, self.sources['android']), target)
            self.assertEqual(load_binding(self.app)['blockers'], [])
            with self.assertRaises(ValueError): project_file(self.app, self.sources['android'])
            before = source_snapshot(self.app, [])
            native_hash = source_hashes(self.app)[self.sources['android']]
            data = json.loads(target.read_text()); data['client'][0]['client_info']['android_client_info']['package_name'] = 'com.changed.app'
            target.write_text(json.dumps(data))
            self.assertNotEqual(native_hash, source_hashes(self.app)[self.sources['android']])
            self.assertNotEqual(before, source_snapshot(self.app, []))
            self.assertTrue(load_binding(self.app)['blockers'])

    def test_untrusted_external_symlink_and_insecure_trustfile_are_rejected(self):
        from firebase_binding import load_binding
        native, target, trust = self.trusted_external()
        with patch('firebase_binding.TRUST_ROOTS_FILE', trust):
            trust.chmod(0o644)
            with self.assertRaises(ValueError): load_binding(self.app)
            trust.chmod(0o600)
            trust.write_text(json.dumps({'schema_version': 1, 'roots': []}))
            with self.assertRaises(ValueError): load_binding(self.app)

    def test_native_source_disallows_parent_paths_even_when_target_is_trusted(self):
        from firebase_binding import native_source_path
        native, target, trust = self.trusted_external()
        with patch('firebase_binding.TRUST_ROOTS_FILE', trust):
            with self.assertRaises(ValueError): native_source_path(self.app, 'android/../private/firebase.json')
            with self.assertRaises(ValueError): native_source_path(self.app, 'private/not-json.txt')

    def test_absent_sidecar_preserves_profile(self):
        from firebase_binding import load_binding, merge_binding
        (self.app / 'mobile-publish.firebase.json').unlink()
        self.assertIsNone(load_binding(self.app))
        self.assertEqual(merge_binding(self.app, {'sdk': {'version': '3.50.1'}}), {'sdk': {'version': '3.50.1'}})


if __name__ == '__main__': unittest.main()
