"""Apply the approved cap amendment while retaining the frozen study instruments."""

import argparse
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
import random
import shutil
import sys
import tempfile
import time
from unittest.mock import patch

import baseline_workflow as base
from baseline_recovery import live_prompt_packet
import bench
import evidence
from operator_preflight import dry_run
from operator_runtime import (CLOCKS, CHILD_CPU_FLOOR, WALL_FLOOR, CollectionLedger, attempt_costs,
                              attempt_key, capped_plan, verify_live_block)
import runtime as rt
import scorer
from validation import replay_disposition


ROOT = rt.ROOT
TIER2 = ROOT / 'tier2/calibration2'
OPERATOR_FILES = ('operator_runtime.py', 'operator_collection.py', 'operator_preflight.py')
FINAL_RESPONSES_LOST = 'harness_response_not_persisted'


def tier_root(tier):
    return ROOT if tier == 1 else TIER2


def tier2_modules():
    sys.path[:0] = [str(TIER2), str(TIER2.parent)]
    import amended_workflow
    import amended_reporting
    return amended_workflow, amended_reporting


def authorization(tier):
    location = tier_root(tier)
    original = location / 'runs/dev/freeze.json'
    if tier == 1:
        freeze = base.validate_freeze(original)
        path = location / 'runs/dev/plans/with_both.json'
        dry = ROOT / 'runs/dry-operator'
        dry_run(dry, freeze)
        if bench.checksum(dry / 'mandatory/packets.jsonl') != bench.checksum(ROOT / 'runs/dry/mandatory/packets.jsonl'):
            raise rt.ProtocolStop('The new zero-call prerequisite contains different primary report packets')
    else:
        workflow, _ = tier2_modules()
        freeze = workflow.validate_freeze(original)
        path = location / 'runs/dev/plans/mandatory.json'
        dry = location / freeze['dry_run']
    approval = bench.read(location / 'approvals/full.json')
    plan = bench.read(path)
    if (approval.get('approved') is not True or approval['freeze_sha256'] != bench.checksum(original)
            or approval['plan_sha256'] != bench.checksum(path) or approval['calls'] != plan['calls']
            or any(approval[clock] != plan['total'][clock] for clock in CLOCKS)
            or tier == 1 and not (approval['repeat'] and approval['unedited'])):
        raise rt.ProtocolStop('Original approval and frozen schedule do not match')
    live = capped_plan(plan)
    amended = {'version': 1, 'tier': tier, 'original_freeze_sha256': bench.checksum(original),
               'original_plan_sha256': bench.checksum(path), 'original_approval': approval,
               'operator_sources': base.files_hashes(ROOT, OPERATOR_FILES), 'live_plan': live,
               'binding_total': plan['total'], 'wall_cap_floor_s': WALL_FLOOR,
               'child_cpu_cap_floor_s': CHILD_CPU_FLOOR, 'maximum_retry_per_slot': 1,
               'previously_cut_off_terra_redispatches': 16 if tier == 2 else 0,
               'maximum_physical_live_attempts': plan['calls'] + (16 if tier == 2 else 0),
               'dry_run': str(dry.relative_to(location)),
               'dry_hashes': base.files_hashes(dry, ('budget.json', 'ledger.jsonl', 'manifest.json', 'scored.json',
                                                     'seed_search.jsonl', 'mandatory/manifest.json'))}
    target = original.with_name('operator-freeze.json')
    if target.exists():
        if bench.read(target) != amended:
            raise rt.ProtocolStop('Operator amendment no longer matches its seal')
    else:
        rt.save(target, amended)
    return target, amended, freeze


def dispatch(ledger, records, out, stage, slot, prompt, directory, **fields):
    if fields.pop('stub', None) is not None:
        raise rt.ProtocolStop('Live dispatch cannot accept a stub')
    key = (fields['id'], fields.get('trial', 0), slot)
    checksum = bench.digest(prompt.encode('utf-8'))
    if key in records:
        saved = records[key]
        if saved['prompt_sha256'] != checksum:
            raise rt.ProtocolStop('Saved call does not match the reconstructed frozen prompt')
        return saved['response']
    response = ledger.hosted(stage, slot, prompt, directory, **fields)
    record = dict(fields, role=slot, prompt_sha256=checksum, response=response)
    rt.append(out / 'calls.jsonl', record)
    records[key] = record
    return response


