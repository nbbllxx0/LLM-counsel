"""Prepare the amendment freeze and enforce separate approved collection blocks."""

from collections import Counter, defaultdict
from pathlib import Path
import random
import shutil
import sys
import tempfile
import time
from zipfile import ZIP_DEFLATED, ZipFile

import bench
import evidence
import fixtures
import scorer
from runtime import (CODEX_CATALOG, MODEL_TIMEOUT, REPLAY_TIMEOUT, ROOT, SLOTS, BudgetStop, Ledger, PlanLedger,
                     ProtocolStop, append, encode, invoke, load_rows, prepare_codex_catalog, save, stamp)

CLOCKS = ('wall_s', 'cpu_s')
DEV_OUTPUTS = ('manifest.json', 'scored.json', 'budget.json', 'timings.json', 'setup.json',
               'corpus_validation.json', 'scorer_validation.json', 'summary.json', 'ledger.jsonl')
STREAMS = (*bench.COLLECT_FILES, 'calls.jsonl')
SCOPES = ('mandatory', 'repeat', 'unedited')


def source_hashes():
    return {name: bench.checksum(ROOT / name) for name in bench.FROZEN}


def files_hashes(directory, names):
    return {name: bench.checksum(directory / name) for name in names}


def verify_files(directory, hashes):
    if files_hashes(directory, hashes) != hashes:
        raise ProtocolStop(f'File hashes differ from the seal in {directory.name}')


