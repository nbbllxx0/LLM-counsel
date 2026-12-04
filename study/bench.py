"""Build, review, seal and score the structural review benchmark."""
import argparse
from collections import defaultdict
from copy import deepcopy
import hashlib
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import time

import evidence
import fixtures
import production
import reference_solver
from runtime import (CODEX_LOCAL, MODEL_TIMEOUT, POLICIES, REPLAY_TIMEOUT, ROOT, SLOTS, BudgetStop, Ledger,
                     ProtocolStop, append, cli_executable, council, encode, install_codex, invoke, load_rows, model_call, parse_vote,
                     prepare_codex_catalog, replay, save, stamp, strict_json)
from validation import anchors, instrument_checks, replay_disposition

DEV = (1729, 1733)
FULL = (73037, 73039)
BOOTSTRAP = 73063
REPEAT = 73079
DEV_PROBES = ('S', 'Astra', 'Terra')
COLLECT_FILES = ('predictions.jsonl', 'reference.jsonl', 'sources.jsonl', 'packets.jsonl')
FROZEN = ('bench.py', 'fixtures.py', 'evidence.py', 'production.py', 'reference_solver.py',
          'replay_worker.py', 'runtime.py', 'model_system.txt', 'producer_prompt.txt',
          'review_prompt.txt', 'validation.py', 'scorer.py', 'baseline_workflow.py',
          'instrument_checks.py', 'baseline_recovery.py', 'requirements.txt', 'experiment.json', '.probe_cli.py')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def checksum(path):
    return digest(path.read_bytes())


def inside(raw):
    path = Path(raw).resolve()
    if not path.is_relative_to(ROOT):
        raise ValueError('Benchmark paths must be inside the workspace')
    return path


def read(path):
    return strict_json(path.read_text(encoding='utf-8'))


def id_for(seed, family, index, variant):
    return digest(encode([seed, family, index, variant]).encode())[:24]


def versions():
    result = {'python': sys.version, 'opensees': production.engine().version()}
    query = subprocess.run([cli_executable('codex'), '--version'], capture_output=True, text=True, timeout=10, check=True)
    result['codex'] = query.stdout.strip()
    return result


def ensure_solver(ledger):
    try:
        production.engine()
    except ModuleNotFoundError:
        with ledger.measure('validation', 'solver_install') as (cost, _remaining):
            installed = invoke([sys.executable, '-m', 'pip', '--isolated', 'install', '--target', str(ROOT / '.deps'),
                                '-r', str(ROOT / 'requirements.txt')], '', ROOT, 180.)
            cost.update(child_cpu_s=installed['child_cpu_s'], failure=installed['failure'])
            if installed['failure']:
                raise ProtocolStop('Workspace-local solver installation failed: ' + installed['stderr'])
        production.engine()


def expected_plan(full, repeat=False, unedited=False):
    n, report_count = (12, 72) if full else (2, 8)
    fixtures_total = 2 * n
    planned = {'corpus': {'codex_tool_catalog': 1, 'call_producer': fixtures_total, 'fixture': fixtures_total,
                          'producer_overhead': fixtures_total, 'corpus_gate': report_count},
               'review': {'packet_overhead': report_count, 'review_overhead': report_count,
                          **{'arm_overhead_' + arm: report_count for arm in ('S', 'C', 'R')},
                          'packet_R': report_count,
                          **{'call_' + slot: report_count for slot in ('S', 'Astra', 'Terra', 'R')}},
               'scoring': {'scoring_overhead': report_count}, 'release': {'release_overhead': report_count}}
    for family in fixtures.FAMILIES:
        planned['corpus']['production_' + family] = 3 * n
        planned['corpus']['reference_' + family] = 3 * n
        planned['review']['replay_' + family] = report_count // 2
    if unedited:
        planned['corpus']['unedited_gate'] = fixtures_total
        planned['corpus']['corpus_gate'] += fixtures_total
        planned['review']['packet_overhead'] += fixtures_total
        planned['review']['review_overhead'] += fixtures_total
        planned['review']['packet_R'] += fixtures_total
        for arm in ('S', 'C', 'R'):
            planned['review']['arm_overhead_' + arm] += fixtures_total
        for slot in ('S', 'Astra', 'Terra', 'R'):
            planned['review']['call_' + slot] += fixtures_total
        for family in fixtures.FAMILIES:
            planned['review']['replay_' + family] += n
    if repeat:
        planned['review']['packet_overhead'] += 12
        planned['review']['review_overhead'] += 12
        planned['review']['packet_R'] += 12
        for arm in ('S', 'C', 'R'):
            planned['review']['arm_overhead_' + arm] += 12
        for slot in ('S', 'Astra', 'Terra', 'R'):
            planned['review']['call_' + slot] += 12
    for stage, unit in [('scoring', 'scoring_overhead'), ('release', 'release_overhead')]:
        planned[stage][unit] += (12 if repeat else 0) + (24 if unedited else 0)
    return planned


