"""Seal and run the authors' two-mechanism calibration using only the fixed S slot."""
from collections import Counter
from pathlib import Path
import random
import tempfile
import time

import baseline_workflow as baseline
from baseline_recovery import live_prompt_packet
import bench
import evidence
from hard_calibration import DEV, FULL, check_environment, exact_upper, sources
from runtime import MODEL_TIMEOUT, REPLAY_TIMEOUT, ROOT, SLOTS, BudgetStop, Ledger, ProtocolStop, append, encode, load_rows, parse_vote, save, stamp
import scorer

from amended_corpus import MECHANISMS, build, engineering_identity

HERE = Path(__file__).resolve().parent
WITHDRAWN = ROOT / 'runs/withdrawn-6.2-subjects'
CAL_ONE = WITHDRAWN / 'tier2/runs/dev'
METHODS = ('bench.py', 'calibration.py', 'amended_corpus.py', 'cue_gate.py', 'mechanics.py',
           '../hard_calibration.py', '../hard_corpus.py', 'verify_calibration.py', 'experiment.json')
SCHEDULED = 24


def local_path(raw):
    path = Path(raw).resolve()
    if not path.is_relative_to(HERE):
        raise ProtocolStop('Calibration 2 files must stay in its separate working folder')
    return path


def prior_evidence():
    freeze_path = ROOT / 'runs/dev/freeze.json'
    frozen = bench.read(freeze_path)
    if frozen['version'] != 2 or frozen['sources'] != baseline.source_hashes():
        raise ProtocolStop('Calibration requires the amended Tier 1 method freeze')
    dry = bench.inside(ROOT / frozen['dry_run_path'])
    baseline.verify_files(dry, frozen['dry_run_hashes'])
    baseline.verify_files(freeze_path.parent, {**frozen['dev_records'],
                                              'methods.json': frozen['methods_sha256']})
    freeze_hash = bench.checksum(freeze_path)
    if frozen['models'] != {role: list(settings) for role, settings in SLOTS.items()}:
        raise ProtocolStop('Calibration subject policies differ from the amended Tier 1 freeze')
    # The selected dry corpus fixes engineering identities before live producer wording is generated.
    directories = (freeze_path.parent, dry / 'mandatory')
    identities = set()
    for directory in directories:
        manifest = bench.read(directory / 'manifest.json')
        baseline.verify_files(directory, {'packets.jsonl': manifest['hashes']['packets.jsonl']})
        identities.update(engineering_identity(live_prompt_packet(r['packet'])['design_brief'])
                          for r in load_rows(directory / 'packets.jsonl'))
    previous = bench.read(CAL_ONE / 'manifest.json')
    baseline.verify_files(CAL_ONE, previous['hashes'])
    baseline.verify_files(WITHDRAWN / 'tier2', bench.read(CAL_ONE / 'methods.json')['sources'])
    identities.update(engineering_identity(live_prompt_packet(r['packet'])['design_brief'])
                      for r in load_rows(CAL_ONE / 'packets.jsonl'))
    if len(identities) != 40:
        raise ProtocolStop('Prior fixture identity registry does not contain all 40 fixtures')
    return frozen, freeze_hash, identities


def candidate_schedule(count, development):
    reports = count * 3
    return {'corpus': {**{f'{role}_{family}': count * 3 // 2 for family in ('beam', 'portal')
                           for role in ('production', 'reference')}, 'design_fixture': count,
                       'fixture': count, 'cue_fixture': count, 'cue_packet': reports,
                       'cue_target': count * 2, 'corpus_gate': reports}}


def search(out, excluded):
    from amended_workflow import TierLedger, audit

    path = out / 'ledger.jsonl'
    seed = DEV[0] + 1
    measurements = None
    append(out / 'seed_search.jsonl', {'seed': DEV[0], 'status': 'excluded', 'reason': 'Used by calibration 1'})
    while True:
        plan = baseline.budget(candidate_schedule(12, True), measurements, stub=True) if measurements else None
        ledger = TierLedger(path, 0, plan, scope=f'seed-{seed}')
        details = []
        record = {'seed': seed, 'scope': ledger.scope}
        try:
            corpus = build(seed, True, MECHANISMS, excluded, ledger, details)
        except evidence.CorpusRejection as error:
            record.update(status='rejected', reason=str(error))
        except (ProtocolStop, BudgetStop) as error:
            record.update(status='stopped', reason=str(error))
            append(out / 'seed_search.jsonl', record)
            raise
        else:
            record['status'] = 'selected'
        finally:
            for detail in details:
                append(out / 'cue_gate.jsonl', {'seed': seed, **detail})
        if measurements is None:
            measurements = baseline.observed_units(ledger.rows, stub=True)
            plan = baseline.budget(candidate_schedule(12, True), measurements, stub=True)
        record['budget'] = audit(ledger, plan, stub=True)
        if any(record['budget']['observed'][clock] > plan['total'][clock] for clock in baseline.CLOCKS):
            append(out / 'seed_search.jsonl', {**record, 'status': 'stopped', 'reason': 'Binding candidate cap exceeded'})
            raise BudgetStop('Calibration 2 candidate exceeded its binding total')
        append(out / 'seed_search.jsonl', record)
        if record['status'] == 'selected':
            return seed, corpus
        seed += 1


