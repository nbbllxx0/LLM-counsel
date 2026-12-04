"""Refresh the end of REPORT.md from the sealed scores and live execution ledgers."""

import bench
from operator_collection import CLOCKS, ROOT, tier_root
import runtime as rt
import scorer


SECTION = '\n## Amended live outcomes\n'
PRIMARY_REPORTS = {1: 72, 2: 288}
POLICIES = ('S', 'Astra', 'Terra', 'C', 'R')
CONTRASTS = ('C minus S', 'S minus C', 'R minus S', 'S minus R', 'R minus C', 'C minus R',
             'C minus Astra', 'C minus Terra')


def ratio(item):
    return f'{item["count"]}/{item["denominator"]}'


def scaled(value, scale=1.):
    return 'Undefined' if value is None else f'{scale * value:.3f}'


def interval(values, scale=1.):
    return f'[{scaled(values["low"], scale)}, {scaled(values["high"], scale)}]'


def link(out, name, label):
    return f'[{label}]({(out / name).relative_to(ROOT).as_posix()})'


def review_effort(policies, out):
    attempts = [row for row in rt.load_rows(out / 'hosted_attempts.jsonl')
                if row['scope'] == 'mandatory' and row['stage'] == 'review']
    lines = ['| Policy | Mean review wall seconds | Mean local CPU seconds | Mean hosted attempts | Attempts with token telemetry |',
             '| --- | ---: | ---: | ---: | ---: |']
    for policy in ('S', 'C', 'R'):
        effort = policies[policy]['effort']
        values = (scaled(effort[key]['rate']) for key in ('wall_s', 'cpu_s', 'calls'))
        relevant = [row for row in attempts if row['slot'] in scorer.POLICIES[policy]]
        telemetry = f'{sum(bool(row.get("tokens")) for row in relevant)}/{len(relevant)}'
        lines.append('| ' + ' | '.join((policy, *values, telemetry)) + ' |')
    return lines


def mechanism_evidence(summary):
    mechanism = summary['mechanism']
    lines = ['| R minus C stratum | Faulty reports | R only | C only | Difference per 100 | Paired 95% interval |',
             '| --- | ---: | ---: | ---: | ---: | ---: |']
    for stratum in ('covered', 'uncovered'):
        comparison = summary['outcomes'][stratum]['paired']['R minus C']
        delta = comparison['catch_sensitivity_diff']
        cells = comparison['cells_faulty']
        lines.append('| ' + ' | '.join((stratum.capitalize(), str(delta['denominator']),
                                       str(cells['second_only']), str(cells['first_only']),
                                       scaled(delta['rate'], 100), interval(delta['interval'], 100))) + ' |')
    signs = mechanism['fixture_difference_signs']
    interaction = scaled(mechanism['coverage_interaction'], 100)
    interaction_interval = interval(mechanism['coverage_interaction_interval'], 100)
    covered_vs_single = summary['outcomes']['covered']['paired']['R minus S']['catch_sensitivity_diff']
    lines.extend(['', f'The covered-minus-uncovered difference was {interaction} percentage points '
                  f'(paired 95% interval {interaction_interval}). Across {mechanism["paired_fixture_count"]} '
                  f'fixtures the differences were positive on {signs["positive"]}, negative on {signs["negative"]}, '
                  f'and zero on {signs["zero"]}. The covered R minus S estimate was '
                  f'{scaled(covered_vs_single["rate"], 100)} catches per 100 covered faults '
                  f'(paired 95% interval {interval(covered_vs_single["interval"], 100)}).'])
    reverse = summary['outcomes']['covered']['paired']['C minus R']
    zero_bound = reverse['zero_event_upper_per_100_screened']
    if zero_bound is not None:
        delta = reverse['catch_sensitivity_diff']
        lines.append(f'There were zero C-only catches across {delta["denominator"]} covered faults. The covered C '
                     f'minus R paired interval was {interval(delta["interval"], 100)} catches per 100 covered faults. '
                     f'The one-sided zero-event bound was {scaled(zero_bound)} per 100 covered faults.')
    if mechanism['central_claim_supported']:
        lines.append('Both prespecified lower limits exceeded zero, supporting the coverage claim for the retained mechanism.')
    else:
        lines.append(f'The prespecified covered contrast was {mechanism["covered_interpretation"]} '
                     f'and the coverage interaction was {mechanism["interaction_interpretation"]}. '
                     'The two-component success criterion was unmet.')
    return lines