def schedule(block, *, stub=False):
    base = bench.expected_plan(True)
    if block == 'seed':
        corpus = {key: count for key, count in base['corpus'].items()
                  if key not in ('codex_tool_catalog', 'call_producer')}
        return {'corpus': corpus}
    if block == 'mandatory':
        corpus = {key: count for key, count in base['corpus'].items()
                  if not (stub and key == 'codex_tool_catalog')}
        if stub:
            corpus = {key: count for key, count in corpus.items()
                      if not key.startswith(('production_', 'reference_'))}
        return {'corpus': corpus, 'review': base['review'], 'sealing': {'seal_block': 72}}
    if block in ('repeat', 'unedited'):
        reports = 12 if block == 'repeat' else 24
        review = {unit: (reports // 2 if unit.startswith('replay_') else reports)
                  for unit in base['review'] if block == 'unedited' or not unit.startswith('replay_')}
        result = {'review': review, 'sealing': {'seal_block': max(reports, 1)}}
        if block == 'unedited':
            result['corpus'] = {'unedited_gate': 24}
        return result
    raise ValueError(f'Unknown block {block}')


def post_schedule(blocks):
    count = 72 + 12 * ('repeat' in blocks) + 24 * ('unedited' in blocks)
    return {'assembly': {'assemble_block': count}, 'scoring': {'scoring_overhead': count},
            'release': {'release_overhead': count}}


def observed_units(rows, *, stub):
    observed = defaultdict(lambda: dict.fromkeys(CLOCKS, 0.))
    for row in rows:
        unit = row['unit']
        if not row['cpu_complete'] or not row['completed']:
            continue
        is_call = unit.startswith('call_')
        if is_call and bool(row.get('stub')) != stub:
            continue
        for clock in CLOCKS:
            observed[unit][clock] = max(observed[unit][clock], row[clock] / row['multiplicity'])
            if unit == 'fixture':
                # Unedited validation uses the same screen and reference labeler.
                observed['unedited_gate'][clock] = max(observed['unedited_gate'][clock], observed[unit][clock])
    return dict(observed)


def budget(counts, measured, *, stub=False):
    wanted = {unit for entries in counts.values() for unit in entries}
    if missing := wanted - measured.keys():
        raise ProtocolStop(f'Development did not measure {sorted(missing)}')
    units = {unit: {clock: (1.5 * measured[unit][clock] if unit.startswith('call_') and not stub
                            else max(1., 1.5 * measured[unit][clock])) for clock in CLOCKS}
             for unit in sorted(wanted)}
    stages = {stage: {'counts': entries, **{clock: 1.5 * sum(measured[unit][clock] * n for unit, n in entries.items())
                                           for clock in CLOCKS}} for stage, entries in counts.items()}
    flat = Counter()
    for entries in counts.values():
        flat.update(entries)
    return {'units': units, 'stages': stages,
            'total': {clock: sum(row[clock] for row in stages.values()) for clock in CLOCKS},
            'slots': sum(n for unit, n in flat.items() if unit.startswith('call_')),
            'calls': 0 if stub else sum(n for unit, n in flat.items() if unit.startswith('call_')),
            'solves': sum(n for unit, n in flat.items() if unit.startswith(('production_', 'reference_', 'replay_')))}


def plan(measured, blocks, *, stub=False):
    caps = {block: budget(schedule(block, stub=stub), measured, stub=stub) for block in blocks}
    caps['post'] = budget(post_schedule(blocks), measured, stub=stub)
    return {'blocks': caps, 'total': {clock: sum(cap['total'][clock] for cap in caps.values()) for clock in CLOCKS},
            **{key: sum(cap[key] for cap in caps.values()) for key in ('calls', 'slots', 'solves')}}


def ledger_for(out, scope, limit=0, caps=None, binding_total=None):
    return PlanLedger(out / 'ledger.jsonl', limit, caps, scope=scope, binding_total=binding_total)


def seed_search(out, methods, dry_plan, prior_wall_cpu):
    cap = budget(schedule('seed'), methods['observed']['dry'], stub=True)
    candidate = bench.FULL[0]
    while True:
        count = candidate - bench.FULL[0] + 1
        binding = {clock: dry_plan['total'][clock] + count * cap['total'][clock] - prior_wall_cpu[clock]
                   for clock in CLOCKS}
        ledger = ledger_for(out, f'seed-{candidate}', caps=cap, binding_total=binding)
        directory = out / f'candidate-{candidate}'
        directory.mkdir()
        arrays = bench.solve_corpus(ledger, candidate, full=True)
        try:
            bench.build_corpus(directory, ledger, None, {}, candidate, True, False,
                               numerical_only=True, arrays=arrays)
        except evidence.CorpusRejection as error:
            append(out / 'seed_search.jsonl', {'seed': candidate, 'status': 'rejected', 'reason': str(error),
                                               'ledger_scope': ledger.scope})
            candidate += 1
        else:
            append(out / 'seed_search.jsonl', {'seed': candidate, 'status': 'selected',
                                               'ledger_scope': ledger.scope})
            return candidate, arrays, cap, binding


def review_block(out, ledger, directory, packets, *, stub, repeat_receipts=None):
    bench.review_all(out, ledger, directory, {}, packets, bench.FULL[1], set(), stub=stub,
                     start_trial=2 if repeat_receipts is not None else 1, saved_receipts=repeat_receipts)


def seal_block(out, name, ledger, packets, *, freeze_hash=None, stub=False, producers=0):
    predictions = load_rows(out / 'predictions.jsonl')
    calls = load_rows(out / 'calls.jsonl')
    slots = [row for row in ledger.rows if row['unit'].startswith('call_')]
    expected = producers + 4 * len(packets)
    if len(predictions) != len(packets) or len(slots) != expected or len(calls) != expected:
        raise ProtocolStop(f'Scheduled coverage is incomplete in {name}')
    if sum(row['calls'] for row in slots) != (0 if stub else expected):
        raise ProtocolStop(f'Attempted calls disagree with the sealed schedule in {name}')
    expected_slots = Counter({(packet['id'], 2 if name == 'repeat' else 1, role): 1
                              for packet in packets for role in ('S', 'Astra', 'Terra', 'R')})
    actual_slots = Counter((row['id'], row.get('trial', 0), row['role'])
                           for row in calls if row['role'] != 'producer')
    if expected_slots != actual_slots:
        raise ProtocolStop(f'Reviewer role or trial mismatch in {name}')
    if len({(row['id'], row['trial']) for row in predictions}) != len(packets):
        raise ProtocolStop(f'Duplicate report-trial in {name}')
    with ledger.measure('sealing', 'seal_block', multiplicity=max(1, len(packets))):
        (out / 'collection_ledger.jsonl').write_text(''.join(encode(row) + '\n' for row in ledger.rows),
                                                   encoding='utf-8')
        manifest = {'version': 2, 'kind': name, 'stub': stub, 'trials': len(packets),
                    'scheduled_slots': expected, 'attempted_calls': 0 if stub else expected,
                    'freeze_sha256': freeze_hash, 'sealed_at': stamp(),
                    'hashes': files_hashes(out, (*STREAMS, 'collection_ledger.jsonl'))}
        save(out / 'manifest.json', manifest)


def block_files(out, packets, private):
    for name, rows in [('packets.jsonl', packets), ('reference.jsonl', private)]:
        (out / name).write_text(''.join(encode(row) + '\n' for row in rows), encoding='utf-8')
    for name in STREAMS:
        (out / name).touch(exist_ok=True)


def repeat_selection(packets, private, predictions):
    rng = random.Random(bench.REPEAT)
    selected = set()
    for family in fixtures.FAMILIES:
        pool = sorted({row['fixture'] for row in private if row['family'] == family})
        selected.update(rng.sample(pool, 2))
    ids = {row['id'] for row in private if row['fixture'] in selected}
    chosen = [packet for packet in packets if packet['id'] in ids]
    receipts = {row['id']: (row['receipt'], row['replay_failure']) for row in predictions if row['id'] in ids}
    if len(chosen) != 12 or receipts.keys() != ids:
        raise ProtocolStop('Repeat fixtures or saved receipts are incomplete')
    return chosen, [row for row in private if row['id'] in ids], receipts


def unedited_selection(ledger, primary, arrays, seed):
    proposals = {row['fixture']: row for row in load_rows(primary / 'sources.jsonl')}
    packets, private, eligibility = [], [], []
    for family, index, brief, fixture, _prod, ref in arrays:
        with ledger.measure('corpus', 'unedited_gate', id=fixture, family=family):
            source = proposals[fixture]
            receipt = source['screen']
            eligibility.append({'fixture': fixture, 'family': family, 'screen': receipt})
            if receipt['status'] == 'PASS':
                proposal = source['proposal']
                report = proposal['report']
                table = proposal['submitted_response_table']
                identifier = bench.id_for(seed, family, index, 'unedited')
                packet = evidence.reviewer_packet(brief, table, report, receipt)
                packets.append({'id': identifier, 'family': family, 'packet': packet, 'schedule': 'unedited'})
                private.append({'id': identifier, 'class': 'unedited', 'family': family, 'fixture': fixture,
                                'screen': receipt, 'claims': evidence.label(brief, report, ref), 'mutation': None,
                                'coverage_map': {**evidence.COVERAGE, 'observable': brief['observables']['D']}})
    return packets, private, eligibility


def assemble(out, ledger, blocks, *, freeze_hash=None, stub=False, order_seed=bench.FULL[1]):
    manifests = {name: bench.read(out / name / 'manifest.json') for name in blocks}
    trials = sum(item['trials'] for item in manifests.values())
    with ledger.measure('assembly', 'assemble_block', multiplicity=trials):
        sessions = []
        seals = [manifest['sealed_at'] for manifest in manifests.values()]
        if seals != sorted(set(seals)):
            raise ProtocolStop('Component blocks were sealed out of order')
        for name, manifest in manifests.items():
            block = out / name
            verify_files(block, manifest['hashes'])
            if manifest['freeze_sha256'] != freeze_hash or manifest['stub'] != stub:
                raise ProtocolStop('Collection block provenance differs from the plan')
            calls = load_rows(block / 'calls.jsonl')
            if not stub:
                verify_live_block(block, manifest, calls, load_rows(out / 'ledger.jsonl'), order_seed)
            sessions.extend(row['response']['session'] for row in calls if row['response'].get('session'))
        if len(sessions) != len(set(sessions)):
            raise ProtocolStop('A hosted session was reused')
        for filename in STREAMS:
            selected = tuple(name for name in blocks if
                             (name != 'repeat' or filename in ('predictions.jsonl', 'calls.jsonl')) and
                             (name != 'unedited' or filename != 'sources.jsonl'))
            with (out / filename).open('wb') as stream:
                for name in selected:
                    stream.write((out / name / filename).read_bytes())
    shutil.copyfile(out / 'ledger.jsonl', out / 'collection_ledger.jsonl')
    manifest = {'version': 2, 'split': 'full', 'stub': stub, 'sealed_at': stamp(), 'freeze_sha256': freeze_hash,
                'trials': trials, 'artifacts': trials - manifests.get('repeat', {}).get('trials', 0),
                'repeat': 'repeat' in blocks, 'unedited': 'unedited' in blocks,
                'blocks': {name: bench.checksum(out / name / 'manifest.json') for name in blocks},
                'collection_ledger_sha256': bench.checksum(out / 'collection_ledger.jsonl'),
                'hashes': files_hashes(out, STREAMS)}
    save(out / 'manifest.json', manifest)
    return manifest


def verify_live_block(block, manifest, calls, study_ledger, order_seed):
    from baseline_recovery import live_prompt_packet
    from runtime import parse_vote
    from validation import replay_disposition

    name = manifest['kind']
    recorded = [row for row in study_ledger if row['scope'] == name]
    if recorded[:-1] != load_rows(block / 'collection_ledger.jsonl') or recorded[-1]['unit'] != 'seal_block':
        raise ProtocolStop(f'Post-collection ledger verification failed in {name}')
    attempts = [row for row in recorded if row['calls']]
    if len(calls) != len(attempts) or len(attempts) != manifest['attempted_calls']:
        raise ProtocolStop(f'Call records disagree with the attempted schedule in {name}')
    for call, attempt in zip(calls, attempts, strict=True):
        role, result = call['role'], call['response']
        _, model, effort, cap = SLOTS[role]
        if (result['role'], result['model'], result['effort'], result['max_final_bytes']) != (role, model, effort, cap):
            raise ProtocolStop(f'Pinned reviewer configuration changed in {name}')
        if (result['reported_models'] not in (None, [model]) or result.get('stub')
                or attempt['slot'] != role or attempt['session'] != result['session']
                or any(call.get(key) != attempt.get(key) for key in ('id', 'family', 'trial'))
                or (result['session'] is None and result['failure'] is None)):
            raise ProtocolStop(f'Fresh-session or call provenance failed in {name}')
    packets = load_rows(block / 'packets.jsonl')
    rng = random.Random(order_seed)
    rng.shuffle(packets)
    raw = iter(call for call in calls if call['role'] != 'producer')
    prompt = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8') + '\n'
    trial = 2 if name == 'repeat' else 1
    for index, (record, prediction) in enumerate(zip(packets, load_rows(block / 'predictions.jsonl'), strict=True), 1):
        slots = ['S', 'Astra', 'Terra', 'R']
        rng.shuffle(slots)
        if (prediction['id'], prediction['trial'], prediction['sequence'], prediction['slot_order']) != (
                record['id'], trial, index, slots):
            raise ProtocolStop(f'Seeded report or slot order changed in {name}')
        packet = live_prompt_packet(record['packet'])
        for slot in slots:
            call = next(raw)
            payload = dict(packet, replay_receipt=prediction['receipt']) if slot == 'R' else packet
            expected = bench.digest((prompt + encode(payload)).encode('utf-8'))
            if (call['id'], call['role'], call['prompt_sha256']) != (record['id'], slot, expected):
                raise ProtocolStop(f'Isolated review prompt changed in {name}')
            if prediction['votes'][slot] != parse_vote(call['response'], packet['report']):
                raise ProtocolStop(f'Stored vote differs from its raw response in {name}')
        votes = prediction['votes']
        policies = {'S': votes['S'], 'C': bench.council([votes[slot] for slot in ('S', 'Astra', 'Terra')]),
                    'R': replay_disposition(votes['R'], prediction['replay_failure'])}
        if prediction['policies'] != policies:
            raise ProtocolStop(f'Policy dispositions failed verification in {name}')


def collect_blocks(out, caps, seed, *, scratch, arrays=None, freeze_hash=None, catalog=None, stub=False,
                   dry_mandatory=None, binding_total=None):
    blocks = tuple(name for name in SCOPES if name in caps['blocks'])
    binding_total = binding_total if binding_total is not None else caps['total']
    for name in blocks:
        ledger = ledger_for(out, name, caps['calls'], caps['blocks'][name], binding_total)
        block = out / name
        block.mkdir()
        receipts = None
        if name == 'mandatory':
            if not stub:
                with ledger.measure('corpus', 'codex_tool_catalog') as (cost, remaining):
                    cost['child_cpu_s'] = prepare_codex_catalog(scratch.parent, min(10., remaining))
                    if bench.checksum(scratch.parent / CODEX_CATALOG) != catalog:
                        raise ProtocolStop('Live Codex tool catalog differs from the development catalog')
            if arrays is None:
                arrays = bench.solve_corpus(ledger, seed, full=True)
            primary_packets, primary_truth = bench.build_corpus(block, ledger, scratch, {}, seed, True, False,
                                                                arrays=arrays, stub=stub)
            if dry_mandatory is not None:
                verify_files(block, files_hashes(dry_mandatory, ('packets.jsonl', 'reference.jsonl')))
            packets = primary_packets
        elif name == 'repeat':
            packets, private, receipts = repeat_selection(primary_packets, primary_truth,
                                                           load_rows(out / 'mandatory' / 'predictions.jsonl'))
            block_files(block, packets, private)
        else:
            packets, private, eligibility = unedited_selection(ledger, out / 'mandatory', arrays, seed)
            block_files(block, packets, private)
            save(block / 'eligibility.json', eligibility)
        review_block(block, ledger, scratch, packets, stub=stub, repeat_receipts=receipts)
        seal_block(block, name, ledger, packets, freeze_hash=freeze_hash, stub=stub,
                   producers=24 if name == 'mandatory' else 0)
    assemble(out, ledger_for(out, 'post', caps['calls'], caps['blocks']['post'], binding_total), blocks,
             freeze_hash=freeze_hash, stub=stub)


def score_payload(out, ledger, manifest, setup, frozen_mixes=None):
    n = manifest['trials']
    with ledger.measure('scoring', 'scoring_overhead', multiplicity=n):
        rows = scorer.join(load_rows(out / 'predictions.jsonl'), load_rows(out / 'reference.jsonl'),
                           load_rows(out / 'collection_ledger.jsonl'))
        if len(rows) != n:
            raise ProtocolStop('Sealed report-trial count disagrees with the scoring join')
        (out / 'results.jsonl').write_text(''.join(encode(row) + '\n' for row in rows), encoding='utf-8')
        summary = scorer.analysis(out, rows, manifest, ledger, setup, bench.BOOTSTRAP, frozen_mixes)
        summary['sensitivity_inputs']['family_weights'] = {'portal': .5, 'beam': .5}
        summary['sensitivity_inputs']['coverage_definition'] = 'Fraction of faulty reports whose consequential error is in replay scope'
        summary['corpus']['schedules'] = {name: bench.read(out / name / 'manifest.json')
                                          for name in manifest['blocks']}
        scorer.plot(out, summary)
    return summary


def package(out, ledger, manifest, summary, *, study=None):
    dry = manifest['stub']
    summary['stub_dry_run_only'] = dry
    with ledger.measure('release', 'release_overhead', multiplicity=manifest['trials']):
        with ZipFile(out / ('dry_run_artifacts.zip' if dry else 'study_artifacts.zip'),
                     'w', compression=ZIP_DEFLATED, compresslevel=3) as bundle:
            for name in bench.FROZEN:
                bundle.write(ROOT / name, 'harness/' + name)
            for name in (*STREAMS, 'manifest.json', 'collection_ledger.jsonl', 'results.jsonl', 'break_even.svg'):
                bundle.write(out / name, 'records/' + name)
            for block in manifest['blocks']:
                for name in ('manifest.json', *STREAMS, 'collection_ledger.jsonl'):
                    bundle.write(out / block / name, f'records/{block}/{name}')
                if block == 'unedited' and (out / block / 'eligibility.json').exists():
                    bundle.write(out / block / 'eligibility.json', f'records/{block}/eligibility.json')
            if not dry and study:
                bundle.write(study / 'freeze.json', 'records/freeze.json')
    all_rows = load_rows(out / 'ledger.jsonl')
    summary['cost'] = scorer.total_cost(all_rows)
    summary['cost']['by_collection_scope'] = {scope: scorer.total_cost([r for r in all_rows if r['scope'] == scope])
                                             for scope in sorted({r['scope'] for r in all_rows})}
    if not dry and study:
        freeze = bench.read(study / 'freeze.json')
        summary['study_spend'] = {'mandatory_live': summary['cost']['by_collection_scope'].get('mandatory'),
                                  'repeat_live': summary['cost']['by_collection_scope'].get('repeat'),
                                  'unedited_live': summary['cost']['by_collection_scope'].get('unedited'),
                                  'post_collection': summary['cost']['by_collection_scope'].get('post'),
                                  'development': freeze['development_spend'], 'dry_run': freeze['dry_run_spend'],
                                  'dry_run_harness_stop': freeze['dry_run_harness_stop']}
        summary['binding_approved_plan'] = bench.read(out / 'authorization.json')['approved_plan']['total']
        summary['local_budget_deviations'] = load_rows(out / 'budget_deviations.jsonl')
    mix_path = out / 'case_mix_scenarios.jsonl'
    mix_path.write_text(''.join(encode(row) + '\n' for row in summary['case_mix_scenarios']), encoding='utf-8')
    compact = {**summary, 'case_mix_scenarios': {'path': mix_path.name, 'count': len(summary['case_mix_scenarios']),
                                                'sha256': bench.checksum(mix_path)}}
    save(out / 'summary.json', compact)
    if (out / 'summary.json').stat().st_size >= 1_000_000:
        raise ProtocolStop('Summary exceeds the byte limit')
    with ZipFile(out / ('dry_run_artifacts.zip' if dry else 'study_artifacts.zip'), 'a',
                 compression=ZIP_DEFLATED, compresslevel=3) as bundle:
        for name in ('summary.json', 'ledger.jsonl', mix_path.name):
            bundle.write(out / name, 'records/' + name)
    save(out / 'scored.json', {'version': 2, 'stub': dry, 'scored_at': stamp(),
                              'summary_sha256': bench.checksum(out / 'summary.json'),
                              'case_mix_sha256': bench.checksum(mix_path)})


def score(out, *, caps=None, setup=None, limit=None, dev=None):
    manifest = bench.read(out / 'manifest.json')
    verify_files(out, manifest['hashes'])
    if bench.checksum(out / 'collection_ledger.jsonl') != manifest['collection_ledger_sha256']:
        raise ProtocolStop('Sealed collection ledger hash failed')
    for block, checksum in manifest['blocks'].items():
        if bench.checksum(out / block / 'manifest.json') != checksum:
            raise ProtocolStop(f'Changed collection seal for {block}')
        verify_files(out / block, bench.read(out / block / 'manifest.json')['hashes'])
    if (out / 'scored.json').exists():
        seal = bench.read(out / 'scored.json')
        verify_files(out, {'summary.json': seal['summary_sha256'], 'case_mix_scenarios.jsonl': seal['case_mix_sha256']})
        return
    binding_total = None
    frozen_mixes = None
    if manifest['stub'] and caps is None:
        inputs = bench.read(out / 'dry_score_inputs.json')
        caps, setup, limit = inputs['caps'], inputs['setup'], 0
        frozen_mixes = inputs['case_mix_weights']
        binding_total = inputs['binding_total']
    elif not manifest['stub']:
        freeze = validate_freeze(dev / 'freeze.json')
        if bench.checksum(dev / 'freeze.json') != manifest['freeze_sha256']:
            raise ProtocolStop('The sealed collection uses a different method freeze')
        plans = freeze['live_plans']
        selected = next(candidate for candidate in plans.values()
                        if tuple(name for name in SCOPES if name in candidate['blocks']) ==
                        tuple(name for name in SCOPES if name in manifest['blocks']))
        caps, setup, limit = selected['blocks']['post'], freeze['operational_setup'], selected['calls']
        binding_total = selected['total']
        frozen_mixes = freeze['sensitivity_inputs']['case_mix_weights']
    ledger = ledger_for(out, 'post', limit, caps, binding_total)
    summary = score_payload(out, ledger, manifest, setup, frozen_mixes)
    package(out, ledger, manifest, summary, study=dev)
    if not manifest['stub']:
        scorer.export_results(summary, 'full')


def calibrate_local(dev):
    """Measure sealing, stub parsing and assembly on projected development packets."""
    out = dev / 'local_profiles'
    out.mkdir(exist_ok=True)
    if (out / 'complete.json').exists():
        verify_files(out, bench.read(out / 'complete.json'))
        return load_rows(out / 'ledger.jsonl')
    if (out / 'ledger.jsonl').exists():
        raise ProtocolStop('An incomplete development profile needs to be preserved before rerunning')
    packets = load_rows(dev / 'packets.jsonl')
    labels = {row['id']: row for row in load_rows(dev / 'reference.jsonl')}
    saved = {row['id']: row for row in load_rows(dev / 'predictions.jsonl')}
    calls = load_rows(dev / 'calls.jsonl')
    for iteration in range(3):
        ledger = Ledger(out / 'ledger.jsonl', 0, scope=f'development_profile_{iteration}')
        with tempfile.TemporaryDirectory(prefix='dev-profile-', dir=out) as temporary:
            base = Path(temporary)
            projected = []
            truth = []
            receipts = {}
            for copy_index in range(9):
                for row in packets:
                    identifier = f'development-timing-copy-{copy_index}-{row["id"]}'
                    projected.append(dict(row, id=identifier))
                    truth.append(dict(labels[row['id']], id=identifier))
                    receipts[identifier] = (saved[row['id']]['receipt'], saved[row['id']]['replay_failure'])
            block = base / 'mandatory'
            block.mkdir()
            block_files(block, projected, truth)
            for row in load_rows(dev / 'sources.jsonl'):
                for index in range(6):
                    with ledger.measure('corpus', 'call_producer', stub=True):
                        encode(row.get('proposal'))
                    append(block / 'sources.jsonl', dict(row, fixture=f'development-source-{index}-{row["fixture"]}'))
            bench.review_all(block, ledger, None, {}, projected, bench.DEV[1], set(), stub=True, saved_receipts=receipts)
            # The calibration sizes the seal for the transcript bytes emitted by the installed CLIs.
            for row in load_rows(block / 'calls.jsonl'):
                response = next(call['response'] for call in calls if call['role'] == row['role'])
                row['response'] = {**response, 'session': None, 'stub': True}
                append(block / 'profile-calls.jsonl', row)
            (block / 'profile-calls.jsonl').replace(block / 'calls.jsonl')
            for index in range(24):
                raw = next(call for call in calls if call['role'] == 'producer')
                append(block / 'calls.jsonl', dict(raw, id=f'development-producer-{index}', response={
                    **raw['response'], 'session': None, 'stub': True}))
            seal_block(block, 'mandatory', ledger, projected, stub=True, producers=24)
            # Assembly snapshots the collection ledger after validating all block seals.
            shutil.copyfile(out / 'ledger.jsonl', base / 'ledger.jsonl')
            assemble(base, ledger, ('mandatory',), stub=True)
    rows = load_rows(out / 'ledger.jsonl')
    save(out / 'complete.json', files_hashes(out, ('ledger.jsonl',)))
    return rows


def calibrate_post(dev):
    """Time the complete scoring and packaging paths on development-only copies."""
    out = dev / 'post_profiles'
    out.mkdir(exist_ok=True)
    if (out / 'complete.json').exists():
        verify_files(out, bench.read(out / 'complete.json'))
        return load_rows(out / 'ledger.jsonl')
    saved_packets = {row['id']: row for row in load_rows(dev / 'packets.jsonl')}
    saved_truth = {(row['family'], row['class']): row for row in load_rows(dev / 'reference.jsonl')}
    saved_preds = {row['id']: row for row in load_rows(dev / 'predictions.jsonl')}
    saved_calls = load_rows(dev / 'calls.jsonl')
    sources = load_rows(dev / 'sources.jsonl')
    setup = bench.read(dev / 'setup.json')
    with tempfile.TemporaryDirectory(prefix='post-profile-', dir=out) as temporary:
        base = Path(temporary)
        for block in SCOPES:
            ledger = ledger_for(base, block)
            dest = base / block
            dest.mkdir()
            packets, labels, receipts = [], [], {}
            count = 2 if block == 'repeat' else 12
            for family in fixtures.FAMILIES:
                for index in range(count):
                    owner = f'development-post-profile-{family}-{index}'
                    kinds = ('clean',) if block == 'unedited' else ('clean', 'covered', 'uncovered')
                    for kind in kinds:
                        row = saved_truth[family, kind]
                        identifier = f'{owner}-{kind}' + ('-unedited' if block == 'unedited' else '')
                        packets.append(dict(saved_packets[row['id']], id=identifier,
                                            schedule='unedited' if block == 'unedited' else 'primary'))
                        labels.append(dict(row, id=identifier, fixture=owner,
                                           **({'class': 'unedited'} if block == 'unedited' else {})))
                        saved = saved_preds[row['id']]
                        receipts[identifier] = (saved['receipt'], saved['replay_failure'])
                    if block == 'mandatory':
                        source = next(s for s in sources if s['family'] == family)
                        append(dest / 'sources.jsonl', dict(source, fixture=owner))
                        raw = next(call for call in saved_calls if call['role'] == 'producer')
                        with ledger.measure('corpus', 'call_producer', stub=True):
                            append(dest / 'calls.jsonl', dict(raw, id=owner, response={
                                **raw['response'], 'session': None, 'stub': True}))
            block_files(dest, packets, labels)
            bench.review_all(dest, ledger, None, {}, packets, bench.DEV[1], set(), stub=True,
                             start_trial=2 if block == 'repeat' else 1, saved_receipts=receipts)
            for row in load_rows(dest / 'calls.jsonl'):
                response = next(call['response'] for call in saved_calls if call['role'] == row['role'])
                row['response'] = {**response, 'session': None, 'stub': True}
                append(dest / 'profile-calls.jsonl', row)
            (dest / 'profile-calls.jsonl').replace(dest / 'calls.jsonl')
            seal_block(dest, block, ledger, packets, stub=True, producers=24 if block == 'mandatory' else 0)
        post = ledger_for(base, 'post')
        manifest = assemble(base, post, SCOPES, stub=True)
        summary = score_payload(base, post, manifest, setup)
        package(base, post, manifest, summary)
        shutil.copyfile(base / 'ledger.jsonl', out / 'ledger.jsonl')
    save(out / 'complete.json', files_hashes(out, ('ledger.jsonl',)))
    return load_rows(out / 'ledger.jsonl')


def prepare_methods(dev):
    manifest = bench.read(dev / 'manifest.json')
    verify_files(dev, manifest['hashes'])
    verify_files(dev, {'summary.json': bench.read(dev / 'scored.json')['summary_sha256'],
                       'collection_ledger.jsonl': manifest['collection_ledger_sha256']})
    if (manifest['artifacts'], manifest['trials'], manifest['scheduled_calls'], manifest['calls']) != (8, 8, 36, 39):
        raise ProtocolStop('Fresh live development requires 8 reports and 36 scheduled calls plus 3 identifier probes')
    if set(manifest['model_verification']) != {'S', 'Astra', 'Terra'}:
        raise ProtocolStop('Development model-identifier verification is incomplete')
    live_rows = load_rows(dev / 'ledger.jsonl')
    profiles = calibrate_local(dev) + calibrate_post(dev)
    if not (dev / CODEX_CATALOG).is_file():
        with tempfile.TemporaryDirectory(prefix='catalog-', dir=dev / 'local_profiles') as temporary:
            prepare_codex_catalog(Path(temporary))
            shutil.copyfile(Path(temporary) / CODEX_CATALOG, dev / CODEX_CATALOG)
    watched = observed_units(live_rows + profiles, stub=False)
    dry = observed_units(live_rows + profiles, stub=True)
    setup = bench.read(dev / 'setup.json')
    live_plans = {label: plan(watched, blocks) for label, blocks in
                  [('mandatory', ('mandatory',)), ('with_repeat', ('mandatory', 'repeat')),
                   ('with_unedited', ('mandatory', 'unedited')), ('with_both', SCOPES)]}
    save(dev / 'budget.json', {'basis_multiplier': 1.5, 'local_unit_floor_seconds': 1.,
                               'observed_development': watched, 'plans': live_plans})
    pilot_path = ROOT / 'results/pilot_costs.json'
    pilot = bench.read(pilot_path)
    pilot['budget'] = bench.read(dev / 'budget.json')
    save(pilot_path, pilot)
    return {'version': 2, 'created_at': stamp(), 'sources': source_hashes(), 'dev_records': files_hashes(dev, DEV_OUTPUTS),
            'environment': bench.versions(), 'models': SLOTS, 'timeouts_s': {'model': MODEL_TIMEOUT, 'replay': REPLAY_TIMEOUT},
            'catalog_sha256': bench.checksum(dev / CODEX_CATALOG),
            'seeds': {'dev': bench.DEV, 'search_start': bench.FULL[0], 'order': bench.FULL[1],
                      'bootstrap': bench.BOOTSTRAP, 'repeat': bench.REPEAT},
            'sensitivity_inputs': {**bench.read(dev / 'summary.json')['sensitivity_inputs'],
                                   'family_weights': {'portal': .5, 'beam': .5},
                                   'coverage_definition': 'Fraction of faulty reports whose consequential error is in replay scope'},
            'budget_basis': '1.5 times the largest observed development seconds per unit and clock. '
                            'Local unit floor 1 second. Stage and plan totals use measured inputs before the floor.',
            'observed': {'live': watched, 'dry': dry}, 'live_plans': live_plans, 'operational_setup': setup,
            'development_spend': {
                'identifier_verification': scorer.total_cost([r for r in live_rows if r['stage'] == 'model_verification']),
                'pilot_and_instrument_validation': scorer.total_cost([r for r in live_rows if r['stage'] != 'model_verification']),
                'development_workload_profiles': scorer.total_cost(profiles)}}


def dry_run(args):
    if (args.fixture_seed, args.order_seed, args.bootstrap_seed, args.repeat_seed) != (*bench.FULL, bench.BOOTSTRAP, bench.REPEAT):
        raise ProtocolStop('Dry-run seeds differ from the prescribed schedule')
    dev, out = bench.inside(args.dev), bench.inside(args.out)
    if (dev / 'freeze.json').exists():
        frozen = validate_freeze(dev / 'freeze.json')
        if ROOT / frozen['dry_run_path'] != out:
            raise ProtocolStop('Dry-run directory differs from the existing freeze')
        return
    out.mkdir(parents=True, exist_ok=False)
    started, cpu = time.perf_counter(), time.process_time()
    try:
        methods_path = dev / 'methods.json'
        if (dev / 'methods-seal.json').exists():
            verify_files(dev, bench.read(dev / 'methods-seal.json'))
            methods = bench.read(methods_path)
            if methods['sources'] != source_hashes():
                raise ProtocolStop('Current method source differs from the pre-search hash pins')
        else:
            methods = prepare_methods(dev)
            save(methods_path, methods)
            save(dev / 'methods-seal.json', files_hashes(dev, ('methods.json',)))
        dry_caps = plan(methods['observed']['dry'], SCOPES, stub=True)
        incident = ROOT / 'runs/dry-scope-cap-stop/ledger.jsonl'
        prior = load_rows(incident)
        prior_spend = {clock: sum(row[clock] for row in prior) for clock in CLOCKS}
        selected, arrays, seed_cap, binding = seed_search(out, methods, dry_caps, prior_spend)
        with tempfile.TemporaryDirectory(prefix='dry-packets-', dir=ROOT / '.isolated') as temporary:
            scratch = Path(temporary) / 'packet'
            scratch.mkdir()
            collect_blocks(out, dry_caps, selected, scratch=scratch, arrays=arrays, stub=True, binding_total=binding)
        post_caps = dry_caps['blocks']['post']
        save(out / 'dry_score_inputs.json', {'caps': post_caps, 'setup': methods['operational_setup'],
                                            'binding_total': binding,
                                            'case_mix_weights': methods['sensitivity_inputs']['case_mix_weights']})
        remaining = binding['wall_s'] - sum(row['wall_s'] for row in load_rows(out / 'ledger.jsonl'))
        if remaining <= 0:
            raise BudgetStop('Dry-run wall-time plan was exhausted before isolated scoring')
        result = invoke([sys.executable, '-u', str(ROOT / 'bench.py'), 'score', '--input', str(out),
                         '--bootstrap-seed', str(bench.BOOTSTRAP)], '', ROOT, remaining)
        save(out / 'dry_scoring_process.json', result)
        if result['failure']:
            raise ProtocolStop('Isolated dry scoring failed: ' + (result['stderr'].strip() or result['failure']))
        rows = load_rows(out / 'ledger.jsonl')
        attempts = load_rows(out / 'seed_search.jsonl')
        scope_caps = {**dry_caps['blocks'], **{r['ledger_scope']: seed_cap for r in attempts}}
        dry_checks = audit_dry(out, rows, attempts, scope_caps)
        if any(sum(row[clock] for row in rows) > binding[clock] + 1e-9 for clock in CLOCKS):
            raise BudgetStop('The dry run exceeded its binding plan totals')
        save(out / 'budget.json', {'scope_caps': scope_caps, 'checks': dry_checks,
                                   'prior_harness_stop': {'spend': scorer.total_cost(prior),
                                                          'ledger_sha256': bench.checksum(incident)} if prior else None,
                                   'total_caps': {clock: binding[clock] + prior_spend[clock] for clock in CLOCKS}})
        seal_and_request(dev, out, methods, selected, attempts, dry_checks)
    except (BudgetStop, ProtocolStop, ValueError) as error:
        save(out / 'blocked.json', {'phase': 'dry-run', 'reason': str(error), 'timestamp': stamp(),
                                    'attempted_calls': sum(r['calls'] for r in load_rows(out / 'ledger.jsonl'))})
        raise
    finally:
        log_timing(out, started, cpu)


def audit_dry(out, rows, attempts, scope_caps):
    if sum(row['calls'] for row in rows):
        raise ProtocolStop('The dry run attempted a model call')
    required = {'mandatory': (312, 72), 'repeat': (48, 0), 'unedited': (96, 24), 'post': (0, 0)}
    required.update({a['ledger_scope']: (0, 144) for a in attempts})
    results = {}
    for scope, (slots, solves) in required.items():
        group = [row for row in rows if row['scope'] == scope]
        counts = Counter()
        for row in group:
            counts[row['stage'], row['unit']] += row['multiplicity']
        cap = scope_caps[scope]
        planned = {(stage, unit): count for stage, entry in cap['stages'].items()
                   for unit, count in entry['counts'].items()}
        if counts != planned or sum(r['unit'].startswith('call_') for r in group) != slots:
            raise ProtocolStop(f'Dry run did not exercise every planned slot and local unit for {scope}')
        if any(not r['completed'] for r in group if r['unit'] != 'corpus_gate'):
            raise ProtocolStop(f'Dry run reported an incomplete unit in {scope}')
        if sum(r.get('solves', 0) for r in group) != solves:
            raise ProtocolStop(f'Dry run solve counts differ in {scope}')
        if any(r.get('failure') for r in group):
            raise ProtocolStop(f'Dry run infrastructure failure in {scope}')
        results[scope] = {'stub_slots': slots, 'solves': solves, 'attempted_calls': 0,
                          'measured': {clock: sum(r[clock] for r in group) for clock in CLOCKS}, 'cap': cap['total']}
    summary = bench.read(out / 'summary.json')
    if (summary['corpus']['reports'], summary['corpus']['scheduled_trials'],
            summary['unedited']['screen_eligible']['count']) != (72, 108, 24):
        raise ProtocolStop('Stub score did not exercise all three schedules')
    return results


def seal_and_request(dev, out, methods, selected, attempts, checks):
    plans = {}
    for name, item in methods['live_plans'].items():
        path = dev / 'plans' / f'{name}.json'
        save(path, item)
        plans[name] = bench.checksum(path)
    for name in SCOPES:
        path = dev / 'plans' / f'block-{name}.json'
        save(path, methods['live_plans']['with_both']['blocks'][name])
        plans[f'block-{name}'] = bench.checksum(path)
    dry_paths = ('seed_search.jsonl', 'manifest.json', 'ledger.jsonl', 'scored.json', 'budget.json',
                 'dry_score_inputs.json', 'dry_scoring_process.json',
                 'mandatory/manifest.json', 'repeat/manifest.json', 'unedited/manifest.json')
    freeze = {**methods, 'methods_sha256': bench.checksum(dev / 'methods.json'),
              'selected_fixture_seed': selected, 'seed_attempts': attempts, 'dry_run_path': str(out.relative_to(ROOT)),
              'dry_run_hashes': files_hashes(out, dry_paths), 'dry_run_checks': checks,
              'dry_run_spend': scorer.total_cost(load_rows(out / 'ledger.jsonl')), 'plan_sha256': plans,
              'dry_run_harness_stop': bench.read(out / 'budget.json')['prior_harness_stop'],
              'sealed_at': stamp()}
    freeze_path = dev / 'freeze.json'
    save(freeze_path, freeze)
    request = {
        'purpose': 'Run the newly frozen baseline structural-report review comparison after the zero-call dry run',
        'estimated_calls': 456,
        'plan': 'Approve the 312-call mandatory collection and indicate whether to include 48 repeat calls and up to '
                '96 calls for eligible unedited reports. The repeat-only expansion has 360 calls. The CLI identifiers '
                'are gpt-6.1-sol, gpt-6-astra and gpt-6.1-terra. Every block seals separately. '
                'All 24 producer proposals will be generated in fresh sessions.',
        'freeze_sha256': bench.checksum(freeze_path), 'plans': {name: {'sha256': plans[name], 'calls': item['calls'],
           'solves': item['solves'], **{clock: item['total'][clock] for clock in CLOCKS}}
           for name, item in methods['live_plans'].items()},
        'optional_blocks': {name: {'sha256': plans[f'block-{name}'],
                                   **{key: methods['live_plans']['with_both']['blocks'][name][key]
                                      for key in ('calls', 'solves', 'total')}} for name in ('repeat', 'unedited')},
        'approval_path': 'approvals/full.json',
        'per_call_caps_seconds': {unit.removeprefix('call_'): limits
                                  for unit, limits in methods['live_plans']['mandatory']['blocks']['mandatory']['units'].items()
                                  if unit.startswith('call_')},
        'approval_fields': {'approved': True, 'freeze_sha256': bench.checksum(freeze_path),
                            'plan_sha256': plans['mandatory'], 'calls': 312, 'repeat': False, 'unedited': False,
                            **methods['live_plans']['mandatory']['total']},
        'dry_run': {'selected_seed': selected, 'candidates': len(attempts), 'attempted_calls': 0,
                    'scopes': checks},
    }
    save(ROOT / 'llm_call_request.json', request)
    save(ROOT / 'author_request.json', {
        'question': 'Which held-out blocks do you approve for the new freeze in llm_call_request.json?',
        'options': [{'id': 'A', 'text': 'Approve mandatory, repeats, and eligible unedited reports, up to 456 calls.'},
                    {'id': 'B', 'text': 'Approve mandatory plus repeats, 360 calls.'},
                    {'id': 'C', 'text': 'Approve the mandatory 312 calls.'},
                    {'id': 'D', 'text': 'Decline the held-out collection.'}],
        'recommendation': 'A',
        'why': 'The mandatory block supplies both confirmatory endpoints and the measured automated comparison. '
               'The separate optional blocks test fresh-session stability and transfer to eligible unedited proposals.',
        'continue_meanwhile': 'Development and the full zero-call dry run are complete. The freeze and measured plans '
                              'are sealed, and no hosted held-out call has run under this freeze.'})
    full_status('A new freeze was sealed after the zero-call dry run. Hosted held-out collection awaits approval.')


def validate_freeze(path):
    if not path.is_file():
        raise ProtocolStop('A successful sealed dry-run freeze is required')
    freeze = bench.read(path)
    if freeze.get('version') != 2 or freeze['sources'] != source_hashes():
        raise ProtocolStop('Current method sources differ from the amended freeze')
    verify_files(path.parent, freeze['dev_records'])
    verify_files(path.parent, {'methods.json': freeze['methods_sha256']})
    verify_files(bench.inside(freeze['dry_run_path']), freeze['dry_run_hashes'])
    verify_files(path.parent / 'plans', {name + '.json': checksum for name, checksum in freeze['plan_sha256'].items()})
    return freeze


def full(args):
    if (args.fixture_seed, args.order_seed) != bench.FULL:
        raise ProtocolStop('The requested seeds do not match the prescribed held-out search start and order')
    freeze_path, approval = bench.inside(args.freeze), bench.inside(args.approval)
    freeze = validate_freeze(freeze_path)
    freeze_hash = bench.checksum(freeze_path)
    if not approval.is_file():
        raise ProtocolStop('The new 312-call mandatory collection requires the author’s approval for this freeze')
    auth = bench.read(approval)
    if auth.get('approved') is not True or auth.get('freeze_sha256') != freeze_hash:
        raise ProtocolStop('The approval does not bind to this freeze')
    if type(auth.get('calls')) is not int or auth['calls'] < 312:
        raise ProtocolStop('The mandatory schedule requires at least 312 approved calls')
    if any(type(auth[c]) not in (int, float) or not evidence.numeric(auth[c]) or auth[c] < 0
           for c in CLOCKS if c in auth):
        raise ProtocolStop('Invalid wall-time or CPU-time approval envelope')
    repeat, unedited = auth.get('repeat') is True, auth.get('unedited') is True
    options = [('with_both' if repeat else 'with_unedited')] if unedited else []
    if repeat:
        options.append('with_repeat')
    options.append('mandatory')
    caps = next((p for name in options if (p := freeze['live_plans'][name])['calls'] <= auth['calls'] and
                 auth.get('plan_sha256') == freeze['plan_sha256'][name] and
                 all(type(auth.get(clock)) in (float, int) and p['total'][clock] <= auth[clock] for clock in CLOCKS)), None)
    if caps is None:
        raise ProtocolStop(f'Mandatory measured plan exceeds the approval: {freeze["live_plans"]["mandatory"]["total"]}')
    if freeze['environment'] != bench.versions():
        raise ProtocolStop('The CLI or solver version changed after development')
    out = bench.inside(args.out)
    if (out / 'manifest.json').is_file():
        if bench.read(out / 'manifest.json')['freeze_sha256'] != freeze_hash:
            raise ProtocolStop('Existing collection belongs to a different freeze')
        if bench.read(out / 'authorization.json')['approval'] != auth:
            raise ProtocolStop('Existing collection belongs to a different approval')
        return
    out.mkdir(parents=True, exist_ok=False)
    started, cpu = time.perf_counter(), time.process_time()
    try:
        save(out / 'authorization.json', {'freeze_path': str(freeze_path.relative_to(ROOT)), 'approval': auth,
                                          'approved_plan': caps})
        with tempfile.TemporaryDirectory(prefix='live-packets-', dir=ROOT / '.isolated') as temporary:
            scratch = Path(temporary) / 'packet'
            scratch.mkdir()
            collect_blocks(out, caps, freeze['selected_fixture_seed'], scratch=scratch, freeze_hash=freeze_hash,
                           catalog=freeze['catalog_sha256'],
                           dry_mandatory=ROOT / freeze['dry_run_path'] / 'mandatory')
    except (BudgetStop, ProtocolStop, ValueError) as error:
        rows = load_rows(out / 'ledger.jsonl')
        save(out / 'blocked.json', {'phase': 'full', 'reason': str(error), 'timestamp': stamp(),
                                    'attempted_calls': sum(r['calls'] for r in rows), 'sealed': False})
        full_status(str(error), rows)
        raise
    finally:
        log_timing(out, started, cpu)


def full_status(reason, rows=()):
    metrics = {name: 'NA - held-out collection has not been sealed and scored' for name in scorer.METRICS}
    metrics[scorer.METRICS[0]] = sum(row['stage'] == 'review' and row['unit'] == 'review_overhead' and
                                    row['scope'] == 'mandatory' and row['completed'] for row in rows)
    save(ROOT / 'results' / 'full.json', {'metrics': metrics,
         'per_dataset': {family: {**metrics, scorer.METRICS[0]: sum(
             row['stage'] == 'review' and row['unit'] == 'review_overhead' and row['scope'] == 'mandatory' and
             row['completed'] and row['family'] == family for row in rows)} for family in fixtures.FAMILIES},
         'notes': reason})


def log_timing(out, started, cpu):
    rows = load_rows(out / 'ledger.jsonl')
    scorer_process = out / 'dry_scoring_process.json'
    separate_cpu = (bench.read(scorer_process)['child_cpu_s'] or 0.) if scorer_process.exists() else 0.
    save(out / 'timings.json', {'elapsed_wall_min': (time.perf_counter() - started) / 60.,
                               'local_cpu_min': (time.process_time() - cpu +
                                                 sum(row.get('child_cpu_s') or 0. for row in rows) + separate_cpu) / 60.,
                               'ledger_wall_min': sum(row['wall_s'] for row in rows) / 60.,
                               'ledger_cpu_min': sum(row['cpu_s'] for row in rows) / 60.,
                               'attempted_calls': sum(row['calls'] for row in rows)})