def budgets(rows):
    observations = defaultdict(list)
    for row in rows:
        observations[row['unit']].append(row)
    dev_gate_reports = expected_plan(False)['corpus']['corpus_gate']

    def observed_per_unit(row, clock):
        count = row.get('multiplicity', 1)
        if row['unit'] == 'corpus_gate':
            # Earlier development records measured the whole eight-report gate as one batch.
            count = max(count, dev_gate_reports)
        return row[clock] / count

    # Native Windows process accounting advances in 15.625 ms ticks on this workstation.
    cpu_quantum = .015625 if os.name == 'nt' else time.get_clock_info('process_time').resolution
    units = {unit: {clock: 1.5 * max((cpu_quantum if clock == 'cpu_s' else 0.),
                                    max(observed_per_unit(row, clock) for row in values))
                     for clock in ('wall_s', 'cpu_s')}
             for unit, values in observations.items() if all(row['cpu_complete'] for row in values)}
    # Unedited screening applies the same routine and reference operations as the corpus fixture unit.
    if 'fixture' in units:
        units['unedited_gate'] = units['fixture']
    plans = {}
    for name, rep, uns in [('mandatory', False, False), ('with_repeat', True, False),
                           ('with_unedited', False, True), ('with_both', True, True)]:
        schedule = expected_plan(True, rep, uns)
        missing = sorted({unit for stage in schedule.values() for unit in stage if unit not in units})
        stages = {stage: {'counts': counts, **{clock: sum(units[unit][clock] * count for unit, count in counts.items())
                                               for clock in ('wall_s', 'cpu_s')}}
                  for stage, counts in schedule.items()} if not missing else {}
        plans[name] = {'units': units, 'stages': stages, 'missing_units': missing,
                       'calls': 312 + (48 if rep else 0) + (96 if uns else 0),
                       'solves': 216 + (24 if uns else 0),
                       'total': {clock: sum(s[clock] for s in stages.values()) for clock in ('wall_s', 'cpu_s')}
                       if stages else None}
    return {'factor': 1.5, 'unit_basis': 'maximum measured development observation per unit and clock',
            'cpu_measurement_quantum_s': cpu_quantum, 'plans': plans}


def call_saved(ledger, records, out, stage, slot, prompt, directory, **fields):
    identity = (fields['id'], fields.get('trial', 0), slot)
    prompt_hash = digest(prompt.encode('utf-8'))
    if identity in records:
        data = records[identity]
        if data['prompt_sha256'] != prompt_hash:
            raise ProtocolStop('Saved model call prompt differs from current prompt')
        return data['response']
    response = model_call(ledger, stage, slot, prompt, directory, **fields)
    record = dict(fields, role=slot, prompt_sha256=prompt_hash, response=response)
    append(out / 'calls.jsonl', record)
    records[identity] = record
    return response


def is_workspace_start_failure(response):
    stderr = response.get('stderr', '') + response.get('stdout', '')
    return ('failed to initialize in-process app-server' in stderr
            or 'ENOENT: no such file' in stderr or response['failure'] == 'launch_failure')


