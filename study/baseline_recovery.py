"""Verify and finish the approved on-disk collection without collecting again."""

from collections import Counter
from datetime import datetime
import random
import subprocess
import sys
import time

import baseline_workflow as workflow
import bench
import evidence
import fixtures
from runtime import ROOT, SLOTS, Ledger, ProtocolStop, encode, load_rows, save, stamp


DEV = ROOT / 'runs/dev'
FULL = ROOT / 'runs/full'
APPROVAL = ROOT / 'approvals/full.json'
BLOCKS = {'mandatory': (72, 312, 216), 'repeat': (12, 48, 0), 'unedited': (24, 96, 24)}
CLOCKS = workflow.CLOCKS
REVIEW_SLOTS = ('S', 'Astra', 'Terra', 'R')


def require(condition, message):
    if not condition:
        raise ProtocolStop(message)


def unique_index(rows, key, description):
    indexed = {key(row): row for row in rows}
    require(len(indexed) == len(rows), f'Duplicate {description}')
    return indexed


def verify_subset(freeze):
    manifest = bench.read(DEV / 'manifest.json')
    require((manifest['split'], manifest['fixture_seed'], manifest['order_seed'], manifest['trials'],
             manifest['scheduled_calls']) == ('dev', *bench.DEV, 8, 36), 'Development schedule changed')
    workflow.verify_files(DEV, {**manifest['hashes'],
                        'collection_ledger.jsonl': manifest['collection_ledger_sha256'],
                        'summary.json': bench.read(DEV / 'scored.json')['summary_sha256']})
    require(freeze['operational_setup'] == bench.read(DEV / 'setup.json'), 'Development setup changed')
    anchors = bench.read(DEV / 'anchors.json')
    require(anchors == {'published_beam_closed_form': 'PASS', 'published_portal_and_equilibrium': 'PASS',
                        'analytical_cantilever': 'PASS', 'validation_solves': 6}, 'Development anchors failed')
    evidence.gate(load_rows(DEV / 'reference.jsonl'), 2, False)


def verify_dry(freeze):
    dry = bench.inside(freeze['dry_run_path'])
    manifest = bench.read(dry / 'manifest.json')
    require(manifest['stub'] and manifest['trials'] == 108 and not (dry / 'blocked.json').exists(),
            'The zero-call prerequisite is incomplete')
    workflow.verify_files(dry, {**manifest['hashes'],
                               'collection_ledger.jsonl': manifest['collection_ledger_sha256']})
    workflow.verify_files(dry, {f'{block}/manifest.json': sha for block, sha in manifest['blocks'].items()})
    for block, (trials, slots, _) in BLOCKS.items():
        meta = bench.read(dry / block / 'manifest.json')
        require((meta['stub'], meta['trials'], meta['scheduled_slots'], meta['attempted_calls']) ==
                (True, trials, slots, 0), f'Dry block schedule changed for {block}')
        workflow.verify_files(dry / block, meta['hashes'])
    search = load_rows(dry / 'seed_search.jsonl')
    require(search == freeze['seed_attempts'] and len(search) == 2 and
            (search[0]['seed'], search[0]['status'], search[0]['reason']) ==
            (bench.FULL[0], 'rejected', 'Incomplete corpus stratum: portal uncovered [5, 7]') and
            (search[1]['seed'], search[1]['status']) == (bench.FULL[0] + 1, 'selected') and
            freeze['selected_fixture_seed'] == search[1]['seed'], 'The recorded seed search changed')
    rows = load_rows(dry / 'ledger.jsonl')
    budget = bench.read(dry / 'budget.json')
    checks = workflow.audit_dry(dry, rows, search, budget['scope_caps'])
    require(checks == freeze['dry_run_checks'] == budget['checks'] and
            not bench.read(dry / 'dry_scoring_process.json')['failure'], 'The dry-run gates changed')
    require(all(sum(r[clock] for r in rows) <= budget['total_caps'][clock] for clock in CLOCKS),
            'The dry run breached its binding plan total')
    verify_caps(rows, budget['scope_caps'], allow_local=False)
    require(bench.read(dry / 'scored.json')['summary_sha256'] == bench.checksum(dry / 'summary.json'),
            'The dry-run score seal changed')
    return dry