def workload_evidence(out):
    mixes = rt.load_rows(out / 'case_mix_scenarios.jsonl')
    mix = next(row for row in mixes if (row['prevalence'], row['covered_share_of_faults']) == (2 / 3, .5))
    startup = {row['measure']: row for row in mix['automated'] if not row['maintenance']}
    wall = startup['wall_min']
    lines = []
    for upgrade in ('C', 'R'):
        item = mix['upgrades'][upgrade]
        delta = item['per_report_diff']
        lines.append(f'{upgrade} versus S changed catches per 100 screened by {scaled(delta["catch"], 100)} '
                     f'(paired 95% interval {interval(item["intervals"]["catch"], 100)}) and sequential review '
                     f'wall minutes per report by {scaled(wall["incremental_per_report"][upgrade])}.')
        if item['yield_resolution'] == 'resolved_positive':
            values = [scaled(startup[key]['effort_per_catch']['100'][upgrade])
                      for key in ('wall_min', 'cpu_min', 'calls')]
            lines.append(f'At 100 reports with startup alone, {upgrade} changed effort per additional catch by '
                         f'{values[0]} wall minutes, {values[1]} CPU minutes and {values[2]} hosted calls.')
    crossover = wall['crossover']
    if crossover['status'] == 'positive_crossover':
        lines.append(f'The startup-only automated wall-time crossover was at {scaled(crossover["volume"])} reports. '
                     f'{crossover["below"]} was more efficient below it and {crossover["above"]} above it.')
    elif crossover['status'] == 'one_policy_ahead':
        lines.append(f'{crossover["all_positive_volumes"]} was more efficient on startup-only automated wall time '
                     'at all positive review volumes.')
    elif crossover['status'] == 'coincident':
        lines.append('The startup-only automated wall-time curves coincided at all positive review volumes.')
    else:
        lines.append('The automated crossover and replay authoring thresholds for the designed mixture are undefined '
                     'because at least one incremental catch yield was nonpositive.')
    thresholds = [row for row in mix['authoring_thresholds'] if row['council_authoring_hours'] == 0
                  and row['handling_minutes_per_claim'] == 0 and not row['maintenance']]
    if any(row['replay_authoring_hours_at_tie'] is not None for row in thresholds):
        values = ', '.join(f'{scaled(row["replay_authoring_hours_at_tie"])} hours at {row["reports"]} reports'
                           for row in thresholds)
        lines.append('With startup alone and zero council authoring and handling costs, the conditional replay '
                     f'authoring thresholds were {values}. See the scenario records for paired yield uncertainty.')
    if all(row['automated'][0]['crossover']['status'] == 'nonpositive_yield' for row in mixes):
        lines.append('The two-upgrade authoring threshold is undefined across all 25 prespecified mixes.')
    return lines


def execution(out, tier):
    calls = rt.load_rows(out / 'hosted_attempts.jsonl')
    completed = len(rt.load_rows(out / 'mandatory/predictions.jsonl'))
    ledger = rt.load_rows(out / 'ledger.jsonl')
    measured = ', '.join(f'{sum(r[k] for r in ledger):.3f} {label} seconds'
                         for k, label in zip(CLOCKS, ('sequential wall', 'local CPU'), strict=True))
    working = [f'### Tier {tier}\n',
               f'The live ledger contains {completed}/{PRIMARY_REPORTS[tier]} saved primary trials and '
               f'{len(calls)} physical model attempts. Recorded work used {measured}. '
               f'{link(out, "ledger.jsonl", "Current ledger")}']
    if (out / 'blocked.json').exists():
        working.append('The runner recorded a stop. ' + link(out, 'blocked.json', 'Stop details'))
    working.append('The collection has no sealed score yet. Performance and effort comparisons are pending.')
    return working


