"""Score the requested post hoc policies from the sealed collections."""

from collections import Counter, defaultdict
from statistics import mean

from baseline_workflow import verify_files
from runtime import ROOT, abstain, council, encode, load_rows, save, strict_json
from scorer import BOOT_DRAWS, OUTCOMES, Bootstrap, mechanism, outcome, rate, transitions, zero_event


TIER1 = ROOT / 'runs/full'
TIER2 = ROOT / 'tier2/calibration2/runs/full'
RESULTS = ROOT / 'results'
MEMBERS = ('S', 'Astra', 'Terra')
B1 = ('receipt_only', 'S_with_receipt_override')
B5 = ('either_S_or_Astra_HOLD', 'any_council_HOLD', 'C_original_Terra_cutoffs')
PAIRS = (
    ('C', 'R'), ('S', 'R'),
    ('C', B1[0]), ('C', B1[1]), ('S', B1[1]), ('R', B1[0]), ('R', B1[1]),
    *(('C', arm) for arm in B5),
)
ENDPOINTS = {'catch': 'faulty', 'catch_yield': 'screened', 'false_release': 'faulty',
             'false_hold': 'clean', 'triage': 'screened', 'ids': 'screened', 'abstain': 'screened',
             'correct_ids_on_fault': 'faulty', 'abstain_faulty': 'faulty', 'abstain_clean': 'clean',
             'triage_zero_ids': 'screened'}
INTERVAL_ENDPOINTS = ('catch', 'catch_yield', 'false_release', 'false_hold', 'triage', 'ids', 'abstain')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return strict_json(path.read_text(encoding='utf-8'))


def sealed_summary(path, tier):
    manifest = read(path / 'manifest.json')
    scored = read(path / 'scored.json')
    require(manifest['split'] == 'full' and not manifest['stub'] and not scored['stub'],
            f'Tier {tier} inputs must be scored live data')
    verify_files(path, {'summary.json': scored['summary_sha256'], **{
        f'{name}/manifest.json': digest for name, digest in manifest['blocks'].items()}})
    return read(path / 'summary.json'), manifest, scored


def key(row):
    return row['id'], row['trial']