def seal_block(out, name, ledger, packets, *, freeze_hash=None, stub=False, producers=0):
    predictions = rt.load_rows(out / 'predictions.jsonl')
    calls = rt.load_rows(out / 'calls.jsonl')
    slots = [row for row in ledger.rows if row['calls']]
    expected = producers + 4 * len(packets)
    if len(predictions) != len(packets) or len(slots) != expected or len(calls) != expected or stub:
        raise rt.ProtocolStop(f'Incomplete live schedule in {name}')
    trial = 2 if name == 'repeat' else 1
    expected_review = Counter((packet['id'], trial, role) for packet in packets for role in ('S', 'Astra', 'Terra', 'R'))
    if Counter(attempt_key(c) for c in calls if c['role'] != 'producer') != expected_review:
        raise rt.ProtocolStop(f'Reviewer role or trial mismatch in {name}')
    if len({(row['id'], row['trial']) for row in predictions}) != len(packets):
        raise rt.ProtocolStop(f'Duplicate report-trial in {name}')
    with ledger.measure('sealing', 'seal_block', multiplicity=max(1, len(packets))):
        write_rows(out / 'collection_ledger.jsonl', ledger.rows)
        rt.save(out / 'manifest.json', {'version': 2, 'kind': name, 'stub': False, 'trials': len(packets),
                'scheduled_slots': expected, 'attempted_calls': sum(row['calls'] for row in slots),
                'physical_attempted_calls': sum(row['calls'] for row in slots), 'freeze_sha256': freeze_hash,
                'sealed_at': rt.stamp(), 'hashes': base.files_hashes(out, (*base.STREAMS, 'collection_ledger.jsonl'))})


@contextmanager
def amended_verification():
    original = base.verify_live_block
    with patch.object(base, 'verify_live_block',
                      lambda *args: verify_live_block(*args, verify_frozen=original)):
        yield


def write_rows(path, rows):
    temporary = path.with_suffix(path.suffix + '.work')
    with temporary.open('w', encoding='utf-8', newline='\n') as stream:
        for row in rows:
            stream.write(rt.encode(row) + '\n')
    temporary.replace(path)


def stopped_collection(out):
    return out.with_name('full-cap-stop')


def save_initial_stop(out):
    archive = stopped_collection(out)
    if archive.exists() or not (out / 'blocked.json').is_file():
        raise rt.ProtocolStop('Expected one original cap-stopped collection')
    out.rename(archive)
    return archive


def enter_collection(tier, out, freeze_path, amended):
    if (out / 'manifest.json').exists():
        if bench.read(out / 'manifest.json')['freeze_sha256'] != bench.checksum(freeze_path):
            raise rt.ProtocolStop('Existing live collection belongs to another freeze')
        return False
    if (out / 'authorization.json').exists() and bench.read(out / 'authorization.json').get('operator_amendment'):
        if tier == 1:
            raise rt.ProtocolStop('An operator collection already started. Preserve it before attempting recovery.')
        return True
    archive = save_initial_stop(out)
    if tier == 2:
        shutil.copytree(archive, out)
        (out / 'blocked.json').unlink()
    else:
        out.mkdir()
    rt.save(out / 'authorization.json', {'operator_amendment': True, 'approval': amended['original_approval'],
            'approved_plan': amended['live_plan'], 'binding_total': amended['binding_total'],
            'freeze_path': str(freeze_path.relative_to(tier_root(tier))), 'freeze_sha256': bench.checksum(freeze_path)})
    return True


def tier_one(out, freeze_path, amended, frozen):
    if not enter_collection(1, out, freeze_path, amended):
        return
    caps = amended['live_plan']
    binding = amended['binding_total']
    dry = ROOT / amended['dry_run'] / 'mandatory'
    if frozen['environment'] != bench.versions():
        raise rt.ProtocolStop('Pinned CLI or solver version changed')

    def ledger_for(_out, scope, limit, plan, binding_total):
        return CollectionLedger(out, scope, plan, binding_total, limit, reserve=plan['calls'])

    start, cpu = time.perf_counter(), time.process_time()
    try:
        with tempfile.TemporaryDirectory(prefix='operator-live-', dir=ROOT / '.isolated') as temp:
            scratch = Path(temp) / 'empty'
            scratch.mkdir()
            with (amended_verification(), patch.object(base, 'ledger_for', ledger_for),
                  patch.object(base, 'seal_block', seal_block), patch.object(bench, 'dispatch', dispatch)):
                base.collect_blocks(out, caps, frozen['selected_fixture_seed'], scratch=scratch,
                                    freeze_hash=bench.checksum(freeze_path), catalog=frozen['catalog_sha256'],
                                    dry_mandatory=dry, binding_total=binding)
    finally:
        base.log_timing(out, start, cpu)


