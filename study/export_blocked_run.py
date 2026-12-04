"""Export the recorded coverage and unavailable endpoints for the stopped collection."""

from bench import expected_plan, read
from runtime import ROOT, load_rows, save
from scorer import METRICS


def main():
    run = ROOT / 'runs' / 'full'
    destination = ROOT / 'results' / 'full.json'
    if (run / 'manifest.json').exists() or (run / 'predictions.jsonl').exists():
        raise SystemExit('This export only applies to the stopped pre-review collection.')
    if destination.exists() and not read(destination)['notes'].startswith('Blocked before review.'):
        raise SystemExit('A different full results export already exists.')

    stop = read(run / 'blocked.json')
    ledger = load_rows(run / 'ledger.jsonl')
    gate, = (row for row in ledger if row['unit'] == 'corpus_gate')
    if (stop['phase'] != 'full' or stop['sealed'] or gate['completed']
            or not stop['reason'].startswith('Clean reference gate failed:')
            or any(row['stage'] == 'review' for row in ledger)):
        raise SystemExit('The recorded stop is not a clean-reference failure before review.')

    planned = expected_plan(full=True)
    scheduled_reports = planned['review']['review_overhead']
    scheduled_calls = sum(count for unit, count in planned['review'].items() if unit.startswith('call_'))
    producers = sum(row['calls'] for row in ledger if row['unit'] == 'call_producer')
    production = sum(row.get('solves', 0) for row in ledger if row['unit'].startswith('production_') and row['completed'])
    reference = sum(row.get('solves', 0) for row in ledger if row['unit'].startswith('reference_') and row['completed'])
    timings = read(run / 'timings.json')
    if producers != stop['attempted_calls'] or gate['multiplicity'] != scheduled_reports:
        raise SystemExit('Stop record and scheduled coverage disagree.')

    metrics = dict.fromkeys(METRICS, 'NA - clean-reference gate failed before review')
    metrics[METRICS[0]] = 0
    metrics[METRICS[-1]] = 'NA - neither optional collection started'
    notes = (
        f'Blocked before review. The coverage count is completed primary reviews, 0 of {scheduled_reports}. '
        f'The corpus gate was attempted for {gate["multiplicity"]} reports. The collection completed {production} '
        f'production and {reference} independent reference combination solves and attempted {producers} of '
        f'{planned["corpus"]["call_producer"]} scheduled producer calls and 0 of {scheduled_calls} scheduled reviewer '
        f'calls. There were zero replay solves. This launch took {timings["elapsed_wall_min"]:.3f} wall minutes and '
        f'{timings["local_cpu_min"]:.3f} measured local CPU minutes. Policy estimates require a sealed collection. '
        'This status export excludes spend from earlier stopped launches, which is preserved in their ledgers.'
    )
    save(destination, {'metrics': metrics, 'per_dataset': {family: metrics for family in ('portal', 'beam')},
                       'notes': notes})


if __name__ == '__main__':
    main()