def load_tier2():
    summary, manifest, scored = sealed_summary(TIER2, 2)
    verify_files(TIER2, {**manifest['hashes'],
                        'results.jsonl': scored['results_sha256'],
                        'hosted_attempts.jsonl': manifest['hosted_attempts_sha256']})
    verify_files(TIER2 / 'mandatory', read(TIER2 / 'mandatory/manifest.json')['hashes'])
    dev = TIER2.parent / 'dev'
    verify_files(dev, {'operator-freeze.json': manifest['freeze_sha256']})
    operator_freeze = read(dev / 'operator-freeze.json')
    verify_files(dev, {'freeze.json': operator_freeze['original_freeze_sha256']})
    seed = read(dev / 'freeze.json')['seeds']['bootstrap']
    require(summary['bootstrap']['seed'] == seed and summary['bootstrap']['draws'] == BOOT_DRAWS,
            'The Tier 2 summary and frozen bootstrap settings disagree')

    rows = load_rows(TIER2 / 'results.jsonl')
    predictions = {key(row): row for row in load_rows(TIER2 / 'predictions.jsonl')}
    keys = {key(row) for row in rows}
    require(len(rows) == len(keys) == manifest['trials'] == 288 and predictions.keys() == keys,
            'The Tier 2 first trials do not reconcile with the seal')
    bundles = defaultdict(list)
    for row in rows:
        pred = predictions[key(row)]
        require(row['trial'] == 1 and row['schedule'] == 'primary' and row['screen']['status'] == 'PASS',
                'Unexpected Tier 2 trial or eligibility status')
        require(all(row[field] == pred[field] for field in ('receipt', 'replay_failure', 'votes')),
                'A scored receipt or vote differs from its sealed prediction')
        require(row['policies']['S'] == row['votes']['S']
                and row['policies']['C'] == council([row['votes'][member] for member in MEMBERS]),
                'Stored S sharing or council aggregation does not match the frozen rule')
        bundles[row['family'], row['fixture']].append(row['class'])
    require(len(bundles) == manifest['fixtures'] == 96
            and all(sorted(classes) == ['clean', 'covered', 'uncovered'] for classes in bundles.values()),
            'The Tier 2 fixture bundles are incomplete')

    sidecar = load_rows(TIER2 / 'receipts.jsonl')
    require(len({key(row) for row in sidecar}) == len(sidecar)
            and all(key(row) in predictions and all(row[field] == predictions[key(row)][field]
                for field in ('receipt', 'replay_failure')) for row in sidecar),
            'The supplemental receipt stream disagrees with sealed predictions')

    attempts = defaultdict(dict)
    for row in load_rows(TIER2 / 'hosted_attempts.jsonl'):
        if row['slot'] in MEMBERS:
            slot = (*key(row), row['slot'])
            require(row['attempt'] not in attempts[slot], 'Duplicate physical attempt for review slot')
            attempts[slot][row['attempt']] = row
    require(attempts.keys() == {(*slot, member) for slot in keys for member in MEMBERS},
            'Council physical attempts do not span the sealed review slots')
    cutoffs = {}
    for (report, trial, member), records in attempts.items():
        if len(records) > 1:
            require(member == 'Terra' and records.keys() == {1, 2}
                    and records[1]['response']['failure'] == 'timeout'
                    and records[2]['response']['failure'] is None
                    and records[1]['session'] != records[2]['session']
                    and records[1]['prompt_sha256'] == records[2]['prompt_sha256'],
                    'A repeated review slot is not an instrument-cutoff recovery')
            cutoffs[report, trial] = records[1]['response']['failure']
    require(len(cutoffs) == operator_freeze['previously_cut_off_terra_redispatches'],
            'Recovered Terra cutoff count differs from the authorized rule')

    calls = [row for row in load_rows(TIER2 / 'calls.jsonl') if row['role'] == 'R']
    tokens = {key(row): row['response']['tokens'] for row in calls}
    require(len(calls) == len(tokens) and tokens.keys() == keys, 'Tier 2 R calls do not reconcile')
    return rows, summary, seed, cutoffs, tokens, len(sidecar)


def replay_state(row, fallback):
    receipt = row['receipt']
    if row['replay_failure'] or not receipt or receipt['status'] not in ('match', 'discrepancy'):
        return abstain('replay_unavailable')
    require(receipt['claim_id'] == row['coverage_map']['claim_id']
            and receipt['combination'] == row['coverage_map']['combination'],
            'A replay receipt differs from the frozen extraction map')
    if receipt['status'] == 'discrepancy':
        return dict(abstain('receipt_discrepancy'), disposition='HOLD', forwarded=[receipt['claim_id']])
    return fallback


def hold_override(votes, members, fallback):
    ids = sorted({claim for member in members if votes[member]['code'] == 'valid'
                  and votes[member]['disposition'] == 'HOLD' for claim in votes[member]['forwarded']})
    return dict(abstain('HOLD_override'), disposition='HOLD', forwarded=ids) if ids else fallback


def counterfactuals(row, cutoffs):
    votes, states = row['votes'], row['policies']
    cutoffs_vote = abstain(cutoffs[key(row)]) if key(row) in cutoffs else votes['Terra']
    return {
        B1[0]: replay_state(row, dict(abstain('receipt_match'), disposition='RELEASE')),
        B1[1]: replay_state(row, states['S']),
        B5[0]: hold_override(votes, MEMBERS[:2], states['C']),
        B5[1]: hold_override(votes, MEMBERS, states['C']),
        B5[2]: council([votes['S'], votes['Astra'], cutoffs_vote]),
    }


def denominator_fields(row):
    return {'screened': 1, 'faulty': int(bool(row['consequential_claims'])), 'clean': int(row['verified_clean'])}


def measure(row, arm, metric):
    return row['outcomes'][arm]['catch' if metric == 'catch_yield' else metric]