def scheduled_reviews(packets, order_seed):
    rng = random.Random(order_seed)
    items = list(packets)
    rng.shuffle(items)
    for record in items:
        roles = ['S', 'Astra', 'Terra', 'R']
        rng.shuffle(roles)
        yield record, roles


def responses_from_ledger(archive, dry, packets, predictions, order_seed):
    ledger_rows = rt.load_rows(archive / 'ledger.jsonl')
    calls = {attempt_key(row): row for row in rt.load_rows(archive / 'mandatory/calls.jsonl')}
    receipts = {row['id']: (row['receipt'], row['replay_failure']) for row in predictions}
    dry_receipts = {row['id']: (row['receipt'], row['replay_failure'])
                    for row in rt.load_rows(dry / 'mandatory/predictions.jsonl')}
    if any(value != dry_receipts[key] for key, value in receipts.items() if not value[1]):
        raise rt.ProtocolStop('The retained receipt differs from its verified identical-input dry replay')
    missing = [row for row in ledger_rows if row['calls'] and attempt_key(row) not in calls]
    if len(missing) != 1 or missing[0] != ledger_rows[-1] or missing[0]['slot'] != 'Astra' or missing[0]['failure']:
        raise rt.ProtocolStop('Unexplained missing raw response in the interrupted Tier 2 ledger')
    absent = missing[0]
    record, roles = list(scheduled_reviews(packets, order_seed))[len(predictions)]
    if (absent['id'], absent['slot']) != (record['id'], roles[0]):
        raise rt.ProtocolStop('Interrupted response does not correspond to the next frozen slot')
    replay = [r for r in ledger_rows if r.get('id') == record['id'] and r['unit'].startswith('replay_')]
    if len(replay) != 1 or replay[0]['failure'] is not None or dry_receipts[record['id']][1] is not None:
        raise rt.ProtocolStop('The interrupted report has no recoverable replay receipt')
    receipts[record['id']] = dry_receipts[record['id']]
    prompt = review_prompts(record, receipts[record['id']][0])['Astra']
    adapter, model, effort, cap = rt.SLOTS['Astra']
    response = {'stdout': None, 'stderr': None, 'text': None, 'model': model, 'effort': effort,
                'max_final_bytes': cap, 'failure': FINAL_RESPONSES_LOST, 'role': 'Astra',
                'timestamp': absent['timestamp'], 'session': absent['session'], 'code': absent['returncode'],
                'reported_models': absent['reported_models'], 'tokens': absent['tokens'],
                'child_cpu_s': absent['child_cpu_s']}
    calls[attempt_key(absent)] = {key: absent[key] for key in ('id', 'family', 'trial')}
    calls[attempt_key(absent)].update(role='Astra', prompt_sha256=bench.digest(prompt.encode('utf-8')), response=response)
    return ledger_rows, calls, receipts


def review_prompts(record, receipt):
    packet = record['packet']
    instruction = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8') + '\n'
    plain = instruction + rt.encode(packet)
    return {**dict.fromkeys(('S', 'Astra', 'Terra'), plain),
            'R': instruction + rt.encode(dict(packet, replay_receipt=receipt))}


def historical_attempt(row, call):
    return {**row, 'attempt': 1, 'prompt_sha256': call['prompt_sha256'], 'response': call['response']}


