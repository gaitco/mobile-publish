"""Two-platform OTA publication and durable automatic second-patch store rollover."""
import json
import os
from pathlib import Path
import re
import secrets

from crashlytics_gate import current, preflight
from project_tools import command, evidence, execute
from publish_readiness import app_id_from_config
from release_request import read_profile, resolve
from release_run import application_lock, application_root, private_directory, state_root

PLATFORMS = ('android', 'ios')


def save(path, state):
    temporary = path.with_suffix('.tmp')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w') as output:
        json.dump(state, output)
        output.flush()
        os.fsync(output.fileno())
    temporary.replace(path)
    descriptor = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def validate(profile, request):
    config = profile.get('ota')
    if (not isinstance(config, dict)
            or set(config) != {'baselines', 'track', 'history', 'dry_run', 'publish',
                               'rollover_check', 'allocate_release'}
            or not isinstance(config['baselines'], dict) or set(config['baselines']) != set(PLATFORMS)
            or any(not isinstance(v, str) or not re.fullmatch(r'\d+(?:\.\d+){1,3}\+\d+', v)
                   for v in config['baselines'].values())
            or config['track'] != 'stable'):
        raise ValueError('OTA needs reviewed exact Android/iOS baselines and stable production adapters')
    values = dict(request='request.json', skill=str(Path(__file__).resolve().parent.parent))
    for field in ('history', 'rollover_check', 'allocate_release'):
        command(config[field], values)
    for field in ('dry_run', 'publish'):
        if not isinstance(config[field], dict) or set(config[field]) != set(PLATFORMS):
            raise ValueError('OTA adapters must cover both platforms')
        for argv in config[field].values():
            command(argv, values)
    return config


def increasing(before, after):
    def version(value):
        parts = tuple(map(int, value.split('.')))
        return parts + (0,) * (4 - len(parts))
    return version(after['version']) > version(before['version']) and int(after['build']) > int(before['build'])


