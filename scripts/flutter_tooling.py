"""Check or explicitly repair the known Flutter font-subset pipe deadlock.

Changes host Flutter tooling only, never the engine, Dart SDK, application or build flags.
"""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import shlex
import stat
import subprocess
import sys
import tempfile

SOURCE = 'packages/flutter_tools/lib/src/build_system/targets/icon_tree_shaker.dart'
KNOWN_UNSAFE_SHA256 = '17a11e4526f274125e580fea03f833a3e97555eeed72adcb9f8f3ca5c9b5af94'
UNSAFE_BLOCK = """\
    final Process fontSubsetProcess = await _processManager.start(cmd);
    try {
      await ProcessUtils.writelnToStdinUnsafe(
        stdin: fontSubsetProcess.stdin,
        line: codePointsString,
      );
      await fontSubsetProcess.stdin.flush();
      await fontSubsetProcess.stdin.close();
    } on Exception {
      // handled by checking the exit code.
    }

    final int code = await fontSubsetProcess.exitCode;
    if (code != 0) {
      _logger.printTrace(await utf8.decodeStream(fontSubsetProcess.stdout));
      _logger.printError(await utf8.decodeStream(fontSubsetProcess.stderr));
      throw IconTreeShakerException._('Font subsetting failed with exit code $code.');
    }
"""
MARKER = '// mobile-publish: drain font-subset pipes before stdin/exitCode.'


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def repaired_source(source):
    if source.count(UNSAFE_BLOCK) != 1:
        raise ValueError('Unrecognized font-subset implementation; inspect upstream before repair')
    block = UNSAFE_BLOCK.replace(
        '    try {',
        '    ' + MARKER + '\n'
        '    final stdoutFuture = fontSubsetProcess.stdout.toList();\n'
        '    final stderrFuture = fontSubsetProcess.stderr.toList();\n'
        '    try {', 1)
    block = block.replace(
        '    if (code != 0) {',
        '    final stdoutChunks = await stdoutFuture;\n'
        '    final stderrChunks = await stderrFuture;\n'
        '    if (code != 0) {', 1)
    block = block.replace('await utf8.decodeStream(fontSubsetProcess.stdout)',
                          'utf8.decode(stdoutChunks.expand((chunk) => chunk).toList())')
    block = block.replace('await utf8.decodeStream(fontSubsetProcess.stderr)',
                          'utf8.decode(stderrChunks.expand((chunk) => chunk).toList())')
    return source.replace(UNSAFE_BLOCK, block)


def sdk_revision(sdk):
    return subprocess.check_output(['git', '-C', str(sdk), 'rev-parse', 'HEAD'], text=True).strip()


def active_sdk_processes(sdk):
    root = str(Path(sdk).resolve()) + '/'
    rows = subprocess.check_output(['ps', '-axo', 'pid=,command='], text=True).splitlines()
    active = []
    for row in rows:
        parts = row.strip().split(None, 1)
        if len(parts) != 2:
            continue
        try:
            arguments = shlex.split(parts[1])
        except ValueError:
            continue
        for argument in arguments:
            if not argument.startswith('/') or argument == str(sdk):
                continue
            resolved = str(Path(argument).resolve())
            if resolved.startswith(root + 'bin/'):
                active.append(int(parts[0]))
                break
    return active


