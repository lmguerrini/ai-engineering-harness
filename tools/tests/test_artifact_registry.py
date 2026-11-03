"""Registry authority, crash and forensic oracles."""
import ast
import copy
import errno
import hashlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import artifact_registry as ar


def fingerprint(path):
    return {p.name: (stat.S_IMODE(p.lstat().st_mode), p.lstat().st_size,
                     p.lstat().st_nlink, hashlib.sha256(p.read_bytes()).hexdigest()
                     if p.is_file() else None) for p in path.iterdir()}


def cli(directory, ledger, verb, *args):
    command = [sys.executable, '-B', str(Path(ar.__file__)), verb,
               '--registry', str(directory)]
    if ledger is not None:
        command += ['--hitl-ledger', str(ledger)]
    return subprocess.run(command + list(args), capture_output=True, text=True, timeout=15)


def create(tmp_path, *, segment_limit=4000000, count=1, state='REGENERABLE'):
    ledger = tmp_path / 'decisions.jsonl'
    ledger.write_bytes(b'')
    directory = tmp_path / 'registry'
    identity = ar.Registry.init(directory, actor='founder', ledger=ledger)
    entries = []
    with ar.Registry(directory, ledger=ledger, writer=True, segment_limit=segment_limit) as r:
        for index in range(count):
            root = tmp_path / f'root-{index}'
            root.write_text('fixture')
            entries.append(r.register(root, 'fixture', 'campaign-A', 'capability-A',
                                      state=state, actor='tester'))
            agree(r, directory, ledger)
    return directory, ledger, identity, entries


def agree(live, directory, ledger):
    with ar.Registry(directory, ledger=ledger) as fresh:
        assert live.integrity == fresh.integrity
        assert live.integrity_reasons == fresh.integrity_reasons
        assert live.entries == fresh.entries
        assert live.head()['seq'] == fresh.head()['seq']


def add_record(ledger, value):
    with ledger.open('ab') as stream:
        stream.write(ar._encoded(value))
    return value


def generation(ledger, info, predecessor=None, decision_id='gen'):
    return add_record(ledger, {'decision_id': decision_id, 'approved_by': 'founder',
        'kind': 'generation', 'generation_id': info['generation_id'],
        'genesis_sha256': info['genesis_sha256'],
        'predecessor_generation_id': predecessor, 'recorded_at': 'now'})


def anchor(ledger, info, seq, sha, decision_id='anchor'):
    return add_record(ledger, {'decision_id': decision_id, 'approved_by': 'founder',
        'kind': 'anchor', 'generation_id': info['generation_id'], 'seq': seq,
        'sha256': sha, 'recorded_at': 'now'})


def decision(ledger, gen_id, entry, to, decision_id='approval', **changes):
    record = {'decision_id': decision_id, 'approved_by': 'founder', 'kind': 'decision',
        'generation_id': gen_id, 'campaign': entry['owner']['campaign'],
        'scope': {'kind': 'transition', 'generation_id': gen_id,
                  'artifact_id': entry['id'],
                  'identity': {k: entry['identity'][k] for k in ('dev', 'ino')},
                  'from': entry['state'], 'to': to}, 'recorded_at': 'now'}
    for key, value in changes.items():
        if key.startswith('scope_'):
            record['scope'][key[6:]] = value
        else:
            record[key] = value
    return add_record(ledger, record)


def mutate_line(path, number, change):
    rows = path.read_bytes().split(b'\n')
    obj = json.loads(rows[number])
    change(obj)
    rows[number] = ar._encoded(obj)[:-1]
    path.write_bytes(b'\n'.join(rows))


def reformat_ledger_line(path, number=-1):
    rows = path.read_bytes().splitlines()
    rows[number] = json.dumps(json.loads(rows[number]), separators=(', ', ': ')).encode()
    path.write_bytes(b'\n'.join(rows) + b'\n')


def segments(directory):
    return sorted(directory.glob('ARTIFACTS-*.jsonl'))


def test_bootstrap_init_and_immutability(tmp_path):
    d, l, info, entries = create(tmp_path)
    with ar.Registry(d, ledger=l) as r:
        assert 'unanchored generation' in r.notes
        assert r.head()['sha256'] != ar.ZERO
        assert r.proposable(entries[0]['id'])
        assert not r.proposable(entries[0])
        view = r.view()
        view['entries'][entries[0]['id']]['state'] = 'ACTIVE'
        assert r.show(id_=entries[0]['id'])['entry']['state'] == 'REGENERABLE'
        assert r.inspect()['forensic'] and not r.inspect()['authoritative']
    assert not r.proposable(entries[0]['id'])
    assert not cli(d, None, 'view').returncode == 0
    assert cli(d, l, 'view').returncode == 0
    assert cli(d, l, 'head').returncode == 0
    assert not (d / 'ARTIFACTS-VIEW.json').exists()
    before = fingerprint(d)
    assert cli(d, None, 'inspect').returncode == 0
    assert fingerprint(d) == before


@pytest.mark.parametrize('kind', [
    'malformed', 'noncanonical', 'seq', 'prev', 'generation', 'second_genesis',
    'number_gap', 'extra_number', 'bad_name', 'case_name', 'unsafe_mode', 'unsafe_type',
    'nlink', 'positional', 'current_deleted', 'checkpoint_missing_segment', 'checkpoint_differ',
    'anchor_mismatch', 'anchor_beyond', 'decision_mismatch',
    'segment1_mode', 'segment1_nlink', 'segment1_bit'])
def test_damage_matrix_gap_is_read_only(tmp_path, kind):
    d, l, info, entries = create(tmp_path, segment_limit=ar.DEFAULT_SEGMENT_LIMIT if kind.startswith('segment1_') else 1000,
                                 count=1 if kind.startswith('segment1_') else 3,
                                  state='ACTIVE' if kind == 'decision_mismatch' else 'REGENERABLE')
    segs = segments(d)
    if kind.startswith('segment1_'):
        if kind == 'segment1_mode': segs[0].chmod(0o644)
        elif kind == 'segment1_nlink': os.link(segs[0], tmp_path / 'hardlink')
        else:
            body = segs[0].read_bytes()
            segs[0].write_bytes(body.replace(b'"actor":"founder"', b'"actor":"fouNder"', 1))
    elif kind in ('malformed', 'noncanonical', 'seq', 'prev', 'generation', 'second_genesis'):
        target = segs[-1]
        if kind == 'malformed':
            target.write_bytes(target.read_bytes() + b'{}\n')
        elif kind == 'noncanonical':
            target.write_bytes(target.read_bytes() + b'{ "x": 1 }\n')
        else:
            def change(obj):
                if kind == 'seq': obj['seq'] += 1
                elif kind == 'prev': obj['prev'] = ar.ZERO
                elif kind == 'generation': obj['generation_id'] = 'f' * 32
                else: obj['event'] = 'genesis'
            mutate_line(target, 0, change)
    elif kind == 'number_gap':
        segs[1].unlink()
    elif kind == 'extra_number':
        (d / 'ARTIFACTS-999999.jsonl').write_bytes(b'')
    elif kind in ('bad_name', 'case_name'):
        (d / ('ARTIFACTS-0001x.jsonl' if kind == 'bad_name' else 'artifacts-000099.jsonl')).write_bytes(b'')
    elif kind == 'unsafe_mode':
        segs[-1].chmod(0o644)
    elif kind == 'unsafe_type':
        segs[-1].rename(tmp_path / 'moved-segment')
        segs[-1].symlink_to(tmp_path / 'moved-segment')
    elif kind == 'nlink':
        os.link(segs[-1], d / 'hard-link')
    elif kind == 'positional':
        segs[0].chmod(0o600)
    elif kind == 'current_deleted':
        segs[-1].unlink()
    elif kind.startswith('checkpoint_'):
        checkpoint = d / 'CHECKPOINT.json'
        obj = json.loads(checkpoint.read_bytes())
        if kind == 'checkpoint_missing_segment':
            obj['segments'].append({'name': 'ARTIFACTS-999998.jsonl', 'sha256': ar.ZERO})
        else:
            obj['segments'][0]['sha256'] = ar.ZERO
        obj.pop('state_sha256')
        obj['state_sha256'] = ar._digest(obj)
        checkpoint.write_bytes(ar._encoded(obj))
    elif kind.startswith('anchor_'):
        generation(l, info)
        with ar.Registry(d, ledger=l) as r:
            h = r.head()
        anchor(l, info, h['seq'] + (1 if kind == 'anchor_beyond' else 0),
               ar.ZERO if kind == 'anchor_mismatch' else h['sha256'])
    else:
        decision(l, info['generation_id'], entries[0], 'ARCHIVE')
        with ar.Registry(d, ledger=l, writer=True) as r:
            r.transition(entries[0]['id'], 'ARCHIVE', 'reason', 'campaign-A', hitl='approval', actor='tester')
        body = l.read_bytes()
        l.write_bytes(body.replace(b'"to":"ARCHIVE"', b'"to":"ORPHANED"'))
    before = fingerprint(d)
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP', (kind, r.view())
        assert not r.entries and not r.proposable(entries[0]['id'])
        assert r.view()['entries'] == {}
        assert r.show(id_=entries[0]['id'])['entry'] is None
        assert r.inspect()['reasons']
    for verb in ('view', 'show'):
        args = ('--id', entries[0]['id']) if verb == 'show' else ()
        assert cli(d, l, verb, *args).returncode == 3
    for verb, args in (('register', ('--path', str(tmp_path / 'root-0'), '--kind', 'fixture',
                                  '--campaign', 'campaign-A', '--capability', 'capability-A', '--actor', 'tester')),
                       ('transition', ('--id', entries[0]['id'], '--to', 'ARCHIVE', '--reason', 'x',
                                       '--campaign', 'campaign-A', '--actor', 'tester')),
                       ('measure', ('--id', entries[0]['id'], '--campaign', 'campaign-A', '--actor', 'tester'))):
        assert cli(d, l, verb, *args).returncode == 3, kind
        assert fingerprint(d) == before


def test_fragments_and_complete_successor(tmp_path):
    d, l, _, entries = create(tmp_path)
    current = segments(d)[-1]
    with current.open('ab') as stream:
        stream.write(b'\x00fragment')
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'OK' and any('fragment' in n for n in r.notes)
    root = tmp_path / 'second'; root.write_text('x')
    with ar.Registry(d, ledger=l, writer=True) as r:
        r.register(root, 'fixture', 'campaign-A', actor='tester')
        agree(r, d, l)
    assert len(segments(d)) == 2
    # A complete accepted line cannot be changed into an ignored fragment.
    latest = segments(d)[-1]
    latest.write_bytes(latest.read_bytes()[:-1])
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'OK'  # newest last line is a fragment
    # With a successor, the predecessor line's break must be visible.
    latest.write_bytes(latest.read_bytes() + b'\n')
    current.chmod(0o600)
    body = current.read_bytes()
    first = body.index(b'\n') + 1
    current.write_bytes(body[:first] + body[first:].replace(b'\n', b'', 1))
    current.chmod(0o400)
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP'


def test_checkpoint_missing_corrupt_unsafe_stale_are_notes(tmp_path):
    d, l, _, _ = create(tmp_path, segment_limit=1000, count=2)
    checkpoint = d / 'CHECKPOINT.json'
    for kind in ('missing', 'corrupt', 'unsafe', 'stale'):
        original = checkpoint.read_bytes()
        if kind == 'missing': checkpoint.unlink()
        elif kind == 'corrupt': checkpoint.write_bytes(b'{')
        elif kind == 'unsafe': checkpoint.chmod(0o644)
        else:
            obj = json.loads(original); obj['head_seq'] = 0
            obj.pop('state_sha256'); obj['state_sha256'] = ar._digest(obj)
            checkpoint.write_bytes(ar._encoded(obj))
        with ar.Registry(d, ledger=l) as r:
            assert r.integrity == 'OK'
            assert (kind == 'stale') == (not any('checkpoint' in n for n in r.notes))
        if kind == 'unsafe': checkpoint.chmod(0o600)
        with ar.Registry(d, ledger=l, writer=True) as r:
            assert r.integrity == 'OK'
        assert json.loads(checkpoint.read_bytes())['head_seq'] >= 0


