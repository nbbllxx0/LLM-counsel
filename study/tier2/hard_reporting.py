"""Second-tier export using frozen metrics and the prespecified directional rule."""
from collections import Counter
import shutil
from zipfile import ZIP_DEFLATED, ZipFile

import baseline_workflow as baseline
import bench
from hard_calibration import HERE
from runtime import ROOT, ProtocolStop, encode, load_rows, save, stamp
import scorer


def primary_rule(paired):
    for contrast, result in paired.items():
        if 'receipt_only' in contrast:
            continue
        fixture_bound = result['zero_event_upper_per_100_screened']
        bound = fixture_bound if result['cells_faulty']['second_only'] == 0 else result['paired_upper_per_100_screened']
        result['upper_per_100_screened'] = bound
        result['upper_method'] = 'fixture_zero_event' if fixture_bound is not None else 'paired_percentile'
        result['five_per_100'] = 'excluded' if bound < scorer.BENCHMARK else 'compatible'


def stratum_additions(rows, summary):
    boot = scorer.Bootstrap(rows, bench.BOOTSTRAP)
    faulty = [row for row in rows if row['consequential_claims']]
    mechanism_names = sorted({r['mutation']['mechanism'] for r in faulty})
    mechanism_groups = {name: [r for r in faulty if r['mutation']['mechanism'] == name] for name in mechanism_names}
    margins = {r['id']: r['claims'][r['consequential_claims'][0]]['reference_margin'] for r in faulty}
    margin_groups = {'0.02_to_0.05_inclusive': [r for r in faulty if .02 <= margins[r['id']] <= .05],
                     'above_0.05': [r for r in faulty if margins[r['id']] > .05]}
    for prefix, groups in (('mechanism', mechanism_groups), ('reference_margin', margin_groups)):
        for name, group in groups.items():
            summary['outcomes'][f'{prefix}/{name}'] = scorer.stratum(group, boot)
    summary['corpus']['hard_faults'] = {
        'mechanisms': {name: {'report_count': len(group),
                             'cells': dict(Counter('/'.join((r['family'], r['class'], r['directions'][0])) for r in group)),
                             'min_reference_margin': min(margins[r['id']] for r in group),
                             'max_reference_margin': max(margins[r['id']] for r in group),
                             'bands': {band: sum(r in members for r in group) for band, members in margin_groups.items()}}
                       for name, group in mechanism_groups.items()}}
    by_fixture = {}
    for row in rows:
        fixture = by_fixture.setdefault((row['family'], row['fixture']), {})
        fixture[row['class']] = row
    contrasts = ('R minus S', 'R minus C')
    inputs, observations = [], []
    for (family, fixture), bundle in by_fixture.items():
        record = {'family': family, 'fixture': fixture}
        effects = {}
        for contrast in contrasts:
            second, first = contrast.split(' minus ')
            by_coverage = {c: bundle[c]['outcomes'][second]['catch'] - bundle[c]['outcomes'][first]['catch']
                           for c in ('covered', 'uncovered')}
            effects[contrast] = by_coverage['covered'] - by_coverage['uncovered']
            record[contrast] = {**by_coverage, 'covered_minus_uncovered': effects[contrast]}
        record['policy_totals'] = {arm: {'catches': sum(r['outcomes'][arm]['catch'] for r in bundle.values()),
                                         'wall_s': sum(r['cost'][arm]['wall_s'] for r in bundle.values()),
                                         'local_cpu_s': sum(r['cost'][arm]['cpu_s'] for r in bundle.values())}
                                   for arm in scorer.ARMS}
        inputs.append((family, fixture, effects, {'fixtures': 1}))
        observations.append(record)
    estimates = boot.estimates(inputs, [(key, 'fixtures') for key in contrasts])
    summary['coverage_interactions'] = {key: {'estimate': sum(row[2][key] for row in inputs) / len(inputs),
                                              'interval': estimates[key], 'paired_fixtures': len(inputs)}
                                         for key in contrasts}
    summary['fixture_level_primary_observations'] = observations