@contextmanager
def sdk_lock(sdk, exclusive):
    with (Path(sdk) / 'bin/cache/.mobile-publish-tool-repair.lock').open('a') as lock:
        try:
            fcntl.flock(lock, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError('SDK has active managed builds or tooling maintenance; retry after they finish') from error
        yield


def run_sdk(sdk, command):
    sdk = Path(sdk).resolve()
    if not command:
        raise ValueError('--run requires a command')
    with sdk_lock(sdk, exclusive=False):
        if inspect_sdk(sdk)['status'] != 'repaired':
            raise ValueError('Known unsafe font-subset tooling; explicit repair is required before building')
        env = dict(os.environ, FLUTTER_ROOT=str(sdk),
                   PATH=str(sdk / 'bin') + os.pathsep + os.environ.get('PATH', ''))
        return subprocess.run(command, env=env).returncode


def inspect_sdk(sdk):
    sdk = Path(sdk).resolve()
    source, manifest = sdk / SOURCE, sdk / 'bin/cache/mobile-publish-font-pipes.json'
    if sha(source) == KNOWN_UNSAFE_SHA256:
        return {'status': 'needs_repair', 'sdk_root': str(sdk)}
    if not manifest.exists():
        raise ValueError('Unrecognized Flutter tooling source; review rather than overwrite it')
    proof = json.loads(manifest.read_text())
    original = Path(proof['backup']) / 'icon_tree_shaker.dart'
    expected = hashlib.sha256(repaired_source(original.read_text()).encode()).hexdigest()
    if (sha(original) != KNOWN_UNSAFE_SHA256 or sha(source) != expected
            or proof.get('repaired_source_sha256') != expected
            or proof.get('revision') != sdk_revision(sdk)):
        raise ValueError('Unrecognized source or SDK revision after tool repair')
    if sha(sdk / 'bin/cache/flutter_tools.snapshot') != proof.get('snapshot_sha256'):
        raise ValueError('Flutter tooling snapshot changed; revalidate the local repair')
    return dict(proof, status='repaired')


def atomic_write(path, data, mode=0o600):
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def compile_snapshot(sdk, output):
    sdk = Path(sdk).resolve()
    tools = sdk / 'packages/flutter_tools'
    config = tools / '.dart_tool/package_config.json'
    dart = sdk / 'bin/cache/dart-sdk/bin/dart'
    if not config.is_file() or not dart.is_file():
        raise ValueError('Pinned Dart/package_config unavailable; do not run pub upgrade to repair')
    result = subprocess.run([
        str(dart), '--verbosity=error', '--snapshot=' + str(output),
        '--snapshot-kind=app-jit', '--packages=' + str(config), '--no-enable-mirrors',
        str(tools / 'bin/flutter_tools.dart'), '--version', '--machine',
    ], cwd=sdk, stdin=subprocess.DEVNULL, capture_output=True, timeout=180,
        env=dict(os.environ, FLUTTER_ROOT=str(sdk),
                 PATH=str(sdk / 'bin') + os.pathsep + os.environ.get('PATH', '')))
    if result.returncode or not output.is_file():
        raise RuntimeError('Flutter tool snapshot rebuild failed; original source/snapshot restored')


def repair_sdk(sdk, state_dir, compile_tool=compile_snapshot):
    sdk = Path(sdk).resolve()
    cache = sdk / 'bin/cache'
    status = inspect_sdk(sdk)
    if status['status'] == 'repaired':
        return status
    with sdk_lock(sdk, exclusive=True):
        if active_sdk_processes(sdk):
            raise ValueError('SDK has active processes; coordinate and stop its builds before repair')
        status = inspect_sdk(sdk)
        if status['status'] == 'repaired':
            return status
        source, snapshot = sdk / SOURCE, cache / 'flutter_tools.snapshot'
        revision = sdk_revision(sdk)
        history = Path(state_dir).expanduser() / hashlib.sha256(str(sdk).encode()).hexdigest()[:16]
        history.mkdir(mode=0o700, parents=True, exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix=revision[:12] + '-', dir=history))
        for original, name in [(source, 'icon_tree_shaker.dart'),
                               (snapshot, 'flutter_tools.snapshot'),
                               (cache / 'flutter_tools.stamp', 'flutter_tools.stamp')]:
            destination = backup / name
            if original.exists():
                shutil.copy2(original, destination)
        original = source.read_bytes()
        temporary = cache / ('.flutter_tools.repaired.' + str(os.getpid()) + '.snapshot')
        try:
            atomic_write(source, repaired_source(original.decode()).encode(), stat.S_IMODE(source.stat().st_mode))
            compile_tool(sdk, temporary)
            if sdk_revision(sdk) != revision:
                raise ValueError('SDK revision changed during repair')
            os.chmod(temporary, stat.S_IMODE(snapshot.stat().st_mode))
            proof = {'sdk_root': str(sdk), 'revision': revision, 'backup': str(backup),
                     'original_source_sha256': hashlib.sha256(original).hexdigest(),
                     'repaired_source_sha256': sha(source), 'snapshot_sha256': sha(temporary)}
            os.replace(temporary, snapshot)
            atomic_write(cache / 'mobile-publish-font-pipes.json', json.dumps(proof, indent=2).encode())
            return dict(proof, status='repaired')
        except BaseException:
            atomic_write(source, original, stat.S_IMODE(source.stat().st_mode))
            atomic_write(snapshot, (backup / 'flutter_tools.snapshot').read_bytes(), stat.S_IMODE(snapshot.stat().st_mode))
            raise
        finally:
            temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk-root', type=Path, required=True)
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument('--check', action='store_true')
    operation.add_argument('--repair', action='store_true', help='explicitly authorize the guarded local tool repair')
    operation.add_argument('--run', nargs=argparse.REMAINDER, help='hold a shared SDK maintenance lock for a build command')
    parser.add_argument('--state-dir', type=Path, default=Path.home() / '.local/state/mobile-publish/flutter-tooling')
    args = parser.parse_args()
    try:
        if args.run is not None:
            sys.exit(run_sdk(args.sdk_root, args.run))
        result = (repair_sdk(args.sdk_root, args.state_dir) if args.repair else inspect_sdk(args.sdk_root))
        print(json.dumps(result))
        if result['status'] == 'needs_repair':
            sys.exit('Known Flutter font-subset pipe deadlock: authorize --repair before building; see references/flutter-build-tools.md')
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        sys.exit(str(error))


if __name__ == '__main__':
    main()
