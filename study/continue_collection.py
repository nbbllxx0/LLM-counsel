"""Collect the separately authorized optional blocks using the frozen runner."""
from collections import Counter
from pathlib import Path
from random import Random
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, process_time
from types import SimpleNamespace
from unittest.mock import patch

import bench
import evidence
import fixtures
import reference_solver
from runtime import CODEX_CATALOG, ROOT, SLOTS, BudgetStop, Ledger, ProtocolStop, append, load_rows, save, stamp

RUNS = ROOT / 'runs'
PRIMARY = RUNS / 'full'
ARCHIVE = RUNS / 'full-mandatory'
WORK = RUNS / 'full-continued'
FREEZE = RUNS / 'dev' / 'freeze.json'
APPROVAL = ROOT / 'approvals' / 'full-with-optionals.json'
CATALOG = RUNS / 'dev-budget-final' / CODEX_CATALOG
CLOCKS = ('wall_s', 'cpu_s')
FILES = (*bench.COLLECT_FILES, 'calls.jsonl')


def verified_manifest(path, expected_freeze):
    manifest = bench.read(path / 'manifest.json')
    if manifest['freeze_sha256'] != expected_freeze:
        raise ProtocolStop(f'Unexpected protocol hash in {path}')
    for name, expected in manifest['hashes'].items():
        if bench.checksum(path / name) != expected:
            raise ProtocolStop(f'Seal mismatch for {path / name}')
    ledger = path / 'collection_ledger.jsonl'
    if not ledger.exists():
        ledger = path / 'ledger.jsonl'
    if bench.checksum(ledger) != manifest['collection_ledger_sha256']:
        raise ProtocolStop(f'Collection ledger seal mismatch for {path}')
    return manifest


def sealed_primary(freeze_hash):
    path = ARCHIVE if ARCHIVE.exists() else PRIMARY
    manifest = verified_manifest(path, freeze_hash)
    if (manifest['split'], manifest['artifacts'], manifest['trials'], manifest['calls'],
            manifest['repeat'], manifest['unedited']) != ('full', 72, 72, 312, False, False):
        raise ProtocolStop('This continuation needs the separate 312-call mandatory seal')
    return path, manifest


def repeat_schedule(private):
    rng = Random(bench.REPEAT)
    ids = set()
    for family in fixtures.FAMILIES:
        pool = sorted({row['fixture'] for row in private if row['family'] == family})
        selected = set(rng.sample(pool, 2))
        ids.update(row['id'] for row in private if row['fixture'] in selected)
    if len(ids) != 12:
        raise ProtocolStop('Frozen repeat selection did not produce 12 reports')
    return ids


def label_from_anchor(brief, report, anchor):
    # An anchor retains all unrounded, independently extracted reference claims.
    # Supply those exact values to the frozen labeller without a second solve.
    claims = {claim_id: row['reference'] for claim_id, row in anchor['claims'].items()}
    with patch.object(reference_solver, 'expected_claims', return_value=claims):
        return evidence.label(brief, report, None)


def unedited_schedule(ledger, packets, private, sources):
    anchors = {row['fixture']: row for row in private if row['class'] == 'clean'}
    primary_by_id = {row['id']: row for row in packets}
    fixture_indexes = {bench.id_for(bench.FULL[0], family, index, 'fixture'): index
                       for family in fixtures.FAMILIES for index in range(12)}
    selected, labels = {}, {}
    for source in sources:
        family, fixture = source['family'], source['fixture']
        with ledger.measure('corpus', 'unedited_gate', id=fixture, family=family):
            proposal = source['proposal']
            if source['screen']['status'] != 'PASS':
                continue
            anchor = anchors[fixture]
            brief = primary_by_id[anchor['id']]['packet']['design_brief']
            submitted, report = proposal['submitted_response_table'], proposal['report']
            receipt = evidence.screen(brief, submitted, report)
            if receipt != source['screen']:
                raise ProtocolStop('Stored producer proposal failed its original routine screen')
            artifact = bench.id_for(bench.FULL[0], family, fixture_indexes[fixture], 'unedited')
            packet = evidence.reviewer_packet(brief, submitted, report, receipt)
            selected[fixture] = dict(id=artifact, family=family, packet=packet, schedule='unedited')
            labels[fixture] = dict(anchor, id=artifact, **{
                'class': 'unedited', 'screen': receipt, 'mutation': None,
                'claims': label_from_anchor(brief, report, anchor),
            })
    # Preserve the frozen combined packet order for the separately run unedited slots.
    merged = []
    for packet, truth in zip(packets, private, strict=True):
        if packet['id'] != truth['id']:
            raise ProtocolStop('Primary packet and reference order differs')
        merged.append(packet)
        if truth['class'] == 'uncovered' and truth['fixture'] in selected:
            merged.append(selected[truth['fixture']])
    added = len(selected)
    if added:
        with ledger.measure('corpus', 'corpus_gate', multiplicity=added):
            for fixture, packet in selected.items():
                append(WORK / 'packets.jsonl', packet)
                append(WORK / 'reference.jsonl', labels[fixture])
    return merged, added


