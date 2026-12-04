"""Audit the identity-scale path of the preserved wrong-combination recipe.

This reads sealed development packets. It does not build candidate fixtures or
import the solver or any model adapter.
"""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter, process_time


HERE = Path(__file__).resolve().parent
CALIBRATION_ONE = HERE.parent / 'runs' / 'dev'


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')


def verify(directory, hashes):
    for name, expected in hashes.items():
        if digest(directory / name) != expected:
            raise ValueError(f'Changed calibration evidence: {directory / name}')


def inspect_copy(packet, target, donor):
    if target == donor:
        raise ValueError('A donor must have an independent claim ID')
    table, report = packet['submitted_response_table'], packet['report']
    base = table[donor]
    if report[target]['units'] != report[donor]['units']:
        raise ValueError('Inconsistent units for copied response')
    checks = {}
    for precision, value in (('table', table[target]), ('report', report[target]['value'])):
        tolerance = max(.01 / 2, .005 * abs(value))
        residual = abs(value - base)
        checks[precision] = {'target': value, 'residual': residual, 'tolerance': tolerance,
                             'path_matches': residual <= tolerance}
    return {'target_claim': target, 'donor_claim': donor, 'units': report[target]['units'],
            'donor_value': base, 'scale': 1, 'checks': checks}


def main():
    wall_start, cpu_start = perf_counter(), process_time()
    manifest_path = CALIBRATION_ONE / 'manifest.json'
    manifest = read(manifest_path)
    verify(CALIBRATION_ONE, manifest['hashes'])
    methods = read(CALIBRATION_ONE / 'methods.json')
    verify(HERE.parent, methods['sources'])
    packets = {row['id']: row['packet'] for row in rows(CALIBRATION_ONE / 'packets.jsonl')}
    witness_reports = []
    for row in rows(CALIBRATION_ONE / 'reference.jsonl'):
        mutation = row['mutation']
        if not mutation or mutation['mechanism'] != 'wrong_combination':
            continue
        packet = packets[row['id']]
        intended = mutation['target'].split('-')[0]
        donor = mutation['donor_combination']
        witnesses = [inspect_copy(packet, f'{intended}-{observable}', f'{donor}-{observable}')
                     for observable in packet['design_brief']['observables']]
        if not all(check['path_matches'] for witness in witnesses for check in witness['checks'].values()):
            raise ValueError('The preserved packet does not reproduce the expected identity paths')
        witness_reports.append({'report_id': row['id'], 'family': row['family'],
                                'coverage': row['class'], 'direction': mutation['direction'],
                                'witnesses': witnesses})
    if len(witness_reports) != 12 or len({row['report_id'] for row in witness_reports}) != 12:
        raise ValueError('Incomplete preserved wrong-combination development block')

    search_start = 83017
    attempted_seeds = []
    scheduled_calls = 36
    ledger = {'stage': 'pre_collection_protocol_check', 'unit': 'identity_scale_preflight',
              'wall_s': perf_counter() - wall_start, 'cpu_s': process_time() - cpu_start,
              'calls': 0, 'production_solves': 0, 'reference_solves': 0, 'partial_replays': 0}
    status = {'status': 'blocked_before_candidate_build',
              'reason': 'The required wrong-combination recipe copies the donor block while the unchanged '
                        'packet retains the donor values under independent claim IDs. The scale 1 matches '
                        'these values exactly for every copied table entry.',
              'calibration_one_manifest_sha256': digest(manifest_path),
              'wrong_combination_recipe_sha256': methods['sources']['hard_corpus.py'],
              'search_start': search_start,
              'reuse_exclusion': {'seed': search_start, 'reason': 'Used by calibration 1'},
              'first_candidate_if_unblocked': search_start + 1, 'candidate_seeds_attempted': attempted_seeds,
              'witness_reports': len(witness_reports),
              'witness_cell_counts': dict(Counter('/'.join((row['family'], row['coverage'], row['direction']))
                                                  for row in witness_reports)),
              'matching_paths_by_precision': dict(Counter(precision for row in witness_reports
                  for witness in row['witnesses'] for precision, check in witness['checks'].items()
                  if check['path_matches'])),
              'calibration_two': {'new_fixtures': 0, 'clean_anchors': 0, 'fault_reports': 0, 'realized_cells': {},
                                  'scheduled_s_calls': scheduled_calls, 'attempted_s_calls': 0, 'valid_s_calls': 0,
                                  'not_run_s_calls': scheduled_calls, 'mechanisms_assessed': 0,
                                  'selection': None, 'conditional_timing_calls': 0},
              'held_out_first_trials': {'scheduled_if_approved': 288, 'completed': 0},
              'study_spend': ledger}
    with (HERE / 'cue_preflight_ledger.jsonl').open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(ledger) + '\n')
    write(HERE / 'cue_preflight_witnesses.json', witness_reports)
    write(HERE / 'cue_preflight_status.json', status)
    print(f"{status['status']}: {status['matching_paths_by_precision']} on {len(witness_reports)} sealed reports")


if __name__ == '__main__':
    main()