def verify_dev_models(out, ledger, directory):
    path = out / 'model_verification.jsonl'
    saved = {row['role']: row for row in load_rows(path)}
    prompt = 'This is a CLI configuration check with no engineering data. Return only {"decision":"ABSTAIN"}.'
    catalog = {entry['slug']: entry for entry in read(directory.parent / 'codex-review-catalog.json')['models']}
    failures = []
    for role in DEV_PROBES:
        if role not in saved:
            response = model_call(ledger, 'model_verification', role, prompt, directory)
            response['catalog_reported_model'] = catalog[SLOTS[role][1]]['slug']
            vote = parse_vote(response, ())
            response['verification_disposition'] = 'verified' if (
                vote['code'] == 'valid' and vote['disposition'] == 'ABSTAIN' and response['session']
                and response['reported_models'] in (None, [SLOTS[role][1]])) else 'failed'
            saved[role] = response
            append(path, response)
        response = saved[role]
        if (response['verification_disposition'] != 'verified' or response['model'] != SLOTS[role][1]
                or response['effort'] != SLOTS[role][2] or response['catalog_reported_model'] != SLOTS[role][1]):
            failures.append(response['model'])
        else:
            print(f'Verified {role} using {response["model"]}', flush=True)
    if failures:
        raise ProtocolStop(f'Model verification failed for {", ".join(failures)}. See model_verification.jsonl.')
    if len({response['session'] for response in saved.values()}) != len(DEV_PROBES):
        raise ProtocolStop('Identifier verification reused a hosted session')
    return {role: {key: response[key] for key in ('model', 'reported_models', 'catalog_reported_model', 'effort',
                                                  'verification_disposition', 'session')}
            for role, response in saved.items()}


def normalized_proposal(response):
    if not response['failure']:
        try:
            return strict_json(response['text'])
        except (TypeError, ValueError):
            pass
    return None


def solve_corpus(ledger, seed, full):
    arrays = []
    n = 12 if full else 2
    for family, index, brief in fixtures.fixtures(seed, n):
        fixture = id_for(seed, family, index, 'fixture')
        prod, ref = {}, {}
        for combo in fixtures.COMBINATIONS:
            with ledger.measure('corpus', 'production_' + family, id=fixture, family=family, combination=combo, solves=1):
                prod[combo] = production.solve(brief, brief['combinations'][combo])
            with ledger.measure('corpus', 'reference_' + family, id=fixture, family=family, combination=combo, solves=1):
                ref[combo] = reference_solver.solve(brief, brief['combinations'][combo])
        arrays.append((family, index, brief, fixture, prod, ref))
    return arrays