def adopt_tier_two(out, archive, amended, packets, predictions, scratch, order_seed):
    old, calls, receipts = responses_from_ledger(archive, TIER2 / amended['dry_run'], packets, predictions, order_seed)
    attempts_path = out / 'hosted_attempts.jsonl'
    if not attempts_path.exists():
        write_rows(attempts_path, [historical_attempt(row, calls[attempt_key(row)]) for row in old if row['calls']])
    known = {attempt_key(r): r for r in rt.load_rows(attempts_path) if r['attempt'] == 2}
    plan, binding = amended['live_plan'], amended['binding_total']
    ledger = CollectionLedger(out, 'mandatory', plan, binding, amended['maximum_physical_live_attempts'], retry=False)
    ledger.attempts = sum(row['calls'] for row in old) + len(known)
    ledger.run_spent = {clock: sum(row[clock] for row in old) + sum(row[clock] for row in known.values()) for clock in CLOCKS}
    roles = {(r['id'], slot): r for r, slots in scheduled_reviews(packets, order_seed) for slot in slots}
    cutoff = [r for r in old if r.get('slot') == 'Terra' and r.get('failure') == 'timeout']
    if len(cutoff) != 16 or not known.keys() <= {attempt_key(r) for r in cutoff}:
        raise rt.ProtocolStop('Retained cutoff set differs from the 16 authorized Terra slots')
    for number, row in enumerate(cutoff, 1):
        key = attempt_key(row)
        record = roles[row['id'], 'Terra']
        prompt = review_prompts(record, receipts[row['id']][0])['Terra']
        if calls[key]['prompt_sha256'] != bench.digest(prompt.encode('utf-8')):
            raise rt.ProtocolStop('The Terra retry prompt differs from its original call')
        if key in known:
            continue
        print(f'Tier 2 saved Terra cutoff {number}/16', flush=True)
        _, event = ledger.run_attempt('review', 'Terra', prompt, scratch, 2, plan['units']['call_Terra'],
                                      **{key: row[key] for key in ('id', 'family', 'trial')})
        known[key] = event
    for row in old:
        if not row['calls']:
            continue
        key = attempt_key(row)
        initial = calls[key]['response']
        row['failure'] = initial['failure']
        row['token_telemetry_attempts'] = int(bool(row['tokens']))
        if key in known:
            retry = known[key]
            response = retry['response']
            calls[key] = {**calls[key], 'response': response}
            row.update(attempt_costs([row, retry]), calls=2, failure=response['failure'],
                       session=response['session'], returncode=response['code'], reported_models=response['reported_models'])
    write_rows(out / 'ledger.jsonl', old)
    write_rows(out / 'mandatory/calls.jsonl', calls.values())
    updated = set(key[0] for key in known)
    for record, _ in scheduled_reviews(packets, order_seed):
        if record['id'] not in updated:
            continue
        prediction = next(p for p in predictions if p['id'] == record['id'])
        vote = rt.parse_vote(calls[record['id'], 1, 'Terra']['response'], record['packet']['report'])
        prediction['votes']['Terra'] = vote
        prediction['policies']['C'] = rt.council([prediction['votes'][slot] for slot in ('S', 'Astra', 'Terra')])
    write_rows(out / 'mandatory/predictions.jsonl', predictions)
    rt.save(out / 'recovery.json', {'original_attempted_calls': 193, 'retried_terra_slots': [list(key) for key in known],
            'preserved_unavailable_astra': [list(attempt_key(old[-1]))],
            'interrupted_receipt_recovery': 'Recorded, identical-input dry replay after the successful live replay output was lost',
            'original_ledger_sha256': bench.checksum(archive / 'ledger.jsonl'),
            'original_calls_sha256': bench.checksum(archive / 'mandatory/calls.jsonl')})
    return receipts


def continue_tier_two(out, ledger, scratch, packets, receipts, order_seed):
    block = out / 'mandatory'
    calls = {attempt_key(row): row for row in rt.load_rows(block / 'calls.jsonl')}
    finished = {row['id'] for row in rt.load_rows(block / 'predictions.jsonl')}
    for index, (record, slots) in enumerate(scheduled_reviews(packets, order_seed), 1):
        identifier, family, packet = record['id'], record['family'], record['packet']
        if identifier in finished:
            continue
        keys = {'id': identifier, 'family': family, 'trial': 1}
        if identifier in receipts:
            receipt, failure = receipts[identifier]
            prompts = review_prompts(record, receipt)
        else:
            receipt, failure = rt.replay(ledger, 'review', packet['design_brief'],
                                         packet['submitted_response_table'][evidence.COVERAGE['claim_id']], scratch, **keys)
            rt.append(out / 'receipts.jsonl', dict(keys, receipt=receipt, replay_failure=failure))
            with ledger.measure('review', 'packet_overhead', **keys):
                plain = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8') + '\n' + rt.encode(packet)
            with ledger.measure('review', 'packet_R', charge=['R'], **keys):
                assisted = (ROOT / 'review_prompt.txt').read_text(encoding='utf-8') + '\n' + rt.encode(dict(packet, replay_receipt=receipt))
            prompts = {**dict.fromkeys(('S', 'Astra', 'Terra'), plain), 'R': assisted}
        raw = {slot: dispatch(ledger, calls, block, 'review', slot, prompts[slot], scratch, **keys) for slot in slots}
        votes, policies = bench.decide(ledger, packet['report'], raw, failure, keys)
        with ledger.measure('review', 'review_overhead', **keys):
            rt.append(block / 'predictions.jsonl', dict(keys, schedule=record['schedule'], sequence=index,
                      timestamp=rt.stamp(), slot_order=slots, votes=votes, policies=policies,
                      receipt=receipt, replay_failure=failure))
        if index % 8 == 0 or index == len(packets):
            print(f'Tier 2, processed {index}/{len(packets)} reports, {ledger.attempts} physical calls', flush=True)


