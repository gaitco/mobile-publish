"""Run reviewed project tools with immutable artifacts and exact store evidence.

Store publication and explicit production OTA share readiness gates and a local lock.
Second-patch rollover uses the same immutable store-artifact pipeline.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from contextlib import nullcontext

from project_tools import command, execute, evidence
from crashlytics_gate import preflight
from publish_policy import load_policy
from publish_readiness import check_shorebird_access, check_usage
from release_request import discover, project_file, read_profile, resolve
from release_run import Journal, application_lock
from store_status import normalize, transfer


def validate_profile(profile, request):
    values = dict(skill=str(Path(__file__).resolve().parent.parent), request='request.json', artifact='artifact', app_id='app',
                  version=request['version'], build=request['build'], track=request['track'],
                  artifact_sha256='0' * 64, environment=request['environment'])
    builds = profile.get('build')
    if not isinstance(builds, list) or not builds:
        raise ValueError('record the existing reviewed build commands in release profile')
    for argv in [*builds, profile.get('qa')]:
        command(argv, values)
    for store in request['stores']:
        target = profile.get('stores', {}).get(store, {})
        for field in ('status', 'verify', 'upload'):
            command(target.get(field), values)
        if not re.fullmatch(r'[A-Fa-f0-9]{64}', target.get('certificate_sha256', '')):
            raise ValueError('record the approved signing certificate SHA256 for each store')
        project_file(Path(request['app']), profile.get('artifacts', {}).get(store))


def verify_signature(data, request, store, sha256, certificate):
    expected = dict(app=request['identities'][store], version=request['version'],
                    build=request['build'], platform='ios' if store == 'asc' else 'android', sha256=sha256)
    if not isinstance(data, dict) or any(data.get(k) != v for k, v in expected.items()):
        raise ValueError('artifact identity/version/hash differs from the resolved release')
    if (data.get('signature_valid') is not True or data.get('distribution') is not True
            or data.get('certificate_sha256', '').lower() != certificate.lower()):
        raise ValueError('artifact signature/distribution/certificate verification failed')


def readiness(app, request, acknowledge):
    policy = load_policy(app, request['stores'][0] if len(request['stores']) == 1 else 'all')
    if policy.runtime == 'shorebird':
        metadata = check_shorebird_access(app)
        check_usage(app, policy, metadata, acknowledge=acknowledge)


def summary(journal):
    print(json.dumps(dict(run=journal.data['id'], stage=journal.data['stage'],
                          stores=journal.data['stores']), indent=2))


def run(args, lock_held=False):
    if args.operation == 'ota_patch':
        from ota_coordinator import run as ota_run
        return ota_run(args)
    if getattr(args, 'publish_patch', False) or getattr(args, 'patch_only', False):
        raise ValueError('patch options require --operation ota_patch')
    request = resolve(args.app, args.store, args.operation, track=args.track)
    if request['operation'] != 'store_upload':
        raise ValueError('coordinator supports store_upload only; use the explicit operation runbook')
    if args.retry_corrected and not args.upload_prepared:
        raise ValueError('--retry-corrected is only for an inspected, fixed transport during upload resume')
    app = Path(request['app'])
    profile = read_profile(app)
    validate_profile(profile, request)
    if args.check:
        print(json.dumps(request, indent=2))
        return 0
    if args.check_online:
        preflight(app, profile, request, repair=False)
        readiness(app, request, args.acknowledge_usage_warning)
        with tempfile.TemporaryDirectory(prefix='mobile-publish-check-') as directory:
            path = Path(directory) / 'request.json'
            path.write_text(json.dumps(dict(request, artifacts={})))
            path.chmod(0o600)
            values = dict(skill=str(Path(__file__).resolve().parent.parent), request=str(path), version=request['version'], build=request['build'],
                          track=request['track'], environment=request['environment'])
            states = {}
            for store in request['stores']:
                data = evidence(profile['stores'][store]['status'], app,
                                dict(values, app_id=request['identities'][store]))
                states[store] = normalize(data, request, store)
            print(json.dumps(states, indent=2))
        return 0
    with (nullcontext() if lock_held else application_lock(request)):
        if args.close_prepared:
            summary(Journal.close_prepared(request, args.close_prepared))
            return 0
        crash_proof = None
        if not args.reconcile_run:
            request, crash_proof = preflight(app, profile, request,
                                            repair=not args.upload_prepared)
        journal = Journal.load(request, args.reconcile_run) if args.reconcile_run else Journal.open(request)
        if crash_proof:
            journal.data['crashlytics'] = crash_proof
            journal.save()
        if args.reconcile_run:
            request = journal.data['request']
            if set(request['stores']) - set(profile['stores']):
                raise ValueError('reconciliation needs status adapters for every original store')
        # All JSON contains only the normalized allowlisted request and hashes.
        request_path = journal.path / 'request.json'
        values = dict(skill=str(Path(__file__).resolve().parent.parent), request=str(request_path), version=request['version'],
                      build=request['build'], track=request['track'],
                      environment=request['environment'])

        def update_request():
            data = dict(request, artifacts={s: item['sha256'] for s, item in journal.data['artifacts'].items()},
                        artifact_files={s: str(journal.artifact(s)) for s in journal.data['artifacts']})
            request_path.write_text(json.dumps(data))
            request_path.chmod(0o600)

        def query(store):
            target = profile['stores'][store]
            scoped = dict(values, app_id=request['identities'][store])
            data = evidence(target['status'], app, scoped)
            state = normalize(data, request, store)
            journal.transition(store, state, data.get('reference'))
            return state

        try:
            update_request()
            if args.reconcile_run:
                states = [query(store) for store in request['stores']]
                if any(state not in {'accepted', 'rejected', 'absent'} for state in states):
                    raise ValueError('store outcome is processing or unknown; preserve this run and query again later')
                journal.stage('closed_reconciled')
                journal.prune()
                summary(journal)
                return 0
            readiness(app, request, args.acknowledge_usage_warning)
            sdk = evidence(request['sdk']['command'] + ['--version', '--machine'], app, values)
            if sdk.get('frameworkVersion') != request['sdk']['version']:
                raise ValueError('installed SDK differs from the exact project pin')
            if not journal.data['artifacts']:
                if args.upload_prepared:
                    raise ValueError('no durable prepared artifacts; prepare this request first')
                # Never build for an already-used or unverified number.
                for store in request['stores']:
                    if query(store) != 'absent':
                        raise ValueError('build number already exists or is unverified; inspect the exact release')
                journal.stage('building')
                started = time.monotonic()
                for argv in profile['build']:
                    if execute(argv, app, values, timeout=1800).returncode:
                        journal.stage('build_failed', time.monotonic() - started)
                        raise ValueError('reviewed project build failed; preserve runtime and inspect its environment')
                # Catch source changes during pub get/generation/build before evidence is pinned.
                if resolve(app, args.store, args.operation, track=args.track) != request:
                    raise ValueError('source/build inputs changed during build; inspect changes before preparing again')
                journal.stage('built', time.monotonic() - started)
                journal.archive({s: project_file(app, profile['artifacts'][s]) for s in request['stores']})
            if set(journal.data['artifacts']) != set(request['stores']):
                raise ValueError('prepared artifact set differs from requested destinations')
            journal.verify_artifacts()
            update_request()
            journal.stage('verifying')
            started = time.monotonic()
            for store in request['stores']:
                target = profile['stores'][store]
                scoped = dict(values, app_id=request['identities'][store],
                              artifact=str(journal.artifact(store)),
                              artifact_sha256=journal.data['artifacts'][store]['sha256'])
                data = evidence(target['verify'], app, scoped)
                verify_signature(data, request, store, scoped['artifact_sha256'], target['certificate_sha256'])
            qa = evidence(profile['qa'], app, values)
            platforms = {'ios' if s == 'asc' else 'android' for s in request['stores']}
            if (qa.get('artifacts') != {s: a['sha256'] for s, a in journal.data['artifacts'].items()}
                    or qa.get('launched') is not True or qa.get('dedicated') is not True
                    or set(qa.get('platforms', [])) != platforms):
                raise ValueError('exact artifacts need launch evidence on dedicated QA targets for all selected platforms')
            journal.verify_artifacts()
            journal.stage('verified', time.monotonic() - started)
            if not args.upload_prepared:
                summary(journal)
                return 0
            # Both/all targets have passed verification before the first upload.
            readiness(app, request, args.acknowledge_usage_warning)
            for store in request['stores']:
                target = profile['stores'][store]
                scoped = dict(values, app_id=request['identities'][store],
                              artifact=str(journal.artifact(store)),
                              artifact_sha256=journal.data['artifacts'][store]['sha256'])

                def upload():
                    _, proof = preflight(app, profile, request, repair=False)
                    journal.data['crashlytics'] = proof
                    journal.save()
                    journal.verify_artifacts()
                    if resolve(app, args.store, args.operation, track=args.track) != request:
                        raise ValueError('source/build inputs changed before upload')
                    journal.transition(store, 'transport')
                    started = time.monotonic()
                    try:
                        result = execute(target['upload'], app, scoped, timeout=1800)
                    except ValueError:
                        # A timeout may have happened after acceptance. Query before any retry.
                        journal.outcome(store, 'unknown')
                        return 'unknown'
                    journal.transition(store, 'processing', elapsed=time.monotonic() - started)
                    outcome = 'transient' if result.returncode == 75 else 'ok' if result.returncode == 0 else 'failed'
                    journal.outcome(store, outcome)
                    return outcome

                state = transfer(lambda: query(store), upload,
                                 journal.transport_budget(store, args.retry_corrected))
                if state == 'unknown':
                    journal.transition(store, 'unknown')
            journal.stage('accepted' if Journal.complete(journal.data) else 'needs_attention')
            journal.prune()
            summary(journal)
            return 0 if Journal.complete(journal.data) else 1
        except (ValueError, OSError, subprocess.SubprocessError):
            summary(journal)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', default='.')
    parser.add_argument('--store', default='all')
    parser.add_argument('--track', default='internal')
    parser.add_argument('--operation', default='store_upload')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--prepare', '--build', action='store_true')
    mode.add_argument('--upload-prepared', action='store_true')
    mode.add_argument('--publish-patch', action='store_true')
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--check-online', action='store_true')
    mode.add_argument('--close-prepared', metavar='RUN_ID')
    mode.add_argument('--reconcile-run', metavar='RUN_ID')
    parser.add_argument('--patch-only', action='store_true', help='explicitly hold second-patch store rollover')
    parser.add_argument('--acknowledge-rollover-usage-warning', action='store_true')
    parser.add_argument('--retry-corrected', action='store_true')
    parser.add_argument('--acknowledge-usage-warning', action='store_true')
    return run(parser.parse_args())


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        # Only our fixed messages are emitted. Never relay raw subprocess exceptions.
        message = str(error) if isinstance(error, ValueError) else 'project release evidence is unavailable'
        sys.exit('error: ' + message)