def verify_caps(rows, scope_caps, *, allow_local):
    stages = Counter()
    deviations = []
    for row in rows:
        scope, stage, unit = row['scope'], row['stage'], row['unit']
        caps = scope_caps[scope]
        for clock in CLOCKS:
            value = row[clock]
            key = (scope, stage, clock)
            limits = {'unit': caps['units'][unit][clock] * row['multiplicity'],
                      'stage': caps['stages'][stage][clock] - stages[key]}
            stages[key] += value
            for level, limit in limits.items():
                if value - limit <= 1e-9:
                    continue
                require(not unit.startswith('call_') and not row['calls'] and allow_local,
                        f'Binding {clock} {level} cap failed for {scope}/{stage}/{unit}')
                deviations.append({'scope': scope, 'stage': stage, 'unit': unit, 'clock': clock,
                                   'cap_level': level, 'measured_s': value, 'cap_s': limit,
                                   'excess_s': value - limit, 'event': row['event'], 'calls': row['calls']})
    return deviations


def verify_budget_and_blocks(freeze_hash, plan):
    rows = load_rows(FULL / 'ledger.jsonl')
    require([r['event'] for r in rows] == list(range(1, len(rows) + 1)), 'Live ledger events are missing or duplicated')
    collected = [r for r in rows if r['scope'] in BLOCKS or
                 (r['scope'], r['stage'], r['unit']) == ('post', 'assembly', 'assemble_block')]
    require(all(r['completed'] and r['cpu_complete'] and not r.get('stub') for r in collected),
            'A collected operation lacks completion or measured CPU')
    manifests = {}
    for name, (trials, calls, solves) in BLOCKS.items():
        block = FULL / name
        meta = bench.read(block / 'manifest.json')
        require((meta['version'], meta['kind'], meta['stub'], meta['trials'], meta['scheduled_slots'],
                 meta['attempted_calls'], meta['freeze_sha256']) == (2, name, False, trials, calls, calls, freeze_hash),
                f'{name} manifest is inconsistent with the approved block')
        require(set(meta['hashes']) == {*workflow.STREAMS, 'collection_ledger.jsonl'}, f'{name} seal is incomplete')
        workflow.verify_files(block, meta['hashes'])
        sealed_rows = load_rows(block / 'collection_ledger.jsonl')
        block_rows = [x for x in collected if x['scope'] == name]
        require(block_rows[:-1] == sealed_rows and block_rows[-1]['unit'] == 'seal_block',
                f'{name} ledger differs from its component seal')
        counts = Counter()
        for r in block_rows:
            counts[r['stage'], r['unit']] += r['multiplicity']
        caps = plan['blocks'][name]
        require(counts == {(stage, unit): n for stage, x in caps['stages'].items() for unit, n in x['counts'].items()}
                and (sum(r['calls'] for r in block_rows), sum(r.get('solves', 0) for r in block_rows)) == (calls, solves),
                f'{name} ledger does not match the approved schedule')
        manifests[name] = meta
    seal_times = [datetime.fromisoformat(meta['sealed_at']) for meta in manifests.values()]
    require(seal_times == sorted(set(seal_times)), 'Component blocks were sealed out of order')
    post = [r for r in collected if r['scope'] == 'post']
    require(len(post) == 1 and post[0]['multiplicity'] == 108 and post[0]['calls'] == post[0].get('solves', 0) == 0,
            'The historical assembly step is missing or ambiguous')
    deviations = verify_caps(collected, plan['blocks'], allow_local=True)
    require(any((d['stage'], d['unit'], d['clock'], d['cap_level'], round(d['excess_s'], 3)) ==
                ('assembly', 'assemble_block', 'wall_s', 'stage', .002) for d in deviations),
            'The recorded assembly deviation does not match the ledger and frozen cap')
    require(sum(r['calls'] for r in rows) == sum(r['calls'] for r in collected) == plan['calls'] and
            sum(r.get('solves', 0) for r in rows) == plan['solves'], 'The binding calls or solve schedule changed')
    remaining_budget(rows, plan)
    return manifests, collected, deviations