def seal_methods(out, frozen, freeze_hash):
    methods = {'version': 2, 'tier': 2, 'calibration': 2, 'amendment_date': '2026-11-19',
               'tier_one_freeze_sha256': freeze_hash, 'tier_one_sources': frozen['sources'],
               'calibration_one_manifest_sha256': bench.checksum(CAL_ONE / 'manifest.json'),
               'sources': baseline.files_hashes(HERE, METHODS), 'models': SLOTS, 'environment': frozen['environment'],
               'sensitivity_inputs': frozen['sensitivity_inputs'],
               'timeouts_s': {'model': MODEL_TIMEOUT, 'replay': REPLAY_TIMEOUT},
               'seeds': {'development': DEV, 'held_out': FULL, 'bootstrap': 73063},
               'mechanisms': MECHANISMS, 'scheduled_s_calls': SCHEDULED,
               'other_calls_before_selection': 0, 'replays_before_selection': 0,
               'candidate_fixtures': 12, 'parity_cell_counts': {'even': 2, 'odd': 1},
               'wrong_combination_excluded': 'The copied response has an independent scale-1 alias under the donor claim.',
               'own_alias_rule': 'Exclude both own-claim aliases for every precision and the hidden reference target.',
               'selection_rule': {'denominator': 12, 'catch_range': [4, 8], 'upper_limit_exclusive': .90,
                                  'one_sided_confidence': .95, 'requires_all_valid': True},
               'timing_roles': ['producer', 'Astra', 'Terra', 'R'],
               'timing_rule': {'seed': DEV[1], 'producer': 'first shuffled source',
                               'Astra_and_Terra': 'first and second shuffled faulty development packets',
                               'R_and_replay': 'first packet overall and first packet in each family'},
               'sealed_at': stamp()}
    save(out / 'methods.json', methods)
    save(out / 'methods-seal.json', {'methods_sha256': bench.checksum(out / 'methods.json'), 'sealed_at': stamp()})


def collect(out, scheduled, frozen):
    ledger = Ledger(out / 'ledger.jsonl', SCHEDULED, scope='calibration2')
    review = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8')
    with tempfile.TemporaryDirectory(prefix='calibration2-', dir=out) as tmp:
        scratch = Path(tmp) / 'empty'
        scratch.mkdir()
        check_environment(ledger, scratch.parent, frozen)
        records = {}
        for index, row in enumerate(scheduled, 1):
            keys = {'id': row['id'], 'family': row['family'], 'trial': 1}
            with ledger.measure('review', 'packet_overhead', **keys):
                prompt = review + '\n' + encode(row['packet'])
            response = bench.dispatch(ledger, records, out, 'review', 'S', prompt, scratch, **keys)
            with ledger.measure('review', 'arm_overhead_S', **keys, charge=['S', 'C']):
                vote = parse_vote(response, row['packet']['report'])
            with ledger.measure('review', 'review_overhead', **keys):
                append(out / 'predictions.jsonl', {**keys, 'sequence': index, 'vote': vote})
            print(f'Calibration 2 S: {index}/{SCHEDULED} ({vote["code"]})', flush=True)
            if vote['code'] != 'valid' or not response['session']:
                break