def outcomes(out, tier):
    summary = bench.read(out / 'summary.json')
    result = tier_root(tier) / 'results/full.json'
    if not result.is_file() or summary['stub_dry_run_only']:
        raise rt.ProtocolStop('The report requires numeric live exports and a sealed non-stub score')
    base_checksum = bench.read(out / 'scored.json')['summary_sha256']
    if bench.checksum(out / 'summary.json') != base_checksum:
        raise rt.ProtocolStop('The scored summary changed after sealing')
    all_outcomes = summary['outcomes']['all']
    policies = all_outcomes['policies']
    detail = [f'### Tier {tier}\n',
              f'{summary["corpus"]["fixtures"]} fixtures supplied {all_outcomes["denominators"]["screened"]} '
              f'routine-eligible primary reports. '
              f'{link(result.parent, result.name, "Numeric results")} · {link(out, "summary.json", "Full analysis")}',
              '',
              '| Policy or member | Verified catches / faults | Faulty releases | Clean HOLDs | Triage reports | Forwarded IDs | Abstentions | Triage with zero IDs |',
              '| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |']
    for member in POLICIES:
        item = policies[member]
        values = [ratio(item[key]) for key in ('catch', 'false_release', 'false_hold')]
        values.extend(str(item[key]['count']) for key in ('triage', 'ids', 'abstain', 'triage_zero_ids'))
        detail.append('| ' + ' | '.join([member, *values]) + ' |')
    best = ', '.join(summary['solo_council_members']['best_observed_members'])
    detail.extend(['', f'Observed solo catch leader(s) in this tier were {best}.', '',
                   '| Contrast | Second only | First only | Net catches per 100 screened | Paired 95% interval | Directional upper bound |',
                   '| --- | ---: | ---: | ---: | ---: | ---: |'])
    for name in CONTRASTS:
        row = all_outcomes['paired'][name]
        yield_diff = row['catch_yield_diff']
        detail.append('| ' + ' | '.join((name, str(row['cells_faulty']['second_only']), str(row['cells_faulty']['first_only']),
                                       scaled(yield_diff['rate'], 100), interval(yield_diff['interval'], 100),
                                       scaled(row['upper_per_100_screened']))) + ' |')
    if tier == 2:
        detail.extend(['', *mechanism_evidence(summary)])
    passing = summary['outcomes']['false_pass']['policies']
    missed_actions = ', '.join(f'{arm} {ratio(passing[arm]["false_release"])}' for arm in ('S', 'C', 'R'))
    agreement = summary['council_agreement']
    clean_accusations = ratio(agreement['clean']['same_correct'])
    faulty_accusations = ratio(agreement['faulty']['same_correct'])
    omitted = ratio(agreement['faulty']['added_consequential_not_forwarded'])
    detail.extend(['', f'Faulty releases on falsely passing claims were {missed_actions}. '
                   f'Shared false accusations occurred on {clean_accusations} clean and {faulty_accusations} faulty '
                   f'reports. An added council member named a consequential claim the council omitted on {omitted} '
                   'faulty reports.'])
    replay = summary['replay']
    detail.extend(['', f'R forwarded the checked claim on {ratio(replay["discrepancies_forwarded"])} consequential '
                   f'discrepancies. Following a matching receipt on an uncovered fault, R caught '
                   f'{ratio(replay["uncovered_catches_after_match"])} and released '
                   f'{ratio(replay["uncovered_releases_after_match"])}.', '', *review_effort(policies, out),
                   '', *workload_evidence(out)])
    spend = summary['cost']['overall']
    approved = bench.read(out / 'authorization.json')['binding_total']
    detail.extend(['', f'Collection and post-collection work used {spend["calls"]} physical hosted attempts, '
                   f'{spend["solves"]} solves, {spend["wall_s"]:.6f} sequential wall seconds and '
                   f'{spend["cpu_s"]:.6f} local CPU seconds. The binding wall and CPU totals were '
                   f'{approved["wall_s"]:.6f} and {approved["cpu_s"]:.6f} seconds, respectively.'])
    deviations = rt.load_rows(out / 'budget_deviations.jsonl')
    for row in deviations:
        if row['stage'] == 'assembly' and row['level'] == 'stage':
            clock = 'wall' if row['clock'] == 'wall_s' else 'local CPU'
            detail.append(f'Before scoring, zero-call assembly recorded {row["measured_s"]:.6f} {clock} seconds '
                          f'against a {row["cap_s"]:.6f}-second stage cap, an excess of {row["excess_s"]:.6f} seconds.')
    detail.extend(['', f'{link(out, "case_mix_scenarios.jsonl", "Twenty-five case mixes and conditional thresholds")} · '
                   f'{link(out, "break_even.svg", "Break-even plot")} · {link(out, "operator_spend.json", "Automated spend")}'])
    return detail


def physical_cost(rows):
    cost = scorer.total_cost(rows)
    counts = dict.fromkeys(cost['by_stage'], 0), dict.fromkeys(cost['by_unit'], 0)
    telemetry = 0
    for row in rows:
        returned = row.get('token_telemetry_attempts', int(bool(row.get('tokens'))))
        counts[0][row['stage']] += returned
        counts[1][row['unit']] += returned
        telemetry += returned
    cost['overall']['token_telemetry_calls'] = telemetry
    for field, values in zip(('by_stage', 'by_unit'), counts, strict=True):
        for key, count in values.items():
            cost[field][key]['token_telemetry_calls'] = count
    return cost