@pytest.mark.parametrize('kind', ['missing', 'directory', 'fifo', 'malformed', 'duplicate'])
def test_ledger_unavailable_no_hang(tmp_path, kind):
    d, l, _, _ = create(tmp_path)
    if kind == 'missing': l.unlink()
    elif kind == 'directory': l.unlink(); l.mkdir()
    elif kind == 'fifo': l.unlink(); os.mkfifo(l)
    elif kind == 'malformed': l.write_bytes(b'{}\n')
    else:
        value = {'decision_id': 'same', 'approved_by': 'founder', 'kind': 'generation',
                 'generation_id': '1'*32, 'genesis_sha256': '2'*64,
                 'predecessor_generation_id': None, 'recorded_at': 'now'}
        l.write_bytes(ar._encoded(value) * 2)
    result = cli(d, l, 'view')
    assert result.returncode == 2 and 'LEDGER_UNAVAILABLE' in result.stderr


def test_generation_transition_and_predecessor_evidence(tmp_path):
    d, l, info, entries = create(tmp_path, segment_limit=1000, count=2)
    generation(l, info)
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'OK'
    successor = tmp_path / 'successor'
    with pytest.raises(ar.RegistryError):
        ar.Registry.init(successor, actor='founder', ledger=l, predecessor=d)
    # A verified gap permits a new generation without touching the predecessor.
    segments(d)[-1].chmod(0o644)
    before = fingerprint(d)
    next_info = ar.Registry.init(successor, actor='founder', ledger=l, predecessor=d)
    assert fingerprint(d) == before
    assert cli(successor, l, 'view').returncode == 2
    generation(l, next_info, predecessor=info['generation_id'], decision_id='successor-gen')
    with ar.Registry(successor, ledger=l) as r:
        assert r.integrity == 'OK' and not r.entries
        assert r.predecessor['generation_id'] == info['generation_id']
    assert cli(d, l, 'view').returncode == 2
    assert cli(successor, l, 'view').returncode == 0
    assert cli(successor, l, 'show', '--id', entries[0]['id']).returncode == 0


def test_anchors_all_checked_and_fresh_id_refused(tmp_path):
    d, l, info, _ = create(tmp_path)
    generation(l, info)
    with ar.Registry(d, ledger=l) as r: h = r.head()
    anchor(l, info, 0, info['genesis_sha256'], 'a0')
    anchor(l, info, h['seq'], h['sha256'], 'a1')
    with ar.Registry(d, ledger=l) as r: assert r.integrity == 'OK'
    other = tmp_path / 'other'
    ar.Registry.init(other, actor='founder', ledger=l)
    assert cli(other, l, 'view').returncode == 2
    # An anchor without a generation record is a malformed ledger.
    bad = tmp_path / 'bad-ledger'
    bad.write_bytes(ar._encoded({'decision_id': 'a', 'approved_by': 'founder',
        'kind': 'anchor', 'generation_id': info['generation_id'],
        'seq': 0, 'sha256': info['genesis_sha256'], 'recorded_at': 'now'}))
    assert cli(d, bad, 'view').returncode == 2


def test_hitl_scope_single_use_and_edited_ledger(tmp_path):
    d, l, info, entries = create(tmp_path, state='ACTIVE')
    entry = entries[0]
    for label, changes in [('generation', {'generation_id': 'f'*32, 'scope_generation_id': 'f'*32}),
                           ('campaign', {'campaign': 'other'}),
                           ('artifact', {'scope_artifact_id': 'other'}),
                           ('identity', {'scope_identity': {'dev': 1, 'ino': 2}}),
                           ('from', {'scope_from': 'EVIDENCE'}),
                           ('to', {'scope_to': 'ORPHANED'}),
                           ('founder', {'approved_by': 'other'})]:
        # Non-founder rows are malformed and refused by the ledger parser.
        if label == 'founder':
            bad = tmp_path / 'bad'; bad.write_bytes(b'')
            decision(bad, info['generation_id'], entry, 'ARCHIVE', label, **changes)
            assert cli(d, bad, 'view').returncode == 2
            continue
        decision(l, info['generation_id'], entry, 'ARCHIVE', label, **changes)
        with ar.Registry(d, ledger=l, writer=True) as r:
            with pytest.raises(ar.RegistryError):
                r.transition(entry['id'], 'ARCHIVE', 'reason', 'campaign-A', hitl=label, actor='tester')
            agree(r, d, l)
    decision(l, info['generation_id'], entry, 'ARCHIVE', 'good')
    with ar.Registry(d, ledger=l, writer=True) as r:
        r.transition(entry['id'], 'ARCHIVE', 'reason', 'campaign-A', hitl='good', actor='tester')
        agree(r, d, l)
        with pytest.raises(ar.RegistryError):
            r.transition(entry['id'], 'ORPHANED', 'reason', 'campaign-A', hitl='good', actor='tester')
        agree(r, d, l)
    with ar.Registry(d, ledger=l, writer=True) as r:
        with pytest.raises(ar.RegistryError):
            r.transition(entry['id'], 'ORPHANED', 'reason', 'campaign-A', hitl='good', actor='tester')
        agree(r, d, l)
    l.write_bytes(l.read_bytes().replace(b'"decision_id":"good"', b'"decision_id":"gone"'))
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP'


def test_writer_rechecks_ledger_and_cross_process_lock(tmp_path):
    d, l, info, _ = create(tmp_path)
    generation(l, info)
    with ar.Registry(d, ledger=l, writer=True) as r:
        blocked = cli(d, l, 'register', '--path', str(tmp_path / 'root-0'), '--kind', 'fixture',
                      '--campaign', 'campaign-A', '--capability', 'capability-A', '--actor', 'x')
        assert blocked.returncode == 2 and 'writer busy' in blocked.stderr
        agree(r, d, l)
        next_info = ar.Registry.init(tmp_path / 'other', actor='founder', ledger=l)
        generation(l, next_info, decision_id='next')
        p = tmp_path / 'another'; p.write_text('x')
        with pytest.raises(ar.GenerationNotAuthoritative):
            r.register(p, 'fixture', 'campaign-A', actor='tester')


def test_positional_seal_current_deleted_and_growth(tmp_path):
    d, l, _, _ = create(tmp_path, segment_limit=1000, count=3)
    segs = segments(d)
    segs[0].chmod(0o600)
    with ar.Registry(d, ledger=l) as r: assert r.integrity == 'GAP'
    segs[0].chmod(0o400)
    segs[-1].unlink()
    with ar.Registry(d, ledger=l) as r: assert r.integrity == 'GAP'
    assert ar.Registry._stable_snapshot((('ARTIFACTS-000001.jsonl', (1,2,5,3,3,0o600,1)),),
                                        (('ARTIFACTS-000001.jsonl', (1,2,8,4,4,0o600,1)),))


def test_retained_refusals_and_no_follow(tmp_path):
    d, l, _, entries = create(tmp_path, segment_limit=1000, count=2)
    with ar.Registry(d, ledger=l, writer=True) as r:
        with pytest.raises(ar.RegistryError):
            r.register(tmp_path / 'root-0', 'fixture', 'other', actor='tester')
        agree(r, d, l)
        with pytest.raises(ar.CampaignMismatch):
            r.transition(entries[0]['id'], 'ARCHIVE', 'x', 'other', actor='tester')
        agree(r, d, l)
        with pytest.raises(ar.RegistryError):
            r.measure('missing', 'campaign-A', actor='tester')
        agree(r, d, l)
    target = tmp_path / 'target'; target.write_text('unchanged')
    current = segments(d)[-1]
    target.write_bytes(current.read_bytes())
    target.chmod(0o600)
    current.rename(tmp_path / 'moved')
    current.symlink_to(target)
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP'
    before = target.read_bytes()
    new = tmp_path / 'new-artifact'; new.write_text('x')
    assert cli(d, l, 'register', '--path', str(new), '--kind', 'fixture',
               '--campaign', 'campaign-A', '--capability', 'capability-A', '--actor', 'x').returncode == 3
    assert target.read_bytes() == before


def test_append_failures_read_only_and_reopen(tmp_path, monkeypatch):
    d, l, _, entries = create(tmp_path)
    root = tmp_path / 'next'; root.write_text('x')
    original_write = ar.os.write
    with ar.Registry(d, ledger=l, writer=True) as r:
        def partial(fd, body):
            if body.startswith(b'{') and b'"event":"register"' in body:
                return original_write(fd, body[:10])
            return original_write(fd, body)
        with monkeypatch.context() as m:
            m.setattr(ar.os, 'write', partial)
            with pytest.raises(ar.RegistryError): r.register(root, 'fixture', 'campaign-A', actor='tester')
        assert r.read_only
        agree(r, d, l)
        with pytest.raises(ar.RegistryError): r.register(root, 'fixture', 'campaign-A', actor='tester')
        agree(r, d, l)
    with ar.Registry(d, ledger=l, writer=True) as r:
        r.register(root, 'fixture', 'campaign-A', actor='tester')
        agree(r, d, l)


def test_sync_failure_complete_line_consumes_decision(tmp_path, monkeypatch):
    d, l, info, entries = create(tmp_path, state='ACTIVE')
    decision(l, info['generation_id'], entries[0], 'ARCHIVE')
    original = ar._full_sync
    with ar.Registry(d, ledger=l, writer=True) as r:
        with monkeypatch.context() as m:
            m.setattr(ar, '_full_sync', lambda fd: (_ for _ in ()).throw(OSError('sync injected')))
            with pytest.raises(OSError):
                r.transition(entries[0]['id'], 'ARCHIVE', 'x', 'campaign-A', hitl='approval', actor='tester')
        assert r.read_only
        agree(r, d, l)
    with ar.Registry(d, ledger=l, writer=True) as r:
        assert r.show(id_=entries[0]['id'])['entry']['state'] == 'ARCHIVE'
        with pytest.raises(ar.RegistryError):
            r.transition(entries[0]['id'], 'ORPHANED', 'x', 'campaign-A', hitl='approval', actor='tester')
        agree(r, d, l)


def test_line_limit_footprint_and_guard(tmp_path):
    d, l, _, _ = create(tmp_path)
    with ar.Registry(d, ledger=l, writer=True, footprint_limit=100) as r:
        root = tmp_path / 'next'; root.write_text('x')
        with pytest.raises(ar.FootprintLimit): r.register(root, 'fixture', 'campaign-A', actor='tester')
        agree(r, d, l)
    source = Path(ar.__file__).read_text()
    tree = ast.parse(source)
    banned = {'unlink', 'remove', 'rmdir', 'rmtree', 'truncate', 'ftruncate', 'pwrite',
              'pwritev', 'writev', 'lchmod', 'chflags', 'lchflags', 'mknod', 'mkfifo'}
    assert not [node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute) and node.attr in banned]
    assert not [node for node in ast.walk(tree) if isinstance(node, ast.Import) and
                any(alias.name == 'mmap' for alias in node.names)]
    assert 'O_TRUNC' not in source

@pytest.mark.parametrize('failure', ['create', 'new_fchmod', 'new_segment_sync', 'directory_sync', 'fchmod', 'seal_sync',
                                    'checkpoint', 'append_write', 'append_sync'])