def run(args):
    from release_coordinator import readiness, run as store_run, validate_profile
    if not args.publish_patch or args.operation != 'ota_patch' or args.store != 'all':
        raise ValueError('OTA requires --operation ota_patch --publish-patch with all approved platforms')
    request = resolve(args.app, 'all', 'ota_patch', track=args.track)
    app = Path(request['app'])
    profile = read_profile(app)
    config = validate(profile, request)
    if not args.patch_only and not {'play', 'asc'} <= set(request['stores']):
        raise ValueError('automatic rollover requires approved Play and App Store destinations')
    validate_profile(profile, request)
    with application_lock(request):
        directory = application_root(request, state_root())
        private_directory(directory)
        path = directory / 'ota.json'
        context = dict(application=request['application'], environment=request['environment'],
                       baselines=config['baselines'], app_id=app_id_from_config(app), track=config['track'])
        state = json.loads(path.read_text()) if path.exists() else None
        if state and state['context'] != context:
            if state['stage'] not in {'complete', 'patched'}:
                raise ValueError('another OTA/rollover is pending; reconcile its original baseline pair')
            state = None
        if state and state['stage'] == 'complete':
            if request['source'] != state['store_request']['source']:
                raise ValueError('rollover complete; review/update exact OTA baselines before another patch')
            print(json.dumps(dict(stage='complete', stores=['play', 'asc'])))
            return 0
        if state and state['request']['source'] != request['source']:
            if state['stage'] == 'patched' or (state['stage'] in {'checking', 'patching'}
                                              and not state['attempts']):
                # No mutation was attempted; corrected candidates must rerun all gates.
                state = None
        if state and (state['stage'] in {'allocating', 'store', 'rollover'}
                      or (state['stage'] == 'held' and not args.patch_only)):
            return followup(args, app, profile, request, state, path, store_run)
        request, proof = preflight(app, profile, request, repair=not bool(state))
        if state and state['request'] != request:
            raise ValueError('OTA candidate changed while publication/rollover is pending')
        if not state:
            state = dict(context=context, request=request, stage='checking', attempts={},
                         published={}, before=None, crashlytics=proof)
            save(path, state)
        request_path = directory / 'ota-request.json'

        def invoke(argv):
            nonce = secrets.token_hex(24)
            payload = dict(request, nonce=nonce, baselines=config['baselines'],
                           patch_track=config['track'], shorebird_app_id=context['app_id'])
            request_path.write_text(json.dumps(payload))
            request_path.chmod(0o600)
            values = dict(request=str(request_path), skill=str(Path(__file__).resolve().parent.parent))
            data = evidence(argv, app, values)
            if (not isinstance(data, dict) or any(data.get(k) != payload[k] for k in
                    ('source', 'nonce', 'environment', 'baselines'))
                    or data.get('app_id') != context['app_id'] or data.get('track') != config['track']):
                raise ValueError('OTA evidence differs from exact source/app/baselines/track')
            if current(app, request) != request:
                raise ValueError('source changed during OTA verification')
            return data, values

        def history():
            data, _ = invoke(config['history'])
            if (data.get('complete') is not True or not isinstance(data.get('platforms'), dict)
                    or set(data['platforms']) != set(PLATFORMS)):
                raise ValueError('complete two-platform Shorebird history is required')
            histories = {}
            for platform, items in data['platforms'].items():
                if not isinstance(items, list):
                    raise ValueError('invalid Shorebird history')
                seen, published = set(), []
                for item in items:
                    if (not isinstance(item, dict) or not isinstance(item.get('id'), str)
                            or not re.fullmatch(r'[A-Za-z0-9_-]{1,120}', item['id']) or item['id'] in seen
                            or item.get('state') not in {'published', 'failed', 'rolled_back'}
                            or not isinstance(item.get('track'), str)
                            or (item.get('source') is not None and
                                (not isinstance(item['source'], str) or
                                 not re.fullmatch(r'[a-f0-9]{64}', item['source'])))):
                        raise ValueError('ambiguous Shorebird patch history; reconcile before publication')
                    seen.add(item['id'])
                    if item['track'] == config['track'] and item['state'] in {'published', 'rolled_back'}:
                        published.append({k: item.get(k) for k in ('id', 'source', 'state')})
                histories[platform] = published
            if state['before'] is not None:
                for platform in PLATFORMS:
                    old = {p['id'] for p in state['before'][platform]}
                    present = {p['id'] for p in histories[platform]}
                    added = [p for p in histories[platform] if p['id'] not in old]
                    if (not old <= present or len(added) > 1
                            or any(p['source'] != request['source'] or p['state'] != 'published' for p in added)):
                        raise ValueError('concurrent or unknown patch detected on either platform')
            return histories

        readiness(app, request, args.acknowledge_usage_warning)
        histories = history()
        if state['before'] is None:
            state['before'] = histories
            save(path, state)
        # A due release discovered before starting this operation needs no third patch.
        due_before = any(len(items) >= 2 for items in state['before'].values())
        if state['stage'] == 'held' or due_before:
            if args.patch_only:
                state['stage'] = 'held'
                save(path, state)
                raise ValueError('second patch reached; store rollover held, no further patch permitted')
            state['stage'] = 'rollover'
            save(path, state)
        else:
            if max(len(items) for items in state['before'].values()) + 1 >= 2 and not args.patch_only:
                check, _ = invoke(config['rollover_check'])
                if (check.get('publish_authorized') is not True or check.get('signing_ready') is not True
                        or set(check.get('stores', [])) != set(request['stores'])):
                    raise ValueError('both store destinations/access/signing must be ready before second patch')
            # Both real dry runs must pass before either mutation, including recovery.
            for platform in PLATFORMS:
                dry, _ = invoke(config['dry_run'][platform])
                if (dry.get('platform') != platform or any(dry.get(k) is not True for k in
                        ('compatible', 'tests_passed', 'runtime_passed'))
                        or any(dry.get(k) is not False for k in ('native_changes', 'asset_changes'))):
                    raise ValueError('both OTA dry runs/native/assets/runtime checks must pass')
            state['stage'] = 'patching'
            save(path, state)
            for platform in PLATFORMS:
                histories = history()
                old_ids = {p['id'] for p in state['before'][platform]}
                added = [p for p in histories[platform] if p['id'] not in old_ids]
                if added:
                    if len(added) != 1 or added[0]['source'] != request['source']:
                        raise ValueError('concurrent or unknown patch detected; reconcile exact remote history')
                    state['published'][platform] = added[0]['id']
                    save(path, state)
                    continue
                if platform in state['published']:
                    raise ValueError('previously accepted patch absent from remote history')
                attempts = state['attempts'].get(platform, 0)
                if attempts >= 2 or (attempts and not args.retry_corrected):
                    raise ValueError('patch transport outcome needs inspection and --retry-corrected; no blind retry')
                preflight(app, profile, request, repair=False)
                readiness(app, request, args.acknowledge_usage_warning)
                fresh = history()
                recovered = [p for p in fresh[platform] if p['id'] not in old_ids]
                if recovered:
                    state['published'][platform] = recovered[0]['id']
                    save(path, state)
                    continue
                values = dict(request=str(request_path), skill=str(Path(__file__).resolve().parent.parent))
                state['attempts'][platform] = attempts + 1
                save(path, state)
                # Always query remote outcome, even after timeout/nonzero or interruption.
                try:
                    execute(config['publish'][platform], app, values, timeout=1800)
                except ValueError:
                    pass
                histories = history()
                added = [p for p in histories[platform] if p['id'] not in old_ids]
                if len(added) != 1 or added[0]['source'] != request['source']:
                    raise ValueError('patch not confirmed accepted; preserve partial state and inspect before retry')
                state['published'][platform] = added[0]['id']
                save(path, state)
            due = any(len(items) >= 2 for items in histories.values())
            state['stage'] = 'held' if due and args.patch_only else 'rollover' if due else 'patched'
            save(path, state)
            if state['stage'] in {'held', 'patched'}:
                print(json.dumps(dict(stage=state['stage'], patches=state['published'])))
                return 0
        return followup(args, app, profile, request, state, path, store_run)


