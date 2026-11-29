"""Application-scoped local lock and durable, private release journal."""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import time
import tempfile
import uuid
import re

from prepared_release import digest

CLOSED_STAGES = {'closed_preparation', 'closed_reconciled'}


def now():
    return datetime.now(timezone.utc).isoformat()


def state_root():
    return Path.home() / '.local/state/mobile-publish'


def application_root(request, root):
    key = request['application'] + '|' + request['environment']
    return Path(root) / hashlib.sha256(key.encode()).hexdigest()


def private_directory(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)


def write_private_json(path, data):
    """Atomically persist credential-free publication state with restricted permissions."""
    descriptor, name = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, 'w') as output:
            json.dump(data, output, indent=2)
            output.write('\n')
            output.flush()
            os.fsync(output.fileno())
        temporary.replace(path)
        descriptor = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def application_lock(request, root=None):
    directory = application_root(request, root or state_root())
    private_directory(directory)
    with (directory / 'release.lock').open('a') as lock:
        os.chmod(lock.name, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('application is locked by another local release') from None
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


class Journal:
    def __init__(self, path, data):
        self.path, self.data = path, data

    @classmethod
    def open(cls, request, root=None):
        directory = application_root(request, root or state_root())
        private_directory(directory)
        runs = []
        for path in directory.glob('*/run.json'):
            data = json.loads(path.read_text())
            runs.append((path, data))
        for path, data in sorted(runs, key=lambda item: item[1]['created'], reverse=True):
            if data['request'] == request and data.get('stage') not in CLOSED_STAGES:
                return cls(path.parent, data)
        if any(not cls.complete(data) and data.get('stage') not in CLOSED_STAGES for _, data in runs):
            raise ValueError('a different pending release exists; inspect it before starting another')
        identifier = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S-') + uuid.uuid4().hex[:12]
        path = directory / identifier
        private_directory(path)
        journal = cls(path, dict(id=identifier, created=now(), request=request,
                                stage='readiness', artifacts={}, events=[],
                                stores={s: {'state': 'pending'} for s in request['stores']}))
        journal.save()
        return journal

    @staticmethod
    def complete(data):
        return bool(data['stores']) and all(s['state'] == 'accepted' for s in data['stores'].values())

    @classmethod
    def load(cls, request, identifier, root=None):
        if not re.fullmatch(r'\d{8}T\d{6}-[a-f0-9]{12}', identifier):
            raise ValueError('invalid release run ID')
        path = application_root(request, root or state_root()) / identifier
        data = json.loads((path / 'run.json').read_text())
        if (data['request']['application'] != request['application']
                or data['request']['environment'] != request['environment']):
            raise ValueError('release run belongs to another application/environment')
        return cls(path, data)

    @classmethod
    def close_prepared(cls, request, identifier, root=None):
        journal = cls.load(request, identifier, root)
        data = journal.data
        if any(event.get('state') == 'transport' for event in data['events']):
            raise ValueError('transport was attempted; reconcile exact store state before closing any release')
        journal.stage('closed_preparation')
        return journal

    def transport_budget(self, store, retry_corrected=False):
        events = [e for e in self.data['events'] if e.get('store') == store]
        attempts = sum(e.get('state') == 'transport' for e in events)
        if not attempts:
            return 2
        outcomes = [e['outcome'] for e in events if 'outcome' in e]
        # Interrupted or ordinary failed tools are never silently reclassified
        # as transient when the process restarts.
        if not retry_corrected and (not outcomes or outcomes[-1] != 'transient'):
            return 0
        return max(2 - attempts, 0)

    def outcome(self, store, outcome):
        if outcome not in {'ok', 'failed', 'transient', 'unknown'}:
            raise ValueError('invalid transport outcome')
        self.data['events'].append(dict(store=store, outcome=outcome, at=now()))
        self.save()

    def save(self):
        write_private_json(self.path / 'run.json', self.data)

    def transition(self, store, state, reference=None, elapsed=None):
        allowed = {'pending', 'querying', 'absent', 'transport', 'processing', 'accepted',
                   'rejected', 'unknown', 'blocked'}
        if state not in allowed or store not in self.data['stores']:
            raise ValueError('invalid release transition')
        entry = {'state': state}
        # Store references are opaque IDs, never arbitrary tool output or URLs.
        if reference is not None:
            if not isinstance(reference, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,200}', reference):
                raise ValueError('unsafe store reference')
            entry['reference'] = reference
        self.data['stores'][store] = entry
        event = dict(store=store, state=state, at=now())
        if elapsed is not None:
            event['seconds'] = round(elapsed, 3)
        self.data['events'].append(event)
        self.save()

    def stage(self, name, seconds=None):
        self.data['stage'] = name
        event = dict(stage=name, at=now())
        if seconds is not None:
            event['seconds'] = round(seconds, 3)
        self.data['events'].append(event)
        self.save()

    def archive(self, artifacts):
        records = {}
        for store, source in artifacts.items():
            if store not in self.data['stores']:
                raise ValueError('artifact store is outside request')
            source = Path(source)
            before = digest(source)
            target = self.path / (store + source.suffix)
            shutil.copyfile(source, target)
            target.chmod(0o400)
            if digest(source) != before or digest(target) != before:
                raise ValueError('artifact changed while archiving')
            records[store] = dict(file=target.name, sha256=before)
        self.data['artifacts'] = records
        self.stage('prepared')

    def artifact(self, store):
        name = self.data['artifacts'][store]['file']
        if Path(name).name != name:
            raise ValueError('invalid artifact path')
        return self.path / name

    def verify_artifacts(self):
        for store, record in self.data['artifacts'].items():
            if digest(self.artifact(store)) != record['sha256']:
                raise ValueError('archived artifact changed; upload blocked')

    def prune(self, keep=20):
        completed = []
        for path in self.path.parent.glob('*/run.json'):
            if path.parent == self.path:
                continue
            data = json.loads(path.read_text())
            if self.complete(data) or data.get('stage') in CLOSED_STAGES:
                completed.append((data['created'], path.parent))
        for _, path in sorted(completed, reverse=True)[max(keep - 1, 0):]:
            shutil.rmtree(path)