def check_spend(ledger):
    if ledger.attempts > ledger.call_limit:
        raise BudgetStop('Approved total call limit passed')
    for clock in CLOCKS:
        if sum(row[clock] for row in ledger.rows) > ledger.budget['total'][clock]:
            raise BudgetStop(f'Approved plan total passed for {clock}')
        for stage, caps in ledger.budget['stages'].items():
            if sum(row[clock] for row in ledger.rows if row['stage'] == stage) > caps[clock]:
                raise BudgetStop(f'Approved {stage} stage total passed for {clock}')


def read_calls(path):
    return {(row['id'], row.get('trial', 0), row['role']): row for row in load_rows(path / 'calls.jsonl')}


def block_manifest(label, budget, freeze_hash, catalog_hash, primary, packets, private):
    block = WORK / 'blocks' / label
    if (block / 'manifest.json').exists():
        return verified_manifest(block, freeze_hash)
    block.mkdir(parents=True, exist_ok=False)
    ledger = Ledger(WORK / 'ledger.jsonl', budget['calls'], budget)
    checkpoints = {name: (WORK / name).stat().st_size for name in (*FILES, 'ledger.jsonl')}
    wall_start, cpu_start, start_row = perf_counter(), process_time(), len(ledger.rows)
    calls = read_calls(WORK)
    try:
        if label == 'repeat':
            schedule, repeats = packets, repeat_schedule(private)
            artifacts = len(repeats)
        else:
            schedule, artifacts = unedited_schedule(ledger, packets, private, load_rows(primary / 'sources.jsonl'))
            repeats = set()
        if artifacts:
            with TemporaryDirectory(prefix='packet-', dir=ROOT / '.isolated') as scratch:
                directory = Path(scratch) / 'packet'
                directory.mkdir()
                if bench.checksum(CATALOG) != catalog_hash:
                    raise ProtocolStop('Saved model catalog hash differs')
                (directory.parent / CODEX_CATALOG).write_bytes(CATALOG.read_bytes())
                bench.review_all(WORK, ledger, directory, calls, schedule, bench.FULL[1], repeats)
        check_spend(ledger)
        events = ledger.rows[start_row:]
        if sum(row['calls'] for row in events) != 4 * artifacts:
            raise ProtocolStop('Optional block call coverage mismatch')
        expected_replays = artifacts if label == 'unedited' else 0
        if sum(row.get('solves', 0) for row in events) != expected_replays:
            raise ProtocolStop('Optional block replay coverage mismatch')
        for name, offset in checkpoints.items():
            with (WORK / name).open('rb') as stream:
                stream.seek(offset)
                (block / name).write_bytes(stream.read())
        if len(load_rows(block / 'predictions.jsonl')) != artifacts:
            raise ProtocolStop('Optional block prediction coverage mismatch')
        manifest = {'version': 1, 'block': label, 'sealed_at': stamp(), 'freeze_sha256': freeze_hash,
                    'primary_manifest_sha256': bench.checksum(primary / 'manifest.json'),
                    'artifacts': artifacts, 'calls': 4 * artifacts, 'solves': expected_replays,
                    'collection_ledger_sha256': bench.checksum(block / 'ledger.jsonl'),
                    'hashes': {name: bench.checksum(block / name) for name in FILES}}
        save(block / 'manifest.json', manifest)
        return manifest
    except (BudgetStop, ProtocolStop, ValueError) as error:
        save(block / 'blocked.json', {'phase': label, 'timestamp': stamp(), 'reason': str(error),
                                     'attempted_calls': ledger.attempts, 'sealed': False})
        raise
    finally:
        save(block / 'timings.json', {'elapsed_wall_min': (perf_counter() - wall_start) / 60,
                                      'local_cpu_min': (process_time() - cpu_start + sum(
                                          (row.get('child_cpu_s') or 0) for row in ledger.rows[start_row:])) / 60})