def build_corpus(out, ledger, directory, calls, seed, full, unedited, numerical_only=False, *, arrays=None, stub=False):
    private_rows, packets, sources = [], [], []
    n = 12 if full else 2
    setup = random.Random(seed ^ 0xC2B2AE35)
    if arrays is None:
        arrays = solve_corpus(ledger, seed, full)
    for family, index, brief, fixture, prod, ref in arrays:
        with ledger.measure('corpus', 'producer_overhead', id=fixture, family=family):
            evidence.set_limits(brief, prod, setup)
            scalars = evidence.read_scalars(brief, prod)
            ref_scalars = evidence.read_scalars(brief, ref)
            if any(abs(scalars[key] - ref_scalars[key]) > 1e-8 * max(1., abs(ref_scalars[key])) for key in scalars):
                raise ProtocolStop('Independent reference and production solvers disagree before rendering')
            data = {'design_brief': brief, 'production_solver_tables_SI': prod}
            prompt = (ROOT / 'producer_prompt.txt').read_text(encoding='utf-8') + '\n' + encode(data)
        if numerical_only:
            response, proposed = None, None
        else:
            stub_proposal = {'submitted_response_table': scalars, 'report': evidence.render(brief, scalars)} if stub else None
            response = dispatch(ledger, calls, out, 'corpus', 'producer', prompt, directory,
                                id=fixture, family=family, stub=stub_proposal)
            if is_workspace_start_failure(response) and not full:
                raise ProtocolStop('A CLI could not initialize its fresh session. See calls.jsonl.')
            proposed = normalized_proposal(response)
        with ledger.measure('corpus', 'fixture', id=fixture, family=family):
            submitted, report, repairs, fallback = evidence.normalize(brief, prod, proposed)
            clean_receipt = evidence.screen(brief, submitted, report)
            proposed_receipt = evidence.screen(brief, proposed.get('submitted_response_table'), proposed.get('report')) if isinstance(proposed, dict) else {'status': 'FAIL', 'reason': 'no_scoreable_proposal'}
            sources.append({'fixture': fixture, 'family': family, 'proposal': proposed, 'normalize_repairs': repairs,
                            'normalize_fallback': fallback if response else None, 'screen': proposed_receipt,
                            'producer_session': response['session'] if response else None})
            development_variant = 'covered' if (index + fixtures.FAMILIES.index(family)) % 2 == 0 else 'uncovered'
            variants = ('clean', 'covered', 'uncovered') if full else ('clean', development_variant)
            for variant in variants:
                if variant == 'clean':
                    table, claims, mutation, receipt = submitted, report, None, clean_receipt
                else:
                    table, claims, mutation = evidence.mutate(brief, submitted, family, index, variant)
                    receipt = evidence.screen(brief, table, claims)
                artifact = id_for(seed, family, index, variant)
                packet = evidence.reviewer_packet(brief, table, claims, receipt)
                packets.append({'id': artifact, 'family': family, 'packet': packet, 'schedule': 'primary'})
                private_rows.append({'id': artifact, 'class': variant, 'family': family, 'fixture': fixture,
                                     'screen': receipt, 'claims': evidence.label(brief, claims, ref), 'mutation': mutation,
                                     'coverage_map': {**evidence.COVERAGE, 'observable': brief['observables']['D']}})
        if unedited:
            with ledger.measure('corpus', 'unedited_gate', id=fixture, family=family):
                if proposed_receipt['status'] == 'PASS':
                    artifact = id_for(seed, family, index, 'unedited')
                    table, claims = proposed['submitted_response_table'], proposed['report']
                    packet = evidence.reviewer_packet(brief, table, claims, proposed_receipt)
                    packets.append({'id': artifact, 'family': family, 'packet': packet, 'schedule': 'unedited'})
                    private_rows.append({'id': artifact, 'class': 'unedited', 'family': family, 'fixture': fixture,
                                         'screen': proposed_receipt, 'claims': evidence.label(brief, claims, ref),
                                         'mutation': None, 'coverage_map': {**evidence.COVERAGE, 'observable': brief['observables']['D']}})
    with ledger.measure('corpus', 'corpus_gate', multiplicity=len(packets)):
        evidence.gate([row for row in private_rows if row['class'] != 'unedited'], n, full)
        if not full:
            save(out / 'corpus_validation.json', instrument_checks(packets[0]['packet'], private_rows))
        for name, rows in [('sources.jsonl', sources), ('packets.jsonl', packets), ('reference.jsonl', private_rows)]:
            for row in rows:
                append(out / name, row)
        for name in COLLECT_FILES:
            (out / name).touch(exist_ok=True)
    return packets, private_rows


def dispatch(ledger, records, out, stage, slot, prompt, directory, **fields):
    stub = fields.pop('stub', None)
    if stub is None:
        return call_saved(ledger, records, out, stage, slot, prompt, directory, **fields)
    if ledger.call_limit != 0 or ledger.attempts:
        raise ProtocolStop('Stub mode requires a zero-call ledger')
    with ledger.measure(stage, 'call_' + slot, slot=slot, stub=True, **fields):
        response = {'text': encode(stub), 'failure': None, 'session': None, 'stdout': '', 'stderr': '', 'stub': True}
        append(out / 'calls.jsonl', dict(fields, role=slot, prompt_sha256=digest(prompt.encode('utf-8')), response=response))
    return response