def remaining_budget(rows, plan):
    left = {clock: plan['total'][clock] - sum(r[clock] for r in rows) for clock in CLOCKS}
    require(all(n > 0 for n in left.values()), f'Binding plan time exhausted. Remaining seconds {left}')
    return left


def verify_private(dry, seed):
    """Check the saved numerical labels and gates without reading predictions."""
    mandatory = FULL / 'mandatory'
    for name in ('packets.jsonl', 'reference.jsonl'):
        require(bench.checksum(mandatory / name) == bench.checksum(dry / 'mandatory' / name),
                f'The live corpus differs from the selected and sealed numerical corpus in {name}')
    primary = load_rows(mandatory / 'reference.jsonl')
    evidence.gate(primary, 12, True)
    design = {bench.id_for(seed, family, i, kind): (family, bench.id_for(seed, family, i, 'fixture'), kind)
              for family in fixtures.FAMILIES for i in range(12) for kind in ('clean', 'covered', 'uncovered', 'unedited')}
    require(len(primary) == len({r['id'] for r in primary}) == 72, 'Primary reference coverage is incomplete')
    rng = random.Random(bench.REPEAT)
    repeated = set()
    for family in fixtures.FAMILIES:
        repeated.update(rng.sample(sorted({r['fixture'] for r in primary if r['family'] == family}), 2))
    require(load_rows(FULL / 'repeat/reference.jsonl') == [r for r in primary if r['fixture'] in repeated],
            'The repeat reference differs from the frozen fixture selection')
    clean = {r['fixture']: r for r in primary if r['class'] == 'clean'}
    optional = load_rows(FULL / 'unedited/reference.jsonl')
    sources = unique_index(load_rows(mandatory / 'sources.jsonl'), lambda r: r['fixture'], 'producer proposal')
    require(len(optional) == 24 and {r['fixture'] for r in optional} == sources.keys() == clean.keys(),
            'The reference or proposal rows do not cover all unedited fixtures')
    for row in primary + optional:
        anchor = clean[row['fixture']]
        require(design[row['id']] == (row['family'], row['fixture'], row['class']) and row['screen']['status'] == 'PASS' and
                row['coverage_map'] == anchor['coverage_map'] and len(row['claims']) == 12 and
                {k: v['reference'] for k, v in row['claims'].items()} ==
                {k: v['reference'] for k, v in anchor['claims'].items()}, 'Saved reference identity or values changed')


def live_prompt_packet(packet):
    # Canonical JSON sorted node/member tags as integers before they became JSON object keys.
    def restore_ids(section):
        result = dict(section)
        for name in ('nodes_m', 'restrained_dofs', 'members'):
            result[name] = {int(k): v for k, v in section[name].items()}
        result['load_cases'] = {case: {kind: {int(k): v for k, v in tags.items()} for kind, tags in loads.items()}
                                for case, loads in section['load_cases'].items()}
        return result

    return dict(packet, design_brief=restore_ids(packet['design_brief']),
                submitted_model=restore_ids(packet['submitted_model']))