def collect_options():
    budget, repeat, unedited, freeze_hash, _ = bench.full_approval(
        SimpleNamespace(freeze=FREEZE, approval=APPROVAL))
    if budget['plan'] != 'with_both' or not (repeat and unedited):
        raise ProtocolStop('The combined approval does not cover both separately sealed options')
    if (PRIMARY / 'manifest.json').is_file() and bench.read(PRIMARY / 'manifest.json').get('optional_seals'):
        manifest = verified_manifest(PRIMARY, freeze_hash)
        for label, expected in manifest['optional_seals'].items():
            block = PRIMARY / 'blocks' / label
            if bench.checksum(block / 'manifest.json') != expected:
                raise ProtocolStop(f'Combined seal mismatch for {label}')
            verified_manifest(block, freeze_hash)
        return
    primary, manifest = sealed_primary(freeze_hash)
    if (primary / 'scored.json').exists():
        raise ProtocolStop('Optional collections must precede held-out scoring')
    if not WORK.exists():
        WORK.mkdir()
        for name in (*FILES, 'ledger.jsonl'):
            (WORK / name).write_bytes((primary / name).read_bytes())
    packets, private = (load_rows(primary / name) for name in ('packets.jsonl', 'reference.jsonl'))
    catalog_seal = bench.read(CATALOG.parent / 'catalog-seal.json')
    if catalog_seal['freeze_sha256'] != freeze_hash:
        raise ProtocolStop('Saved catalog is bound to a different freeze')
    catalog_hash = catalog_seal['sha256']
    repeat_budget = bench.read(FREEZE)['budgets']['plans']['with_repeat']
    repeat_seal = block_manifest('repeat', repeat_budget, freeze_hash, catalog_hash, primary, packets, private)
    unedited_seal = block_manifest('unedited', budget, freeze_hash, catalog_hash, primary, packets, private)
    predictions = load_rows(WORK / 'predictions.jsonl')
    calls = read_calls(WORK)
    sessions = [(SLOTS[row['role']][0], row['response']['session'])
                for row in calls.values() if row['response']['session']]
    if len(sessions) != len(set(sessions)):
        raise ProtocolStop('A hosted model session was reused across collection blocks')
    actual_calls = manifest['calls'] + repeat_seal['calls'] + unedited_seal['calls']
    if Counter(row['trial'] for row in predictions) != {1: 72 + unedited_seal['artifacts'], 2: 12}:
        raise ProtocolStop('Combined collection coverage mismatch')
    if len(calls) != actual_calls:
        raise ProtocolStop('Combined collection call identities mismatch')
    save(WORK / 'manifest.json', dict(
        manifest, sealed_at=stamp(), approved_budget=budget, repeat=True, unedited=True,
        artifacts=72 + unedited_seal['artifacts'], trials=len(predictions),
        calls=actual_calls, scheduled_calls=actual_calls,
        primary_collection_sha256=bench.checksum(primary / 'manifest.json'),
        optional_seals={label: bench.checksum(WORK / 'blocks' / label / 'manifest.json')
                        for label in ('repeat', 'unedited')},
        hashes={name: bench.checksum(WORK / name) for name in FILES},
        collection_ledger_sha256=bench.checksum(WORK / 'ledger.jsonl'),
    ))
    timing = bench.read(primary / 'timings.json')
    for label in ('repeat', 'unedited'):
        block_timing = bench.read(WORK / 'blocks' / label / 'timings.json')
        for clock in ('elapsed_wall_min', 'local_cpu_min'):
            timing[clock] += block_timing[clock]
    timing['attempted_calls'] = actual_calls
    save(WORK / 'timings.json', timing)
    verified_manifest(WORK, freeze_hash)
    if primary == PRIMARY:
        PRIMARY.rename(ARCHIVE)
    WORK.rename(PRIMARY)
    print(f'Sealed {len(predictions)} trials in three blocks with {actual_calls} calls.', flush=True)


if __name__ == '__main__':
    try:
        collect_options()
    except (BudgetStop, ProtocolStop) as error:
        sys.exit(str(error))
