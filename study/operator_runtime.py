"""Budget-only recovery for the approved hosted collections."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import subprocess
import time

import bench
import runtime as rt


WALL_FLOOR = 300.0
CHILD_CPU_FLOOR = 120.0
CLOCKS = ('wall_s', 'cpu_s')
RETRIABLE = {'timeout', 'child_cpu_timeout', 'launch_failure'}


def capped_plan(plan):
    plan = deepcopy(plan)
    for cap in plan.get('blocks', {'mandatory': plan}).values():
        for unit, limits in cap['units'].items():
            if unit.startswith('call_'):
                limits['wall_s'] = max(WALL_FLOOR, limits['wall_s'])
                limits['cpu_s'] = max(CHILD_CPU_FLOOR, limits['cpu_s'])
    return plan


def call_process(slot, prompt, directory, wall_cap, cpu_cap):
    _, model, effort, byte_cap = rt.SLOTS[slot]
    command = rt.codex_command(model, effort, directory.parent)
    start, cpu = time.perf_counter(), time.process_time()
    failure, process = None, None
    try:
        process = subprocess.Popen(command, cwd=directory, env=rt.call_environment(),
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as error:
        stdout, stderr, child = '', str(error), 0.0
        failure = 'launch_failure'
    if process is not None:
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(process.communicate, prompt.encode('utf-8'))
            try:
                while process.poll() is None:
                    remaining = wall_cap - (time.perf_counter() - start)
                    if remaining <= 0:
                        failure = 'timeout'
                        break
                    if rt.child_cpu(process) >= cpu_cap:
                        failure = 'child_cpu_timeout'
                        break
                    try:
                        future.result(timeout=min(0.25, remaining))
                        break
                    except TimeoutError:
                        continue
            finally:
                if failure or process.poll() is None and not future.done():
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
            stdout, stderr = (value.decode('utf-8', errors='replace') for value in future.result())
        child = rt.child_cpu(process)
        if not failure:
            if child > cpu_cap:
                failure = 'child_cpu_timeout'
            elif process.returncode:
                failure = 'nonzero_exit'
    response = {'stdout': stdout, 'stderr': stderr, 'code': process.returncode if process else None,
                'failure': failure, 'child_cpu_s': child}
    parsed = rt.parse_cli(response)
    if parsed['reported_models'] not in (None, [model]):
        raise rt.ProtocolStop(f'The hosted CLI reported a different identifier for {slot}')
    if not failure and parsed['text'] is None:
        failure = 'missing_final_response'
    if not failure and not parsed['session']:
        failure = 'missing_fresh_session_id'
    if isinstance(parsed['text'], str) and len(parsed['text'].encode('utf-8')) > byte_cap:
        failure = failure or 'response_over_byte_cap'
    response.update(parsed, failure=failure, role=slot, model=model, effort=effort,
                    max_final_bytes=byte_cap, timestamp=rt.stamp())
    cost = {'wall_s': time.perf_counter() - start, 'cpu_s': time.process_time() - cpu + child,
            'child_cpu_s': child, 'failure': failure, 'returncode': response['code'],
            'tokens': parsed['tokens'], 'session': parsed['session'], 'reported_models': parsed['reported_models']}
    return response, cost


def attempt_key(row):
    return row['id'], row.get('trial', 0), row.get('role', row.get('slot'))


def attempt_costs(rows):
    return {**{clock: sum(r[clock] for r in rows) for clock in (*CLOCKS, 'child_cpu_s')},
            'tokens': dict(sum((Counter(r.get('tokens', {})) for r in rows), Counter())),
            'token_telemetry_attempts': sum(bool(r.get('tokens')) for r in rows)}


class CollectionLedger(rt.PlanLedger):
    def __init__(self, directory, scope, plan, binding, call_limit, *, reserve=0, retry=True):
        super().__init__(directory / 'ledger.jsonl', call_limit, plan, scope=scope, binding_total=binding)
        self.attempt_path = directory / 'hosted_attempts.jsonl'
        self.reserve = reserve
        self.retry = retry

    def hosted(self, stage, slot, prompt, directory, **keys):
        unit = 'call_' + slot
        limits = self.budget['units'][unit]
        if self.units[stage, unit] >= self.budget['stages'][stage]['counts'][unit]:
            raise rt.BudgetStop(f'Scheduled slots exhausted before {slot}')
        at = rt.stamp()
        attempts = []
        self.reserve = max(0, self.reserve - 1)
        for index in range(1, 1 + (2 if self.retry else 1)):
            if index == 2 and self.attempts + self.reserve >= self.call_limit:
                break
            response, attempt = self.run_attempt(stage, slot, prompt, directory, index, limits, **keys)
            attempts.append(attempt)
            if response['failure'] not in RETRIABLE:
                break
        self.write_slot(stage, slot, response, attempts, timestamp=at, **keys)
        return response

    def run_attempt(self, stage, slot, prompt, scratch, index, limits, **keys):
        wall = min(limits['wall_s'], self.binding_total['wall_s'] - self.run_spent['wall_s'])
        cpu = min(limits['cpu_s'], self.binding_total['cpu_s'] - self.run_spent['cpu_s'])
        if wall <= 0 or cpu <= 0 or self.attempts >= self.call_limit:
            raise rt.BudgetStop(f'Binding approval exhausted before {stage}/{slot}')
        prompt_hash = bench.digest(prompt.encode('utf-8'))
        response, cost = call_process(slot, prompt, scratch, wall, cpu)
        event = dict(keys, **cost, stage=stage, slot=slot, attempt=index, scope=self.scope, calls=1,
                     timestamp=response['timestamp'], prompt_sha256=prompt_hash, model=response['model'],
                     effort=response['effort'], response=response)
        rt.append(self.attempt_path, event)
        self.attempts += 1
        for clock in CLOCKS:
            self.run_spent[clock] += cost[clock]
        return response, event

    def write_slot(self, stage, slot, response, attempts, **fields):
        row = dict(fields, **attempt_costs(attempts), stage=stage, unit='call_' + slot, slot=slot,
                   scope=self.scope, multiplicity=1, completed=True, cpu_complete=True, calls=len(attempts),
                   event=self.sequence + 1, failure=response['failure'], returncode=response['code'],
                   session=response['session'], reported_models=response['reported_models'],
                   model=response['model'], effort=response['effort'])
        rt.append(self.path, row)
        self.sequence += 1
        self.rows.append(row)
        self.record(row)
        for clock in CLOCKS:
            if self.run_spent[clock] > self.binding_total[clock]:
                raise rt.BudgetStop(f'Binding approval exceeded at {stage}/{slot} by '
                                    f'{self.run_spent[clock] - self.binding_total[clock]:.9f} {clock}')


def verify_live_block(block, manifest, calls, ledger, order_seed, verify_frozen):
    """Verify physical attempts and apply the frozen slot-level verification."""
    logical = [r for r in ledger if r['scope'] == manifest['kind'] and r['calls']]
    attempts = rt.load_rows(block.parent / 'hosted_attempts.jsonl')
    relevant = [r for r in attempts if r['scope'] == manifest['kind']]
    if sum(r['calls'] for r in logical) != manifest['physical_attempted_calls']:
        raise rt.ProtocolStop('Physical attempt counts differ from the block seal')
    sessions = [r['session'] for r in attempts if r.get('session')]
    if len(sessions) != len(set(sessions)):
        raise rt.ProtocolStop('A retry or an initial attempt reused a hosted session')
    by_key = {}
    for row in relevant:
        by_key.setdefault(attempt_key(row), []).append(row)
    for slot, final in zip(logical, calls, strict=True):
        events = by_key.pop(attempt_key(slot), [])
        if (len(events) != slot['calls'] or not 1 <= len(events) <= 2
                or [r['attempt'] for r in events] != list(range(1, len(events) + 1))
                or any(r['prompt_sha256'] != final['prompt_sha256'] for r in events)
                or events[-1]['response'] != final['response']
                or any(r['failure'] not in RETRIABLE for r in events[:-1])):
            raise rt.ProtocolStop('Physical attempt or retry provenance differs from the scheduled slot')
    if by_key:
        raise rt.ProtocolStop('Unscheduled hosted attempt in the sealed block')
    verify_frozen(block, {**manifest, 'attempted_calls': len(logical)}, calls, ledger, order_seed)