def tier_two(out, freeze_path, amended, frozen):
    if not enter_collection(2, out, freeze_path, amended):
        return
    workflow, _ = tier2_modules()
    block, archive = out / 'mandatory', stopped_collection(out)
    dry = TIER2 / amended['dry_run'] / 'mandatory'
    base.verify_files(block, base.files_hashes(dry, ('packets.jsonl', 'reference.jsonl')))
    packets = [{**item, 'packet': live_prompt_packet(item['packet'])} for item in rt.load_rows(block / 'packets.jsonl')]
    plan, binding = amended['live_plan'], amended['binding_total']
    catalog = ROOT / 'runs/dev' / rt.CODEX_CATALOG
    if bench.checksum(catalog) != bench.read(ROOT / 'runs/dev/freeze.json')['catalog_sha256']:
        raise rt.ProtocolStop('Pinned tool-free model catalog changed')
    with tempfile.TemporaryDirectory(prefix='operator-hard-live-', dir=ROOT / '.isolated') as temp:
        scratch = Path(temp) / 'empty'
        scratch.mkdir()
        shutil.copyfile(catalog, scratch.parent / rt.CODEX_CATALOG)
        if not (out / 'recovery.json').exists():
            predictions = rt.load_rows(archive / 'mandatory/predictions.jsonl')
            receipts = adopt_tier_two(out, archive, amended, packets, predictions, scratch, workflow.FULL[1])
        else:
            _, _, receipts = responses_from_ledger(archive, dry.parent, packets,
                rt.load_rows(archive / 'mandatory/predictions.jsonl'), workflow.FULL[1])
            receipts.update({r['id']: (r['receipt'], r['replay_failure']) for r in rt.load_rows(out / 'receipts.jsonl')})
        ledger = CollectionLedger(out, 'mandatory', plan, binding, amended['maximum_physical_live_attempts'], retry=False)
        continue_tier_two(out, ledger, scratch, packets, receipts, workflow.FULL[1])
        with amended_verification(), patch.object(base, 'seal_block', seal_block):
            from hard_workflow import finalize_block
            finalize_block(block, ledger, packets, bench.checksum(freeze_path), False)
            manifest = base.assemble(out, ledger, ('mandatory',), freeze_hash=bench.checksum(freeze_path), order_seed=workflow.FULL[1])
        rt.save(out / 'manifest.json', {**manifest, 'tier': 2, 'version': 3, 'fixtures': 96})
        workflow.audit(ledger, plan, stub=False)


def score(tier, out, freeze_path, amended, frozen):
    auth = bench.read(out / 'authorization.json')
    manifest = bench.read(out / 'manifest.json')
    if (auth['freeze_sha256'] != bench.checksum(freeze_path) or manifest['freeze_sha256'] != auth['freeze_sha256']
            or auth['approved_plan'] != amended['live_plan'] or auth['binding_total'] != amended['binding_total']):
        raise rt.ProtocolStop('Live authorization and the sealed run disagree')
    base.verify_files(out, {**manifest['hashes'], 'collection_ledger.jsonl': manifest['collection_ledger_sha256'],
                            'hosted_attempts.jsonl': manifest['hosted_attempts_sha256']})
    for block, digest in manifest['blocks'].items():
        base.verify_files(out / block, {'manifest.json': digest})
        base.verify_files(out / block, bench.read(out / block / 'manifest.json')['hashes'])
    if (out / 'scored.json').exists():
        sealed = bench.read(out / 'scored.json')
        base.verify_files(out, {'summary.json': sealed['summary_sha256'],
                                'case_mix_scenarios.jsonl': sealed['case_mix_sha256']})
        return
    plan, binding = amended['live_plan'], amended['binding_total']
    limit = amended['maximum_physical_live_attempts']
    mixes = frozen['sensitivity_inputs']['case_mix_weights']
    rows = rt.load_rows(out / 'ledger.jsonl')
    physical = rt.load_rows(out / 'hosted_attempts.jsonl')
    if not (len(physical) == sum(r['calls'] for r in rows) <= limit and
            all(sum(r[clock] for r in rows) < binding[clock] for clock in CLOCKS)):
        raise rt.BudgetStop('Collection accounting is outside the amended approval')
    if tier == 1:
        ledger = CollectionLedger(out, 'post', plan['blocks']['post'], binding, limit, retry=False)
        summary = base.score_payload(out, ledger, manifest, frozen['operational_setup'], mixes)
        base.package(out, ledger, manifest, summary, study=freeze_path.parent)
        scorer.export_results(summary, 'full')
    else:
        workflow, reporting = tier2_modules()
        ledger = CollectionLedger(out, 'mandatory', plan, binding, limit, retry=False)
        workflow.audit(ledger, plan, stub=False)
        summary = reporting.score_payload(out, ledger, manifest, workflow.prior_evidence()[0]['operational_setup'], mixes)
        reporting.package(out, ledger, manifest, summary, freeze_path.with_name('freeze.json'))
        workflow.audit(ledger, plan, stub=False, post=True)