def score_payload(out, ledger, manifest, setup):
    with ledger.measure('scoring', 'scoring_overhead', multiplicity=manifest['trials']):
        rows = scorer.join(load_rows(out / 'predictions.jsonl'), load_rows(out / 'reference.jsonl'),
                           load_rows(out / 'collection_ledger.jsonl'))
        if len(rows) != manifest['trials']:
            raise ProtocolStop('Isolated join changed the scheduled denominator')
        (out / 'results.jsonl').write_text(''.join(encode(row) + '\n' for row in rows), encoding='utf-8')
        summary = scorer.analysis(out, rows, manifest, ledger, setup, bench.BOOTSTRAP)
        summary['tier'] = 2
        summary['corpus']['scheduled_primary_reports'] = manifest['trials']
        summary['corpus']['scheduled_primary_fixtures'] = manifest['fixtures']
        summary['stub_dry_run_only'] = manifest['stub']
        summary['scorer_validation'] = scorer.scorer_checks()
        summary['sensitivity_inputs']['family_weights'] = {'portal': .5, 'beam': .5}
        primary_rule(summary['outcomes']['all']['paired'])
        stratum_additions(rows, summary)
        mix = next(m for m in summary['case_mix_scenarios'] if (m['prevalence'], m['covered_share_of_faults']) == (2 / 3, .5))
        summary['primary_100_report_comparison'] = {
            'fixtures': len(summary['fixture_level_primary_observations']), 'screened_reports': len(rows),
            'volume': 100, 'handling_minutes_per_id': 0, 'authoring_hours': {'C': 0, 'R': 0},
            'startup_only_wall': next(s for s in mix['automated'] if s['measure'] == 'wall_min' and not s['maintenance']),
            'yield_vs_single': {arm: mix['upgrades'][arm]['intervals']['catch'] for arm in ('C', 'R')},
            'paired_replay_vs_council_catch_yield': summary['outcomes']['all']['paired']['R minus C']['catch_yield_diff']}
        scorer.plot(out, summary)
        save(out / 'summary.json', summary)
    return summary


def package(out, ledger, manifest, summary, freeze_path=None):
    from hard_calibration import METHODS
    from hard_workflow import WORKFLOW_SOURCES

    dry = manifest['stub']
    name = 'dry_run_artifacts.zip' if dry else 'study_artifacts.zip'
    with ledger.measure('release', 'release_overhead', multiplicity=manifest['trials']):
        with ZipFile(out / name, 'w', compression=ZIP_DEFLATED, compresslevel=3) as bundle:
            for file in bench.FROZEN:
                bundle.write(ROOT / file, 'harness/' + file)
            for file in (*METHODS, *WORKFLOW_SOURCES):
                bundle.write(HERE / file, 'harness/tier2/' + file)
            for file in (*baseline.STREAMS, 'manifest.json', 'collection_ledger.jsonl', 'results.jsonl',
                         'break_even.svg', 'summary.json', 'mandatory/manifest.json'):
                bundle.write(out / file, 'records/' + file)
            if freeze_path:
                bundle.write(freeze_path, 'records/freeze.json')
    summary['cost'] = scorer.total_cost(load_rows(out / 'ledger.jsonl'))
    if freeze_path:
        dev = freeze_path.parent
        freeze = bench.read(freeze_path)
        summary['study_spend'] = {
            'calibration': scorer.total_cost(load_rows(dev / 'ledger.jsonl')),
            'timing': scorer.total_cost(load_rows(dev / 'timing/ledger.jsonl') + load_rows(dev / 'timing/profile_ledger.jsonl')),
            'seed_search': scorer.total_cost([r for r in load_rows(HERE / freeze['dry_run'] / 'ledger.jsonl')
                                              if r['scope'].startswith('seed-')]),
            'dry_run': scorer.total_cost([r for r in load_rows(HERE / freeze['dry_run'] / 'ledger.jsonl')
                                           if r['scope'] == 'mandatory']),
            'collection': scorer.total_cost([r for r in ledger.rows if r['stage'] not in ('assembly', 'scoring', 'release')]),
            'post_collection': scorer.total_cost([r for r in ledger.rows if r['stage'] in ('assembly', 'scoring', 'release')]),
            'tier_one_preserved': bench.read(ROOT / 'runs/full/baseline_spend.json'),
            'policy_setup_shared_and_charged_once_in_study_spend': True,
        }
        export_results(out, summary)
    save(out / 'summary.json', summary)
    save(out / 'scored.json', {'version': 3, 'tier': 2, 'stub': dry, 'summary_sha256': bench.checksum(out / 'summary.json'),
                               'results_sha256': bench.checksum(out / 'results.jsonl'), 'scored_at': stamp()})


