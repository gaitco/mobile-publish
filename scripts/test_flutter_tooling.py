import hashlib
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SDK = os.environ.get('MOBILE_PUBLISH_TEST_FLUTTER')
SOURCE = 'packages/flutter_tools/lib/src/build_system/targets/icon_tree_shaker.dart'


def process_block(source):
    start = source.index('    final Process fontSubsetProcess =')
    return source[start:source.index('    final String message =', start)]


@unittest.skipUnless(SDK, 'set MOBILE_PUBLISH_TEST_FLUTTER for real Dart/process tests')
class PipeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dart = Path(SDK) / 'bin/cache/dart-sdk/bin/dart'
        self.block = process_block((Path(SDK) / SOURCE).read_text())

    def run_block(self, command, payload='59470', timeout=8):
        harness = self.root / 'font_driver.dart'
        harness.write_text('''import 'dart:io';
import 'dart:convert';
class Manager {
  Future<Process> start(List<String> command) => Process.start(command.first, command.sublist(1));
}
class ProcessUtils {
  static Future<void> writelnToStdinUnsafe({required IOSink stdin, required String line}) async {
    stdin.writeln(line);
  }
}
class Logger {
  void printTrace(String text) => stdout.write(text);
  void printError(String text) => stderr.write(text);
}
class IconTreeShakerException implements Exception {
  IconTreeShakerException._(this.message);
  final String message;
  String toString() => message;
}
Future<void> main(List<String> args) async {
  final cmd = args;
  final codePointsString = ''' + json.dumps(payload) + ''';
  final _processManager = Manager();
  final _logger = Logger();
''' + self.block + '''
  print('SUBSET_OK');
}
''')
        process = subprocess.Popen([str(self.dart), str(harness), *command],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        try:
            out, err = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            import signal
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            self.fail('font-subset deadlocked: consume both output pipes before stdin/exitCode')
        return process.returncode, out.decode(), err.decode()

    def noisy_child(self, fail=False):
        child = self.root / 'noisy_font.py'
        child.write_text('''import os,sys
os.write(1, b'OUT:' + b'o' * 1048576)
os.write(2, b'ERR:' + b'e' * 1048576)
payload = sys.stdin.readline()
assert payload == '59470\\n'
sys.exit(''' + ('31' if fail else '0') + ''')
''')
        return [sys.executable, str(child)]

    def test_sdk_pipe_lifecycle_handles_large_both_streams(self):
        code, out, err = self.run_block(self.noisy_child())
        self.assertEqual((code, out.strip(), err), (0, 'SUBSET_OK', ''))

    def test_failed_tool_retains_both_diagnostics_and_exit_code(self):
        code, out, err = self.run_block(self.noisy_child(fail=True))
        self.assertNotEqual(code, 0)
        self.assertIn('OUT:' + 'o' * 1048576, out)
        self.assertIn('ERR:' + 'e' * 1048576, err)
        self.assertIn('Font subsetting failed with exit code 31.', err)

    def test_real_font_bytes_match_with_long_paths(self):
        engine = Path(SDK) / 'bin/cache/artifacts/engine'
        executable = next(engine.glob('darwin-*/font-subset'))
        font = engine.parent / 'material_fonts/MaterialIcons-Regular.otf'
        directory = self.root / ('long-path-' * 15) / ('nested-' * 20)
        directory.mkdir(parents=True)
        before, after = directory / 'reference.ttf', directory / 'drained.ttf'
        baseline = subprocess.run([str(executable), str(before), str(font)],
                                  input='59470\n', text=True, capture_output=True, timeout=8)
        self.assertEqual(baseline.returncode, 0, baseline.stderr)
        code, _, err = self.run_block([str(executable), str(after), str(font)])
        self.assertEqual(code, 0, err)
        self.assertEqual(after.read_bytes(), before.read_bytes())


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.module = importlib.import_module('flutter_tooling')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sdk = self.root / 'sdk'
        self.source = self.sdk / SOURCE
        self.source.parent.mkdir(parents=True)
        self.original = '// fixture\n' + self.module.UNSAFE_BLOCK
        self.source.write_text(self.original)
        self.snapshot = self.sdk / 'bin/cache/flutter_tools.snapshot'
        self.snapshot.parent.mkdir(parents=True)
        self.snapshot.write_bytes(b'original-snapshot')
        self.allow = patch.object(self.module, 'KNOWN_UNSAFE_SHA256', hashlib.sha256(self.original.encode()).hexdigest())
        self.allow.start()
        self.addCleanup(self.allow.stop)

    def compile(self, sdk, output):
        output.write_bytes(b'repaired-snapshot')

    def test_repair_is_explicit_idempotent_and_preserves_backup(self):
        with patch.object(self.module, 'sdk_revision', return_value='revision'), \
             patch.object(self.module, 'active_sdk_processes', return_value=[]):
            self.assertEqual(self.module.inspect_sdk(self.sdk)['status'], 'needs_repair')
            proof = self.module.repair_sdk(self.sdk, self.root / 'state', self.compile)
            self.assertEqual(self.snapshot.read_bytes(), b'repaired-snapshot')
            self.assertEqual(Path(proof['backup']).joinpath('icon_tree_shaker.dart').read_text(), self.original)
            self.assertEqual(self.module.inspect_sdk(self.sdk)['status'], 'repaired')
            self.module.repair_sdk(self.sdk, self.root / 'state', lambda *_: self.fail('recompiled'))

    def test_unknown_source_and_active_build_are_rejected_without_changes(self):
        with patch.object(self.module, 'sdk_revision', return_value='revision'), \
             patch.object(self.module, 'active_sdk_processes', return_value=[123]):
            with self.assertRaisesRegex(ValueError, 'active'):
                self.module.repair_sdk(self.sdk, self.root / 'state', self.compile)
        self.source.write_text(self.original + '// unexpected modification')
        with self.assertRaisesRegex(ValueError, 'Unrecognized'):
            self.module.repair_sdk(self.sdk, self.root / 'state', self.compile)
        self.assertEqual(self.snapshot.read_bytes(), b'original-snapshot')

    def test_compile_failure_rolls_back_and_tampered_snapshot_fails_check(self):
        def fail(*_):
            raise RuntimeError('compile failed')
        with patch.object(self.module, 'sdk_revision', return_value='revision'), \
             patch.object(self.module, 'active_sdk_processes', return_value=[]):
            with self.assertRaisesRegex(RuntimeError, 'compile failed'):
                self.module.repair_sdk(self.sdk, self.root / 'state', fail)
            self.assertEqual(self.source.read_text(), self.original)
            self.assertEqual(self.snapshot.read_bytes(), b'original-snapshot')
            self.module.repair_sdk(self.sdk, self.root / 'state', self.compile)
            self.snapshot.write_bytes(b'stale-snapshot')
            with self.assertRaisesRegex(ValueError, 'snapshot'):
                self.module.inspect_sdk(self.sdk)

    def test_failed_repair_restores_this_attempt_not_an_older_backup(self):
        with patch.object(self.module, 'sdk_revision', return_value='revision'), \
             patch.object(self.module, 'active_sdk_processes', return_value=[]):
            self.module.repair_sdk(self.sdk, self.root / 'state', self.compile)
            self.source.write_text(self.original)
            self.snapshot.write_bytes(b'reinstalled-sdk-snapshot')
            def fail(*_):
                raise RuntimeError('failed rebuild')
            with self.assertRaisesRegex(RuntimeError, 'failed rebuild'):
                self.module.repair_sdk(self.sdk, self.root / 'state', fail)
            self.assertEqual(self.snapshot.read_bytes(), b'reinstalled-sdk-snapshot')

    def test_running_managed_build_excludes_repair(self):
        lock = self.sdk / 'bin/cache/.mobile-publish-tool-repair.lock'
        child = subprocess.Popen([sys.executable, '-c',
            'import fcntl,sys; f=open(sys.argv[1],"a"); '
            'fcntl.flock(f,fcntl.LOCK_SH); print("ready",flush=True); sys.stdin.read()',
            str(lock)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'ready')
            with self.assertRaisesRegex(ValueError, 'active'):
                self.module.repair_sdk(self.sdk, self.root / 'state', self.compile)
            self.assertEqual(self.source.read_text(), self.original)
        finally:
            child.communicate('')
            child.stdout.close()

    def test_active_sdk_detection_includes_shell_wrappers(self):
        rows = f'123 /bin/bash {self.sdk}/bin/flutter build ipa\n456 {self.sdk}/bin/cache/dart-sdk/bin/dart app.dart\n789 /usr/bin/python helper --sdk-root {self.sdk}\n'
        with patch.object(self.module.subprocess, 'check_output', return_value=rows):
            self.assertEqual(self.module.active_sdk_processes(self.sdk), [123, 456])

    def test_snapshot_compiler_overrides_an_inherited_wrong_sdk(self):
        config = self.sdk / 'packages/flutter_tools/.dart_tool/package_config.json'
        config.parent.mkdir(parents=True)
        config.write_text('{}')
        dart = self.sdk / 'bin/cache/dart-sdk/bin/dart'
        dart.parent.mkdir(parents=True)
        dart.write_text('#!' + sys.executable + '\n' + '''import os,sys
from pathlib import Path
sdk = Path(__file__).resolve().parents[4]
assert os.environ.get('FLUTTER_ROOT') == str(sdk)
assert os.environ['PATH'].split(os.pathsep)[0] == str(sdk / 'bin')
output = next(arg.split('=',1)[1] for arg in sys.argv if arg.startswith('--snapshot='))
Path(output).write_bytes(b'compiled-with-pinned-sdk')
''')
        dart.chmod(0o755)
        output = self.root / 'tool.snapshot'
        with patch.dict(os.environ, FLUTTER_ROOT='/wrong-sdk', PATH='/wrong-sdk/bin:/usr/bin:/bin'):
            self.module.compile_snapshot(self.sdk, output)
        self.assertEqual(output.read_bytes(), b'compiled-with-pinned-sdk')


if __name__ == '__main__':
    unittest.main()
