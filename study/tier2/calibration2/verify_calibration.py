"""Verify the calibration seals, isolated S calls, and recorded cue measurements."""
from collections import Counter
from pathlib import Path
import random
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parent)]

import baseline_workflow as baseline
from baseline_recovery import live_prompt_packet
import bench
from calibration import CAL_ONE, DEV, METHODS, SCHEDULED, prior_evidence, select
from runtime import ROOT, SLOTS, Ledger, ProtocolStop, encode, load_rows, parse_vote, save
import scorer


def measure_checks(details):
    sets = {'authoritative_physical': [], 'authoritative_assembled': [],
            'authoritative_displacement': [], 'submitted_physical': [], 'submitted_assembled': []}
    scalar = Counter()
    for row in details:
        for pair in row.get('authoritative_pairs', []):
            for category in ('physical', 'assembled', 'displacement'):
                sets[f'authoritative_{category}'].append(pair[f'{category}_residual'])
        for option in row.get('options', []):
            for pair in option.get('submitted_pairs', []):
                for category in ('physical', 'assembled'):
                    sets[f'submitted_{category}'].append(pair[f'{category}_residual'])
            visible = option.get('visible', {})
            scalar['visible_paths_tested'] += visible.get('paths_tested', 0)
            scalar['visible_matching_targets'] += len(visible.get('witnesses', []))
        hidden = row.get('hidden', {})
        scalar['hidden_paths_tested'] += hidden.get('paths_tested', 0)
        scalar['hidden_matching_targets'] += len(hidden.get('witnesses', []))
    return {'vector_residuals': {name: {'minimum': min(items, default=None), 'pairs_evaluated': len(items)}
                                 for name, items in sets.items()}, 'scalar': dict(scalar)}


def verify(out):
    _, tier_one_hash, excluded = prior_evidence()
    manifest = bench.read(out / 'manifest.json')
    methods = bench.read(out / 'methods.json')
    baseline.verify_files(out, manifest['hashes'])
    baseline.verify_files(HERE, methods['sources'])
    baseline.verify_files(out, {'methods.json': bench.read(out / 'methods-seal.json')['methods_sha256'],
                                'selection.json': bench.read(out / 'selection-seal.json')['selection_sha256']})
    if (set(methods['sources']) != set(METHODS) or methods['tier_one_freeze_sha256'] != tier_one_hash
            or methods['calibration_one_manifest_sha256'] != bench.checksum(CAL_ONE / 'manifest.json')):
        raise ProtocolStop('Calibration freeze does not bind the earlier protocol evidence')
    selection = bench.read(out / 'selection.json')
    recomputed = select(out)
    if {k: v for k, v in recomputed.items() if k != 'sealed_at'} != {k: v for k, v in selection.items() if k != 'sealed_at'}:
        raise ProtocolStop('Isolated calibration selection did not reproduce')
    packets = load_rows(out / 'packets.jsonl')
    references = {r['id']: r for r in load_rows(out / 'reference.jsonl')}
    gate = bench.read(out / 'gate.json')
    attempts = load_rows(out / 'seed_search.jsonl')
    if (attempts[0]['seed'], attempts[0]['status']) != (83017, 'excluded') or attempts[-1]['status'] != 'selected':
        raise ProtocolStop('Calibration seed progression does not bind the reuse exclusion and selected seed')
    if set(gate['engineering_identities']) & excluded or len(set(gate['engineering_identities'])) != 12:
        raise ProtocolStop('Development corpus is not fixture-disjoint')
    ordered = [p for p in packets if references[p['id']]['mutation']]
    random.Random(DEV[1]).shuffle(ordered)
    if [p['id'] for p in ordered] != gate['calibration_call_order'] or len(ordered) != SCHEDULED:
        raise ProtocolStop('Calibration fault schedule cannot be reconstructed')
    calls = load_rows(out / 'calls.jsonl')
    predictions = load_rows(out / 'predictions.jsonl')
    ledger = load_rows(out / 'ledger.jsonl')
    call_cost = [row for row in ledger if row['calls']]
    if [(row['id'], row['unit'], row['calls']) for row in call_cost] != [(r['id'], 'call_S', 1) for r in calls]:
        raise ProtocolStop('Recorded calls and attempted S slots differ')
    prompt = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8') + '\n'
    for packet, call, prediction in zip(ordered[:len(calls)], calls, predictions, strict=True):
        inputs = live_prompt_packet(packet['packet'])
        if (call['role'], call['id'], call['prompt_sha256']) != (
                'S', packet['id'], bench.digest((prompt + encode(inputs)).encode('utf-8'))):
            raise ProtocolStop('A calibration call diverged from its isolated S packet')
        _, model, effort, cap = SLOTS['S']
        response = call['response']
        if (response['model'], response['effort'], response['max_final_bytes']) != (model, effort, cap):
            raise ProtocolStop('Recorded calibration subject configuration changed')
        if prediction['id'] != packet['id'] or prediction['vote'] != parse_vote(call['response'], inputs['report']):
            raise ProtocolStop('The recorded calibration verdict cannot be reproduced')
    margins = {name: [r['claims'][r['mutation']['target']]['reference_margin'] for r in references.values()
                      if r['mutation'] and r['mutation']['mechanism'] == name] for name in selection['records']}
    return {'calibration_2': {'records': selection['records'], 'scheduled': selection['scheduled'], 'attempted': selection['attempted'],
                              'valid': selection['valid'], 'selected_mechanisms': selection['selected'], 'stop': selection['stop']},
            'seed_attempts': attempts, 'cell_counts': gate['assignment_counts'],
            'routine_eligible': sum(r['screen']['status'] == 'PASS' for r in references.values()),
            'anchors': sum(not r['mutation'] for r in references.values()),
            'claim_counts': dict(Counter(v['reference']['type'] for r in references.values() for v in r['claims'].values())),
            'reference_margin_ranges': {name: [min(items), max(items)] for name, items in margins.items()},
            'cue_gate': measure_checks(load_rows(out / 'cue_gate.jsonl')),
            'calibration_2_cost': scorer.total_cost(ledger)}