def review_all(out, ledger, directory, calls, packets, order_seed, repeat_ids, *, stub=False, start_trial=1, saved_receipts=None):
    existing = {(row['id'], row['trial']): row for row in load_rows(out / 'predictions.jsonl')}
    receipts = {artifact: row['receipt'] for (artifact, trial), row in existing.items() if trial == 1}
    failures = {artifact: row['replay_failure'] for (artifact, trial), row in existing.items() if trial == 1}
    rng = random.Random(order_seed)
    first = list(packets)
    rng.shuffle(first)
    second = [row for row in packets if row['id'] in repeat_ids]
    rng.shuffle(second)
    review_prompt = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8')
    if saved_receipts is not None:
        for artifact, (receipt, failure) in saved_receipts.items():
            receipts[artifact], failures[artifact] = receipt, failure
    for trial, schedule in [(start_trial, first), (2, second)]:
        for sequence, record in enumerate(schedule, 1):
            artifact, family, packet = record['id'], record['family'], record['packet']
            slots = ['S', 'Astra', 'Terra', 'R']
            rng.shuffle(slots)
            if (artifact, trial) in existing:
                continue
            keys = {'id': artifact, 'family': family, 'trial': trial}
            if trial == 1 and artifact not in receipts:
                receipt, failure = replay(ledger, 'review', packet['design_brief'],
                                          packet['submitted_response_table'][evidence.COVERAGE['claim_id']], directory, **keys)
                receipts[artifact], failures[artifact] = receipt, failure
            receipt, failure = receipts[artifact], failures[artifact]
            with ledger.measure('review', 'packet_overhead', **keys):
                base = review_prompt + '\n' + encode(packet)
            with ledger.measure('review', 'packet_R', **keys, charge=['R']):
                assisted = review_prompt + '\n' + encode(dict(packet, replay_receipt=receipt))
            raw = {}
            for slot in slots:
                reply = None
                if stub:
                    reply = {'decision': 'RELEASE'}
                    if slot == 'R' and receipt['status'] == 'discrepancy':
                        reply = {'decision': 'HOLD', 'claim_id': receipt['claim_id'], 'reason': 'Replay discrepancy.'}
                raw[slot] = dispatch(ledger, calls, out, 'review', slot, assisted if slot == 'R' else base,
                                     directory, **keys, stub=reply)
                if is_workspace_start_failure(raw[slot]) and not ledger.budget:
                    raise ProtocolStop(f'The {slot} slot could not initialize a fresh session. See calls.jsonl.')
            votes, policies = decide(ledger, packet['report'], raw, failure, keys)
            with ledger.measure('review', 'review_overhead', **keys):
                prediction = dict(keys, schedule=record['schedule'], sequence=sequence, timestamp=stamp(),
                                  slot_order=slots, votes=votes, policies=policies, receipt=receipt, replay_failure=failure)
                append(out / 'predictions.jsonl', prediction)
            if sequence == 1 or sequence % 8 == 0:
                print(f'Trial {trial}, processed {sequence}/{len(schedule)} reports, {ledger.attempts} calls', flush=True)


def decide(ledger, report, raw, replay_failure, keys):
    with ledger.measure('review', 'arm_overhead_S', **keys, charge=['S', 'C']):
        s = parse_vote(raw['S'], report)
    with ledger.measure('review', 'arm_overhead_C', **keys, charge=['C']):
        astra, terra = (parse_vote(raw[role], report) for role in ('Astra', 'Terra'))
        c = council([s, astra, terra])
    with ledger.measure('review', 'arm_overhead_R', **keys, charge=['R']):
        assisted = parse_vote(raw['R'], report)
        r = replay_disposition(assisted, replay_failure)
    return {'S': s, 'Astra': astra, 'Terra': terra, 'R': assisted}, {'S': s, 'C': c, 'R': r}


def full_approval(args):
    approval = inside(args.approval)
    if not approval.is_file():
        raise ProtocolStop('Held-out runs require author approval for the complete batch')
    freeze_path = inside(args.freeze)
    if not freeze_path.is_file():
        raise ProtocolStop('Held-out runs require a successfully completed development freeze')
    auth, freeze = read(approval), read(freeze_path)
    if auth.get('approved') is not True or auth.get('freeze_sha256') != checksum(freeze_path):
        raise ProtocolStop('Approval does not authorize this frozen protocol')
    if freeze['sources'] != {name: checksum(ROOT / name) for name in FROZEN}:
        raise ProtocolStop('Current source differs from the development freeze')
    if freeze['environment'] != versions():
        raise ProtocolStop('CLI or solver version differs from the development freeze')
    budget, repeat, unedited = select_plan(auth, freeze['budgets']['plans'])
    return budget, repeat, unedited, checksum(freeze_path), freeze_path