def export_results(out, summary):
    payload = {'metrics': scorer.result_metrics(summary, 'all'),
               'per_dataset': {family: scorer.result_metrics(summary, family) for family in ('portal', 'beam')},
               'notes': 'Tier 2 primary first trials only. Headline metrics refer to replay assistance and the replay-minus-council bound. '
                        'Separate paired estimates, trial denominators, cost components, and conditional scenarios are in the sealed summary. '
                        'Human effort and natural error prevalence were unmeasured.',
               'comparators': {policy: {'metrics': {key: summary['outcomes']['all']['policies'][policy][metric]['rate']
                   for key, metric in [('sensitivity', 'catch'), ('false_releases', 'false_release'), ('false_flags', 'false_hold')]},
                   'notes': 'Tier 2 primary first trials'} for policy in scorer.ALL_ARMS}}
    save(out / 'numeric_results.json', payload)
    (HERE / 'results').mkdir(exist_ok=True)
    shutil.copyfile(out / 'numeric_results.json', HERE / 'results/full.json')


def score(out):
    from hard_workflow import TierLedger, audit, validate_freeze

    manifest = bench.read(out / 'manifest.json')
    if (manifest['version'], manifest['tier'], manifest['trials'], manifest['fixtures']) != (3, 2, 288, 96):
        raise ProtocolStop('Tier 2 scoring requires the sealed 288-report mandatory collection')
    baseline.verify_files(out, {**manifest['hashes'], 'collection_ledger.jsonl': manifest['collection_ledger_sha256'],
                                'mandatory/manifest.json': manifest['blocks']['mandatory']})
    baseline.verify_files(out / 'mandatory', bench.read(out / 'mandatory/manifest.json')['hashes'])
    if (out / 'scored.json').exists():
        sealed = bench.read(out / 'scored.json')
        baseline.verify_files(out, {'summary.json': sealed['summary_sha256'], 'results.jsonl': sealed['results_sha256']})
        return
    freeze_path = None
    if manifest['stub']:
        data = bench.read(out / 'score_inputs.json')
        plan, setup = data['plan'], data['setup']
    else:
        authorized = bench.read(out / 'authorization.json')
        freeze_path = HERE / authorized['freeze_path']
        freeze = validate_freeze(freeze_path)
        if bench.checksum(freeze_path) != manifest['freeze_sha256'] or authorized['approved_plan'] != bench.read(freeze_path.parent / 'plans/mandatory.json'):
            raise ProtocolStop('The collection manifest does not bind to the approval and frozen budget')
        from hard_calibration import tier_one
        setup = tier_one()[0]['operational_setup']
        plan = authorized['approved_plan']
    ledger = TierLedger(out / 'ledger.jsonl', plan['calls'], plan, scope='mandatory')
    audit(ledger, plan, stub=manifest['stub'])
    summary = score_payload(out, ledger, manifest, setup)
    package(out, ledger, manifest, summary, freeze_path)
    audit(ledger, plan, stub=manifest['stub'], post=True)