def test_rotation_failure_table_reopens_and_chains(tmp_path, monkeypatch, failure):
    d, l, _, _ = create(tmp_path, count=0)
    root = tmp_path / 'new'; root.write_text('x')
    before_head = ar.Registry(d, ledger=l).head()
    with ar.Registry(d, ledger=l, writer=True, segment_limit=1) as r:
        original_open, original_sync, original_chmod = ar.os.open, ar._full_sync, ar.os.fchmod
        original_derived, original_write = r._write_derived, ar.os.write
        fired = [False]
        def fail_open(name, flags, *args, **kwargs):
            if not fired[0] and name == 'ARTIFACTS-000002.jsonl':
                fired[0] = True; raise OSError('create injected')
            return original_open(name, flags, *args, **kwargs)
        def fail_sync(fd):
            mode = stat.S_IMODE(os.fstat(fd).st_mode)
            target = (failure == 'new_segment_sync' and mode == 0o600 and os.fstat(fd).st_size == 0
                      and os.fstat(fd).st_ino == os.stat('ARTIFACTS-000002.jsonl', dir_fd=r.fd).st_ino) or \
                     (failure == 'directory_sync' and stat.S_ISDIR(os.fstat(fd).st_mode)) or \
                     (failure == 'seal_sync' and mode == 0o400) or \
                     (failure == 'append_sync' and mode == 0o600 and os.fstat(fd).st_size > 0
                      and os.fstat(fd).st_ino == os.stat('ARTIFACTS-000002.jsonl', dir_fd=r.fd).st_ino)
            if target and not fired[0]:
                fired[0] = True; raise OSError('sync injected')
            return original_sync(fd)
        def fail_chmod(fd, mode):
            if ((failure == 'new_fchmod' and mode == 0o600) or
                    (failure == 'fchmod' and mode == 0o400)) and not fired[0]:
                fired[0] = True; raise OSError('chmod injected')
            return original_chmod(fd, mode)
        def fail_derived(name, value):
            if name == 'CHECKPOINT.json' and not fired[0]:
                fired[0] = True; raise OSError('checkpoint injected')
            return original_derived(name, value)
        def fail_write(fd, body):
            if b'"event":"register"' in body and not fired[0]:
                fired[0] = True; return original_write(fd, body[:11])
            return original_write(fd, body)
        with monkeypatch.context() as m:
            if failure == 'create': m.setattr(ar.os, 'open', fail_open)
            if failure in ('new_segment_sync', 'directory_sync', 'seal_sync', 'append_sync'): m.setattr(ar, '_full_sync', fail_sync)
            if failure in ('new_fchmod', 'fchmod'): m.setattr(ar.os, 'fchmod', fail_chmod)
            if failure == 'checkpoint': m.setattr(r, '_write_derived', fail_derived)
            if failure == 'append_write': m.setattr(ar.os, 'write', fail_write)
            if failure == 'checkpoint':
                r.register(root, 'fixture', 'campaign-A', actor='tester')
                assert not r.read_only
            else:
                with pytest.raises((OSError, ar.RegistryError)):
                    r.register(root, 'fixture', 'campaign-A', actor='tester')
                assert r.read_only
        assert fired[0], failure
        agree(r, d, l)
    with ar.Registry(d, ledger=l, writer=True, segment_limit=1) as r:
        if failure not in ('checkpoint', 'append_sync'):
            r.register(root, 'fixture', 'campaign-A', actor='tester')
        assert r.integrity == 'OK'
        assert r.head()['seq'] == before_head['seq'] + 1
        agree(r, d, l)


def test_two_failed_writes_and_nul_tail(tmp_path, monkeypatch):
    d, l, _, _ = create(tmp_path, count=0)
    root = tmp_path / 'new'; root.write_text('x')
    original_write = ar.os.write
    for number in range(2):
        with ar.Registry(d, ledger=l, writer=True) as r:
            with monkeypatch.context() as m:
                m.setattr(ar.os, 'write', lambda fd, body: original_write(fd, b'\0' if number else body[:7])
                          if b'"event":"register"' in body else original_write(fd, body))
                with pytest.raises(ar.RegistryError):
                    r.register(root, 'fixture', 'campaign-A', actor='tester')
            assert r.integrity == 'OK' and any('fragment' in n for n in r.notes)
            agree(r, d, l)
    with ar.Registry(d, ledger=l, writer=True) as r:
        r.register(root, 'fixture', 'campaign-A', actor='tester')
        assert r.integrity == 'OK'
        agree(r, d, l)
    assert len(segments(d)) == 3


def test_reader_during_rotation_is_ok_or_busy(tmp_path, monkeypatch):
    d, l, _, _ = create(tmp_path, count=0)
    root = tmp_path / 'new'; root.write_text('x')
    results = []
    errors = []
    import threading
    stop = threading.Event()
    def reader():
        while not stop.is_set():
            try:
                with ar.Registry(d, ledger=l) as r:
                    results.append(r.integrity)
            except ar.RegistryBusy:
                results.append('BUSY')
            except BaseException as exc:
                errors.append(exc)
                stop.set()
    thread = threading.Thread(target=reader)
    thread.start()
    try:
        with ar.Registry(d, ledger=l, writer=True, segment_limit=1) as r:
            r.register(root, 'fixture', 'campaign-A', actor='tester')
    finally:
        stop.set(); thread.join(timeout=5)
    assert results and set(results) <= {'OK', 'BUSY'}
    if errors:
        raise errors[0]


def test_read_line_limit_and_checkpoint_view_has_no_verdict(tmp_path):
    d, l, _, _ = create(tmp_path, segment_limit=1, count=1)
    view = json.loads((d / 'ARTIFACTS-VIEW.json').read_bytes())
    assert 'integrity' not in view and view['authority'] == 'non-authoritative snapshot'
    current = segments(d)[-1]
    with current.open('ab') as stream: stream.write(b'x' * ar.MAX_LINE + b'\n')
    with ar.Registry(d, ledger=l) as r: assert r.integrity == 'GAP'


def test_generation_record_predecessor_mismatch_is_malformed(tmp_path):
    d, l, info, _ = create(tmp_path)
    generation(l, info, predecessor='f'*32)
    assert cli(d, l, 'view').returncode == 2


def test_anchored_line_rewrite_without_recomputed_chain_is_detected(tmp_path):
    d, l, info, _ = create(tmp_path, segment_limit=1000, count=2)
    generation(l, info)
    with ar.Registry(d, ledger=l) as r: h = r.head()
    anchor(l, info, h['seq'], h['sha256'])
    target = segments(d)[-1]
    mutate_line(target, 0, lambda obj: obj['data']['entry'].__setitem__('state', 'ARCHIVE'))
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP'


def test_post_anchor_recomputed_chain_rewrite_is_documented_residual(tmp_path):
    d, l, info, _ = create(tmp_path, count=0)
    generation(l, info)
    anchor(l, info, 0, info['genesis_sha256'])
    with ar.Registry(d, ledger=l, writer=True) as r:
        for index in range(2):
            root = tmp_path / f'post-{index}'; root.write_text('x')
            r.register(root, 'fixture', 'campaign-A', actor='tester')
    segment = segments(d)[0]
    rows = segment.read_bytes().splitlines()
    first = json.loads(rows[1]); first['data']['entry']['state'] = 'ARCHIVE'
    rows[1] = ar._encoded(first)[:-1]
    second = json.loads(rows[2]); second['prev'] = hashlib.sha256(rows[1]).hexdigest()
    rows[2] = ar._encoded(second)[:-1]
    segment.write_bytes(b'\n'.join(rows) + b'\n')
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'OK'


def test_unreadable_ledger_and_empty_valid(tmp_path):
    d, l, _, _ = create(tmp_path)
    assert cli(d, l, 'view').returncode == 0
    l.chmod(0)
    try:
        result = cli(d, l, 'view')
        assert result.returncode == 2 and 'LEDGER_UNAVAILABLE' in result.stderr
    finally:
        l.chmod(0o600)


def test_old_generation_decision_cannot_enter_successor(tmp_path):
    d, l, info, entries = create(tmp_path, segment_limit=1000, count=2, state='ACTIVE')
    decision(l, info['generation_id'], entries[0], 'ARCHIVE', 'old')
    generation(l, info)
    # Supersession allows the successor, but no entry or decision transfers.
    next_d = tmp_path / 'next'
    segments(d)[-1].chmod(0o644)
    next_info = ar.Registry.init(next_d, actor='founder', ledger=l, predecessor=d)
    generation(l, next_info, predecessor=info['generation_id'], decision_id='next-gen')
    with ar.Registry(next_d, ledger=l, writer=True) as r:
        next_entry = r.register(tmp_path / 'root-0', 'fixture', 'campaign-A',
                                state='ACTIVE', actor='tester')
        with pytest.raises(ar.RegistryError):
            r.transition(next_entry['id'], 'ARCHIVE', 'x', 'campaign-A',
                         hitl='old', actor='tester')
        agree(r, next_d, l)


def test_actor_and_identity_drift_and_write_line_limit(tmp_path):
    d, l, _, entries = create(tmp_path)
    with ar.Registry(d, ledger=l, writer=True) as r:
        next_root = tmp_path / 'next'; next_root.write_text('x')
        with pytest.raises(ar.RegistryError):
            r.register(next_root, 'fixture', 'campaign-A', actor=' ')
        agree(r, d, l)
        with pytest.raises(ar.RegistryError):
            r.transition(entries[0]['id'], 'ARCHIVE', 'x' * ar.MAX_LINE,
                         'campaign-A', actor='tester')
        agree(r, d, l)
        original = tmp_path / 'root-0'
        original.rename(tmp_path / 'moved-original')
        original.write_text('changed identity')
        with pytest.raises(ar.RegistryError):
            r.measure(entries[0]['id'], 'campaign-A', actor='tester')
        agree(r, d, l)


def test_full_sync_fallback_only_for_supported_errno(tmp_path, monkeypatch):
    import errno
    path = tmp_path / 'sync-file'; path.write_bytes(b'x')
    fd = os.open(path, os.O_RDONLY)
    try:
        attempts = []
        with monkeypatch.context() as m:
            m.setattr(ar.fcntl, 'F_FULLFSYNC', 0x12345, raising=False)
            m.setattr(ar.fcntl, 'fcntl', lambda *_: (_ for _ in ()).throw(OSError(errno.EINVAL, 'unsupported')))
            m.setattr(ar.os, 'fsync', lambda _: attempts.append('fallback'))
            ar._full_sync(fd)
        assert attempts == ['fallback']
        with monkeypatch.context() as m:
            m.setattr(ar.fcntl, 'F_FULLFSYNC', 0x12345, raising=False)
            m.setattr(ar.fcntl, 'fcntl', lambda *_: (_ for _ in ()).throw(OSError(errno.EIO, 'I/O')))
            m.setattr(ar.os, 'fsync', lambda _: attempts.append('wrong'))
            with pytest.raises(OSError): ar._full_sync(fd)
        assert attempts == ['fallback']
    finally:
        os.close(fd)


def test_inspect_without_ledger_after_decision_has_no_authority(tmp_path):
    d, l, info, entries = create(tmp_path, state='ACTIVE')
    decision(l, info['generation_id'], entries[0], 'ARCHIVE')
    with ar.Registry(d, ledger=l, writer=True) as r:
        r.transition(entries[0]['id'], 'ARCHIVE', 'x', 'campaign-A', hitl='approval', actor='tester')
    before = fingerprint(d)
    result = cli(d, None, 'inspect')
    assert result.returncode == 0
    value = json.loads(result.stdout)
    assert value['forensic'] and not value['authoritative']
    assert value['anchors'] == 'not checked'
    assert value['authority'] == 'not checked'
    assert value['decisions'] == 'not checked'
    assert 'proposable' not in result.stdout
    assert fingerprint(d) == before


def test_writer_rechecks_new_anchor(tmp_path):
    d, l, info, _ = create(tmp_path)
    generation(l, info)
    with ar.Registry(d, ledger=l, writer=True) as r:
        anchor(l, info, r.head()['seq'], ar.ZERO)
        root = tmp_path / 'new'; root.write_text('x')
        with pytest.raises(ar.IntegrityGap):
            r.register(root, 'fixture', 'campaign-A', actor='tester')
        assert r.integrity == 'GAP'
        agree(r, d, l)