def pilot_costs(out):
    rows = load_rows(out / 'ledger.jsonl')
    timed = load_rows(out / 'timing/ledger.jsonl')
    required = ['call_' + role for role in ('S', 'Astra', 'Terra', 'R', 'producer')]
    required.extend(f'{operation}_{family}' for family in ('portal', 'beam')
                    for operation in ('production', 'reference', 'replay'))
    required.extend(('cue_fixture', 'cue_packet', 'cue_target', 'packet_overhead', 'arm_overhead_S', 'review_overhead'))
    measured = {}
    for unit in required:
        row = next((r for r in rows + timed if r['unit'] == unit), None)
        measured[unit] = {key: row[key] for key in ('wall_s', 'cpu_s')} if row else None
    plan = out / 'timing/budget.json'
    return {'units_seconds_first_observation': measured, 'simultaneous_human_time_measured': False,
            'budget_multiplier': 1.5, 'local_unit_floor_s': 1.,
            'timing_plan': plan.relative_to(HERE).as_posix() if plan.is_file() else None}


if __name__ == '__main__':
    destination = HERE / 'results'
    destination.mkdir(exist_ok=True)
    ledger = Ledger(destination / 'verification_ledger.jsonl', 0, scope='calibration2_post_collection')
    with ledger.measure('verification', 'verify_calibration'):
        development = HERE / 'runs/dev'
        audit = verify(development)
        save(destination / 'calibration_verification.json', audit)
        save(destination / 'pilot_costs.json', pilot_costs(development))
        selection = bench.read(development / 'selection.json')
        (development / 'results.jsonl').write_text(''.join(encode(row) + '\n' for row in selection['decisions']),
                                                   encoding='utf-8')
        save(development / 'budget.json', {'candidate_attempts': audit['seed_attempts'],
                                           'scheduled_calibration_s_calls': SCHEDULED,
                                           'post_selection_timing_calls': 4 if selection['selected'] else 0,
                                           'post_selection_partial_replays': 2 if selection['selected'] else 0})