def select(out):
    manifest = out / 'manifest.json'
    baseline.verify_files(out, bench.read(manifest)['hashes'])
    refs = {r['id']: r for r in load_rows(out / 'reference.jsonl') if r['mutation']}
    predictions = {r['id']: r['vote'] for r in load_rows(out / 'predictions.jsonl')}
    calls = {r['id']: r for r in load_rows(out / 'calls.jsonl')}
    decisions = []
    sessions = [r['response']['session'] for r in calls.values() if r['response']['session']]
    for identifier in bench.read(out / 'gate.json')['calibration_call_order']:
        ref, vote = refs[identifier], predictions.get(identifier)
        recorded = calls.get(identifier)
        valid = bool(vote and vote['code'] == 'valid' and recorded and recorded['response']['session'])
        decisions.append({'id': identifier, 'family': ref['family'], 'coverage': ref['class'],
                          'direction': ref['mutation']['direction'], 'mechanism': ref['mutation']['mechanism'],
                          'vote': vote, 'attempted': recorded is not None, 'valid': valid,
                          'disposition': vote['disposition'] if vote is not None else 'unrun',
                          'caught': bool(valid and any(ref['claims'][key]['truth'] == 'consequential'
                                                       for key in vote['forwarded']))})
    valid = len(decisions) == len(sessions) == len(set(sessions)) == SCHEDULED and all(r['valid'] for r in decisions)
    details = {}
    for mechanism in MECHANISMS:
        slots = [r for r in decisions if r['mechanism'] == mechanism]
        count = sum(r['caught'] for r in slots)
        upper = exact_upper(count, len(slots)) if all(row['valid'] for row in slots) else None
        details[mechanism] = {'catches': count, 'denominator': len(slots), 'valid': sum(r['valid'] for r in slots),
                              'counts_by_disposition': dict(Counter(r['disposition'] for r in slots)),
                              'one_sided_exact_95_upper': upper,
                              'selected': valid and 4 <= count <= 8 and upper < .90}
    selected = [name for name, row in details.items() if row['selected']]
    stop = ('invalid_calibration' if not valid else None if selected else
            'all_at_ceiling' if all(r['catches'] == 12 for r in details.values()) else 'no_qualifying_mechanism')
    return {'version': 2, 'tier': 2, 'calibration': 2, 'records': details, 'decisions': decisions,
            'selected': selected, 'stop': stop, 'scheduled': SCHEDULED, 'attempted': len(calls),
            'valid': sum(r['valid'] for r in decisions), 'calibration_manifest_sha256': bench.checksum(manifest),
            'sealed_at': stamp()}


def export(out, selection=None):
    gates = bench.read(out / 'gate.json') if (out / 'gate.json').exists() else {}
    ledger = load_rows(out / 'ledger.jsonl')
    timing = out / 'timing'
    first_trials = 288
    unavailable = 'NA: Tier 2 held-out live collection has not been completed'
    outcomes = scorer.METRICS
    coverage = next(iter(outcomes))
    base_metrics = {name: unavailable for name in outcomes}
    base_metrics[coverage] = 0
    payload = {'metrics': base_metrics, 'per_dataset': {},
               'notes': 'Tier 2 calibration uses only the single verifier. Live comparison requires a successful selection, dry run and approval.',
               'calibration_stop': selection['stop'] if selection else None,
               'scheduled_primary': {'fixtures': 96, 'first_trials': first_trials}, 'completed_primary': 0}
    calibration = {'metrics': {**base_metrics, coverage: selection['valid'] if selection else 0},
                   'per_dataset': {}, 'notes': 'Calibration dispositions and catches are development selection evidence.',
                   'calibration_2': {k: v for k, v in selection.items() if k != 'decisions'} if selection else None,
                   'engineering_gate': gates,
                   'seed_search': load_rows(out / 'seed_search.jsonl'),
                   'study_spend': {'calibration_2_seed_search': scorer.total_cost([r for r in ledger if r['scope'].startswith('seed-')]),
                                   'calibration_2': scorer.total_cost([r for r in ledger if r['scope'] == 'calibration2']),
                                   'calibration_2_timing': scorer.total_cost(load_rows(timing / 'ledger.jsonl') + load_rows(timing / 'profile_ledger.jsonl')),
                                   'analytical_template_development': bench.read(HERE / 'template_probe.json')}}
    save(HERE / 'results/subset.json', calibration)
    if not (HERE / 'runs/full/scored.json').exists():
        save(HERE / 'results/full.json', payload)


