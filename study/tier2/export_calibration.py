"""Export the sealed S-only calibration and the held-out status."""
from collections import Counter
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import baseline_workflow as baseline
from baseline_recovery import live_prompt_packet
import bench
from hard_calibration import exact_upper, tier_one
from hard_corpus import engineering_identity
from runtime import ROOT, Ledger, ProtocolStop, encode, load_rows, parse_vote, save
import scorer

DEV = HERE / 'runs/dev'
RESULTS = HERE / 'results'


def verify():
    manifest = bench.read(DEV / 'manifest.json')
    baseline.verify_files(DEV, manifest['hashes'])
    methods = bench.read(DEV / 'methods.json')
    baseline.verify_files(HERE, methods['sources'])
    if (tier_one()[1] != methods['tier_one_freeze_sha256']
            or bench.checksum(DEV / 'methods.json') != bench.read(DEV / 'methods-seal.json')['methods_sha256']):
        raise ProtocolStop('Tier 2 calibration did not bind the original policy and pre-call methods')
    selection = bench.read(DEV / 'selection.json')
    if selection['calibration_manifest_sha256'] != bench.checksum(DEV / 'manifest.json'):
        raise ProtocolStop('The selection does not bind the sealed calibration')
    packets = {row['id']: row for row in load_rows(DEV / 'packets.jsonl')}
    engineering_ids = {engineering_identity(live_prompt_packet(row['packet'])['design_brief'])
                       for row in packets.values()}
    prior = {engineering_identity(live_prompt_packet(row['packet'])['design_brief'])
             for name in ('dev', 'full') for row in load_rows(ROOT / 'runs' / name / 'packets.jsonl')}
    if len(engineering_ids) != 12 or len(prior) != 28 or engineering_ids & prior:
        raise ProtocolStop('Engineering fixture disjointness failed under canonical serialization')
    targets = {row['id']: row for row in load_rows(DEV / 'reference.jsonl') if row['mutation']}
    predictions = load_rows(DEV / 'predictions.jsonl')
    calls = load_rows(DEV / 'calls.jsonl')
    schedule = bench.read(DEV / 'gate.json')['calibration_call_order']
    if len(schedule) != 36 or len(set(schedule)) != 36 or len(calls) != len(predictions):
        raise ProtocolStop('Invalid calibration schedule or persisted call coverage')
    if [r['id'] for r in calls] != schedule[:len(calls)] or [r['id'] for r in predictions] != schedule[:len(calls)]:
        raise ProtocolStop('Call or prediction order differs from the frozen schedule')
    decisions = {row['id']: row for row in selection['decisions']}
    if list(decisions) != schedule:
        raise ProtocolStop('Selection disposition record differs from the frozen schedule')
    prompt = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8') + '\n'
    sessions = [row['response']['session'] for row in calls if row['response']['session']]
    if len(sessions) != len(set(sessions)):
        raise ProtocolStop('The calibration reused an inference session')
    for call, pred in zip(calls, predictions, strict=True):
        identifier = call['id']
        packet = live_prompt_packet(packets[identifier]['packet'])
        prompt_hash = bench.digest((prompt + encode(packet)).encode('utf-8'))
        vote = parse_vote(call['response'], packet['report'])
        classified = scorer.outcome(vote, targets[identifier]['claims'])
        decision = decisions[identifier]
        if (call['role'] != 'S' or call['prompt_sha256'] != prompt_hash or pred['vote'] != vote
                or decision['vote'] != vote or decision['caught'] != bool(classified['catch'])
                or decision['valid'] != (vote['code'] == 'valid')):
            raise ProtocolStop('A sealed calibration call or verified outcome does not reconstruct')
    for name, record in selection['records'].items():
        group = [x for x in decisions.values() if x['mechanism'] == name]
        count, valid = (sum(x[key] for x in group) for key in ('caught', 'valid'))
        upper = exact_upper(count, 12) if valid == 12 else None
        qualifies = selection['valid'] == 36 and valid == 12 and 4 <= count <= 8 and upper < .90
        if (len(group), count, valid, upper, qualifies) != (
                record['denominator'], record['catches'], record['valid'], record['one_sided_exact_95_upper'], record['selected']):
            raise ProtocolStop('Calibration count or prespecified eligibility decision differs')
    return selection, packets, targets