def followup(args, app, profile, request, state, path, store_run):
    if args.patch_only:
        raise ValueError('store rollover is pending; --patch-only cannot resume its store stage')
    original = state['request']
    if state['stage'] == 'held':
        state['stage'] = 'rollover'
        save(path, state)
    if state['stage'] == 'rollover':
        stable = set(original) - {'source', 'revision'}
        if any(original[k] != request[k] for k in stable) or read_profile(app) != profile:
            raise ValueError('pending rollover context changed before store allocation')
        # Patches remain immutable, but a newly fixed store candidate may be verified.
        request, proof = preflight(app, profile, request, repair=True)
        state['crashlytics'] = proof
        save(path, state)
    if state['stage'] in {'rollover', 'allocating'}:
        if state['stage'] == 'rollover':
            preflight(app, profile, request, repair=False)
            state['stage'] = 'allocating'
            save(path, state)
            request_path = path.parent / 'ota-allocate.json'
            request_path.write_text(json.dumps(dict(request, baselines=state['context']['baselines'],
                                                   patch_track=state['context']['track'],
                                                   shorebird_app_id=state['context']['app_id'],
                                                   nonce=secrets.token_hex(24))))
            request_path.chmod(0o600)
            result = execute(profile['ota']['allocate_release'], app,
                             dict(request=str(request_path), skill=str(Path(__file__).resolve().parent.parent)),
                             timeout=120)
            if result.returncode:
                raise ValueError('store version allocation failed; inspect durable allocating state before retry')
        # An interrupted allocator is never run twice; adopt only its verified higher context.
        target = resolve(app, 'all', 'store_upload', track=args.track)
        stable = set(original) - {'operation', 'source', 'revision', 'version', 'build'}
        if (not increasing(original, target) or any(original[k] != target[k] for k in stable)
                or read_profile(app) != profile):
            raise ValueError('allocator must reserve a higher version/build without changing release context')
        state.update(stage='store', store_request=target)
        save(path, state)
    if resolve(app, 'all', 'store_upload', track=args.track) != state['store_request']:
        raise ValueError('pending rollover source/version differs; reconcile before continuing')
    from argparse import Namespace
    options = dict(vars(args), operation='store_upload', publish_patch=False, patch_only=False,
                   prepare=True, upload_prepared=False, close_prepared=None, reconcile_run=None,
                   check=False, check_online=False,
                   acknowledge_usage_warning=args.acknowledge_rollover_usage_warning,
                   retry_corrected=False)
    if store_run(Namespace(**options), lock_held=True):
        return 1
    options.update(prepare=False, upload_prepared=True, retry_corrected=args.retry_corrected)
    result = store_run(Namespace(**options), lock_held=True)
    if result == 0:
        state['stage'] = 'complete'
        save(path, state)
    return result