def summarize(rows, arms, boot=None, pairs=()):
    denominators = Counter()
    totals = {arm: Counter() for arm in arms}
    for row in rows:
        denominators.update(denominator_fields(row))
        for arm in arms:
            totals[arm].update(row['outcomes'][arm])
    for total in totals.values():
        total['catch_yield'] = total['catch']

    estimates = {}
    if boot is not None:
        requests = {(arm, metric): ENDPOINTS[metric] for arm in arms for metric in INTERVAL_ENDPOINTS}
        requests.update({(a, b, metric): ENDPOINTS[metric] for a, b in pairs for metric in INTERVAL_ENDPOINTS})
        inputs = []
        for row in rows:
            counts = {(arm, metric): measure(row, arm, metric) for arm in arms for metric in INTERVAL_ENDPOINTS}
            counts.update({(a, b, metric): counts[b, metric] - counts[a, metric]
                           for a, b in pairs for metric in INTERVAL_ENDPOINTS})
            inputs.append((row['family'], row['fixture'], counts, denominator_fields(row)))
        estimates = boot.estimates(inputs, list(requests.items()))

    policy_metrics = {}
    for arm, total in totals.items():
        policy_metrics[arm] = {metric: rate(total[metric], denominators[denom])
                               for metric, denom in ENDPOINTS.items()}
        for metric in INTERVAL_ENDPOINTS:
            if boot is not None:
                policy_metrics[arm][metric]['interval'] = estimates[arm, metric]
        policy_metrics[arm]['dispositions'] = dict(Counter(row['policies'][arm]['disposition'] for row in rows))

    bundles = defaultdict(Counter)
    for row in rows:
        bundles[row['family'], row['fixture']].update(denominator_fields(row))
    max_fraction = max(v['faulty'] / v['screened'] for v in bundles.values())
    paired = {}
    for a, b in pairs:
        delta = {}
        for metric in INTERVAL_ENDPOINTS:
            delta[metric] = {**rate(totals[b][metric] - totals[a][metric], denominators[ENDPOINTS[metric]]),
                             'interval': estimates[a, b, metric]}
        faulty = [row for row in rows if row['consequential_claims']]
        cells = Counter((measure(row, a, 'catch'), measure(row, b, 'catch')) for row in faulty)
        lost = Counter(row['policies'][b]['disposition'] for row in faulty
                       if measure(row, a, 'catch') and not measure(row, b, 'catch'))
        bounds = {}
        for direction, favorable, sign in ((f'{b} minus {a}', cells[0, 1], 1),
                                           (f'{a} minus {b}', cells[1, 0], -1)):
            endpoint = delta['catch_yield']['interval']['high' if sign == 1 else 'low']
            bounds[direction] = {
                'paired_upper_per_100_screened': sign * 100 * endpoint if endpoint is not None else None,
                'zero_event_upper_per_100_screened': 100 * max_fraction * zero_event(len(bundles))
                if not favorable and denominators['faulty'] else None,
            }
        paired[f'{b} minus {a}'] = {
            'differences': delta,
            'faulty_cells': {'first_only': cells[1, 0], 'second_only': cells[0, 1],
                             'both': cells[1, 1], 'neither': cells[0, 0]},
            'lost_catches': {'incorrect_HOLD': lost['HOLD'], 'RELEASE': lost['RELEASE'], 'ABSTAIN': lost['ABSTAIN']},
            'bounds': bounds,
            **{metric + '_transitions': transitions(Counter(
                (measure(row, a, metric), measure(row, b, metric)) for row in rows if row[population]),
                denominators[ENDPOINTS[metric]]) for metric, population in (
                    ('false_release', 'consequential_claims'), ('false_hold', 'verified_clean'))},
        }
    return {'denominators': dict(denominators), 'fixtures': len(bundles),
            'policies': policy_metrics, 'paired': paired}