def write_guard_violations(source):
    tree = ast.parse(source)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    bad = []
    forbidden = {'unlink', 'remove', 'rmdir', 'removedirs', 'rmtree', 'move',
                 'truncate', 'ftruncate', 'pwrite', 'pwritev', 'writev', 'lchmod',
                 'chflags', 'lchflags', 'mknod', 'mkfifo', 'symlink', 'link',
                 'chown', 'utime', 'system', 'popen', 'touch', 'write_text', 'write_bytes'}
    banned_imports = {'shutil', 'subprocess', 'mmap', 'tempfile', 'io', 'importlib'}
    ctypes_calls = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'ctypes':
            parent = parents.get(node)
            while parent is not None and not isinstance(parent, ast.FunctionDef):
                parent = parents.get(parent)
            owner = parents.get(parent) if parent is not None else None
            top_level = isinstance(owner, ast.Module) or (isinstance(owner, ast.ClassDef) and
                         owner.name == 'Registry' and
                         isinstance(parents.get(owner), ast.Module))
            if parent is None or parent.name != 'init' or not top_level or node.attr not in {'CDLL', 'c_int', 'c_char_p', 'c_uint', 'get_errno'}:
                bad.append('ctypes')
            if node.attr == 'CDLL':
                ctypes_calls += 1
                call = parents.get(node)
                selected = parents.get(call)
                if (not isinstance(call, ast.Call) or len(call.args) != 1 or
                    not isinstance(call.args[0], ast.Constant) or call.args[0].value is not None or
                    not isinstance(selected, ast.Attribute) or selected.attr != 'renameatx_np'):
                    bad.append('ctypes')
        if isinstance(node, ast.Import):
            if any(alias.name.split('.')[0] in banned_imports for alias in node.names): bad.append('import')
            if any(alias.name == 'ctypes' and alias.asname is not None for alias in node.names):
                bad.append('ctypes')
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.module.split('.')[0] in banned_imports | {'ctypes'}: bad.append('import')
            if any(alias.name == '*' for alias in node.names): bad.append('star import')
        elif isinstance(node, ast.Attribute) and node.attr in forbidden:
            bad.append(node.attr)
        elif isinstance(node, ast.Attribute) and node.attr == 'renameatx_np':
            if not (isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Attribute) and
                    isinstance(node.value.func.value, ast.Name) and node.value.func.value.id == 'ctypes' and
                    node.value.func.attr == 'CDLL'):
                bad.append('renameatx_np')
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id == 'rename_exclusive':
                if len(node.args) != 5 or not isinstance(node.args[-1], ast.Constant) or node.args[-1].value != 0x4:
                    bad.append('RENAME_EXCL')
            if isinstance(func, ast.Attribute) and func.attr == 'renameatx_np':
                if len(node.args) != 5 or not isinstance(node.args[-1], ast.Constant) or node.args[-1].value != 0x4:
                    bad.append('RENAME_EXCL')
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == 'importlib':
                bad.append('importlib')
            if isinstance(func, ast.Name) and func.id in {'eval', 'exec', '__import__'}:
                bad.append(func.id)
            if isinstance(func, ast.Name) and func.id == 'getattr' and not (
                    len(node.args) == 3 and isinstance(node.args[0], ast.Name) and
                    node.args[0].id == 'fcntl' and isinstance(node.args[1], ast.Constant) and
                    node.args[1].value == 'F_FULLFSYNC'):
                bad.append('getattr')
            if isinstance(func, ast.Name) and func.id == 'open':
                modes = [node.args[1]] if len(node.args) > 1 else []
                modes += [kw.value for kw in node.keywords if kw.arg == 'mode']
                if not modes or any(not isinstance(m, ast.Constant) or m.value not in ('r', 'rb') for m in modes):
                    bad.append('open')
            if isinstance(func, ast.Attribute) and func.attr in {'rename', 'replace', 'mkdir'}:
                # Only init's atomic directory rename and derived-file replace are permitted.
                parent = parents.get(node)
                while parent is not None and not isinstance(parent, ast.FunctionDef):
                    parent = parents.get(parent)
                if parent is None or parent.name not in ({'init'} if func.attr in {'rename', 'mkdir'} else {'_write_derived'}):
                    bad.append(func.attr)
            if isinstance(func, ast.Attribute) and func.attr == 'open' and not (
                    isinstance(func.value, ast.Name) and func.value.id == 'os'):
                bad.append('open method')
            if isinstance(func, ast.Attribute) and func.attr == 'open' and isinstance(func.value, ast.Name) and func.value.id == 'os':
                flags = node.args[1] if len(node.args) > 1 else next((kw.value for kw in node.keywords if kw.arg == 'flags'), None)
                names = {n.attr for n in ast.walk(flags) if isinstance(n, ast.Attribute)} if flags else set()
                if 'O_TRUNC' in names or ('O_RDWR' in names and (not node.args or not isinstance(node.args[0], ast.Constant) or node.args[0].value != 'ARTIFACTS.lock')):
                    bad.append('os.open flags')
    if ctypes_calls > 1:
        bad.append('ctypes')
    return bad


@pytest.mark.parametrize('snippet', ["os.unlink('x')", "os.pwrite(3,b'x',0)",
    "os.writev(3,[b'x'])", "os.mknod('x')", "import mmap", "import subprocess",
    "open('x','w')", "os.open('x',os.O_RDWR)", "os.open('x',os.O_TRUNC)",
    "os.replace('a','b')", "os.rename('a','b')", "os.mkdir('x')"])
def test_write_guard_kills_forbidden_forms(snippet):
    assert write_guard_violations(snippet), snippet


def test_write_guard_passes_registry_source():
    assert write_guard_violations(Path(ar.__file__).read_text()) == []


def test_write_guard_restricts_ctypes_to_init():
    assert write_guard_violations('def outside():\n    ctypes.CDLL(None)\n')
    assert write_guard_violations('def init():\n    ctypes.memmove(1, 2, 3)\n')
    assert write_guard_violations('from ctypes import CDLL\n')
    assert write_guard_violations('import ctypes as c\nc.CDLL(None)\n')
    assert write_guard_violations('def init():\n    ctypes.CDLL(None)\n    ctypes.CDLL(None)\n')
    assert not write_guard_violations('def init():\n    ctypes.CDLL(None).renameatx_np\n')
    for snippet in (
        'def init():\n    lib = ctypes.CDLL(None)\n    lib.unlinkat\n',
        'def init():\n    ctypes.CDLL(None).unlinkat\n',
        'def init():\n    rename_exclusive(1, b"a", 1, b"b", 0x1)\n',
        'def init():\n    ctypes.CDLL(None).renameatx_np(0, b"a", 0, b"b", 0x2)\n',
        'import importlib\ndef init():\n    importlib.import_module("ctypes")\n',
        'def init():\n    ctypes.CDLL(None)\n',
        'def outer():\n    def init():\n        ctypes.CDLL(None).renameatx_np\n',
        'class Outer:\n    def method(self):\n        def init():\n            ctypes.CDLL(None).renameatx_np\n',
        'class X:\n    def init(self):\n        ctypes.CDLL(None).renameatx_np\n',
    ):
        assert write_guard_violations(snippet), snippet


def test_init_keeps_and_reports_crash_temp(tmp_path):
    ledger = tmp_path / 'ledger'; ledger.write_bytes(b'')
    stale = tmp_path / 'registry.init-crash'
    stale.mkdir()
    (stale / 'evidence').write_text('keep')
    result = ar.Registry.init(tmp_path / 'registry', actor='founder', ledger=ledger)
    assert stale.joinpath('evidence').read_text() == 'keep'
    assert any('registry.init-crash' in note for note in result['notes'])


def test_head_writer_activity_and_ledger_required(tmp_path):
    d, l, _, _ = create(tmp_path)
    with ar.Registry(d, ledger=l) as r:
        assert r.head()['writer_active'] is False
    with ar.Registry(d, ledger=l, writer=True) as r:
        with ar.Registry(d, ledger=l) as reader:
            assert reader.head()['writer_active'] is True
    assert cli(d, None, 'head').returncode == 2


def test_superseded_predecessor_diagnostics(tmp_path):
    d, l, info, _ = create(tmp_path)
    generation(l, info)
    other = tmp_path / 'other'
    other_info = ar.Registry.init(other, actor='founder', ledger=l)
    generation(l, other_info, decision_id='other-gen')
    before = fingerprint(d)
    next_info = ar.Registry.init(tmp_path / 'successor', actor='founder',
                                 ledger=l, predecessor=d)
    assert fingerprint(d) == before
    generation(l, next_info, predecessor=info['generation_id'], decision_id='successor-gen')
    with ar.Registry(tmp_path / 'successor', ledger=l) as r:
        assert r.predecessor['reasons'] == ['GENERATION_NOT_AUTHORITATIVE']
        assert not r.entries


@pytest.mark.parametrize('damage', ['mode', 'hardlink', 'missing', 'bit'])
def test_segment_one_damage_is_gap_and_successor_allowed(tmp_path, damage):
    d, l, info, entries = create(tmp_path, segment_limit=1 if damage == 'missing' else ar.DEFAULT_SEGMENT_LIMIT)
    first = segments(d)[0]
    if damage == 'mode': first.chmod(0o644)
    elif damage == 'hardlink': os.link(first, tmp_path / 'linked')
    elif damage == 'missing':
        first.unlink()
    else:
        body = first.read_bytes()
        first.write_bytes(body.replace(b'"actor":"founder"', b'"actor":"fouNder"', 1))
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP'
        assert r.inspect()['reasons']
        assert not r.proposable(entries[0]['id'])
    assert cli(d, l, 'view').returncode == 3
    assert cli(d, None, 'inspect').returncode == 3
    assert cli(d, l, 'register', '--path', str(tmp_path / 'root-0'), '--kind', 'fixture',
               '--campaign', 'campaign-A', '--capability', 'cap', '--actor', 'tester').returncode == 3
    successor = tmp_path / 'successor'
    ar.Registry.init(successor, actor='founder', ledger=l, predecessor=d)
    genesis = json.loads(segments(successor)[0].read_bytes().splitlines()[0])
    assert genesis['data']['predecessor']['generation_id'] == info['generation_id']


@pytest.mark.parametrize('damage', ['mode', 'hardlink', 'bit_parseable',
    'bit_unparseable', 'truncate_empty', 'missing_multi'])
def test_recorded_generation_segment_one_damage_matrix(tmp_path, damage):
    d, l, info, _ = create(tmp_path, count=2, segment_limit=1 if damage == 'missing_multi' else 4000000)
    generation(l, info)
    first = segments(d)[0]
    if damage == 'mode':
        first.chmod(0o644)
    elif damage == 'hardlink':
        os.link(first, tmp_path / 'hardlink')
    elif damage == 'missing_multi':
        first.unlink()
    else:
        body = first.read_bytes()
        if damage == 'bit_parseable':
            body = body.replace(b'"actor":"founder"', b'"actor":"fouNder"', 1)
        elif damage == 'bit_unparseable':
            body = b'#' + body[1:]
        else:
            body = b''
        first.write_bytes(body)
    before = fingerprint(d)
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP' and r.inspect()['reasons']
    assert cli(d, l, 'view').returncode == 3
    assert cli(d, None, 'inspect').returncode == 3
    assert cli(d, l, 'register', '--path', str(tmp_path / 'new'), '--kind', 'fixture',
               '--campaign', 'campaign-A', '--capability', 'cap', '--actor', 'tester').returncode == 3
    assert fingerprint(d) == before
    successor = ar.Registry.init(tmp_path / 'successor', actor='founder', ledger=l, predecessor=d)
    assert successor['predecessor_generation_id'] == (info['generation_id'] if damage !=
        'truncate_empty' else '0' * 32)


def test_damaged_genesis_identity_and_authority_scenarios(tmp_path):
    for kind in ('deleted', 'flipped'):
        root = tmp_path / kind
        root.mkdir()
        d, l, info, _ = create(root, count=3, segment_limit=1000)
        generation(l, info)
        first = segments(d)[0]
        if kind == 'deleted':
            first.unlink()
        else:
            first.chmod(0o600)
            body = bytearray(first.read_bytes()); body[5] ^= 1
            first.write_bytes(body); first.chmod(0o400)
        assert cli(d, l, 'view').returncode == 3
        assert cli(d, None, 'inspect').returncode == 3
        ar.Registry.init(root / 'successor', actor='founder', ledger=l, predecessor=d)


def test_only_segment_deleted_is_gap_with_unknown_identity(tmp_path):
    d, l, info, _ = create(tmp_path, count=0)
    generation(l, info)
    segments(d)[0].unlink()
    assert cli(d, l, 'view').returncode == 3
    assert cli(d, None, 'inspect').returncode == 3
    successor = ar.Registry.init(tmp_path / 'successor', actor='founder', ledger=l, predecessor=d)
    assert successor['predecessor_generation_id'] == '0' * 32


