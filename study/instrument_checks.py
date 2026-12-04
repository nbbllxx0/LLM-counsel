"""Run the development numerical and scoring checks without hosted calls."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import tempfile
import time

from evidence import COVERAGE
from runtime import ROOT, Ledger, abstain, append, council, load_rows, replay, save
from scorer import (METRICS, NA, analysis, scorer_checks, setup_measure, join, total_cost)
from validation import anchors, replay_disposition


def instrument_predictions(packets, reference, receipts):
    truth = {r['id']: r for r in reference}
    rows, model_records = [], []
    for i, artifact in enumerate(packets):
        identifier, family = artifact['id'], artifact['family']
        receipt, failure = receipts[identifier]
        key = {'id': identifier, 'family': family, 'trial': 1}
        faults = [claim for claim, label in truth[identifier]['claims'].items() if label['truth'] == 'consequential']
        target = faults[0] if faults else 'G-D'
        hold = {'disposition': 'HOLD', 'forwarded': [target], 'reason': 'Deterministic test stub', 'code': 'valid'}
        release = dict(abstain('valid'), disposition='RELEASE')
        votes = {'S': hold if i % 3 == 1 else release, 'Astra': hold, 'Terra': hold if i % 3 == 2 else release,
                 'R': hold if receipt['status'] == 'discrepancy' else release}
        rows.append(dict(key, schedule='primary', votes=votes, receipt=receipt, replay_failure=failure,
                         policies={'S': votes['S'], 'C': council([votes[s] for s in ('S', 'Astra', 'Terra')]),
                                   'R': replay_disposition(votes['R'], failure)}))
        for role in votes:
            model_records.append(dict(key, stage='review', unit='call_' + role, slot=role, calls=1,
                                      wall_s=1., cpu_s=.25, cpu_complete=True, tokens={'input_tokens': 5}))
    return rows, model_records


def blocked_results(instrument, pilot_source):
    from bench import budgets, read

    if (pilot_source / 'freeze.json').exists():
        return
    measured = load_rows(instrument / 'ledger.jsonl')
    attempted = load_rows(pilot_source / 'ledger.jsonl')
    diagnosis = read(instrument / 'validation.json')
    caps = budgets(measured + [row for row in attempted if row['calls'] and not row.get('failure')])
    save(pilot_source / 'budget.json', caps)
    first = read(pilot_source / 'timings.json') if (pilot_source / 'timings.json').exists() else {}
    observations = {r['unit']: r for r in reversed(measured)}
    observations.update(first.get('first_units', {}))
    calls = sum(r['calls'] for r in attempted)
    save(ROOT / 'results' / 'pilot_costs.json', {
        'status': 'incomplete', 'measured_workstation_development': first,
        'separate_numerical_instrument': read(instrument / 'timings.json'),
        'first_observations': observations, 'full_plan': caps,
        'attempted_subscription_calls': calls, 'complete_live_timings': False})
    metrics = {key: NA + 'live development review did not complete' for key in METRICS}
    metrics[METRICS[0]] = diagnosis['reports_eligible']
    per_dataset = {name: {**metrics, METRICS[0]: count} for name, count in diagnosis['reports_by_family'].items()}
    save(ROOT / 'results' / 'subset.json', {'metrics': metrics, 'per_dataset': per_dataset,
        'notes': (f"Partial development validation. {diagnosis['reports_eligible']} numerical instrument reports passed the routine check, "
                  f"with {diagnosis['clean_controls']} verified clean controls and {diagnosis['action_reversals']} independently verified consequential errors. "
                  f"Attempted subscription CLI calls in live development: {calls}. Completed paired reviews: 0. "
                  'Deterministic scorer checks are instrument observations and provide no model performance estimates. Human effort was unmeasured.')})


def run(out):
    from bench import DEV, build_corpus, decide, ensure_solver, versions

    if (out / 'validation.json').exists():
        blocked_results(out, ROOT / 'runs' / 'dev')
        return
    start_wall, start_cpu = time.perf_counter(), time.process_time()
    out.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(out / 'ledger.jsonl', call_limit=0)
    isolation = ROOT / '.isolated'
    isolation.mkdir(exist_ok=True)
    ensure_solver(ledger)
    with ledger.measure('validation', 'anchors', solves=6):
        save(out / 'anchors.json', anchors())
    with tempfile.TemporaryDirectory(prefix='instrument-', dir=isolation) as directory:
        packets, reference = build_corpus(out, ledger, Path(directory), {}, DEV[0], False, False, numerical_only=True)
        receipts = {}
        for artifact in packets:
            packet = artifact['packet']
            key = {'id': artifact['id'], 'family': artifact['family'], 'trial': 1}
            receipts[artifact['id']] = replay(ledger, 'review', packet['design_brief'],
                packet['submitted_response_table'][COVERAGE['claim_id']], Path(directory), **key)
            with ledger.measure('review', 'packet_overhead', **key):
                from runtime import encode
                packet_prompt = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8') + '\n' + encode(packet)
                assert set(packet) == {'design_brief', 'submitted_model', 'submitted_response_table', 'report', 'routine_receipt'}
                assert packet_prompt
            with ledger.measure('review', 'packet_R', **key, charge=['R']):
                assert encode(dict(packet, replay_receipt=receipts[artifact['id']][0]))
            raw = {role: {'failure': None, 'text': '{"decision":"RELEASE"}'} for role in ('S', 'Astra', 'Terra', 'R')}
            _votes, states = decide(ledger, packet['report'], raw, receipts[artifact['id']][1], key)
            with ledger.measure('review', 'review_overhead', **key):
                assert states['S']['disposition'] == 'RELEASE'
                append(out / 'instrument_replays.jsonl', dict(key, receipt=receipts[artifact['id']][0], failure=receipts[artifact['id']][1]))
        broken = deepcopy(packets[0]['packet']['design_brief'])
        del broken['combinations']['SVC']
        _receipt, failure = replay(ledger, 'validation', broken, 0., Path(directory),
                                   id='failure-probe', family=packets[0]['family'], trial=0)
        assert failure == 'nonzero_exit' and _receipt['status'] == 'execution_failure'
    for row in reference:
        receipt, failure = receipts[row['id']]
        assert failure is None
        assert receipt['status'] == ('discrepancy' if row['class'] == 'covered' else 'match')
    observed = instrument_predictions(packets, reference, receipts)
    setup = setup_measure(out, ledger, packets, observed[0], versions())
    with ledger.measure('scoring', 'scoring_overhead', multiplicity=len(packets)):
        joined = join(observed[0], reference, ledger.rows + observed[1])
        checks = scorer_checks(joined)
        analysis_input = {'split': 'dev', 'repeat': False, 'unedited': False, 'trials': len(joined)}
        summary = analysis(out, joined, analysis_input, ledger, setup, 73063)
        assert summary['outcomes']['all']['denominators'] == {'screened': 8, 'faulty': 4, 'clean': 4}
        assert summary['replay']['covered']['discrepancies_forwarded'] == 2
        assert summary['council_agreement']['all']['same_correct']['count'] > 0
        assert summary['mechanism']['coverage_interaction'] is None
        assert summary['case_mix_scenarios'] == []
        save(out / 'scorer_validation.json', checks)
    with ledger.measure('release', 'release_overhead', multiplicity=len(packets)):
        from zipfile import ZIP_DEFLATED, ZipFile
        with ZipFile(out / 'instrument_artifacts.zip', 'w', compression=ZIP_DEFLATED) as bundle:
            for name in ('anchors.json', 'corpus_validation.json', 'scorer_validation.json', 'instrument_replays.jsonl'):
                bundle.write(out / name, name)
    status = {'scope': 'Numerical and deterministic development instruments only',
              'fixtures': len({row['fixture'] for row in reference}), 'reports_eligible': len(packets),
              'reports_by_family': dict(Counter(p['family'] for p in packets)),
              'clean_controls': sum(r['class'] == 'clean' for r in reference),
              'action_reversals': sum(c['truth'] == 'consequential' for r in reference for c in r['claims'].values()),
              'smallest_action_reversal_reference_margin': min(c['reference_margin'] for r in reference for c in r['claims'].values() if c['truth'] == 'consequential'),
              'valid_receipts': len(receipts), 'unexpected_replay_failures': 0, 'model_attempts': 0,
              'calls_in_scorer_tests': 'Deterministic test records in memory only', 'tests': checks}
    save(out / 'validation.json', status)
    save(out / 'timings.json', {'elapsed_wall_min': (time.perf_counter() - start_wall) / 60,
                                'local_cpu_min': ((time.process_time() - start_cpu)
                                                  + sum((r.get('child_cpu_s') or 0) for r in ledger.rows)) / 60,
                                'cost': total_cost(ledger.rows)})
    blocked_results(out, ROOT / 'runs' / 'dev')
    print(f"Numerical instrument passed {len(packets)} reports and {len(receipts)} partial replays, zero model calls", flush=True)