def select_plan(auth, plans):
    if type(auth.get('calls')) is not int or auth['calls'] < 312:
        raise ProtocolStop('Approval must cover at least the 312-call mandatory batch')
    for clock in ('wall_s', 'cpu_s'):
        if clock in auth and (type(auth[clock]) not in (int, float) or auth[clock] < 0):
            raise ProtocolStop(f'Invalid author envelope for {clock}')
    repeat, unedited = auth.get('repeat') is True, auth.get('unedited') is True
    order = []
    if unedited:
        order.append(('with_both' if repeat else 'with_unedited', repeat, True))
    if repeat:
        order.append(('with_repeat', True, False))
    order.append(('mandatory', False, False))
    for name, rep, unedited in order:
        candidate = plans[name]
        if candidate['missing_units'] or candidate['calls'] > auth['calls']:
            continue
        if all(clock not in auth or candidate['total'][clock] <= auth[clock] for clock in ('wall_s', 'cpu_s')):
            return {**candidate, 'plan': name, 'dropped_optional': [label for label, use, approved in
                    [('unedited', unedited, auth.get('unedited')), ('repeat', rep, auth.get('repeat'))]
                    if approved is True and not use]}, rep, unedited
    mandatory = plans['mandatory']
    raise ProtocolStop(f'Mandatory batch does not fit the measured or approved envelope: '
                       f'{mandatory["calls"]} calls, {mandatory["solves"]} solves, time {mandatory["total"]}, '
                       f'missing units {mandatory["missing_units"]}')