def test_damaged_directory_identity_never_comes_from_ledger(tmp_path):
    d, l, old, _ = create(tmp_path, count=2, segment_limit=1)
    generation(l, old)
    a = tmp_path / 'A'
    # Give the old directory a verified gap so the founder may create A.
    first = segments(d)[0]; last = segments(d)[-1]; last.chmod(0o644)
    newest = ar.Registry.init(a, actor='founder', ledger=l, predecessor=d)
    generation(l, newest, predecessor=old['generation_id'], decision_id='A-gen')
    first.chmod(0o600)
    body = first.read_bytes(); first.write_bytes(b'#' + body[1:])
    first.chmod(0o400)
    with ar.Registry(d, ledger=l, forensic=True) as damaged:
        assert damaged.inspect()['generation_id'] == old['generation_id']
    assert cli(d, l, 'view').returncode == 2
    successor = ar.Registry.init(tmp_path / 'C', actor='founder', ledger=l, predecessor=d)
    assert successor['predecessor_generation_id'] == old['generation_id']
    with ar.Registry(a, ledger=l) as healthy:
        assert healthy.integrity == 'OK'


def test_identity_search_uses_line_two_and_unknown_is_zero(tmp_path):
    d, l, info, _ = create(tmp_path, count=1)
    first = segments(d)[0]
    body = first.read_bytes(); first.write_bytes(b'#' + body[1:])
    with ar.Registry(d, forensic=True) as r:
        assert r.generation_id == info['generation_id']
    other = tmp_path / 'unknown'; other.mkdir()
    ledger = tmp_path / 'empty-ledger'; ledger.write_bytes(b'')
    unknown = ar.Registry.init(other / 'registry', actor='founder', ledger=ledger)
    bad = other / 'registry' / 'ARTIFACTS-000001.jsonl'
    bad.write_bytes(b'#' + bad.read_bytes()[1:])
    generation(ledger, unknown)
    with ar.Registry(other / 'registry', ledger=ledger, forensic=True) as r:
        assert r.generation_id == '0' * 32
        assert 'generation identity unknown' in ' '.join(r.notes + r.integrity_reasons)
        assert r.integrity == 'GAP'
    successor = ar.Registry.init(other / 'successor', actor='founder', ledger=ledger,
                                 predecessor=other / 'registry')
    assert successor['predecessor_generation_id'] == '0' * 32
    generation(ledger, successor, predecessor='0' * 32, decision_id='successor-gen')
    with ar.Registry(other / 'successor', ledger=ledger) as r:
        assert r.integrity == 'OK'


@pytest.mark.parametrize('damage', ['gap', 'superseded', 'anchor'])
def test_forensic_instance_never_authorizes_entries(tmp_path, damage):
    d, l, info, entries = create(tmp_path)
    if damage == 'gap': segments(d)[0].chmod(0o644)
    elif damage == 'superseded':
        generation(l, info)
        other = ar.Registry.init(tmp_path / 'other', actor='founder', ledger=l)
        generation(l, other, decision_id='other')
    else:
        generation(l, info)
        anchor(l, info, 0, ar.ZERO)
    for kwargs in ({'forensic': True}, {'forensic': True, 'ledger': l}):
        with ar.Registry(d, **kwargs) as r:
            assert not r.proposable(entries[0]['id'])
            assert not r.entries
            for method in (r.view, r.head, lambda: r.entry(entries[0]['id']),
                           lambda: r.show(id_=entries[0]['id'])):
                with pytest.raises(ar.RegistryError, match='FORENSIC_ONLY'):
                    method()
            assert r.inspect()['forensic']


def test_forensic_writer_flag_still_cannot_write(tmp_path):
    d, l, _, _ = create(tmp_path, count=0)
    (d / 'CHECKPOINT.json').unlink()
    before = fingerprint(d)
    root = tmp_path / 'next'; root.write_text('x')
    with ar.Registry(d, ledger=l, writer=True, forensic=True) as r:
        assert r.read_only
        with pytest.raises(ar.RegistryError, match='read-only'):
            r.register(root, 'fixture', 'campaign-A', actor='tester')
    assert fingerprint(d) == before


def test_older_anchor_mismatch_and_genesis_sha_are_checked(tmp_path):
    d, l, info, _ = create(tmp_path)
    generation(l, info)
    anchor(l, info, 0, ar.ZERO, decision_id='older')
    with ar.Registry(d, ledger=l) as r: head = r.head()
    anchor(l, info, head['seq'], head['sha256'], decision_id='newer')
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP'
        assert any('older' in reason for reason in r.integrity_reasons)
    l.write_bytes(b'')
    generation(l, {**info, 'genesis_sha256': ar.ZERO})
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP'
        assert any('genesis hash mismatch' in reason for reason in r.integrity_reasons)


def test_bootstrap_successor_requires_generation_and_predecessor_copy(tmp_path):
    d, l, info, _ = create(tmp_path)
    segments(d)[0].chmod(0o644)
    successor = tmp_path / 'successor'
    next_info = ar.Registry.init(successor, actor='founder', ledger=l, predecessor=d)
    with pytest.raises(ar.GenerationNotAuthoritative):
        ar.Registry(successor, ledger=l)
    generation(l, next_info, predecessor=next_info['predecessor_generation_id'])
    with ar.Registry(successor, ledger=l) as r:
        first = r.predecessor
        first['reasons'].append('caller mutation')
        assert 'caller mutation' not in r.predecessor['reasons']
        assert 'caller mutation' not in r.view()['integrity']['predecessor']['reasons']


@pytest.mark.parametrize('path_kind', ['equal', 'inside'])
def test_successor_path_must_be_outside_predecessor(tmp_path, path_kind):
    d, l, _, _ = create(tmp_path)
    segments(d)[0].chmod(0o644)
    target = d if path_kind == 'equal' else d / 'child'
    with pytest.raises(ar.RegistryError):
        ar.Registry.init(target, actor='founder', ledger=l, predecessor=d)
    assert not (d / 'child').exists()


def test_successor_rejects_case_insensitive_predecessor_alias(tmp_path):
    d, l, _, _ = create(tmp_path)
    segments(d)[0].chmod(0o644)
    alias = d.with_name(d.name.upper())
    if not alias.exists():
        pytest.skip('filesystem does not resolve case-insensitive aliases')
    assert os.stat(alias).st_ino == os.stat(d).st_ino
    before = fingerprint(d)
    with pytest.raises(ar.RegistryError, match='outside predecessor'):
        ar.Registry.init(alias / 'successor', actor='founder', ledger=l, predecessor=d)
    assert fingerprint(d) == before


def test_init_exclusive_rename_refuses_racing_target(tmp_path, monkeypatch):
    ledger = tmp_path / 'ledger'; ledger.write_bytes(b'')
    target = tmp_path / 'registry'
    original = ar._full_sync
    created = [False]
    def race(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode) and not created[0]:
            created[0] = True
            target.mkdir(mode=0o700)
            (target / 'owner').write_text('other')
        return original(fd)
    with monkeypatch.context() as m:
        m.setattr(ar, '_full_sync', race)
        with pytest.raises(ar.RegistryError, match='already exists') as error:
            ar.Registry.init(target, actor='founder', ledger=ledger)
    assert created[0]
    assert (target / 'owner').read_text() == 'other'
    retained = list(tmp_path.glob('registry.init-*'))
    assert len(retained) == 1
    assert str(retained[0]) in str(error.value)
    assert error.value.__cause__ is None


def test_consumed_decision_reformatted_is_gap(tmp_path):
    d, l, info, entries = create(tmp_path, state='ACTIVE')
    decision(l, info['generation_id'], entries[0], 'ARCHIVE')
    with ar.Registry(d, ledger=l, writer=True) as r:
        r.transition(entries[0]['id'], 'ARCHIVE', 'approved', 'campaign-A',
                     hitl='approval', actor='tester')
    record = json.loads(l.read_bytes())
    l.write_text(json.dumps(record, separators=(', ', ': ')) + '\n')
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP'
        assert any('decision mismatch' in x for x in r.integrity_reasons)
        assert 'noncanonical own-generation decision: approval' in r.integrity_reasons
    assert cli(d, l, 'view').returncode == 3


def test_reformatted_consumed_decision_allows_init_and_other_generation(tmp_path):
    d, l, info, entries = create(tmp_path, state='ACTIVE')
    generation(l, info)
    decision(l, info['generation_id'], entries[0], 'ARCHIVE')
    with ar.Registry(d, ledger=l, writer=True) as r:
        r.transition(entries[0]['id'], 'ARCHIVE', 'approved', 'campaign-A',
                     hitl='approval', actor='tester')
    rows = l.read_bytes().splitlines()
    rows[1] = json.dumps(json.loads(rows[1]), separators=(', ', ': ')).encode()
    l.write_bytes(b'\n'.join(rows) + b'\n')
    assert cli(d, l, 'view').returncode == 3
    successor = ar.Registry.init(tmp_path / 'successor', actor='founder', ledger=l, predecessor=d)
    assert successor['predecessor_generation_id'] == info['generation_id']
    fresh = ar.Registry.init(tmp_path / 'fresh', actor='founder', ledger=l)
    generation(l, fresh, decision_id='fresh-gen')
    with ar.Registry(tmp_path / 'fresh', ledger=l) as r:
        assert r.integrity == 'OK'
        assert any('another generation ignored' in note for note in r.notes)


@pytest.mark.parametrize('kind', ['anchor', 'generation'])
def test_noncanonical_old_generation_records_do_not_affect_newest(tmp_path, kind):
    d, l, old, _ = create(tmp_path, count=2, segment_limit=1)
    generation(l, old)
    if kind == 'anchor': anchor(l, old, 0, old['genesis_sha256'])
    segments(d)[-1].chmod(0o644)
    successor = ar.Registry.init(tmp_path / 'successor', actor='founder', ledger=l, predecessor=d)
    generation(l, successor, predecessor=old['generation_id'], decision_id='successor-gen')
    rows = l.read_bytes().splitlines()
    index = 1 if kind == 'anchor' else 0
    rows[index] = json.dumps(json.loads(rows[index]), separators=(', ', ': ')).encode()
    l.write_bytes(b'\n'.join(rows) + b'\n')
    with ar.Registry(tmp_path / 'successor', ledger=l) as r:
        assert r.integrity == 'OK'
        assert any('another generation ignored' in note for note in r.notes)


def test_unconsumed_noncanonical_own_decision_is_refused(tmp_path):
    d, l, info, entries = create(tmp_path)
    decision(l, info['generation_id'], entries[0], 'ARCHIVE')
    l.write_text(json.dumps(json.loads(l.read_bytes()), separators=(', ', ': ')) + '\n')
    result = cli(d, l, 'view')
    assert result.returncode == 2
    assert 'noncanonical unconsumed decision' in result.stderr


def test_decision_reference_after_first_gap_is_still_checked(tmp_path):
    d, l, info, entries = create(tmp_path, state='ACTIVE')
    decision(l, info['generation_id'], entries[0], 'ARCHIVE')
    with ar.Registry(d, ledger=l, writer=True) as r:
        r.transition(entries[0]['id'], 'ARCHIVE', 'approved', 'campaign-A',
                     hitl='approval', actor='tester')
    first = segments(d)[0]
    first.write_bytes(first.read_bytes().replace(b'"actor":"founder"', b'"actor":"fouNder"', 1))
    l.write_text(json.dumps(json.loads(l.read_bytes()), separators=(', ', ': ')) + '\n')
    assert cli(d, l, 'view').returncode == 3


@pytest.mark.parametrize('checkpoint_damage', ['missing', 'corrupt'])
def test_gap_writer_with_bad_checkpoint_writes_nothing(tmp_path, checkpoint_damage):
    d, l, _, _ = create(tmp_path)
    segments(d)[0].chmod(0o644)
    checkpoint = d / 'CHECKPOINT.json'
    if checkpoint_damage == 'missing': checkpoint.unlink()
    else: checkpoint.write_bytes(b'not json\n')
    before = fingerprint(d)
    with ar.Registry(d, ledger=l, writer=True) as r:
        assert r.integrity == 'GAP' and r.read_only
    assert fingerprint(d) == before


def test_forensic_healthy_ledger_open_has_no_entries(tmp_path):
    d, l, _, entries = create(tmp_path)
    with ar.Registry(d, ledger=l, forensic=True) as r:
        assert r.integrity == 'OK'
        assert r.entries == {}
        assert not r.proposable(entries[0]['id'])