def spend_record(tier, out, amended):
    attempts = rt.load_rows(out / 'hosted_attempts.jsonl')
    rows = rt.load_rows(out / 'ledger.jsonl')
    stop = rt.load_rows(stopped_collection(out) / 'ledger.jsonl')
    physical = {name: {'attempted': len(group), 'tokens_reported': sum(bool(r.get('tokens')) for r in group),
                       'failures': dict(Counter(r['failure'] for r in group if r['failure']))}
                for name in rt.SLOTS if (group := [r for r in attempts if r['slot'] == name])}
    rt.save(out / 'operator_spend.json', {'physical_live_attempts_by_role': physical,
            'live_and_post_collection': scorer.total_cost(rows), 'original_cap_stop': scorer.total_cost(stop),
            'original_cap_stop_included_in_live': tier == 2, 'binding_approved_plan': amended['binding_total'],
            'dry_run': scorer.total_cost(rt.load_rows(tier_root(tier) / amended['dry_run'] / 'ledger.jsonl')),
            'local_budget_deviations_file': 'budget_deviations.jsonl', 'human_effort_measured': False})


def full(tier, out, freeze_path, amended, frozen):
    (tier_one if tier == 1 else tier_two)(out, freeze_path, amended, frozen)
    manifest = bench.read(out / 'manifest.json')
    attempts = bench.checksum(out / 'hosted_attempts.jsonl')
    if manifest.get('hosted_attempts_sha256', attempts) != attempts:
        raise rt.ProtocolStop('The physical attempt stream changed after sealing')
    if 'hosted_attempts_sha256' not in manifest:
        rt.save(out / 'manifest.json', {**manifest, 'hosted_attempts_sha256': attempts})
    remaining = amended['binding_total']['wall_s'] - sum(r['wall_s'] for r in rt.load_rows(out / 'ledger.jsonl'))
    if remaining <= 0:
        raise rt.BudgetStop('Binding plan exhausted before isolated scoring')
    command = [sys.executable, '-u', str(ROOT / 'operator_collection.py'), 'score', '--tier', str(tier)]
    result = rt.invoke(command, '', ROOT, remaining)
    rt.save(out / 'scoring_process.json', {**result, 'cpu_accounted_in_child_ledger': True})
    if result['failure']:
        raise rt.ProtocolStop(f'Isolated scoring failed: {result["stderr"] or result["failure"]}')
    spend_record(tier, out, amended)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'full', 'score'))
    parser.add_argument('--tier', type=int, choices=(1, 2), required=True)
    args = parser.parse_args()
    tier = args.tier
    out = tier_root(tier) / 'runs/full'
    freeze_path, amended, frozen = authorization(tier)
    try:
        if args.action == 'full':
            full(tier, out, freeze_path, amended, frozen)
        elif args.action == 'score':
            score(tier, out, freeze_path, amended, frozen)
        else:
            print(f'Validated Tier {tier} amendment and zero-call prerequisite.', flush=True)
    except (rt.BudgetStop, rt.ProtocolStop, ValueError) as error:
        if out.is_dir():
            physical = rt.load_rows(out / 'hosted_attempts.jsonl')
            rt.save(out / 'blocked.json', {'stage': args.action, 'reason': str(error), 'timestamp': rt.stamp(),
                    'physical_attempted_calls': len(physical), 'sealed': (out / 'manifest.json').exists()})
            spend_record(tier, out, amended)
        raise


if __name__ == '__main__':
    main()