def verify_public(collected, freeze):
    """Check scheduling, evidence sent and fresh sessions without opening reference rows."""
    original = {}
    sessions = set()
    proposals = {r['fixture']: r for r in load_rows(FULL / 'mandatory/sources.jsonl')}
    seed = freeze['selected_fixture_seed']
    fixtures_by_unedited_id = {bench.id_for(seed, family, i, 'unedited'): bench.id_for(seed, family, i, 'fixture')
                              for family in fixtures.FAMILIES for i in range(12)}
    prompt = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8') + '\n'
    for name, (trials, expected_calls, _) in BLOCKS.items():
        directory = FULL / name
        packets = load_rows(directory / 'packets.jsonl')
        predictions = load_rows(directory / 'predictions.jsonl')
        calls = load_rows(directory / 'calls.jsonl')
        call_ledger = [r for r in collected if r['scope'] == name and r['calls']]
        require(len(packets) == len(predictions) == trials and len(calls) == len(call_ledger) == expected_calls,
                f'Incomplete scheduled records in {name}')
        producers = calls[:24] if name == 'mandatory' else []
        require(set(proposals) == {r['id'] for r in producers} if producers else True,
                'Producer identity or proposal coverage failed')
        for row in producers:
            saved = proposals[row['id']]
            require(row['role'] == 'producer' and row['family'] == saved['family'] and
                    saved['producer_session'] == row['response']['session'] and
                    saved['proposal'] == bench.normalized_proposal(row['response']), 'Saved producer response changed')
        rng = random.Random(bench.FULL[1])
        shuffled = list(packets)
        rng.shuffle(shuffled)
        scope_calls = iter(calls[len(producers):])
        for sequence, (record, prediction) in enumerate(zip(shuffled, predictions), 1):
            identifier, family, packet = record['id'], record['family'], record['packet']
            slots = list(REVIEW_SLOTS)
            rng.shuffle(slots)
            trial = 2 if name == 'repeat' else 1
            require((prediction['id'], prediction['family'], prediction['trial'], prediction['sequence'],
                     prediction['slot_order'], prediction['schedule']) ==
                    (identifier, family, trial, sequence, slots, record['schedule']), f'Seeded review order changed in {name}')
            brief, table, report = (packet[k] for k in ('design_brief', 'submitted_response_table', 'report'))
            screen = evidence.screen(brief, table, report)
            require(screen['status'] == 'PASS' and packet == evidence.reviewer_packet(brief, table, report, screen),
                    f'Routine receipt or packet boundary failed in {name}')
            receipt = prediction['receipt']
            if name == 'mandatory':
                original[identifier] = record, receipt, prediction['replay_failure']
            if name == 'repeat':
                require((record, receipt, prediction['replay_failure']) == original[identifier],
                        'The repeat changed its packet or saved receipt')
            if name == 'unedited':
                source = proposals[fixtures_by_unedited_id[identifier]]
                require(source['screen'] == screen and source['proposal'] ==
                        {'submitted_response_table': table, 'report': report}, 'Unedited proposal or screen changed')
            payload = live_prompt_packet(packet)
            for slot in slots:
                call = next(scope_calls)
                data = dict(payload, replay_receipt=receipt) if slot == 'R' else payload
                require((call['id'], call['family'], call['trial'], call['role'], call['prompt_sha256']) ==
                        (identifier, family, trial, slot, bench.digest((prompt + encode(data)).encode('utf-8'))),
                        f'The saved review call does not match the scheduled slot and isolated packet in {name}')
        for call, ledger in zip(calls, call_ledger):
            role, response = call['role'], call['response']
            adapter, model, effort, cap = SLOTS[role]
            session = adapter, response['session']
            require(response['session'] and session not in sessions and not response.get('stub') and
                    (response['role'], response['model'], response['effort'], response['max_final_bytes']) ==
                    (role, model, effort, cap) and response['reported_models'] in (None, [model]),
                    f'Fresh-session or pinned-model verification failed in {name}')
            require(all(call.get(k) == ledger.get(k) for k in ('id', 'family', 'trial')) and
                    (ledger['unit'], ledger['slot'], ledger['model'], ledger['session'], ledger['calls'],
                     ledger['tokens'], ledger['failure']) == ('call_' + role, role, model, response['session'], 1,
                                                               response['tokens'], response['failure']),
                    f'Saved call metadata disagrees with the ledger in {name}')
            sessions.add(session)
    eligibility = bench.read(FULL / 'unedited/eligibility.json')
    require(eligibility == [{'fixture': row['fixture'], 'family': row['family'], 'screen': row['screen']}
                            for row in proposals.values()], 'Saved unedited eligibility changed')
    return len(sessions)


def merged_hashes():
    hashes = {}
    for name in workflow.STREAMS:
        blocks = [b for b in BLOCKS if (b != 'repeat' or name in ('predictions.jsonl', 'calls.jsonl')) and
                  (b != 'unedited' or name != 'sources.jsonl')]
        expected = bench.digest(b''.join((FULL / b / name).read_bytes() for b in blocks))
        require(bench.checksum(FULL / name) == expected, f'Assembled {name} differs from the sealed blocks')
        hashes[name] = expected
    return hashes


