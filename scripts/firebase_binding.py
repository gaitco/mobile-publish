"""Credential-free local Firebase identity binding for publishing and diagnostics."""
import copy
import json
import os
from pathlib import Path
import plistlib
import re
import stat

from prepared_release import digest
from publish_policy import unique_keys

BINDING = 'mobile-publish.firebase.json'
FIX_LEDGER = 'mobile-publish.crashlytics-fixes.json'
TRUST_ROOTS_FILE = Path.home() / '.config/mobile-publish/trusted-firebase-roots.json'
PLATFORMS = {'android', 'ios'}
DEFAULT_SOURCES = {'android': 'android/app/google-services.json',
                   'ios': 'ios/Runner/GoogleService-Info.plist'}
IDENTITY = re.compile(r'[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+')


def _trusted_roots():
    path = Path(TRUST_ROOTS_FILE)
    if not path.exists():
        return []
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise ValueError('Firebase trust roots file must be protected and user-owned')
    data = json.loads(path.read_text(), object_pairs_hook=unique_keys)
    if (not isinstance(data, dict) or set(data) != {'schema_version', 'roots'}
            or type(data['schema_version']) is not int or data['schema_version'] != 1
            or not isinstance(data['roots'], list)):
        raise ValueError('invalid trusted Firebase roots schema')
    roots = []
    for name in data['roots']:
        if not isinstance(name, str) or not Path(name).is_absolute() or not Path(name).is_dir():
            raise ValueError('trusted Firebase roots must be existing absolute directories')
        roots.append(Path(name).resolve())
    return roots


def native_source_path(app, name):
    """Resolve only native JSON/plist files, with explicit trust for external symlinks."""
    app = Path(app).resolve()
    if (not isinstance(name, str) or not name or Path(name).is_absolute()
            or '..' in Path(name).parts or Path(name).suffix not in ('.json', '.plist')):
        raise ValueError('Firebase identity sources must be relative JSON/plist application paths')
    lexical = app / name
    path = lexical.resolve()
    if app in path.parents:
        return path
    if lexical.is_symlink() and any(root in path.parents for root in _trusted_roots()):
        return path
    raise ValueError('Firebase native identity source is outside trusted roots')


def _native_identities(path, platform):
    if platform == 'ios':
        data = plistlib.loads(path.read_bytes())
        return [dict(project=data.get('PROJECT_ID'), app_id=data.get('GOOGLE_APP_ID'),
                     identity=data.get('BUNDLE_ID'))]
    data = json.loads(path.read_text(), object_pairs_hook=unique_keys)
    project = data.get('project_info', {}).get('project_id')
    return [dict(project=project, app_id=item.get('client_info', {}).get('mobilesdk_app_id'),
                 identity=item.get('client_info', {}).get('android_client_info', {}).get('package_name'))
            for item in data.get('client', [])]


