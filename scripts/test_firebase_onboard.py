import copy
import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch

from firebase_binding import BINDING, load_binding
import firebase_onboard as onboard


class FirebaseOnboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.app = self.make_app('first')
        self.binding = {
            'schema_version': 1, 'environment': 'production',
            'apps': {
                'android': {'project': 'example-prod', 'app_id': '1:123:android:abc',
                            'identity': 'com.example.app'},
                'ios': {'project': 'example-prod', 'app_id': '1:123:ios:def',
                        'identity': 'com.example.app'},
            },
            'identity_sources': {'android': 'android/app/google-services.json',
                                 'ios': 'ios/Runner/GoogleService-Info.plist'},
            'blockers': [],
        }
        self.native(self.app)

    def make_app(self, name):
        app = self.root / name
        (app / 'android/app').mkdir(parents=True)
        (app / 'ios/Runner').mkdir(parents=True)
        (app / 'pubspec.yaml').write_text('name: example\n')
        return app

    def native(self, app):
        (app / 'android/app/google-services.json').write_text(json.dumps({
            'project_info': {'project_id': 'example-prod'}, 'client': [
                {'client_info': {'mobilesdk_app_id': '1:123:android:abc',
                                 'android_client_info': {'package_name': 'com.example.app'}}}]}))
        (app / 'ios/Runner/GoogleService-Info.plist').write_bytes(plistlib.dumps({
            'PROJECT_ID': 'example-prod', 'GOOGLE_APP_ID': '1:123:ios:def',
            'BUNDLE_ID': 'com.example.app'}))

    def plan(self, app=None, binding=None):
        return [{'app': str(app or self.app), 'binding': copy.deepcopy(
            self.binding if binding is None else binding)}]

    def snapshot(self, app=None):
        app = app or self.app
        return {str(f.relative_to(app)): f.read_bytes() for f in app.rglob('*') if f.is_file()}

    def test_dry_run_changes_no_files_and_does_not_mutate_input(self):
        before = self.snapshot()
        plan = self.plan()
        original = copy.deepcopy(plan)
        result = onboard.run(plan)
        self.assertEqual(result[0]['status'], 'planned')
        self.assertEqual(before, self.snapshot())
        self.assertEqual(plan, original)

    def test_apply_creates_only_sidecar_and_reapply_preserves_inode_mtime(self):
        before = self.snapshot()
        onboard.run(self.plan(), apply=True)
        target = self.app / BINDING
        self.assertEqual(load_binding(self.app)['blockers'], [])
        self.assertEqual(before, {k: v for k, v in self.snapshot().items() if k != BINDING})
        state = (target.stat().st_ino, target.stat().st_mtime_ns, target.read_bytes())
        self.assertEqual(onboard.run(self.plan(), apply=True)[0]['status'], 'unchanged')
        self.assertEqual(state, (target.stat().st_ino, target.stat().st_mtime_ns, target.read_bytes()))

    def test_missing_native_and_explicit_blockers_are_persisted_fail_closed(self):
        (self.app / 'ios/Runner/GoogleService-Info.plist').unlink()
        binding = copy.deepcopy(self.binding)
        binding['blockers'] = ['Production variant unresolved']
        onboard.run(self.plan(binding=binding), apply=True)
        saved = json.loads((self.app / BINDING).read_text())
        self.assertIn('Production variant unresolved', saved['blockers'])
        self.assertTrue(any('ios:' in reason for reason in saved['blockers']))
        self.assertEqual(onboard.run(self.plan(binding=binding), apply=True)[0]['status'], 'unchanged')

    def test_missing_platform_binding_is_written_with_blocker(self):
        binding = copy.deepcopy(self.binding)
        del binding['apps']['ios']
        onboard.run(self.plan(binding=binding), apply=True)
        self.assertTrue(load_binding(self.app)['blockers'])

    def test_native_mismatch_is_persisted_as_blocker(self):
        binding = copy.deepcopy(self.binding)
        binding['apps']['android']['app_id'] = '1:123:android:aaa'
        onboard.run(self.plan(binding=binding), apply=True)
        self.assertTrue(any('differs' in item for item in load_binding(self.app)['blockers']))

    def test_existing_conflicting_file_is_never_touched(self):
        target = self.app / BINDING
        target.write_bytes(b'user unfinished data\n')
        state = self.snapshot()
        with self.assertRaises(ValueError):
            onboard.run(self.plan(), apply=True)
        self.assertEqual(state, self.snapshot())

    def test_invalid_later_entry_prevents_first_write(self):
        other = self.make_app('second')
        invalid = self.plan(other)[0]
        invalid['binding']['extra'] = True
        before = self.snapshot()
        with self.assertRaises(ValueError):
            onboard.run(self.plan() + [invalid], apply=True)
        self.assertEqual(before, self.snapshot())
        self.assertFalse((other / BINDING).exists())

    def test_schema_secret_and_path_payloads_are_rejected_without_changes(self):
        cases = []
        for key, value in [('schema_version', True), ('environment', 'staging'),
                           ('extra', 'value'), ('blockers', ['api_key=not-a-real-secret'])]:
            binding = copy.deepcopy(self.binding)
            binding[key] = value
            cases.append(self.plan(binding=binding))
        for source in ['../outside.json', '/tmp/native.json', 'android/../native.json']:
            binding = copy.deepcopy(self.binding)
            binding['identity_sources']['android'] = source
            cases.append(self.plan(binding=binding))
        binding = copy.deepcopy(self.binding)
        binding['apps']['android']['app_id'] = 'malformed'
        cases.append(self.plan(binding=binding))
        for plan in cases:
            with self.subTest(plan=plan):
                before = self.snapshot()
                with self.assertRaises(ValueError):
                    onboard.run(plan, apply=True)
                self.assertEqual(before, self.snapshot())

    def test_sdk_credential_flags_are_rejected_but_plain_sdk_is_preserved(self):
        for command in [['flutter', '--token', 'not-a-real-token'],
                        ['env', 'FIREBASE_TOKEN=not-a-real-token', 'flutter']]:
            binding = copy.deepcopy(self.binding)
            binding['sdk'] = {'version': '3.38.1', 'command': command}
            with self.assertRaises(ValueError):
                onboard.run(self.plan(binding=binding), apply=True)
            self.assertFalse((self.app / BINDING).exists())
        binding = copy.deepcopy(self.binding)
        binding['sdk'] = {'version': '3.38.1', 'command': ['flutter']}
        onboard.run(self.plan(binding=binding), apply=True)
        self.assertEqual(json.loads((self.app / BINDING).read_text())['sdk'], binding['sdk'])

    def test_source_symlink_escape_and_sidecar_symlink_refuse(self):
        external = self.root / 'external.json'
        external.write_text('{}')
        source = self.app / 'android/app/google-services.json'
        source.unlink()
        source.symlink_to(external)
        with self.assertRaises(ValueError):
            onboard.run(self.plan(), apply=True)
        source.unlink()
        self.native(self.app)
        (self.app / BINDING).symlink_to(external)
        with self.assertRaises(ValueError):
            onboard.run(self.plan(), apply=True)
        self.assertEqual(external.read_text(), '{}')

    def test_trusted_native_symlinks_are_read_without_copy_and_reapply_is_noop(self):
        protected = self.root / 'protected'
        protected.mkdir(mode=0o700)
        trust = self.root / 'trusted-firebase-roots.json'
        trust.write_text(json.dumps({'schema_version': 1, 'roots': [str(protected)]}))
        trust.chmod(0o600)
        sources = [self.app / value for value in self.binding['identity_sources'].values()]
        targets = []
        for source in sources:
            target = protected / source.name
            source.rename(target)
            source.symlink_to(target)
            targets.append(target)
        original = self.snapshot()
        target_state = {str(f): (f.stat().st_ino, f.stat().st_mtime_ns, f.read_bytes())
                        for f in targets}
        with patch('firebase_binding.TRUST_ROOTS_FILE', trust):
            self.assertEqual(onboard.run(self.plan())[0]['blockers'], [])
            self.assertFalse((self.app / BINDING).exists())
            onboard.run(self.plan(), apply=True)
            sidecar = self.app / BINDING
            installed = (sidecar.stat().st_ino, sidecar.stat().st_mtime_ns)
            self.assertEqual(onboard.run(self.plan(), apply=True)[0]['status'], 'unchanged')
            self.assertEqual(installed, (sidecar.stat().st_ino, sidecar.stat().st_mtime_ns))
        self.assertTrue(all(source.is_symlink() for source in sources))
        self.assertEqual(original, {key: value for key, value in self.snapshot().items()
                                    if key != BINDING})
        self.assertEqual(target_state, {str(f): (f.stat().st_ino, f.stat().st_mtime_ns,
                                                f.read_bytes()) for f in targets})
        self.assertEqual(set(protected.iterdir()), set(targets))
        self.assertNotIn(str(protected), sidecar.read_text())

    def test_duplicate_app_and_inexact_module_refuse(self):
        with self.assertRaises(ValueError):
            onboard.run(self.plan() * 2, apply=True)
        with self.assertRaises(ValueError):
            onboard.run(self.plan(self.root), apply=True)
        self.assertFalse((self.app / BINDING).exists())

    def test_atomic_install_failure_removes_new_sidecars_and_temp_files(self):
        other = self.make_app('second')
        self.native(other)
        original = onboard.os.link
        def fail_second(source, target):
            if target.parent == other:
                raise OSError('simulated filesystem failure')
            original(source, target)
        with patch.object(onboard.os, 'link', side_effect=fail_second):
            with self.assertRaises(OSError):
                onboard.run(self.plan() + self.plan(other), apply=True)
        for app in [self.app, other]:
            self.assertFalse((app / BINDING).exists())
            self.assertEqual(list(app.glob('.' + BINDING + '.*')), [])

    def test_concurrent_sidecar_creation_is_not_overwritten(self):
        original = onboard.os.link
        def concurrent(source, target):
            target.write_text('concurrent user data')
            original(source, target)
        with patch.object(onboard.os, 'link', side_effect=concurrent):
            with self.assertRaises(OSError):
                onboard.run(self.plan(), apply=True)
        self.assertEqual((self.app / BINDING).read_text(), 'concurrent user data')
        self.assertEqual(list(self.app.glob('.' + BINDING + '.*')), [])


if __name__ == '__main__':
    unittest.main()