def flat_metrics(stats):
    return {
        'Corpus and execution coverage': stats['triage']['denominator'],
        'Verified consequential catches': stats['catch']['rate'],
        'Consequential catch count': stats['catch']['count'],
        'Faulty reports': stats['catch']['denominator'],
        'Catch yield per screened report': stats['catch_yield']['rate'],
        'Consequential false releases': stats['false_release']['rate'],
        'False release count': stats['false_release']['count'],
        'False flags and escalation burden': stats['triage']['count'],
        'False HOLD rate': stats['false_hold']['rate'],
        'False HOLD count': stats['false_hold']['count'],
        'Clean reports': stats['false_hold']['denominator'],
        'Triage reports': stats['triage']['count'],
        'Forwarded claim IDs': stats['ids']['count'],
        'Abstentions': stats['abstain']['count'],
        'Triage reports with zero forwarded IDs': stats['triage_zero_ids']['count'],
        'Screened reports': stats['triage']['denominator'],
    }


def receipt_telemetry(rows, tokens):
    fields = ('output_tokens', 'reasoning_output_tokens')
    telemetry = {}
    for status in ('discrepancy', 'match'):
        selected = [tokens[key(row)] for row in rows if receipt_status(row) == status]
        telemetry[status] = {'calls': len(selected)}
        for field in fields:
            values = [record[field] for record in selected if field in record]
            telemetry[status][field] = {'reported_calls': len(values),
                                        'mean': mean(values) if values else None, 'total': sum(values)}
    return telemetry


def receipt_status(row):
    receipt = row['receipt']
    return 'failure' if row['replay_failure'] or not receipt else receipt['status']


def catch_contrast(stats, a, b):
    name = f'{b} minus {a}'
    paired = stats['paired'][name]
    yield_diff = paired['differences']['catch_yield']
    bounds = paired['bounds'][name]
    upper = bounds['zero_event_upper_per_100_screened']
    return {
        'Paired gains, lost catches, and quantitative upper bounds':
            bounds['paired_upper_per_100_screened'] if upper is None else upper,
        'Second-policy-only catches': paired['faulty_cells']['second_only'],
        'First-policy-only catches': paired['faulty_cells']['first_only'],
        'Net additional catches per 100 screened': 100 * yield_diff['rate'],
        'Net additional catches per 100 screened interval low': 100 * yield_diff['interval']['low'],
        'Net additional catches per 100 screened interval high': 100 * yield_diff['interval']['high'],
    }


