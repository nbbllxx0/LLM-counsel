"""Lock recipes and assess the three mechanisms with the single verifier."""
from collections import Counter
from math import comb
from pathlib import Path
import random
import tempfile
import time

import baseline_workflow as baseline
import bench
import evidence
from hard_corpus import MECHANISMS, build, engineering_identity
from runtime import (CODEX_CATALOG, MODEL_TIMEOUT, REPLAY_TIMEOUT, ROOT, SLOTS, Ledger,
                     ProtocolStop, append, encode, load_rows, parse_vote, prepare_codex_catalog, save, stamp)

HERE = Path(__file__).resolve().parent
DEV = (83017, 83019)
FULL = (83037, 83039)
METHODS = ('bench.py', 'hard_corpus.py', 'hard_calibration.py')
CAL_STREAMS = ('packets.jsonl', 'reference.jsonl', 'calls.jsonl', 'predictions.jsonl',
               'sources.jsonl', 'ledger.jsonl', 'seed_search.jsonl', 'gate.json', 'methods.json', 'methods-seal.json')


def local_path(raw):
    path = Path(raw).resolve()
    if not path.is_relative_to(HERE):
        raise ProtocolStop('Tier 2 output must stay inside its working folder')
    return path


def tier_one():
    path = ROOT / 'runs/dev/freeze.json'
    freeze = bench.read(path)
    if freeze['sources'] != baseline.source_hashes():
        raise ProtocolStop('Tier 1 frozen source hashes differ')
    if freeze['models'] != bench.read(bench.ROOT / 'runs/dev/methods.json')['models']:
        raise ProtocolStop('Tier 1 model settings differ across preserved records')
    if freeze['models'] != {name: list(settings) for name, settings in SLOTS.items()} or (
            freeze['timeouts_s'] != {'model': MODEL_TIMEOUT, 'replay': REPLAY_TIMEOUT}):
        raise ProtocolStop('The runtime policy differs from the Tier 1 freeze')
    paths = [ROOT / 'runs/dev', ROOT / 'runs/full']
    for directory in paths:
        manifest = bench.read(directory / 'manifest.json')
        baseline.verify_files(directory, {'packets.jsonl': manifest['hashes']['packets.jsonl']})
    identities = {engineering_identity(row['packet']['design_brief']) for directory in paths
                  for row in load_rows(directory / 'packets.jsonl')}
    if len(identities) != 28:
        raise ProtocolStop('Tier 1 engineering identity registry is incomplete')
    return freeze, bench.checksum(path), identities


def sources(family, brief, prod):
    scalars = evidence.read_scalars(brief, prod)
    return {'submitted_response_table': scalars, 'report': evidence.render(brief, scalars)}


def producer_prompt(brief, prod):
    prompt = (ROOT / 'producer_prompt.txt').read_text(encoding='utf-8')
    return prompt + '\n' + encode({'design_brief': brief, 'production_solver_tables_SI': prod})


def check_environment(ledger, directory, frozen):
    with ledger.measure('corpus', 'environment'):
        if bench.versions() != frozen['environment']:
            raise ProtocolStop('Workstation launch versions differ from the Tier 1 freeze')
    with ledger.measure('corpus', 'codex_tool_catalog') as (cost, remaining):
        cost['child_cpu_s'] = prepare_codex_catalog(directory, min(10., remaining))
    if bench.checksum(directory / CODEX_CATALOG) != frozen['catalog_sha256']:
        raise ProtocolStop('Tool-disabled CLI catalog differs from the Tier 1 freeze')


def exact_upper(count, n):
    """One-sided Clopper–Pearson limit, found by inverting the binomial CDF."""
    if count == n:
        return 1.
    low, high = 0., 1.
    for _ in range(70):
        p = (low + high) / 2
        cdf = sum(comb(n, k) * p**k * (1 - p)**(n - k) for k in range(count + 1))
        if cdf > .05:
            low = p
        else:
            high = p
    return (low + high) / 2


def select(out):
    baseline.verify_files(out, bench.read(out / 'manifest.json')['hashes'])
    references = {r['id']: r for r in load_rows(out / 'reference.jsonl') if r['mutation']}
    predictions = {r['id']: r for r in load_rows(out / 'predictions.jsonl')}
    scheduled = bench.read(out / 'gate.json')['calibration_call_order']
    decisions = []
    for identifier in scheduled:
        row = references[identifier]
        vote = predictions.get(identifier, {}).get('vote')
        decisions.append({'id': identifier, 'mechanism': row['mutation']['mechanism'], 'vote': vote,
                          'valid': bool(vote and vote['code'] == 'valid'),
                          'caught': bool(vote and any(row['claims'][key]['truth'] == 'consequential'
                                                     for key in vote['forwarded']))})
    validity = len(decisions) == 36 and all(row['valid'] for row in decisions)
    records = {}
    for mechanism in MECHANISMS:
        slots = [r for r in decisions if r['mechanism'] == mechanism]
        count = sum(row['caught'] for row in slots)
        valid = sum(row['valid'] for row in slots)
        upper = exact_upper(count, 12) if valid == 12 else None
        records[mechanism] = {
            'catches': count, 'denominator': 12, 'valid': valid,
            'counts_by_disposition': dict(Counter(r['vote']['disposition'] if r['vote'] else 'missing' for r in slots)),
            'one_sided_exact_95_upper': upper,
            'selected': validity and 4 <= count <= 8 and upper < .90,
        }
    selected = [m for m in MECHANISMS if records[m]['selected']]
    stop = (None if selected else 'invalid_calibration' if not validity else
            'all_at_ceiling' if all(row['catches'] == 12 for row in records.values()) else 'no_qualifying_mechanism')
    result = {'version': 1, 'tier': 2, 'records': records, 'decisions': decisions, 'selected': selected,
              'stop': stop, 'scheduled': 36, 'attempted': len(predictions),
              'valid': sum(row['valid'] for row in decisions),
              'calibration_manifest_sha256': bench.checksum(out / 'manifest.json'),
              'sealed_at': stamp()}
    save(out / 'selection.json', result)
    return result


