"""Second-tier export using frozen metrics and the prespecified directional rule."""
from hashlib import sha256
import shutil
from zipfile import ZIP_DEFLATED, ZipFile

import baseline_workflow as baseline
import bench
from calibration import HERE, prior_evidence
from runtime import ROOT, ProtocolStop, encode, load_rows, save, stamp
import scorer
from hard_reporting import primary_rule, stratum_additions


def score_payload(out, ledger, manifest, setup, frozen_mixes=None):
    with ledger.measure('scoring', 'scoring_overhead', multiplicity=manifest['trials']):
        rows = scorer.join(load_rows(out / 'predictions.jsonl'), load_rows(out / 'reference.jsonl'),
                           load_rows(out / 'collection_ledger.jsonl'))
        if len(rows) != manifest['trials']:
            raise ProtocolStop('Isolated join changed the scheduled denominator')
        (out / 'results.jsonl').write_text(''.join(encode(row) + '\n' for row in rows), encoding='utf-8')
        summary = scorer.analysis(out, rows, manifest, ledger, setup, bench.BOOTSTRAP, frozen_mixes)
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
        write_summary(out, summary)
    return summary


def write_summary(out, summary):
    companions = ('case_mix_scenarios', 'fixture_level_primary_observations')
    compact = {k: v for k, v in summary.items() if k not in companions}
    for key in companions:
        path = out / (key + '.jsonl')
        if not path.exists():
            path.write_text(''.join(encode(row) + '\n' for row in summary[key]), encoding='utf-8')
        compact[key] = {'path': path.name, 'count': len(summary[key]), 'sha256': sha256(path.read_bytes()).hexdigest()}
    target = out / 'summary.json'
    target.write_text(encode(compact) + '\n', encoding='utf-8')
    if target.stat().st_size >= 1_000_000:
        raise ProtocolStop('Tier 2 summary exceeds its byte limit')


def package(out, ledger, manifest, summary, freeze_path=None):
    from calibration import METHODS
    from amended_workflow import WORKFLOW_SOURCES

    dry = manifest['stub']
    name = 'dry_run_artifacts.zip' if dry else 'study_artifacts.zip'
    with ledger.measure('release', 'release_overhead', multiplicity=manifest['trials']):
        with ZipFile(out / name, 'w', compression=ZIP_DEFLATED, compresslevel=3) as bundle:
            for file in bench.FROZEN:
                bundle.write(ROOT / file, 'harness/' + file)
            for file in dict.fromkeys((*METHODS, *WORKFLOW_SOURCES)):
                path = (HERE / file).resolve()
                bundle.write(path, 'harness/' + path.relative_to(ROOT).as_posix())
            for file in (*baseline.STREAMS, 'manifest.json', 'collection_ledger.jsonl', 'results.jsonl',
                         'break_even.svg', 'summary.json', 'mandatory/manifest.json', 'case_mix_scenarios.jsonl',
                         'fixture_level_primary_observations.jsonl'):
                bundle.write(out / file, 'records/' + file)
            if freeze_path:
                bundle.write(freeze_path, 'records/freeze.json')
    summary['cost'] = scorer.total_cost(load_rows(out / 'ledger.jsonl'))
    if freeze_path:
        dev = freeze_path.parent
        freeze = bench.read(freeze_path)
        summary['study_spend'] = {
            'calibration_2': scorer.total_cost([r for r in load_rows(dev / 'ledger.jsonl') if r['scope'] == 'calibration2']),
            'calibration_2_seed_search': scorer.total_cost([r for r in load_rows(dev / 'ledger.jsonl') if r['scope'].startswith('seed-')]),
            'analytical_template_development': bench.read(HERE / 'template_probe.json'),
            'timing': scorer.total_cost(load_rows(dev / 'timing/ledger.jsonl') + load_rows(dev / 'timing/profile_ledger.jsonl')),
            'seed_search': scorer.total_cost([r for r in load_rows(HERE / freeze['dry_run'] / 'ledger.jsonl')
                                              if r['scope'].startswith('seed-')]),
            'dry_run': scorer.total_cost([r for r in load_rows(HERE / freeze['dry_run'] / 'ledger.jsonl')
                                           if r['scope'] == 'mandatory']),
            'collection': scorer.total_cost([r for r in ledger.rows if r['stage'] not in ('assembly', 'scoring', 'release')]),
            'post_collection': scorer.total_cost([r for r in ledger.rows if r['stage'] in ('assembly', 'scoring', 'release')]),
            'policy_setup_shared_and_charged_once_in_study_spend': True,
        }
        export_results(out, summary)
    write_summary(out, summary)
    save(out / 'scored.json', {'version': 3, 'tier': 2, 'stub': dry, 'summary_sha256': bench.checksum(out / 'summary.json'),
                               'results_sha256': bench.checksum(out / 'results.jsonl'),
                               'case_mix_sha256': bench.checksum(out / 'case_mix_scenarios.jsonl'),
                               'fixture_observations_sha256': bench.checksum(out / 'fixture_level_primary_observations.jsonl'),
                               'release_sha256': bench.checksum(out / name), 'scored_at': stamp()})