def study_accounting():
    tiers = {tier: tier_root(tier) for tier in (1, 2)}
    dev = {tier: root / 'runs/dev' for tier, root in tiers.items()}
    live = {tier: root / 'runs/full' for tier, root in tiers.items()}
    tier1_development = rt.load_rows(dev[1] / 'ledger.jsonl')
    tier2_development = rt.load_rows(dev[2] / 'ledger.jsonl')
    groups = {
        'tier_1_identifier_verification': [r for r in tier1_development if r['stage'] == 'model_verification'],
        'tier_1_pilot_validation_and_shared_setup': [r for r in tier1_development if r['stage'] != 'model_verification'],
        'tier_1_development_profiles': rt.load_rows(dev[1] / 'local_profiles/ledger.jsonl') +
        rt.load_rows(dev[1] / 'post_profiles/ledger.jsonl'),
        'tier_1_initial_dry_run_scope_stop': rt.load_rows(ROOT / 'runs/dry-scope-cap-stop/ledger.jsonl'),
        'tier_1_initial_live_cap_stop': rt.load_rows(ROOT / 'runs/full-cap-stop/ledger.jsonl'),
        'tier_2_cue_preflight': rt.load_rows(tiers[2] / 'cue_preflight_ledger.jsonl'),
        'tier_2_calibration_2_seed_search': [r for r in tier2_development if r['scope'].startswith('seed-')],
        'tier_2_calibration_2_review': [r for r in tier2_development if not r['scope'].startswith('seed-')],
        'tier_2_post_selection_timing': rt.load_rows(dev[2] / 'timing/ledger.jsonl') +
        rt.load_rows(dev[2] / 'timing/profile_ledger.jsonl'),
    }
    for name, path in (('tier_1_initial', ROOT / 'runs/dry'), ('tier_1_amended', ROOT / 'runs/dry-operator'),
                       ('tier_2', tiers[2] / 'runs/dry')):
        rows = rt.load_rows(path / 'ledger.jsonl')
        groups[name + '_seed_search'] = [r for r in rows if r['scope'].startswith('seed-')]
        groups[name + '_dry_run_after_selection'] = [r for r in rows if not r['scope'].startswith('seed-')]
    post_stages = {'sealing', 'assembly', 'scoring', 'release'}
    for tier, path in live.items():
        rows = rt.load_rows(path / 'ledger.jsonl')
        scopes = ('mandatory', 'repeat', 'unedited') if tier == 1 else ('mandatory',)
        for scope in scopes:
            groups[f'tier_{tier}_live_{scope}'] = [r for r in rows if r['scope'] == scope and r['stage'] not in post_stages]
        groups[f'tier_{tier}_post_collection'] = [r for r in rows if r['stage'] in post_stages]
    totals = physical_cost([row for rows in groups.values() for row in rows])
    for tier, path in live.items():
        attempts = rt.load_rows(path / 'hosted_attempts.jsonl')
        live_rows = [row for name, rows in groups.items() if name.startswith(f'tier_{tier}_live_') for row in rows]
        accounted = physical_cost(live_rows)['overall']
        if (len(attempts) != accounted['calls']
                or sum(bool(row.get('tokens')) for row in attempts) != accounted['token_telemetry_calls']):
            raise rt.ProtocolStop(f'Tier {tier} physical attempts and study cost accounting disagree')
    dst = ROOT / 'results/study_spend.json'
    rt.save(dst, {'total': totals, 'phase': {name: physical_cost(rows) for name, rows in groups.items()},
                  'human_effort_measured': False, 'shared_setup_charged_once': True,
                  'includes_only_persisted_measurements': True, 'withdrawn_subject_records_excluded': True,
                  'tier_2_original_stop_included_in_live_mandatory': True})
    return totals['overall']


def main():
    contents = [SECTION.strip(), '']
    for tier in (1, 2):
        out = tier_root(tier) / 'runs/full'
        build = outcomes if (out / 'scored.json').is_file() else execution
        contents.extend(build(out, tier))
        contents.append('')
    if all((tier_root(tier) / 'runs/full/scored.json').is_file() for tier in (1, 2)):
        spend = study_accounting()
        contents.extend(['### Combined study accounting\n',
                         f'The persisted ledgers record {spend["calls"]} hosted attempts including both tiers, '
                         f'development, and the authorized recovery work. Token telemetry was returned on '
                         f'{spend["token_telemetry_calls"]} attempts. [Stage-by-stage study spend](results/study_spend.json)', ''])
    report = ROOT / 'REPORT.md'
    current = report.read_text(encoding='utf-8').split(SECTION, 1)[0].rstrip()
    temp = report.with_suffix('.md.new')
    temp.write_text(current + '\n\n' + '\n'.join(contents), encoding='utf-8')
    temp.replace(report)


if __name__ == '__main__':
    main()