def development_metrics(targets, decisions, events):
    metrics = dict.fromkeys(scorer.METRICS, 'NA - calibration exercised the single verifier only')
    complete = [r for r in decisions if r['vote']]
    metrics.update({scorer.METRICS[0]: len(complete),
                    scorer.METRICS[1]: sum(r['caught'] for r in decisions) / len(targets),
                    scorer.METRICS[3]: sum(r['vote']['disposition'] == 'RELEASE' for r in complete) / len(targets),
                    scorer.METRICS[4]: sum(r['vote']['disposition'] != 'RELEASE' for r in complete),
                    scorer.METRICS[7]: sum(row['wall_s'] for row in events) / 60})
    return metrics


def main():
    RESULTS.mkdir(exist_ok=True)
    ledger = Ledger(RESULTS / 'calibration_post_ledger.jsonl', 0, scope='calibration_export')
    began = time.perf_counter()
    with ledger.measure('verification', 'calibration_seal_and_vote_check'):
        selection, packets, targets = verify()
    study = load_rows(DEV / 'ledger.jsonl')
    review_ids = {row['id'] for row in study if row['calls']}
    if len(review_ids) != sum(row['calls'] for row in study) or review_ids != {
            row['id'] for row in selection['decisions'] if row['vote']}:
        raise ProtocolStop('Calibration study ledger does not bind the call dispositions')
    decisions = selection['decisions']
    groups = {}
    for family in ('portal', 'beam'):
        subset = {key: r for key, r in targets.items() if r['family'] == family}
        groups[family] = development_metrics(subset, [x for x in decisions if x['id'] in subset],
                                             [x for x in study if x.get('family') == family])
    coverage = Counter(row['packet']['report'][claim]['type'] for row in packets.values()
                       for claim in row['packet']['report'])
    margins = {key: row['claims'][row['mutation']['target']]['reference_margin'] for key, row in targets.items()}
    calibration = {'seed_search': load_rows(DEV / 'seed_search.jsonl'), 'selection': selection,
                   'timings': bench.read(DEV / 'timings.json'), 'study_spend': scorer.total_cost(study),
                   'first_single_verifier_observation': next(row for row in study if row['unit'] == 'call_S'),
                   'fixture_count': len({row['fixture'] for row in targets.values()}),
                   'built_reports': len(packets), 'built_claims_by_type': dict(coverage),
                   'engineering_eligibility': sum(row['packet']['routine_receipt']['status'] == 'PASS'
                                                  for row in packets.values()),
                   'clean_anchors': len(packets) - len(targets), 'fault_reports': len(targets),
                   'source_proposals_live': 0, 'source_proposals_stub': len(load_rows(DEV / 'sources.jsonl')),
                   'reference_margin_range': [min(margins.values()), max(margins.values())]}
    with ledger.measure('release', 'write_calibration_and_status'):
        save(RESULTS / 'subset.json', {
            'metrics': development_metrics(targets, decisions, study), 'per_dataset': groups,
            'notes': 'Tier 2 development selection evidence. Only the single verifier reviewed the scheduled faults. '
                     'The clean anchors were independently checked without reviewer calls.',
            'calibration': calibration,
        })
        if selection['stop']:
            status = dict.fromkeys(scorer.METRICS, 'NA - Tier 2 held-out collection blocked by the frozen calibration gate')
            status[scorer.METRICS[0]] = 0
            save(RESULTS / 'full.json', {
                'metrics': status, 'per_dataset': dict.fromkeys(('portal', 'beam'), status),
                'notes': 'Tier 2 held-out results are unavailable. See the sealed Tier 2 calibration for the stop decision. '
                         'Completed Tier 1 results remain in the parent benchmark.',
                'status': selection['stop'], 'held_out_primary_plan': {'fixtures': 96, 'reports': 288, 'faulty': 192,
                            'clean': 96, 'planned_calls': 1248, 'attempted_calls': 0, 'completed_trials': 0},
                'post_selection_development': {'planned_calls_if_eligible': 4, 'attempted_calls': 0},
            })
    print(f'Verified and exported Tier 2 evidence in {time.perf_counter() - began:.3f} seconds')


if __name__ == '__main__':
    main()
