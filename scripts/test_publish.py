"""Exercise the release entrypoint without network access or real credentials."""
import os
import json
from pathlib import Path
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).with_name('publish.sh')


class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.app = self.root / 'project' / 'flutter'
        (self.app / 'android/app').mkdir(parents=True)
        (self.app / 'ios/Runner.xcodeproj').mkdir(parents=True)
        (self.app / '.tool-versions').write_text('flutter 3.47.7\n')
        (self.app / 'pubspec.yaml').write_text('name: fixture\nversion: 1.2.0+42\n')
        self.set_policy('flutter', ['asc'])
        (self.app / 'android/app/build.gradle').write_text('applicationId "com.test.app"\n')
        (self.app / 'ios/Runner.xcodeproj/project.pbxproj').write_text(
            'PRODUCT_BUNDLE_IDENTIFIER = com.test.ios;\n')
        self.home = self.root / 'home'
        config = self.home / '.config/asc'
        config.mkdir(parents=True)
        config.joinpath('config').write_text('ASC_KEY_ID=TEST\nASC_ISSUER_ID=TEST\n')
        keys = self.home / '.appstoreconnect/private_keys'
        keys.mkdir(parents=True)
        keys.joinpath('AuthKey_TEST.p8').touch()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.log = self.root / 'calls'
        self.log.touch()
        self.env = dict(os.environ, HOME=str(self.home), PATH=f'{self.bin}:/usr/bin:/bin',
                        CALLS=str(self.log), PLAY_STORE_JSON_KEY='', AGC_KEY_FILE='')
        for key in ['SHOREBIRD_TOKEN', 'ASC_KEY_ID', 'ASC_ISSUER_ID', 'ASC_PRIVATE_KEY_PATH']:
            self.env.pop(key, None)
        self.stub('flutter', '''
if [ "$1" = --version ]; then echo '{"frameworkVersion":"3.47.7"}'; exit 0; fi
echo "flutter $*" >> "$CALLS"
if [ "$1" = clean ]; then rm -rf build; fi
if [ "$1" = build ]; then
  mkdir -p build/ios/ipa
  touch build/ios/ipa/fixture.ipa
fi
''')
        self.stub('xcrun', 'echo "xcrun $*" >> "$CALLS"\n')
        self.stub('asc', '''
echo "asc $*" >> "$CALLS"
case "$*" in
 *"apps list"*) echo '{"data":[{"id":"123"}]}' ;;
esac
exit "${ASC_TEST_EXIT:-0}"
''')

    def stub(self, name, body):
        path = self.bin / name
        path.write_text('#!/bin/bash\n' + body)
        path.chmod(0o755)

    def set_policy(self, runtime, stores):
        (self.app / 'mobile-publish.config.json').write_text(json.dumps(
            dict(schema_version=1, runtime=runtime, stores=stores)))

    def run_publish(self, *args):
        return subprocess.run(['bash', str(SCRIPT), *args], cwd=self.app,
                              env=self.env, text=True, capture_output=True, timeout=10)

    def test_all_legacy_mutations_require_crashlytics_profile(self):
        for args in [(), ('--prepare',), ('--upload-prepared',),
                     ('--operation', 'ota_patch', '--publish-patch')]:
            with self.subTest(args=args):
                result = self.run_publish(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.log.read_text(), '')

    def test_batch_refuses_arbitrary_apk_manifest_without_querying_stores(self):
        manifest = self.root / 'apps.tsv'
        manifest.write_text('fixture\tcom.test.app\t/tmp/arbitrary.apk\n')
        result = subprocess.run(['bash', str(SCRIPT.with_name('release-all.sh')), str(manifest)],
                                cwd=self.app, env=self.env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.log.read_text(), '')

    def test_readonly_check_does_not_build_or_upload(self):
        result = self.run_publish('--store', 'asc', '--check')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), '')

    def test_missing_and_unknown_options_fail_without_build(self):
        for args in [('--store', 'typo'), ('--store',), ('--track',), ('--skip-crashlytics',)]:
            with self.subTest(args=args):
                self.assertNotEqual(self.run_publish(*args).returncode, 0)
                self.assertEqual(self.log.read_text(), '')

    def test_profile_dispatches_to_crashlytics_guarded_coordinator(self):
        (self.app / 'mobile-publish.release.json').write_text('{}')
        result = self.run_publish('--prepare')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.log.read_text(), '')

    def test_legacy_cannot_register_shorebird_baseline(self):
        self.set_policy('shorebird', ['asc'])
        (self.app / 'shorebird.yaml').write_text('app_id: fixture-app\n')
        self.stub('shorebird', 'echo UNEXPECTED_RELEASE >> "$CALLS"\n')
        self.assertNotEqual(self.run_publish('--prepare').returncode, 0)
        self.assertEqual(self.log.read_text(), '')


if __name__ == '__main__':
    unittest.main()