def test_init_refuses_unavailable_exclusive_rename_before_writing(tmp_path, monkeypatch, capsys):
    l = tmp_path / 'ledger'; l.write_bytes(b'')
    class NoRename:
        def __init__(self, *args, **kwargs): pass
    monkeypatch.setattr(ar.ctypes, 'CDLL', NoRename)
    assert ar._cli(['init', '--registry', str(tmp_path / 'target'),
                    '--hitl-ledger', str(l), '--actor', 'founder']) == 2
    captured = capsys.readouterr()
    assert 'UNSUPPORTED_PLATFORM' in captured.err and 'Traceback' not in captured.err
    with pytest.raises(ar.RegistryError, match='UNSUPPORTED_PLATFORM'):
        ar.Registry.init(tmp_path / 'target', actor='founder', ledger=l)
    assert not (tmp_path / 'target').exists()
    assert not list(tmp_path.glob('target.init-*'))


def test_init_prints_founder_record_fields(tmp_path):
    l = tmp_path / 'ledger'; l.write_bytes(b'')
    result = cli(tmp_path / 'target', l, 'init', '--actor', 'founder')
    assert result.returncode == 0
    info = json.loads(result.stdout)
    assert set(('generation_id', 'genesis_sha256', 'predecessor_generation_id')) <= set(info)
    assert info['predecessor_generation_id'] is None


@pytest.mark.parametrize('fault', ['newest_generation', 'own_decision', 'own_anchor'])
def test_failed_ledger_refresh_permanently_refuses_writer(tmp_path, fault):
    d, l, info, entries = create(tmp_path)
    generation(l, info)
    extra = tmp_path / 'extra'; extra.write_text('extra')
    with ar.Registry(d, ledger=l, writer=True) as writer:
        if fault == 'newest_generation':
            successor = ar.Registry.init(tmp_path / 'successor', actor='founder', ledger=l)
            generation(l, successor, decision_id='successor')
        elif fault == 'own_decision':
            decision(l, info['generation_id'], entries[0], 'ARCHIVE')
        else:
            anchor(l, info, 0, ar.ZERO)
        reformat_ledger_line(l)
        before = fingerprint(d)
        for _ in range(2):
            with pytest.raises(ar.RegistryError):
                writer.register(extra, 'fixture', 'campaign-A', actor='tester')
            assert writer.read_only
            assert fingerprint(d) == before


@pytest.mark.parametrize('unsafe', ['mode', 'hardlink'])
def test_unsafe_segment_keeps_identity_for_superseded_predecessor(tmp_path, unsafe):
    d, l, info, _ = create(tmp_path)
    generation(l, info)
    successor = ar.Registry.init(tmp_path / 'other', actor='founder', ledger=l)
    generation(l, successor, decision_id='other-generation')
    if unsafe == 'mode':
        segments(d)[0].chmod(0o644)
    else:
        os.link(segments(d)[0], tmp_path / 'linked-segment')
    with ar.Registry(d, ledger=l, forensic=True) as old:
        assert old.integrity == 'GAP'
        assert old.generation_id == info['generation_id']
        assert old._authority_error == 'GENERATION_NOT_AUTHORITATIVE'
    result = cli(d, l, 'view')
    assert result.returncode == 2 and 'GENERATION_NOT_AUTHORITATIVE' in result.stderr
    recovered = ar.Registry.init(tmp_path / 'recovered', actor='founder', ledger=l, predecessor=d)
    assert recovered['predecessor_generation_id'] == info['generation_id']


@pytest.mark.parametrize('change', ['created_at', 'campaign', 'fresh_id'])
def test_recorded_genesis_corruption_is_gap_and_fresh_identity_is_refused(tmp_path, change):
    d, l, info, _ = create(tmp_path)
    generation(l, info)
    if change == 'created_at':
        mutate_line(segments(d)[0], 0, lambda row: row['data'].__setitem__(
            'created_at', '3' + row['data']['created_at'][1:]))
    elif change == 'campaign':
        mutate_line(segments(d)[0], 0, lambda row: row.__setitem__('campaign', 'systen'))
    else:
        mutate_line(segments(d)[0], 0, lambda row: (row.__setitem__('generation_id', 'f' * 32),
                    row['data'].__setitem__('generation_id', 'f' * 32)))
    result = cli(d, l, 'view')
    if change == 'fresh_id':
        assert result.returncode == 2 and 'GENERATION_NOT_AUTHORITATIVE' in result.stderr
    else:
        assert result.returncode == 3 and '"state": "GAP"' in result.stdout


@pytest.mark.parametrize('damage', ['unsafe', 'damaged', 'deleted'])
def test_gap_with_noncanonical_own_decision_permits_successor(tmp_path, damage):
    d, l, info, entries = create(tmp_path, state='ACTIVE')
    generation(l, info)
    decision(l, info['generation_id'], entries[0], 'ARCHIVE')
    with ar.Registry(d, ledger=l, writer=True, segment_limit=1) as writer:
        writer.transition(entries[0]['id'], 'ARCHIVE', 'approved', 'campaign-A',
                          hitl='approval', actor='tester')
    more = tmp_path / 'more'; more.write_text('more')
    with ar.Registry(d, ledger=l, writer=True, segment_limit=1) as writer:
        writer.register(more, 'fixture', 'campaign-A', actor='tester')
    consuming = next(seg for seg in segments(d) if b'"hitl":"approval"' in seg.read_bytes())
    if damage == 'unsafe':
        consuming.chmod(0o644)
    elif damage == 'damaged':
        consuming.chmod(0o600)
        consuming.write_bytes(consuming.read_bytes().replace(b'"hitl":"approval"',
                                                        b'"hitl":#approval"', 1))
    else:
        consuming.unlink()
    reformat_ledger_line(l)
    with ar.Registry(d, ledger=l, forensic=True) as old:
        assert old.integrity == 'GAP'
        assert any('noncanonical own-generation decision' in x for x in old.integrity_reasons)
    assert cli(d, l, 'view').returncode == 3
    successor = ar.Registry.init(tmp_path / 'successor', actor='founder', ledger=l, predecessor=d)
    assert successor['predecessor_generation_id'] == info['generation_id']


@pytest.mark.parametrize('decision_fault', ['missing', 'mismatched'])
def test_decision_after_existing_gap_adds_mismatch_reason(tmp_path, decision_fault):
    d, l, info, entries = create(tmp_path, state='ACTIVE')
    generation(l, info)
    decision(l, info['generation_id'], entries[0], 'ARCHIVE')
    with ar.Registry(d, ledger=l, writer=True, segment_limit=1) as writer:
        writer.transition(entries[0]['id'], 'ARCHIVE', 'approved', 'campaign-A',
                          hitl='approval', actor='tester')
    segments(d)[0].chmod(0o644)
    records = [json.loads(raw) for raw in l.read_bytes().splitlines()]
    if decision_fault == 'missing':
        records = records[:1]
    else:
        records[1]['scope']['to'] = 'ORPHANED'
    l.write_bytes(b''.join(ar._encoded(record) for record in records))
    with ar.Registry(d, ledger=l, forensic=True) as old:
        assert old.integrity == 'GAP'
        assert any('ledger decision mismatch after gap' in x for x in old.integrity_reasons)
    assert cli(d, l, 'view').returncode == 3


def test_own_anchor_and_newest_generation_require_canonical_lines(tmp_path):
    d, l, info, _ = create(tmp_path)
    generation(l, info)
    anchor(l, info, 0, info['genesis_sha256'])
    reformat_ledger_line(l)
    assert cli(d, l, 'view').returncode == 2
    l.write_bytes(b'')
    generation(l, info)
    other = ar.Registry.init(tmp_path / 'other', actor='founder', ledger=l)
    generation(l, other, decision_id='newest')
    reformat_ledger_line(l)
    result = cli(d, l, 'view')
    assert result.returncode == 2 and 'LEDGER_UNAVAILABLE' in result.stderr


def test_unknown_identity_note_and_existing_target_leaves_no_init_temp(tmp_path):
    d, l, _, _ = create(tmp_path)
    segments(d)[0].write_bytes(b'damaged\n')
    with ar.Registry(d, ledger=l, forensic=True) as old:
        assert old.generation_id == '0' * 32
        assert 'generation identity unknown' in old.notes
    target = tmp_path / 'existing'; target.mkdir()
    with pytest.raises(ar.RegistryError, match='already exists'):
        ar.Registry.init(target, actor='founder', ledger=l)
    assert not list(tmp_path.glob('existing.init-*'))


@pytest.mark.parametrize('code', [errno.ENOTSUP, errno.EINVAL])
def test_unsupported_exclusive_rename_reports_retained_temp(tmp_path, monkeypatch, code):
    l = tmp_path / 'ledger'; l.write_bytes(b'')
    class RefuseRename:
        def __call__(self, *args):
            ar.ctypes.set_errno(code)
            return -1
    class Library:
        renameatx_np = RefuseRename()
    with monkeypatch.context() as patch:
        patch.setattr(ar.ctypes, 'CDLL', lambda *args, **kwargs: Library())
        with pytest.raises(ar.RegistryError, match='UNSUPPORTED_PLATFORM') as error:
            ar.Registry.init(tmp_path / 'target', actor='founder', ledger=l)
    retained = list(tmp_path.glob('target.init-*'))
    assert len(retained) == 1 and str(retained[0]) in str(error.value)
    assert not (tmp_path / 'target').exists()


def test_init_sync_failure_names_retained_temp(tmp_path, monkeypatch):
    l = tmp_path / 'ledger'; l.write_bytes(b'')
    with monkeypatch.context() as patch:
        patch.setattr(ar, '_full_sync', lambda fd: (_ for _ in ()).throw(OSError('sync refused')))
        with pytest.raises(ar.RegistryError, match='sync refused') as error:
            ar.Registry.init(tmp_path / 'target', actor='founder', ledger=l)
    retained = list(tmp_path.glob('target.init-*'))
    assert len(retained) == 1 and str(retained[0]) in str(error.value)


@pytest.mark.parametrize('state', ['ACTIVE', 'EVIDENCE'])
def test_transition_from_protected_state_requires_founder_decision(tmp_path, state):
    d, l, _, entries = create(tmp_path, state=state)
    with ar.Registry(d, ledger=l, writer=True) as r:
        with pytest.raises(ar.MissingHITL):
            r.transition(entries[0]['id'], 'ARCHIVE', 'x', 'campaign-A', actor='tester')
        agree(r, d, l)


def test_decision_record_sha_is_checked_at_fold(tmp_path):
    d, l, info, entries = create(tmp_path, state='ACTIVE')
    decision(l, info['generation_id'], entries[0], 'ARCHIVE')
    with ar.Registry(d, ledger=l, writer=True) as r:
        r.transition(entries[0]['id'], 'ARCHIVE', 'x', 'campaign-A',
                     hitl='approval', actor='tester')
    mutate_line(segments(d)[0], 2,
                lambda event: event['data'].__setitem__('hitl_sha256', ar.ZERO))
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP'
        assert any('decision mismatch' in x for x in r.integrity_reasons)


@pytest.mark.parametrize('where', ['segment', 'ledger', 'checkpoint'])
def test_recursive_json_is_named_refusal_or_gap(tmp_path, where):
    d, l, _, _ = create(tmp_path)
    deep = b'[' * 200000 + b'\n'
    if where == 'segment':
        with segments(d)[0].open('ab') as stream: stream.write(deep)
    elif where == 'ledger': l.write_bytes(deep)
    else: (d / 'CHECKPOINT.json').write_bytes(deep)
    result = cli(d, l, 'view')
    assert result.returncode == (2 if where == 'ledger' else 3 if where == 'segment' else 0)
    assert 'Traceback' not in result.stderr
    if where == 'checkpoint':
        with ar.Registry(d, ledger=l, writer=True) as r:
            assert r.integrity == 'OK'
        assert json.loads((d / 'CHECKPOINT.json').read_bytes())