def calibrate(out, frozen, freeze_hash, excluded):
    out.mkdir(parents=True)
    started, cpu = time.perf_counter(), time.process_time()
    methods = {'version': 1, 'tier': 2, 'tier_one_freeze_sha256': freeze_hash,
               'sources': baseline.files_hashes(HERE, METHODS), 'models': SLOTS,
               'environment': frozen['environment'], 'seeds': {'development': DEV, 'held_out': FULL, 'bootstrap': 73063},
               'mechanisms': MECHANISMS, 'scheduled_s_calls': 36, 'scheduled_other_calls_before_selection': 0,
               'replays_before_selection': 0, 'candidate_fixture_count': 12,
               'selection_rule': {'denominator': 12, 'catch_range': [4, 8], 'maximum_upper_exclusive': .90,
                                  'one_sided_confidence': .95, 'requires_all_valid': True},
               'timing_role_schedule': ['producer', 'Sol', 'Claude', 'R'],
               'timing_packet_rule': {'seed': DEV[1], 'producer': 'first shuffled source',
                                      'added_reviewers': 'first two shuffled calibration packets',
                                      'replay': 'first shuffled calibration packet per family',
                                      'R': 'first shuffled calibration packet'},
               'sealed_at': stamp()}
    save(out / 'methods.json', methods)
    save(out / 'methods-seal.json', {'methods_sha256': bench.checksum(out / 'methods.json'), 'sealed_at': stamp()})
    baseline.verify_files(HERE, methods['sources'])
    ledger = Ledger(out / 'ledger.jsonl', 36)
    seed = DEV[0]
    while True:
        try:
            packets, labels, inputs, identities = build(seed, True, MECHANISMS, excluded, ledger)
        except evidence.CorpusRejection as error:
            append(out / 'seed_search.jsonl', {'seed': seed, 'status': 'rejected', 'reason': str(error)})
            seed += 1
        else:
            append(out / 'seed_search.jsonl', {'seed': seed, 'status': 'selected'})
            break
    baseline.block_files(out, packets, labels)
    for owner, (family, brief, prod) in inputs.items():
        append(out / 'sources.jsonl', {'fixture': owner, 'family': family, 'proposal': sources(family, brief, prod),
                                      'stub': True, 'normalize_repairs': [], 'normalize_fallback': None})
    faults = {r['id'] for r in labels if r['mutation']}
    scheduled = [r for r in packets if r['id'] in faults]
    random.Random(DEV[1]).shuffle(scheduled)
    save(out / 'gate.json', {'status': 'PASS', 'fixture_seed': seed, 'engineering_identities': identities,
                             'fixtures': len(identities), 'clean_anchors': len(identities), 'reports': len(packets),
                             'faulty_reports': len(faults), 'calibration_call_order': [r['id'] for r in scheduled],
                             'assignment_counts': {m: dict(Counter('/'.join((r['family'], r['class'], r['mutation']['direction']))
                                                   for r in labels if r['mutation'] and r['mutation']['mechanism'] == m))
                                                   for m in MECHANISMS}})
    # Store the calibration corpus input for scheduled post-selection producer timing.
    save(out / 'timing_inputs.json', inputs)
    with tempfile.TemporaryDirectory(prefix='tier2-calibration-', dir=out) as tmp:
        scratch = Path(tmp) / 'empty'
        scratch.mkdir()
        check_environment(ledger, scratch.parent, frozen)
        review = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8')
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
            print(f'Calibration S: {index}/36 ({vote["code"]})', flush=True)
            if bench.is_workspace_start_failure(response):
                break
    sessions = [r['response']['session'] for r in load_rows(out / 'calls.jsonl') if r['response']['session']]
    if len(sessions) != len(set(sessions)):
        raise ProtocolStop('Calibration reused a hosted session')
    save(out / 'manifest.json', {'version': 1, 'tier': 2, 'split': 'calibration',
                                 'hashes': baseline.files_hashes(out, (*CAL_STREAMS, 'timing_inputs.json')),
                                 'sealed_at': stamp()})
    result = select(out)
    rows = load_rows(out / 'ledger.jsonl')
    save(out / 'timings.json', {'elapsed_wall_min': (time.perf_counter() - started) / 60,
                                'runner_cpu_min': (time.process_time() - cpu) / 60,
                                'calls': sum(r['calls'] for r in rows), 'solves': sum(r.get('solves', 0) for r in rows)})
    return result


def develop(args):
    if (args.fixture_seed, args.order_seed) != DEV:
        raise ProtocolStop('Tier 2 development seeds differ from the frozen schedule')
    out = local_path(args.out)
    frozen, freeze_hash, excluded = tier_one()
    if out.exists():
        baseline.verify_files(out, bench.read(out / 'manifest.json')['hashes'])
        baseline.verify_files(HERE, bench.read(out / 'methods.json')['sources'])
        selection = bench.read(out / 'selection.json')
        if selection['calibration_manifest_sha256'] != bench.checksum(out / 'manifest.json'):
            raise ProtocolStop('Calibration selection provenance failed')
    else:
        selection = calibrate(out, frozen, freeze_hash, excluded)
    if selection['stop']:
        print('Tier 2 stopped at the calibration gate:', selection['stop'], flush=True)
        return
    from hard_workflow import time_roles
    time_roles(out, frozen, selection)