def export_denominators():
    summary = bench.read(FULL / 'summary.json')
    path = ROOT / 'results/full.json'
    payload = bench.read(path)
    payload['denominators'] = {'primary_fixtures': summary['corpus']['fixtures'],
                               'primary_and_strata': {name: data['denominators'] for name, data in summary['outcomes'].items()},
                               'repeat': {k: summary['repeat'][k] for k in ('fixtures', 'reports', 'faulty')},
                               'unedited': {'fixtures': summary['unedited']['outcomes']['fixtures'],
                                            **summary['unedited']['outcomes']['denominators']},
                               'unedited_eligibility': summary['unedited']['screen_eligible'],
                               'coverage_interaction_fixtures': summary['mechanism']['paired_fixture_count']}
    if payload != bench.read(path):
        save(path, payload)


def clear_resolved_request():
    path = ROOT / 'author_request.json'
    if not path.exists():
        return
    question = bench.read(path).get('question', '')
    if question.startswith('May I accept the recorded 0.002037700-second assembly-stage wall overage'):
        path.rename(ROOT / 'approvals/author_request-assembly-stop.json')
    elif question == 'How should the baseline proceed after the saved collection could not be verified or scored?':
        path.unlink()


def recover():
    score_command = ('bench.py', 'score', '--input', 'runs/full', '--bootstrap-seed', str(bench.BOOTSTRAP))
    if (FULL / 'baseline_spend.json').exists():
        # Reuse the recorded recovery. The frozen score command rechecks all component seals.
        spend = bench.read(FULL / 'baseline_spend.json')
        workflow.verify_files(FULL, {'baseline_verification.json': spend['verification_sha256'],
                                     'summary.json': spend['scored_summary_sha256']})
        audit = bench.read(FULL / 'baseline_verification.json')
        require(bench.checksum(DEV / 'freeze.json') == audit['freeze_sha256'] and
                bench.checksum(APPROVAL) == audit['approval_sha256'] and
                bench.checksum(FULL / 'manifest.json') == audit['aggregate_manifest_sha256'],
                'Completed recovery provenance changed')
        plan = workflow.validate_freeze(DEV / 'freeze.json')['live_plans']['with_both']
        remaining = remaining_budget(load_rows(FULL / 'ledger.jsonl'), plan)
        subprocess.run([sys.executable, *score_command], cwd=ROOT, check=True, timeout=min(remaining.values()))
        export_denominators()
        clear_resolved_request()
        return

    ledger = Ledger(FULL / 'ledger.jsonl', 456, scope='baseline_recovery')
    with ledger.measure('verification', 'verify_saved_collection'):
        freeze = workflow.validate_freeze(DEV / 'freeze.json')
        freeze_hash = bench.checksum(DEV / 'freeze.json')
        verify_subset(freeze)
        dry = verify_dry(freeze)
        auth = bench.read(APPROVAL)
        plan = freeze['live_plans']['with_both']
        authorization = bench.read(FULL / 'authorization.json')
        require(auth['approved'] is True and auth['repeat'] is True and auth['unedited'] is True and
                auth['freeze_sha256'] == freeze_hash and auth['plan_sha256'] == freeze['plan_sha256']['with_both'] and
                (auth['calls'], auth['solves']) == (plan['calls'], plan['solves']) == (456, 240) and
                all(plan['total'][clock] <= auth[clock] for clock in CLOCKS) and
                bench.inside(authorization['freeze_path']) == DEV / 'freeze.json' and
                authorization['approval'] == auth and authorization['approved_plan'] == plan,
                'Stored approval does not authorize the frozen complete plan')
        require(workflow.historical_spend() == freeze['historical_spend'], 'Historical spend or stops changed')
        manifests, collected, deviations = verify_budget_and_blocks(freeze_hash, plan)
        verify_private(dry, freeze['selected_fixture_seed'])
        sessions = verify_public(collected, freeze)
        hashes = merged_hashes()

    require(sessions == plan['calls'], 'The fresh-session count is incomplete')
    remaining_budget(load_rows(ledger.path), plan)
    # The recorded component seals already satisfy the required order. Commit only the missing aggregate seal.
    manifest_path = FULL / 'manifest.json'
    if not manifest_path.exists():
        with ledger.measure('sealing', 'commit_aggregate_seal'):
            ledger_path = FULL / 'collection_ledger.jsonl'
            ledger_path.write_bytes(ledger.path.read_bytes())
            save(manifest_path, {'version': 2, 'split': 'full', 'stub': False, 'sealed_at': stamp(),
                                 'freeze_sha256': freeze_hash, 'trials': 108, 'artifacts': 96,
                                 'repeat': True, 'unedited': True,
                                 'blocks': {b: bench.checksum(FULL / b / 'manifest.json') for b in manifests},
                                 'collection_ledger_sha256': bench.checksum(ledger_path), 'hashes': hashes})
    audit = {'freeze_sha256': freeze_hash, 'approval_sha256': bench.checksum(APPROVAL),
             'approved_limits': {key: auth[key] for key in ('calls', 'solves', *CLOCKS)},
             'binding_plan_totals': {**plan['total'], 'calls': plan['calls'], 'solves': plan['solves']},
             'original_collection': {key: sum(r[key] for r in collected) for key in ('calls', *CLOCKS)},
             'local_budget_deviations': deviations, 'component_seals': {b: m['sealed_at'] for b, m in manifests.items()},
             'distinct_hosted_sessions': sessions, 'resolution_before_outcome_join': True,
             'aggregate_manifest_sha256': bench.checksum(manifest_path), 'verified_at': stamp()}
    audit_path = FULL / 'baseline_verification.json'
    if not audit_path.exists():
        save(audit_path, audit)

    # The stored dev command returns immediately at its verified collection and scoring seals.
    dev_command = ('bench.py', 'dev', '--fixture-seed', str(bench.DEV[0]), '--order-seed', str(bench.DEV[1]), '--out', 'runs/dev')
    if not (FULL / 'scored.json').exists():
        with ledger.measure('verification', 'recheck_development_command'):
            subprocess.run([sys.executable, *dev_command], cwd=ROOT, check=True,
                           timeout=min(remaining_budget(load_rows(ledger.path), plan).values()))
    subprocess.run([sys.executable, *score_command], cwd=ROOT, check=True,
                   timeout=min(remaining_budget(load_rows(ledger.path), plan).values()))
    export_denominators()
    rows = load_rows(ledger.path)
    remaining = remaining_budget(rows, plan)
    require(sum(r['calls'] for r in rows) == 456 and sum(r.get('solves', 0) for r in rows) == 240,
            'Unexpected model call or solve during baseline recovery')
    save(FULL / 'baseline_spend.json', {'verification_sha256': bench.checksum(audit_path),
         'measured_total': {clock: sum(r[clock] for r in rows) for clock in CLOCKS},
         'remaining_plan_s': remaining,
         'new_post_collection': {key: sum(r[key] for r in rows if r not in collected) for key in ('calls', *CLOCKS)},
         'new_solves': 0, 'scored_summary_sha256': bench.checksum(FULL / 'summary.json')})
    clear_resolved_request()


def decision(reason):
    path = ROOT / 'author_request.json'
    archive = ROOT / 'approvals/author_request-assembly-stop.json'
    if path.exists() and not archive.exists():
        path.rename(archive)
    save(path, {'question': 'How should the baseline proceed after the saved collection could not be verified or scored?',
                'options': [{'id': 'A', 'text': 'Provide corrected or restored evidence, or confirm additional local time if the plan total is exhausted.'},
                            {'id': 'B', 'text': 'Close the baseline as incomplete and preserve the records.'}],
                'recommendation': 'A', 'why': f'{reason}. The baseline requires valid saved evidence and binding plan compliance.',
                'continue_meanwhile': 'The frozen methods and collected records are preserved. No model calls or solves were launched.'})


if __name__ == '__main__':
    try:
        recover()
    except (ProtocolStop, OSError, ValueError, KeyError, IndexError, StopIteration, subprocess.SubprocessError) as error:
        decision(str(error))
        sys.exit(str(error))