def test_checkpoint_valid_prefix_is_silent_and_not_rebuilt(tmp_path):
    d, l, _, entries = create(tmp_path)
    checkpoint = d / 'CHECKPOINT.json'
    before = checkpoint.read_bytes()
    with ar.Registry(d, ledger=l, writer=True) as r:
        r.transition(entries[0]['id'], 'ARCHIVE', 'x', 'campaign-A', actor='tester')
        agree(r, d, l)
    assert checkpoint.read_bytes() == before
    with ar.Registry(d, ledger=l) as r:
        assert not any('checkpoint stale' in note for note in r.notes)


def test_rotation_race_writes_no_derived_file_in_gap(tmp_path, monkeypatch):
    d, l, _, _ = create(tmp_path, segment_limit=1000, count=3)
    sealed = segments(d)[1]
    checkpoint = d / 'CHECKPOINT.json'
    prior = checkpoint.read_bytes()
    view = d / 'ARTIFACTS-VIEW.json'
    prior_view = view.read_bytes()
    root = tmp_path / 'next'; root.write_text('x')
    with ar.Registry(d, ledger=l, writer=True, segment_limit=1000) as r:
        original = ar.os.open
        fired = [False]
        def race(name, flags, *args, **kwargs):
            if not fired[0] and isinstance(name, str) and name.startswith('ARTIFACTS-') and flags & os.O_EXCL:
                fired[0] = True
                sealed.chmod(0o600)
                with sealed.open('ab') as stream: stream.write(b'{"x":1}\n')
                sealed.chmod(0o400)
            return original(name, flags, *args, **kwargs)
        with monkeypatch.context() as m:
            m.setattr(ar.os, 'open', race)
            with pytest.raises(ar.IntegrityGap):
                r.register(root, 'fixture', 'campaign-A', actor='tester')
        assert fired[0] and r.read_only
        agree(r, d, l)
    assert checkpoint.read_bytes() == prior
    assert view.read_bytes() == prior_view
    with ar.Registry(d, ledger=l) as fresh:
        assert fresh.integrity == 'GAP'


def test_rotation_derived_write_does_not_absorb_other_file_change(tmp_path, monkeypatch):
    d, l, _, _ = create(tmp_path, count=0)
    root = tmp_path / 'next'; root.write_text('x')
    first = segments(d)[0]
    with ar.Registry(d, ledger=l, writer=True, segment_limit=1) as r:
        original = r._write_derived
        def race(name, value):
            original(name, value)
            if name == 'ARTIFACTS-VIEW.json':
                first.chmod(0o600)
                with first.open('ab') as stream: stream.write(b'{"x":1}\n')
                first.chmod(0o400)
        with monkeypatch.context() as m:
            m.setattr(r, '_write_derived', race)
            with pytest.raises(ar.IntegrityGap):
                r.register(root, 'fixture', 'campaign-A', actor='tester')
        assert r.read_only
        agree(r, d, l)
    with ar.Registry(d, ledger=l) as fresh:
        assert fresh.integrity == 'GAP'


@pytest.mark.parametrize('failure', ['fchmod', 'sync'])
def test_default_limit_resume_failure_is_read_only(tmp_path, monkeypatch, failure):
    d, l, _, _ = create(tmp_path, count=0)
    (d / 'ARTIFACTS-000002.jsonl').write_bytes(b'')
    (d / 'ARTIFACTS-000002.jsonl').chmod(0o600)
    root = tmp_path / 'new'; root.write_text('x')
    with ar.Registry(d, ledger=l, writer=True) as r:
        assert r.integrity == 'OK'
        original_chmod, original_sync = ar.os.fchmod, ar._full_sync
        def fail_chmod(fd, mode):
            if mode == 0o400 and failure == 'fchmod': raise OSError('resume injected')
            return original_chmod(fd, mode)
        def fail_sync(fd):
            if failure == 'sync' and stat.S_IMODE(os.fstat(fd).st_mode) == 0o400:
                raise OSError('resume injected')
            return original_sync(fd)
        with monkeypatch.context() as m:
            m.setattr(ar.os, 'fchmod', fail_chmod)
            m.setattr(ar, '_full_sync', fail_sync)
            with pytest.raises(OSError, match='resume injected'):
                r.register(root, 'fixture', 'campaign-A', actor='tester')
        assert r.read_only
        with pytest.raises(ar.RegistryError, match='read-only'):
            r.register(root, 'fixture', 'campaign-A', actor='tester')
        agree(r, d, l)
    with ar.Registry(d, ledger=l, writer=True) as fresh:
        fresh.register(root, 'fixture', 'campaign-A', actor='tester')
        agree(fresh, d, l)


def test_resume_at_default_limit_seals_before_append(tmp_path):
    d, l, _, _ = create(tmp_path, count=0)
    (d / 'ARTIFACTS-000002.jsonl').write_bytes(b'')
    (d / 'ARTIFACTS-000002.jsonl').chmod(0o600)
    root = tmp_path / 'new'; root.write_text('x')
    with ar.Registry(d, ledger=l, writer=True) as r:
        r.register(root, 'fixture', 'campaign-A', actor='tester')
        agree(r, d, l)
    assert stat.S_IMODE(segments(d)[0].stat().st_mode) == 0o400


def test_nonempty_newest_does_not_excuse_unsealed_predecessor(tmp_path):
    d, l, _, _ = create(tmp_path)
    first = segments(d)[0]
    genesis, registered = first.read_bytes().splitlines()
    first.write_bytes(genesis + b'\n')
    (d / 'ARTIFACTS-000002.jsonl').write_bytes(registered + b'\n')
    (d / 'ARTIFACTS-000002.jsonl').chmod(0o600)
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP'
        assert r.integrity_reasons == ['positional seal violation: ARTIFACTS-000001.jsonl']


def test_numbering_gap_alone_is_gap(tmp_path):
    d, l, _, _ = create(tmp_path, count=0)
    segments(d)[0].chmod(0o400)
    (d / 'ARTIFACTS-000003.jsonl').write_bytes(b'')
    (d / 'ARTIFACTS-000003.jsonl').chmod(0o600)
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP'
        assert any('numbering gap' in x for x in r.integrity_reasons)


def test_identity_uniqueness_and_deep_show_copy(tmp_path):
    d, l, _, entries = create(tmp_path)
    linked = tmp_path / 'linked'
    os.link(tmp_path / 'root-0', linked)
    with ar.Registry(d, ledger=l, writer=True) as r:
        with pytest.raises(ar.RegistryError, match='duplicate'):
            r.register(linked, 'fixture', 'campaign-A', actor='tester')
        agree(r, d, l)
        shown = r.show(id_=entries[0]['id'])
        shown['entry']['state'] = 'ACTIVE'
        assert r.show(id_=entries[0]['id'])['entry']['state'] == 'REGENERABLE'
    # A second path to the same inode in a forged log is rejected during fold.
    with ar.Registry(d, ledger=l, writer=True) as r:
        fake = copy.deepcopy(entries[0]); fake['id'] = 'another'; fake['path'] = str(linked)
        event = {'schema_version': 1, 'seq': r.head()['seq'] + 1,
                 'prev': r.head()['sha256'], 'generation_id': r.generation_id,
                 'event': 'register', 'id': 'another', 'campaign': 'campaign-A',
                 'actor': 'tester', 'data': {'entry': fake}}
    with segments(d)[-1].open('ab') as stream: stream.write(ar._encoded(event))
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP'


def test_directory_and_lock_modes_are_enforced(tmp_path):
    d, l, _, _ = create(tmp_path)
    d.chmod(0o755)
    with pytest.raises(ar.RegistryError, match='unsafe registry directory'):
        ar.Registry(d, ledger=l)
    d.chmod(0o700)
    lock = d / 'ARTIFACTS.lock'
    lock.chmod(0o644)
    with pytest.raises(ar.RegistryError, match='unsafe lock'):
        ar.Registry(d, ledger=l, writer=True)


def test_line_over_limit_is_gap_even_when_complete(tmp_path):
    d, l, _, entries = create(tmp_path)
    with ar.Registry(d, ledger=l) as r: head = r.head()
    fake = copy.deepcopy(entries[0])
    fake['id'] = 'oversized'
    fake['path'] = str(tmp_path / 'oversized')
    fake['identity']['ino'] += 1
    fake['dependencies'] = [{'target': 'x', 'relation': 'references'}] * 30000
    event = {'schema_version': 1, 'seq': head['seq'] + 1, 'prev': head['sha256'],
             'generation_id': head['generation_id'], 'event': 'register',
             'id': fake['id'], 'campaign': 'campaign-A', 'actor': 'tester',
             'data': {'entry': fake}}
    body = ar._encoded(event)
    assert len(body) > ar.MAX_LINE
    with segments(d)[-1].open('ab') as stream: stream.write(body)
    with ar.Registry(d, ledger=l) as r:
        assert r.integrity == 'GAP'
        assert any('line exceeds limit' in x for x in r.integrity_reasons)


