"""Fail-closed live Crashlytics coverage and candidate remediation evidence."""
import json
from pathlib import Path
import re
import secrets
import tempfile
import time

from project_tools import command, evidence, execute
from release_request import read_profile, resolve

PLATFORMS = {'android', 'ios'}
KINDS = {'fatal', 'nonfatal', 'anr'}


def current(app, request):
    return resolve(app, 'all' if len(request['stores']) > 1 else request['stores'][0],
                   request['operation'], track=request['track'])


def validate_config(profile):
    config = profile.get('crashlytics')
    if not isinstance(config, dict) or set(config) - {'apps', 'inspect', 'verify', 'repair'}:
        raise ValueError('Crashlytics requires reviewed apps, inspect and verify adapters')
    apps = config.get('apps')
    if not isinstance(apps, dict) or set(apps) != PLATFORMS:
        raise ValueError('Crashlytics coverage must include Android and iOS')
    for platform, item in apps.items():
        if (not isinstance(item, dict) or set(item) != {'project', 'app_id', 'identity'}
                or any(not isinstance(v, str) or not v for v in item.values())):
            raise ValueError('invalid Crashlytics project/app identity')
        stores = ['asc'] if platform == 'ios' else ['play', 'agc']
        identities = [profile.get('identities', {}).get(s) for s in stores
                      if s in profile.get('identities', {})]
        if identities and any(item['identity'] != identity for identity in identities):
            raise ValueError('Crashlytics identity differs from the reviewed store identity')
    values = {'request': 'request.json', 'skill': str(Path(__file__).resolve().parent.parent)}
    for field in ('inspect', 'verify'):
        command(config.get(field), values)
    if 'repair' in config:
        command(config['repair'], values)
    return config


def inspect(config, data, request, nonce, started):
    if (not isinstance(data, dict) or data.get('source') != request['source']
            or data.get('nonce') != nonce or data.get('environment') != request['environment']
            or type(data.get('checked_at')) not in (int, float)
            or not started <= data['checked_at'] <= time.time() + 5
            or not isinstance(data.get('apps'), dict) or set(data['apps']) != PLATFORMS):
        raise ValueError('Crashlytics evidence is stale, incomplete or belongs to another candidate')
    issues = set()
    for platform, expected in config['apps'].items():
        app = data['apps'][platform]
        if (not isinstance(app, dict) or any(app.get(k) != v for k, v in expected.items())
                or any(app.get(k) is not True for k in
                       ('complete', 'reporting', 'symbolicated', 'supported_versions_complete'))
                or set(app.get('categories', [])) != (KINDS if platform == 'android' else KINDS - {'anr'})
                or not isinstance(app.get('issues'), list)):
            raise ValueError('Crashlytics app/history/category coverage is incomplete')
        for issue in app['issues']:
            if (not isinstance(issue, dict) or issue.get('kind') not in KINDS
                    or not isinstance(issue.get('id'), str)
                    or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,200}', issue['id'])
                    or (platform, issue['id']) in issues):
                raise ValueError('invalid or duplicate Crashlytics issue evidence')
            issues.add((platform, issue['id']))
    return issues


def verified(data, issues, request, nonce):
    if (not isinstance(data, dict) or data.get('source') != request['source']
            or data.get('nonce') != nonce or not isinstance(data.get('results'), list)
            or data.get('candidate_instrumentation_verified') is not True):
        return False
    seen = set()
    for item in data['results']:
        if not isinstance(item, dict):
            return False
        key = (item.get('platform'), item.get('issue_id'))
        if key not in issues or key in seen:
            return False
        disposition = item.get('disposition')
        if disposition not in {'fixed', 'already_fixed', 'obsolete', 'duplicate'}:
            return False
        # References are opaque local test/fix/triage record IDs, never event bodies.
        for field in ('root_cause_ref', 'evidence_ref'):
            if not isinstance(item.get(field), str) or not re.fullmatch(r'[A-Za-z0-9_.:/-]{1,240}', item[field]):
                return False
        if disposition in {'fixed', 'already_fixed'} and item.get('tests_passed') is not True:
            return False
        seen.add(key)
    return seen == issues


def preflight(app, profile, request, repair=False):
    config = validate_config(profile)
    if current(app, request) != request:
        raise ValueError('candidate changed before Crashlytics inspection')
    original = request
    for attempt in range(2):
        nonce, started = secrets.token_hex(24), time.time()
        with tempfile.TemporaryDirectory(prefix='mobile-crashlytics-') as folder:
            path = Path(folder) / 'request.json'
            payload = dict(request, nonce=nonce, firebase_apps=config['apps'])
            path.write_text(json.dumps(payload))
            path.chmod(0o600)
            values = dict(request=str(path), skill=str(Path(__file__).resolve().parent.parent))
            data = evidence(config['inspect'], app, values)
            issues = inspect(config, data, request, nonce, started)
            # Supply the exact query result to the reviewed verifier/repair adapter.
            path.write_text(json.dumps(dict(payload, crashlytics=data)))
            result = evidence(config['verify'], app, values)
            if current(app, request) != request:
                raise ValueError('candidate changed during Crashlytics evidence collection')
            if verified(result, issues, request, nonce):
                return request, dict(source=request['source'], checked_at=data['checked_at'],
                                     issues=[dict(platform=p, id=i) for p, i in sorted(issues)])
            if not repair or attempt or 'repair' not in config:
                raise ValueError('Crashlytics issues lack verified candidate fixes; repair and prepare again')
            if execute(config['repair'], app, values, timeout=1800).returncode:
                raise ValueError('Crashlytics repair failed; no publication performed')
            request = current(app, request)
            stable = set(original) - {'source', 'revision'}
            if (any(request[k] != original[k] for k in stable) or read_profile(app) != profile):
                raise ValueError('Crashlytics repair changed release policy/version/context; review before retrying')
    raise ValueError('Crashlytics remediation remains unverified')
