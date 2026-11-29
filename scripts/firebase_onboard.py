#!/usr/bin/env python3
"""Plan or install credential-free Firebase sidecars; never build or publish apps."""
import argparse
import copy
import json
import os
from pathlib import Path
import re
import tempfile

from firebase_binding import BINDING, DEFAULT_SOURCES, PLATFORMS, load_binding, native_source_path
from publish_policy import unique_keys

SECRET = re.compile(
    r'AIza[0-9A-Za-z_-]{20,}|-----BEGIN [^-]*PRIVATE KEY-----|'
    r'\b(?:gh[pousr]_|github_pat_|xox[baprs]-)[A-Za-z0-9_-]+|'
    r'\bBearer\s+\S+|(?:password|access_token|refresh_token|api_key|private_key|'
    r'firebase_token|service_account|client_secret)\s*[=:]\s*\S+',
    re.I,
)


def read_json(path):
    return json.loads(path.read_text(), object_pairs_hook=unique_keys)


def relative_source(app, name):
    if (not isinstance(name, str) or not name or Path(name).is_absolute()
            or '..' in Path(name).parts or '\\' in name):
        raise ValueError('identity source must be a relative path without traversal')
    return native_source_path(app, name)


def validate_metadata(binding):
    if not isinstance(binding, dict):
        raise ValueError('binding must be an object')
    encoded = json.dumps(binding, ensure_ascii=False)
    sdk = binding.get('sdk')
    command = sdk.get('command', []) if isinstance(sdk, dict) else []
    credential_flag = any(isinstance(part, str) and re.search(
        r'(?i)(?:^|--|_)(?:token|password|secret|credential|api[-_]key)(?:$|[=_-])', part)
        for part in command) if isinstance(command, list) else False
    if SECRET.search(encoded) or credential_flag:
        raise ValueError('binding contains credential-like material')
    # load_binding intentionally treats missing evidence as a runtime blocker. Reject
    # malformed supplied identities here, while allowing absent platform evidence.
    apps = binding.get('apps')
    if not isinstance(apps, dict):
        raise ValueError('binding applications must be an object')
    for platform, item in apps.items():
        if (platform not in PLATFORMS or not isinstance(item, dict)
                or set(item) != {'project', 'app_id', 'identity'}
                or any(not isinstance(v, str) for v in item.values())
                or not re.fullmatch(r'[a-z][a-z0-9-]{3,62}', item['project'])
                or not re.fullmatch(r'1:\d+:' + platform + r':[A-Za-z0-9]+', item['app_id'])
                or not re.fullmatch(r'[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+', item['identity'])):
            raise ValueError('binding contains a malformed application identity')
    sources = binding.get('identity_sources', {})
    if not isinstance(sources, dict) or set(sources) - PLATFORMS:
        raise ValueError('invalid identity sources')


def validate_entry(entry):
    if not isinstance(entry, dict) or set(entry) != {'app', 'binding'}:
        raise ValueError('each plan entry requires only app and binding')
    name = entry['app']
    if (not isinstance(name, str) or not Path(name).is_absolute()
            or '..' in Path(name).parts):
        raise ValueError('application must be an absolute path without traversal')
    app = Path(name).resolve()
    if not (app / 'pubspec.yaml').is_file() or any(
            not (app / platform).is_dir() for platform in PLATFORMS):
        raise ValueError('application requires pubspec.yaml, android and ios')
    binding = copy.deepcopy(entry['binding'])
    validate_metadata(binding)
    sources = {**DEFAULT_SOURCES, **binding.get('identity_sources', {})}
    for platform, name in sources.items():
        source = relative_source(app, name)
        expected = '.json' if platform == 'android' else '.plist'
        if source.suffix != expected:
            raise ValueError('identity source has an invalid native config extension')
    validated = load_binding(app, data=binding)
    # Persist derived blockers, so incomplete/mismatched metadata fails closed.
    binding['blockers'] = validated['blockers']
    target = app / BINDING
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError('existing Firebase sidecar is not a regular file')
    unchanged = False
    if target.exists():
        try:
            unchanged = read_json(target) == binding
        except (ValueError, OSError):
            pass
        if not unchanged:
            raise ValueError('existing Firebase sidecar conflicts with proposal; preserved')
    return {'app': app, 'binding': binding, 'unchanged': unchanged}


def prepare_plan(plan):
    if not isinstance(plan, list) or not plan:
        raise ValueError('plan must be a nonempty array')
    prepared = [validate_entry(entry) for entry in plan]
    paths = [entry['app'] for entry in prepared]
    if len(set(paths)) != len(paths):
        raise ValueError('duplicate application entries in plan')
    return prepared


def apply_plan(prepared):
    created = []
    try:
        for entry in prepared:
            if entry['unchanged']:
                continue
            target = entry['app'] / BINDING
            fd, temporary = tempfile.mkstemp(prefix='.' + BINDING + '.', dir=entry['app'])
            try:
                with os.fdopen(fd, 'w') as handle:
                    json.dump(entry['binding'], handle, ensure_ascii=False, indent=2)
                    handle.write('\n')
                    handle.flush()
                    os.fsync(handle.fileno())
                # Hard-link installation is atomic and never overwrites user files,
                # including a sidecar created concurrently after plan validation.
                os.link(temporary, target)
                created.append((target, target.stat().st_ino))
            finally:
                Path(temporary).unlink(missing_ok=True)
    except BaseException:
        for target, inode in reversed(created):
            if not target.is_symlink() and target.exists() and target.stat().st_ino == inode:
                target.unlink()
        raise


def run(plan, apply=False):
    prepared = prepare_plan(plan)
    if apply:
        apply_plan(prepared)
    return [{'app': str(entry['app']),
             'status': 'unchanged' if entry['unchanged'] else 'written' if apply else 'planned',
             'blockers': entry['binding']['blockers']} for entry in prepared]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', required=True, type=Path)
    parser.add_argument('--apply', action='store_true', help='install sidecars after validating all entries')
    args = parser.parse_args()
    try:
        result = run(read_json(args.plan), apply=args.apply)
    except (ValueError, OSError, TypeError, KeyError) as error:
        # Do not echo the input or parser exception, which may contain credentials.
        parser.exit(2, 'Firebase onboarding refused: invalid/conflicting plan or filesystem state ('
                    + type(error).__name__ + '). No existing sidecar was overwritten.\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