def test_repeated_unstable_snapshot_is_busy(tmp_path, monkeypatch):
    d, l, _, _ = create(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(ar.Registry, '_stable_snapshot', staticmethod(lambda *_: False))
        calls = [0]
        original = ar.Registry._load
        def counted(self, ledger=None):
            calls[0] += 1
            if calls[0] > 3:
                raise AssertionError('reload cap exceeded')
            return original(self, ledger)
        m.setattr(ar.Registry, '_load', counted)
        with pytest.raises(ar.RegistryBusy): ar.Registry(d, ledger=l)
        assert calls[0] == 3


def test_cross_process_reader_during_rotations_never_reports_gap(tmp_path):
    d, l, _, _ = create(tmp_path, count=0)
    for index in range(60):
        (tmp_path / f'parallel-{index}').write_text('x')
    module_dir = str(Path(ar.__file__).parent)
    writer = '''import sys
sys.path.insert(0, sys.argv[1])
from artifact_registry import Registry
from pathlib import Path
d, l, root = map(Path, sys.argv[2:])
with Registry(d, ledger=l, writer=True, segment_limit=1) as r:
    for i in range(60): r.register(root / f"parallel-{i}", "fixture", "campaign-A", actor="tester")
'''
    reader = '''import sys, time
sys.path.insert(0, sys.argv[1])
from artifact_registry import Registry, RegistryBusy
from pathlib import Path
d, l, done = map(Path, sys.argv[2:])
gap = 0
count = 0
deadline = time.monotonic() + 20
while (not done.exists() or count < 60) and time.monotonic() < deadline:
    try:
        with Registry(d, ledger=l) as r:
            gap += r.integrity == "GAP"
    except RegistryBusy: pass
    count += 1
print(gap, count)
'''
    done = tmp_path / 'writer-done'
    reader_process = subprocess.Popen([sys.executable, '-B', '-c', reader, module_dir,
        str(d), str(l), str(done)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        written = subprocess.run([sys.executable, '-B', '-c', writer, module_dir,
            str(d), str(l), str(tmp_path)], capture_output=True, text=True, timeout=30)
        done.write_text('done')
        output, errors = reader_process.communicate(timeout=30)
    finally:
        if reader_process.poll() is None:
            reader_process.kill()
            reader_process.communicate(timeout=5)
    assert written.returncode == 0, written.stderr
    assert reader_process.returncode == 0, errors
    gap, count = map(int, output.split())
    assert count >= 60 and gap == 0


def test_cross_process_reader_reloads_rotation_snapshot(tmp_path):
    import select
    d, l, _, _ = create(tmp_path, count=0)
    root = tmp_path / 'rotating'; root.write_text('x')
    module_dir = str(Path(ar.__file__).parent)
    reader = '''import sys
sys.path.insert(0, sys.argv[1])
from artifact_registry import Registry
original = Registry._names
calls = [0]
def names(self):
    value = original(self)
    calls[0] += 1
    if calls[0] == 2:
        print("READY", flush=True)
        sys.stdin.readline()
    return value
Registry._names = names
with Registry(sys.argv[2], ledger=sys.argv[3]) as r: print(r.integrity, flush=True)
'''
    writer = '''import sys
sys.path.insert(0, sys.argv[1])
from artifact_registry import Registry
with Registry(sys.argv[2], ledger=sys.argv[3], writer=True, segment_limit=1) as r:
    r.register(sys.argv[4], "fixture", "campaign-A", actor="tester")
'''
    process = subprocess.Popen([sys.executable, '-B', '-c', reader, module_dir, str(d), str(l)],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    try:
        ready, _, _ = select.select([process.stdout], [], [], 10)
        assert ready, 'reader did not reach snapshot boundary'
        assert process.stdout.readline().strip() == 'READY'
        written = subprocess.run([sys.executable, '-B', '-c', writer, module_dir,
                                  str(d), str(l), str(root)], capture_output=True,
                                 text=True, timeout=30)
        output, errors = process.communicate('GO\n', timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
    assert written.returncode == 0, written.stderr
    assert process.returncode == 0, errors
    assert output.strip() == 'OK'


def test_generation_id_uses_sixteen_random_bytes(tmp_path, monkeypatch):
    ledger = tmp_path / 'ledger'; ledger.write_bytes(b'')
    calls = []
    with monkeypatch.context() as m:
        m.setattr(ar.secrets, 'token_hex', lambda count: calls.append(count) or 'a' * 32)
        info = ar.Registry.init(tmp_path / 'registry', actor='founder', ledger=ledger)
    assert calls == [16]
    assert info['generation_id'] == 'a' * 32


def test_readme_describes_ledger_and_measure_semantics(tmp_path):
    readme = (Path(__file__).parents[2] / 'README.md').read_text()
    assert 'sort_keys=True, separators=(",", ":"), ensure_ascii=True' in readme
    assert 'Decisions, anchors and generation records' in readme
    for kind in ('"decision"', '"anchor"', '"generation"'):
        assert kind in readme
    assert 'lstat-root' in readme
    d, l, _, entries = create(tmp_path)
    with ar.Registry(d, ledger=l, writer=True) as r:
        measured = r.measure(entries[0]['id'], 'campaign-A', actor='tester')
        assert measured['size']['method'] == 'lstat-root'
        agree(r, d, l)


def test_release_surface_has_no_internal_design_label():
    root = Path(__file__).parents[2]
    marker = 'option' + '-b'
    for path in (Path(ar.__file__), Path(__file__), root / 'README.md', root / 'CHANGELOG.md'):
        assert marker not in path.read_text().lower()


def test_decision_single_use_even_when_scope_matches_again(tmp_path):
    d, l, info, entries = create(tmp_path, state='ACTIVE')
    entry = entries[0]
    decision(l, info['generation_id'], entry, 'ARCHIVE')
    with ar.Registry(d, ledger=l, writer=True) as r:
        r.transition(entry['id'], 'ARCHIVE', 'first', 'campaign-A', hitl='approval', actor='tester')
        r.transition(entry['id'], 'ACTIVE', 'return', 'campaign-A', actor='tester')
        with pytest.raises(ar.RegistryError):
            r.transition(entry['id'], 'ARCHIVE', 'second', 'campaign-A', hitl='approval', actor='tester')
        agree(r, d, l)
    with ar.Registry(d, ledger=l, writer=True) as r:
        with pytest.raises(ar.RegistryError):
            r.transition(entry['id'], 'ARCHIVE', 'again', 'campaign-A', hitl='approval', actor='tester')
        agree(r, d, l)


@pytest.mark.parametrize('gap', ['anchor_beyond_truncated', 'anchor_mismatch',
                                 'genesis_hash_mismatch', 'checkpoint_bytes_differ'])
def test_late_gap_with_unconsumed_noncanonical_own_decision_allows_successor(tmp_path, gap):
    d, l, info, entries = create(tmp_path, segment_limit=1, count=2, state='ACTIVE')
    generation(l, info)
    if gap == 'anchor_beyond_truncated':
        decision(l, info['generation_id'], entries[0], 'ARCHIVE', 'consumed')
        with ar.Registry(d, ledger=l, writer=True, segment_limit=1) as writer:
            writer.transition(entries[0]['id'], 'ARCHIVE', 'approved', 'campaign-A',
                              hitl='consumed', actor='tester')
        with ar.Registry(d, ledger=l) as r:
            head = r.head()
        anchor(l, info, head['seq'], head['sha256'])
        segments(d)[-1].write_bytes(b'')
        expected = 'anchor beyond the head'
    elif gap == 'anchor_mismatch':
        anchor(l, info, 0, ar.ZERO)
        expected = 'anchor mismatch'
    elif gap == 'genesis_hash_mismatch':
        segments(d)[0].chmod(0o600)
        mutate_line(segments(d)[0], 0, lambda row: row['data'].__setitem__(
            'created_at', '3' + row['data']['created_at'][1:]))
        expected = 'recorded generation genesis hash mismatch'
    else:
        checkpoint = d / 'CHECKPOINT.json'
        obj = json.loads(checkpoint.read_bytes())
        assert obj['segments']
        obj['segments'][0]['sha256'] = 'b' * 64
        obj['state_sha256'] = ar._digest({k: v for k, v in obj.items() if k != 'state_sha256'})
        checkpoint.write_bytes(ar._encoded(obj))
        expected = 'checkpoint segment bytes differ'
    decision(l, info['generation_id'], entries[1], 'ARCHIVE', 'unused')
    reformat_ledger_line(l)
    with ar.Registry(d, ledger=l, forensic=True) as old:
        assert old.integrity == 'GAP'
        assert any(expected in reason for reason in old.integrity_reasons)
        assert any('noncanonical own-generation decision: unused' in reason
                   for reason in old.integrity_reasons)
    viewed = cli(d, l, 'view')
    inspected = cli(d, l, 'inspect')
    assert viewed.returncode == 3 and json.loads(viewed.stdout)['integrity']['state'] == 'GAP'
    assert inspected.returncode == 3 and expected in inspected.stdout
    successor = ar.Registry.init(tmp_path / 'successor', actor='founder', ledger=l, predecessor=d)
    assert successor['predecessor_generation_id'] == info['generation_id']


def test_genesis_hash_mismatch_with_unconsumed_noncanonical_decision_allows_successor(tmp_path):
    d, l, info, _ = create(tmp_path, count=0)
    generation(l, info)
    mutate_line(segments(d)[0], 0, lambda row: row['data'].__setitem__(
        'created_at', '3' + row['data']['created_at'][1:]))
    unused_entry = {'id': 'artifact-x', 'owner': {'campaign': 'campaign-A'},
                    'identity': {'dev': 1, 'ino': 2}, 'state': 'ACTIVE'}
    decision(l, info['generation_id'], unused_entry, 'ARCHIVE', 'unused')
    reformat_ledger_line(l)
    with ar.Registry(d, ledger=l, forensic=True) as old:
        assert old.integrity == 'GAP'
        assert 'recorded generation genesis hash mismatch' in old.integrity_reasons
    viewed = cli(d, l, 'view')
    assert viewed.returncode == 3
    assert json.loads(viewed.stdout)['integrity']['state'] == 'GAP'
    initialized = cli(tmp_path / 'successor', l, 'init', '--actor', 'founder',
                      '--predecessor', str(d))
    assert initialized.returncode == 0, initialized.stderr
    assert json.loads(initialized.stdout)['predecessor_generation_id'] == info['generation_id']


@pytest.mark.parametrize('failure', [ar.RegistryBusy('REGISTRY_BUSY: injected'),
                                    OSError('refresh injected')])
def test_failed_nonledger_refresh_restores_writer_state_and_makes_it_read_only(tmp_path,
                                                                                 monkeypatch, failure):
    d, l, info, entries = create(tmp_path)
    root = tmp_path / 'extra'; root.write_text('extra')
    with ar.Registry(d, ledger=l, writer=True) as writer:
        original_entries = writer.entries
        original_head = writer.head()
        decision(l, info['generation_id'], entries[0], 'ARCHIVE', 'new-decision')
        def broken_load(*args):
            writer._entries = {}
            writer._head_seq = -100
            raise failure
        with monkeypatch.context() as patch:
            patch.setattr(writer, '_stable_load', broken_load)
            with pytest.raises(type(failure), match='injected'):
                writer.register(root, 'fixture', 'campaign-A', actor='tester')
        assert writer.read_only
        assert writer.entries == original_entries
        assert writer.head() == original_head
        with pytest.raises(ar.RegistryError, match='read-only'):
            writer.register(root, 'fixture', 'campaign-A', actor='tester')


@pytest.mark.parametrize('damage', ['symlink', 'noncanonical', 'invalid'])
def test_unsafe_segment_identity_requires_regular_canonical_valid_event(tmp_path, damage):
    d, l, info, _ = create(tmp_path, count=0)
    segment = segments(d)[0]
    if damage == 'symlink':
        outside = tmp_path / 'outside-segment'
        outside.write_bytes(segment.read_bytes())
        segment.unlink()
        segment.symlink_to(outside)
    else:
        row = json.loads(segment.read_bytes())
        if damage == 'noncanonical':
            segment.write_text(json.dumps(row, separators=(', ', ': ')) + '\n')
        else:
            row['actor'] = ''
            segment.write_bytes(ar._encoded(row))
        segment.chmod(0o644)
    with ar.Registry(d, ledger=l, forensic=True) as r:
        assert r.integrity == 'GAP'
        assert r.generation_id == '0' * 32
        assert 'generation identity unknown' in r.notes
    successor = ar.Registry.init(tmp_path / 'successor', actor='founder', ledger=l, predecessor=d)
    assert successor['predecessor_generation_id'] == '0' * 32


def test_after_gap_decision_sha_change_with_same_scope_is_reported(tmp_path):
    d, l, info, entries = create(tmp_path, state='ACTIVE')
    generation(l, info)
    decision(l, info['generation_id'], entries[0], 'ARCHIVE')
    with ar.Registry(d, ledger=l, writer=True) as writer:
        writer.transition(entries[0]['id'], 'ARCHIVE', 'approved', 'campaign-A',
                          hitl='approval', actor='tester')
    segments(d)[0].write_bytes(segments(d)[0].read_bytes().replace(
        b'"actor":"founder"', b'"actor":"fouNder"', 1))
    rows = [json.loads(raw) for raw in l.read_bytes().splitlines()]
    rows[1]['recorded_at'] = 'later'
    l.write_bytes(b''.join(ar._encoded(row) for row in rows))
    with ar.Registry(d, ledger=l, forensic=True) as old:
        assert old.integrity == 'GAP'
        assert any('ledger decision mismatch after gap: approval' in reason
                   for reason in old.integrity_reasons)


def test_init_parent_sync_after_rename_reports_existing_generation(tmp_path, monkeypatch):
    ledger = tmp_path / 'ledger'; ledger.write_bytes(b'')
    target = tmp_path / 'registry'
    original_sync = ar._full_sync
    def fail_after_rename(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode) and target.exists():
            raise OSError('parent sync injected')
        return original_sync(fd)
    with monkeypatch.context() as patch:
        patch.setattr(ar, '_full_sync', fail_after_rename)
        with pytest.raises(ar.RegistryError, match='INIT_SYNC_UNCERTAIN') as error:
            ar.Registry.init(target, actor='founder', ledger=ledger)
    assert target.is_dir()
    genesis = (target / 'ARTIFACTS-000001.jsonl').read_bytes().splitlines()[0]
    event = json.loads(genesis)
    assert 'generation_id=' + event['generation_id'] in str(error.value)
    assert 'genesis_sha256=' + hashlib.sha256(genesis).hexdigest() in str(error.value)
    assert 'registry exists' in str(error.value)
    assert not list(tmp_path.glob('registry.init-*'))


def test_planted_superseded_generation_copy_is_gap_and_predecessor_records_planted_id(tmp_path):
    old, ledger, old_info, _ = create(tmp_path, count=0)
    generation(ledger, old_info)
    current = tmp_path / 'current'
    current_info = ar.Registry.init(current, actor='founder', ledger=ledger)
    generation(ledger, current_info, decision_id='current-gen')
    planted = segments(current)[0]
    planted.write_bytes(segments(old)[0].read_bytes())
    planted.chmod(0o644)
    viewed = cli(current, ledger, 'view')
    assert viewed.returncode == 2
    assert 'GENERATION_NOT_AUTHORITATIVE' in viewed.stderr
    inspected = cli(current, ledger, 'inspect')
    assert inspected.returncode == 3
    assert json.loads(inspected.stdout)['reasons']
    successor = ar.Registry.init(tmp_path / 'successor', actor='founder',
                                 ledger=ledger, predecessor=current)
    assert successor['predecessor_generation_id'] == old_info['generation_id']