def main():
    tier1, _, _ = sealed_summary(TIER1, 1)
    rows, tier2, seed, cutoffs, tokens, sidecar_count = load_tier2()
    arms = ('S', 'C', 'R', *B1, *B5)
    raw = []
    receipt_counts = defaultdict(Counter)
    vote_codes = defaultdict(Counter)
    terra_dispositions = Counter()
    cutoff_transitions = Counter()
    terra_enabling_catches = 0
    for row in rows:
        states = counterfactuals(row, cutoffs)
        row['policies'].update(states)
        row['outcomes'].update({arm: outcome(state, row['claims']) for arm, state in states.items()})
        status = receipt_status(row)
        receipt_counts[row['class']][status] += 1
        for member in MEMBERS:
            vote_codes[member][row['votes'][member]['code']] += 1
        terra_dispositions[row['votes']['Terra']['disposition']] += 1
        if key(row) in cutoffs:
            cutoff_transitions[row['policies']['C']['disposition'], states[B5[2]]['disposition']] += 1
        without_terra = council([row['votes']['S'], row['votes']['Astra'], abstain('removed')])
        terra_enabling_catches += row['outcomes']['C']['catch'] - outcome(without_terra, row['claims'])['catch']
        raw.append({
            'id': row['id'], 'trial': row['trial'], 'fixture': row['fixture'], 'family': row['family'],
            'class': row['class'], 'direction': row['directions'], 'receipt_status': status,
            'checked_claim_id': row['coverage_map']['claim_id'], 'consequential_claims': row['consequential_claims'],
            'terra_original_cutoff': key(row) in cutoffs,
            'votes': {member: {k: row['votes'][member][k] for k in ('disposition', 'forwarded', 'code')}
                      for member in MEMBERS},
            'policies': {arm: {'disposition': row['policies'][arm]['disposition'],
                               'forwarded': row['policies'][arm]['forwarded'], **row['outcomes'][arm]} for arm in arms},
            'R_token_telemetry': tokens[key(row)],
        })

    boot = Bootstrap(rows, seed)
    groups = {'all': rows, **{group: [row for row in rows if row[field] == group]
              for field, names in (('class', ('covered', 'uncovered')), ('family', ('beam', 'portal')))
              for group in names}}
    analyses = {name: summarize(group, arms, boot, PAIRS) if name in ('all', 'covered', 'uncovered')
                else summarize(group, arms) for name, group in groups.items()}
    for name in ('all', 'covered', 'uncovered'):
        sealed = tier2['outcomes'][name]
        observed = analyses[name]
        require(observed['denominators'] == sealed['denominators'], 'Revision changed the report denominator')
        for arm in ('S', 'C', 'R'):
            require(all(observed['policies'][arm][metric]['count'] == sealed['policies'][arm][metric]['count']
                for metric in OUTCOMES), f'Revision did not reproduce the sealed {arm} outcomes')
        for contrast in ('R minus C', 'R minus S'):
            require(observed['paired'][contrast]['differences']['catch']['interval'] ==
                    sealed['paired'][contrast]['catch_sensitivity_diff']['interval'],
                    f'Revision did not reproduce the sealed {contrast} fixture bootstrap')
    interaction = mechanism(rows, boot, full=True)
    for field in ('coverage_interaction', 'coverage_interaction_interval', 'fixture_difference_signs'):
        require(interaction[field] == tier2['mechanism'][field], 'Revision did not reproduce the frozen interaction')

    telemetry = receipt_telemetry(rows, tokens)
    r_discrepancies = sum(receipt_status(row) == 'discrepancy'
                          and row['receipt']['claim_id'] in row['policies']['R']['forwarded'] for row in rows)
    repeat = tier1['repeat']
    require(repeat['measured'] and not tier2['repeat']['measured'], 'Unexpected repeat-study populations')
    review_effort = {'new_model_calls': 0, 'new_numerical_solves': 0}
    details = {
        'post_hoc': True, 'bootstrap': tier2['bootstrap'], 'revision_execution': review_effort,
        'policy_rules': {
            B1[0]: 'HOLD and forward the checked claim on a valid discrepancy. RELEASE on a valid match. Otherwise ABSTAIN.',
            B1[1]: 'Use the discrepancy rule. On a valid match keep the stored S disposition and IDs. Otherwise ABSTAIN.',
            B5[0]: 'HOLD and forward the union of valid S and Astra HOLD IDs if any. Otherwise keep C.',
            B5[1]: 'HOLD and forward the union of valid HOLD IDs from all three members if any. Otherwise keep C.',
            B5[2]: 'Use the frozen council rule with ABSTAIN for each recovered original Terra timeout.',
        },
        'outcomes': analyses,
        'B1': {'receipt_counts_by_class': receipt_counts, 'sidecar_receipts_checked': sidecar_count,
               'receipts_from_sealed_predictions': len(rows), 'R_discrepancies_forwarded': r_discrepancies,
               'R_token_telemetry': telemetry},
        'B13': {'tier1_repeat': repeat, 'tier2_repeat': tier2['repeat']},
        'B5': {'Terra_dispositions': terra_dispositions, 'Terra_catches': sum(
                   row['outcomes']['Terra']['catch'] for row in rows),
               'Terra_enabling_catches_via_other_member_ID': terra_enabling_catches,
               'recovered_Terra_cutoffs': len(cutoffs), 'council_vote_reason_codes': vote_codes,
               'original_to_cutoff_council_dispositions': [
                   {'original': a, 'cutoff_as_abstain': b, 'reports': n}
                   for (a, b), n in sorted(cutoff_transitions.items())]},
        'frozen_Tier_2_primary_check': {field: tier2['mechanism'][field] for field in (
            'covered_R_minus_C_interval', 'coverage_interaction', 'coverage_interaction_interval',
            'fixture_difference_signs', 'central_claim_supported')},
    }

    def datasets(selected):
        return {f'Tier 2 / {group} / {arm}': flat_metrics(stats['policies'][arm])
                for group, stats in analyses.items() for arm in selected}

    def core(arm):
        return flat_metrics(analyses['all']['policies'][arm])

    results = {
        'B1': {
            'metrics': {**core(B1[1]), **catch_contrast(analyses['all'], 'R', B1[1]),
                        'Discrepant receipts': sum(v['discrepancy'] for v in receipt_counts.values()),
                        'Matching receipts': sum(v['match'] for v in receipt_counts.values()),
                        'R checked claim forwards on discrepancies': r_discrepancies,
                        'Replay coverage and use': r_discrepancies / telemetry['discrepancy']['calls'],
                        'R mean reported output tokens on discrepancies': telemetry['discrepancy']['output_tokens']['mean'],
                        'R reported reasoning output tokens on discrepancies':
                            telemetry['discrepancy']['reasoning_output_tokens']['total'],
                        'New model calls': 0},
            'per_dataset': datasets((*B1, 'S', 'C', 'R')),
            'notes': 'Aggregate policy metrics refer to S with receipt override. Both receipt comparators are post hoc. '
                     'Paired metrics compare S with receipt override against R. Output-token telemetry describes '
                     'observable tool reports. The frozen R−C joint test remains primary. '
                     'Paired intervals, discordance, workload and receipt accounting are in revision_analysis.json.',
        },
        'B13': {
            'metrics': {'Tier 1 repeated fixtures': repeat['fixtures'], 'Tier 1 repeated reports': repeat['reports'],
                        'Tier 1 repeated faulty reports': repeat['faulty'], 'Tier 2 repeated reports': 0,
                        'New model calls': 0},
            'per_dataset': {f'Tier 1 / {arm}': {
                'Repeat and unedited-report sensitivity': values['catch_agreement']['rate'],
                'Repeat catch agreement count': values['catch_agreement']['count'],
                'Repeat disposition agreement count': values['disposition_agreement']['count'],
                'Repeated reports': repeat['reports']} for arm, values in repeat['policies'].items()},
            'notes': 'The Tier 1 repeats were at ceiling. Hard-tier sampling variance was unmeasured this cycle. '
                     'The fixture bootstrap resamples one realized set of verdicts per report and cannot separately '
                     'estimate within-report variation across fresh sessions. New hard-tier repeats require an author decision.',
        },
        'B5': {
            'metrics': {**core(B5[2]), **catch_contrast(analyses['all'], 'C', B5[2]),
                        'Terra original cutoffs treated as ABSTAIN': len(cutoffs),
                        'Terra consequential catches': details['B5']['Terra_catches'],
                        'Council catches enabled by Terra HOLD on another ID': terra_enabling_catches,
                        **{f'Terra {disposition} count': count for disposition, count in terra_dispositions.items()},
                        'S vote timeouts': vote_codes['S']['timeout'], 'Astra vote timeouts': vote_codes['Astra']['timeout'],
                        'Astra unavailable replies': vote_codes['Astra']['harness_response_not_persisted'],
                        'New model calls': 0},
            'per_dataset': datasets(('C', *B5)),
            'notes': 'Aggregate policy metrics refer to C with the original Terra cutoffs scored as ABSTAIN. '
                     'The two HOLD overrides retain C when none of the designated members flags a claim. '
                     'The S-or-Astra rule and the all-three rule use different HOLD electorates. '
                     'Both are post hoc. The per-policy files provide paired intervals, changed dispositions and claim load.',
        },
    }
    save(RESULTS / 'revision_analysis.json', details)
    (RESULTS / 'revision_predictions.jsonl').write_text(
        ''.join(encode(row) + '\n' for row in raw), encoding='utf-8', newline='\n')
    save(RESULTS / 'revision.json', results)


if __name__ == '__main__':
    main()