def develop(args):
    if (args.fixture_seed, args.order_seed) != DEV:
        raise ProtocolStop('Calibration 2 development seeds differ from the locked schedule')
    out = local_path(args.out)
    frozen, freeze_hash, excluded = prior_evidence()
    if out.exists():
        if not (out / 'selection.json').is_file():
            raise ProtocolStop('Existing calibration 2 did not reach a selection seal; inspect its recorded stop')
        result = bench.read(out / 'selection.json')
        baseline.verify_files(out, bench.read(out / 'manifest.json')['hashes'])
        baseline.verify_files(HERE, bench.read(out / 'methods.json')['sources'])
        baseline.verify_files(out, {'selection.json': bench.read(out / 'selection-seal.json')['selection_sha256'],
                                    'methods.json': bench.read(out / 'methods-seal.json')['methods_sha256']})
        if result['calibration_manifest_sha256'] != bench.checksum(out / 'manifest.json'):
            raise ProtocolStop('Calibration 2 selection provenance failed')
    else:
        out.mkdir(parents=True)
        wall, cpu = time.perf_counter(), time.process_time()
        seal_methods(out, frozen, freeze_hash)
        try:
            seed, (packets, labels, inputs, identities) = search(out, excluded)
            baseline.block_files(out, packets, labels)
            for owner, (family, brief, prod) in inputs.items():
                append(out / 'sources.jsonl', {'fixture': owner, 'family': family, 'proposal': sources(family, brief, prod),
                                              'stub': True, 'normalize_repairs': [], 'normalize_fallback': None})
            faults = [r for r in labels if r['mutation']]
            fault_ids = {r['id'] for r in faults}
            scheduled = [r for r in packets if r['id'] in fault_ids]
            random.Random(DEV[1]).shuffle(scheduled)
            save(out / 'gate.json', {'status': 'PASS', 'fixture_seed': seed, 'engineering_identities': identities,
                                     'fixtures': len(identities), 'clean_anchors': len(identities), 'reports': len(packets),
                                     'faulty_reports': len(faults), 'calibration_call_order': [r['id'] for r in scheduled],
                                     'assignment_counts': {mechanism: dict(Counter('/'.join((r['family'], r['class'], r['mutation']['direction']))
                                                          for r in faults if r['mutation']['mechanism'] == mechanism))
                                                           for mechanism in MECHANISMS}})
            save(out / 'timing_inputs.json', inputs)
            collect(out, scheduled, frozen)
            names = ('packets.jsonl', 'reference.jsonl', 'calls.jsonl', 'predictions.jsonl', 'sources.jsonl',
                     'ledger.jsonl', 'seed_search.jsonl', 'cue_gate.jsonl', 'gate.json', 'timing_inputs.json', 'methods.json', 'methods-seal.json')
            save(out / 'manifest.json', {'version': 2, 'tier': 2, 'split': 'calibration2',
                                        'hashes': baseline.files_hashes(out, names), 'sealed_at': stamp()})
            result = select(out)
            save(out / 'selection.json', result)
            save(out / 'selection-seal.json', {'selection_sha256': bench.checksum(out / 'selection.json'), 'sealed_at': stamp()})
            (out / 'results.jsonl').write_text(''.join(encode(row) + '\n' for row in result['decisions']), encoding='utf-8')
            save(out / 'budget.json', {'candidate_attempts': load_rows(out / 'seed_search.jsonl'),
                                       'scheduled_calibration_s_calls': SCHEDULED,
                                       'post_selection_timing_calls': 4 if result['selected'] else 0,
                                       'post_selection_partial_replays': 2 if result['selected'] else 0})
        except (ProtocolStop, BudgetStop) as error:
            save(out / 'blocked.json', {'reason': str(error), 'scheduled': SCHEDULED,
                                       'attempted': sum(row['calls'] for row in load_rows(out / 'ledger.jsonl'))})
            export(out)
            raise
        finally:
            save(out / 'timings.json', {'elapsed_wall_min': (time.perf_counter() - wall) / 60,
                                       'runner_cpu_min': (time.process_time() - cpu) / 60,
                                       **scorer.total_cost(load_rows(out / 'ledger.jsonl'))})
    export(out, result)
    if result['stop']:
        if result['stop'] == 'invalid_calibration':
            save(ROOT / 'author_request.json', {
                'question': 'How should the study handle the invalid Tier 2 calibration 2?',
                'options': [{'id': 'A', 'text': 'Record the calibration failure and leave the Tier 2 claim untested.'},
                            {'id': 'B', 'text': 'Supply a new decision specifying the exact permitted work and resource limits.'}],
                'recommendation': 'A',
                'why': 'The valid-response requirement was not met. The sealed dispositions show each attempted and unrun slot.',
                'continue_meanwhile': 'The calibration evidence and Tier 1 records are preserved.'})
        print('Tier 2 stopped at the calibration 2 gate:', result['stop'], flush=True)
        return
    from amended_workflow import time_roles
    time_roles(out, frozen, result)
    export(out, result)