def export_results(out, summary):
    payload = {'metrics': scorer.result_metrics(summary, 'all'),
               'per_dataset': {family: scorer.result_metrics(summary, family) for family in ('portal', 'beam')},
               'notes': 'Tier 2 primary first trials only. Headline metrics refer to replay assistance and the replay-minus-council bound. '
                        'Separate paired estimates, trial denominators, cost components, and conditional scenarios are in the sealed summary. '
                        'Human effort and natural error prevalence were unmeasured.',
               'comparators': {policy: {'metrics': {key: summary['outcomes']['all']['policies'][policy][metric]['rate']
                   for key, metric in [('sensitivity', 'catch'), ('false_releases', 'false_release'), ('false_flags', 'false_hold')]},
                   'notes': 'Tier 2 primary first trials'} for policy in (*scorer.ARMS, *scorer.ADDED)},
               'denominators': {'primary_fixtures': summary['corpus']['fixtures'],
                                'primary_and_strata': {key: group['denominators'] for key, group in summary['outcomes'].items()}}}
    save(out / 'numeric_results.json', payload)
    (HERE / 'results').mkdir(exist_ok=True)
    shutil.copyfile(out / 'numeric_results.json', HERE / 'results/full.json')


def score(out):
    from amended_workflow import TierLedger, audit, validate_freeze

    manifest = bench.read(out / 'manifest.json')
    if (manifest['version'], manifest['tier'], manifest['trials'], manifest['fixtures']) != (3, 2, 288, 96):
        raise ProtocolStop('Tier 2 scoring requires the sealed 288-report mandatory collection')
    baseline.verify_files(out, {**manifest['hashes'], 'collection_ledger.jsonl': manifest['collection_ledger_sha256'],
                                'mandatory/manifest.json': manifest['blocks']['mandatory']})
    baseline.verify_files(out / 'mandatory', bench.read(out / 'mandatory/manifest.json')['hashes'])
    if (out / 'scored.json').exists():
        sealed = bench.read(out / 'scored.json')
        archive = 'dry_run_artifacts.zip' if manifest['stub'] else 'study_artifacts.zip'
        baseline.verify_files(out, {'summary.json': sealed['summary_sha256'], 'results.jsonl': sealed['results_sha256'],
                                    'case_mix_scenarios.jsonl': sealed['case_mix_sha256'],
                                    'fixture_level_primary_observations.jsonl': sealed['fixture_observations_sha256'],
                                    archive: sealed['release_sha256']})
        return
    freeze_path = None
    if manifest['stub']:
        data = bench.read(out / 'score_inputs.json')
        plan, setup = data['plan'], data['setup']
        frozen_mixes = data['case_mix_weights']
        binding_total = data['binding_total']
    else:
        authorized = bench.read(out / 'authorization.json')
        freeze_path = HERE / authorized['freeze_path']
        freeze = validate_freeze(freeze_path)
        if bench.checksum(freeze_path) != manifest['freeze_sha256'] or authorized['approved_plan'] != bench.read(freeze_path.parent / 'plans/mandatory.json'):
            raise ProtocolStop('The collection manifest does not bind to the approval and frozen budget')
        setup = prior_evidence()[0]['operational_setup']
        plan = authorized['approved_plan']
        frozen_mixes = freeze['sensitivity_inputs']['case_mix_weights']
        binding_total = None
    ledger = TierLedger(out / 'ledger.jsonl', plan['calls'], plan, scope='mandatory', binding_total=binding_total)
    audit(ledger, plan, stub=manifest['stub'])
    summary = score_payload(out, ledger, manifest, setup, frozen_mixes)
    package(out, ledger, manifest, summary, freeze_path)
    audit(ledger, plan, stub=manifest['stub'], post=True)