def load_binding(app, data=None):
    """Read safe metadata and recheck native identities; incomplete evidence stays blocked."""
    app = Path(app).resolve()
    path = app / BINDING
    if data is None:
        if not path.exists():
            return None
        data = json.loads(path.read_text(), object_pairs_hook=unique_keys)
    allowed = {'schema_version', 'environment', 'apps', 'blockers', 'identity_sources', 'sdk'}
    if (not isinstance(data, dict) or type(data.get('schema_version')) is not int
            or data['schema_version'] != 1 or set(data) - allowed
            or data.get('environment') != 'production'):
        raise ValueError('invalid Firebase binding schema or environment')
    apps = data.get('apps')
    blockers = data.get('blockers', [])
    sources = data.get('identity_sources', {})
    if (not isinstance(apps, dict) or set(apps) - PLATFORMS
            or not isinstance(blockers, list)
            or any(not isinstance(item, str) or not item.strip() for item in blockers)
            or not isinstance(sources, dict) or set(sources) - PLATFORMS):
        raise ValueError('invalid Firebase binding applications, blockers or identity sources')
    if 'sdk' in data:
        sdk = data['sdk']
        if (not isinstance(sdk, dict) or set(sdk) != {'version', 'command'}
                or not isinstance(sdk['version'], str)
                or not re.fullmatch(r'\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?', sdk['version'])
                or not isinstance(sdk['command'], list) or not sdk['command']
                or any(not isinstance(v, str) or not v for v in sdk['command'])):
            raise ValueError('invalid Firebase binding SDK evidence')
    result = copy.deepcopy(data)
    result['blockers'] = list(blockers)
    result['identity_sources'] = {**DEFAULT_SOURCES, **sources}
    for platform in sorted(PLATFORMS):
        source = native_source_path(app, result['identity_sources'][platform])
        item = apps.get(platform)
        if item is not None and (not isinstance(item, dict) or set(item) - {'project', 'app_id', 'identity'}):
            raise ValueError('invalid Firebase application identity fields')
        valid = (isinstance(item, dict) and set(item) == {'project', 'app_id', 'identity'}
                 and all(isinstance(v, str) and v for v in item.values())
                 and re.fullmatch(r'[a-z][a-z0-9-]{3,62}', item['project'])
                 and re.fullmatch(r'1:\d+:' + platform + r':[A-Za-z0-9]+', item['app_id'])
                 and IDENTITY.fullmatch(item['identity']))
        if not valid:
            result['blockers'].append(platform + ': missing or invalid Firebase identity')
            continue
        try:
            native = _native_identities(source, platform)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, plistlib.InvalidFileException):
            result['blockers'].append(platform + ': native Firebase identity source unavailable or invalid')
            continue
        if item not in native:
            result['blockers'].append(platform + ': Firebase identity differs from native configuration')
    result['blockers'] = list(dict.fromkeys(result['blockers']))
    return result


def merge_binding(app, profile):
    """Add shared gates only; preserve reviewed custom adapters and release decisions."""
    binding = load_binding(app)
    if binding is None:
        return profile
    if profile.get('environment', binding['environment']) != binding['environment']:
        raise ValueError('Firebase binding environment conflicts with release profile')
    apps = binding['apps']
    identities = profile.get('identities', {})
    if not isinstance(identities, dict):
        raise ValueError('invalid reviewed store identities')
    for store, platform in [('play', 'android'), ('agc', 'android'), ('asc', 'ios')]:
        item = apps.get(platform)
        identity = item.get('identity') if isinstance(item, dict) else None
        if store in identities and identity and identities[store] != identity:
            raise ValueError('Firebase binding identity conflicts with reviewed store identity')
    existing = profile.get('crashlytics')
    if existing is not None:
        if binding['blockers']:
            raise ValueError('Firebase binding blockers must be resolved before custom Crashlytics adapters run')
        if not isinstance(existing, dict) or existing.get('apps') != apps:
            raise ValueError('Firebase binding conflicts with explicit Crashlytics configuration')
        return profile
    result = copy.deepcopy(profile)
    result['crashlytics'] = dict(apps=copy.deepcopy(apps), **{
        mode: ['python3', '{skill}/scripts/firebase_adapter.py', mode, '{request}']
        for mode in ('inspect', 'verify', 'repair')})
    return result


def source_inputs(app):
    """Return safe in-application sidecar and remediation ledger inputs."""
    app = Path(app).resolve()
    binding = load_binding(app)
    names = []
    if binding is not None:
        names.append(BINDING)
    if (app / FIX_LEDGER).is_file():
        names.append(FIX_LEDGER)
    return sorted(set(names))


def source_hashes(app):
    """Hash native configuration bytes without relaxing general project-file boundaries."""
    app = Path(app).resolve()
    binding = load_binding(app)
    if binding is None:
        return {}
    hashes = {}
    for name in binding['identity_sources'].values():
        path = native_source_path(app, name)
        hashes[name] = digest(path) if path.is_file() else 'missing'
    return hashes