def collect(args):
    full = args.action == 'full'
    if (args.fixture_seed, args.order_seed) != (FULL if full else DEV):
        raise ProtocolStop('Requested fixture and order seeds do not match the specified split')
    budget, repeat, unedited, freeze_hash, freeze_path = full_approval(args) if full else (None, False, False, None, None)
    out = inside(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if (out / 'manifest.json').exists():
        return out
    start_wall, start_cpu = time.perf_counter(), time.process_time()
    ledger = Ledger(out / 'ledger.jsonl', budget['calls'] if full else 36 + len(DEV_PROBES), budget)
    initial_events = len(ledger.rows)
    prior_timing = read(out / 'timings.json') if (out / 'timings.json').exists() else {}
    calls = {(r['id'], r.get('trial', 0), r['role']): r for r in load_rows(out / 'calls.jsonl')}
    isolation = ROOT / '.isolated'
    isolation.mkdir(exist_ok=True)
    try:
        if any(is_workspace_start_failure(r['response']) for r in calls.values()):
            raise ProtocolStop('Recorded CLI startup failure blocks this collection. See calls.jsonl.')
        if not full and not CODEX_LOCAL.is_file():
            with ledger.measure('validation', 'codex_install') as (cost, _remaining):
                try:
                    cost['child_cpu_s'] = install_codex(isolation)
                except OSError as error:
                    raise ProtocolStop(f'Cannot install the pinned Codex CLI: {error}') from error
        with tempfile.TemporaryDirectory(prefix='packet-', dir=isolation) as scratch:
            directory = Path(scratch) / 'packet'
            directory.mkdir()
            with ledger.measure('corpus', 'codex_tool_catalog') as (cost, remaining):
                cost['child_cpu_s'] = prepare_codex_catalog(directory.parent, min(10., remaining))
                (out / 'codex-review-catalog.json').write_bytes((directory.parent / 'codex-review-catalog.json').read_bytes())
            model_verification = {} if full else verify_dev_models(out, ledger, directory)
            if not full and not any(row['unit'] == 'anchors' and row['completed'] for row in ledger.rows):
                ensure_solver(ledger)
                with ledger.measure('validation', 'anchors', solves=6):
                    save(out / 'anchors.json', anchors())
            if (out / 'packets.jsonl').exists():
                packets = load_rows(out / 'packets.jsonl')
                private = load_rows(out / 'reference.jsonl')
                evidence.gate([r for r in private if r['class'] != 'unedited'], 12 if full else 2, full)
            else:
                packets, private = build_corpus(out, ledger, directory, calls, args.fixture_seed, full, unedited)
            repeat_ids = set()
            if repeat:
                rng = random.Random(REPEAT)
                for family in fixtures.FAMILIES:
                    pool = sorted({r['fixture'] for r in private if r['family'] == family})
                    selection = set(rng.sample(pool, 2))
                    repeat_ids.update(r['id'] for r in private if r['fixture'] in selection and r['class'] != 'unedited')
            del private
            review_all(out, ledger, directory, calls, packets, args.order_seed, repeat_ids)
        rows = load_rows(out / 'predictions.jsonl')
        scheduled_calls = sum(r['calls'] for r in ledger.rows if r['stage'] in ('corpus', 'review'))
        if len(rows) != len(packets) + len(repeat_ids) or scheduled_calls != 4 * len(rows) + (24 if full else 4):
            raise ProtocolStop('Collection row or call coverage does not match the realized schedule')
        completed = [r for r in calls.values() if r['response']['session']]
        sessions = [(SLOTS[r['role']][0], r['response']['session']) for r in completed]
        sessions.extend((SLOTS[role][0], info['session']) for role, info in model_verification.items())
        if len(sessions) != len(set(sessions)):
            raise ProtocolStop('A hosted model session was reused across slots')
        if not full and set(SLOTS) - {r['role'] for r in completed if r['response']['text'] is not None}:
            raise ProtocolStop('Development did not observe a completed hosted response in every model role')
        save(out / 'manifest.json', {'version': 1, 'split': args.action, 'sealed_at': stamp(),
                                     'fixture_seed': args.fixture_seed, 'order_seed': args.order_seed,
                                     'freeze_sha256': freeze_hash, 'freeze_path': str(freeze_path.relative_to(ROOT)) if full else None,
                                     'approved_budget': budget, 'repeat': repeat, 'unedited': unedited,
                                     'artifacts': len(packets), 'trials': len(rows), 'calls': ledger.attempts,
                                     'scheduled_calls': scheduled_calls, 'model_verification': model_verification,
                                     'hashes': {name: checksum(out / name) for name in (*COLLECT_FILES, 'calls.jsonl',
                                                *(() if full else ('model_verification.jsonl',)))},
                                     'collection_ledger_sha256': checksum(out / 'ledger.jsonl')})
    except (ProtocolStop, BudgetStop, ValueError) as error:
        save(out / 'blocked.json', {'phase': args.action, 'timestamp': stamp(), 'reason': str(error),
                                    'attempted_calls': ledger.attempts, 'sealed': False})
        raise
    finally:
        save(out / 'timings.json', {'elapsed_wall_min': prior_timing.get('elapsed_wall_min', 0.) + (time.perf_counter() - start_wall) / 60,
                                    'local_cpu_min': prior_timing.get('local_cpu_min', 0.) + ((time.process_time() - start_cpu)
                                                      + sum((r.get('child_cpu_s') or 0) for r in ledger.rows[initial_events:])) / 60,
                                    'attempted_calls': ledger.attempts,
                                    'first_units': {unit: next(r for r in ledger.rows if r['unit'] == unit)
                                                    for unit in dict.fromkeys(r['unit'] for r in ledger.rows)}})
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    for action in ('dev', 'full'):
        command = commands.add_parser(action)
        command.add_argument('--fixture-seed', type=int, required=True)
        command.add_argument('--order-seed', type=int, required=True)
        command.add_argument('--out', required=True)
        if action == 'full':
            command.add_argument('--freeze', required=True)
            command.add_argument('--approval', required=True)
    score = commands.add_parser('score')
    score.add_argument('--input', required=True)
    score.add_argument('--bootstrap-seed', type=int, required=True)
    dry = commands.add_parser('dry-run')
    for seed in ('fixture', 'order', 'bootstrap', 'repeat'):
        dry.add_argument(f'--{seed}-seed', type=int, required=True)
    dry.add_argument('--dev', required=True)
    dry.add_argument('--out', required=True)
    instrument = commands.add_parser('instrument', help='Validate development instruments with zero model calls')
    instrument.add_argument('--out', required=True)
    args = parser.parse_args()
    if args.action == 'instrument':
        from instrument_checks import run
        run(inside(args.out))
    elif args.action == 'score':
        if args.bootstrap_seed != BOOTSTRAP:
            parser.error('bootstrap seed differs from the frozen seed')
        destination = inside(args.input)
        if not (destination / 'manifest.json').is_file():
            raise ProtocolStop('Scoring requires the sealed collection manifest')
        if read(destination / 'manifest.json')['version'] == 2:
            import baseline_workflow
            baseline_workflow.score(destination, dev=inside('runs/dev'))
        else:
            from scorer import score_and_export
            score_and_export(destination, args.bootstrap_seed)
    elif args.action in ('dry-run', 'full'):
        import baseline_workflow
        if args.action == 'dry-run':
            baseline_workflow.dry_run(args)
        else:
            baseline_workflow.full(args)
    else:
        destination = collect(args)
        if args.action == 'dev':
            from scorer import score_and_export
            score_and_export(destination, BOOTSTRAP)


if __name__ == '__main__':
    try:
        main()
    except (ProtocolStop, BudgetStop) as error:
        sys.exit(str(error))
