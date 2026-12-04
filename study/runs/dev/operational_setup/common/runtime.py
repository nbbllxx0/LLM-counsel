"""Isolated command-line adapters and study resource ledger."""
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from math import isfinite
import os
from pathlib import Path
import subprocess
import sys
import time

from evidence import COVERAGE, numeric

ROOT = Path(__file__).resolve().parent
SLOTS = {'producer': ('codex', 'gpt-6.1-sol', 'low', 8000),
         'S': ('codex', 'gpt-6.1-sol', 'low', 1000),
         'Astra': ('codex', 'gpt-6-astra', 'low', 1000),
         'Terra': ('codex', 'gpt-6.1-terra', 'low', 1000),
         'R': ('codex', 'gpt-6.1-sol', 'low', 1000)}
POLICIES = {'S': ('S',), 'C': ('S', 'Astra', 'Terra'), 'R': ('R',)}
MODEL_TIMEOUT = 180.
REPLAY_TIMEOUT = 30.
CODEX_FEATURES_OFF = ('unified_exec', 'shell_tool', 'apps', 'skill_search', 'multi_agent',
                      'in_app_browser', 'enable_mcp_apps', 'memories', 'image_generation', 'hooks',
                      'deferred_tool_world_state', 'code_mode', 'code_mode_only', 'browser_use',
                      'remote_plugin', 'plugins', 'multi_agent_v2', 'goals', 'view_image',
                      'shell_snapshot', 'current_time_reminder', 'sleep_tool')
CODEX_CATALOG = 'codex-review-catalog.json'
CODEX_VERSION = '0.170.0'
CODEX_ARCHIVE_SHA256 = '6ff4b22c63645ffd83aed9b722cbb0b9e5b79dc6e8916f50e362b3015fb327a9'
CODEX_INSTALL = ROOT / '.isolated' / f'codex-{CODEX_VERSION}'
CODEX_LOCAL = CODEX_INSTALL / 'bin' / 'codex.exe'


def cli_executable(adapter):
    return str(CODEX_LOCAL) if adapter == 'codex' and CODEX_LOCAL.is_file() else adapter


def install_codex(directory):
    """Supply the pinned CLI in a fresh checkout without changing the workstation install."""
    from hashlib import sha256
    import tarfile
    from tempfile import TemporaryDirectory
    from urllib.request import urlopen

    query = invoke(['codex', '--version'], '', directory, 10., call_environment())
    if not query['failure'] and query['stdout'].strip() == f'codex-cli {CODEX_VERSION}':
        return query['child_cpu_s']
    if os.name != 'nt' or os.environ.get('PROCESSOR_ARCHITECTURE') != 'AMD64':
        raise ProtocolStop(f'Install Codex CLI {CODEX_VERSION} for this platform and add it to PATH')
    asset = 'codex-package-x86_64-pc-windows-msvc.tar.gz'
    url = f'https://github.com/openai/codex/releases/download/rust-v{CODEX_VERSION}/{asset}'
    with TemporaryDirectory(prefix='codex-download-', dir=directory) as temporary:
        work = Path(temporary)
        archive = work / 'release.tar.gz'
        digest = sha256()
        with urlopen(url, timeout=30.) as source, archive.open('wb') as destination:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
                destination.write(chunk)
        if digest.hexdigest() != CODEX_ARCHIVE_SHA256:
            raise ProtocolStop('Pinned Codex release archive checksum mismatch')
        extracted = work / 'package'
        with tarfile.open(archive, 'r:gz') as package:
            package.extractall(extracted, filter='data')
        if not extracted.resolve().is_relative_to(ROOT) or not CODEX_INSTALL.resolve().is_relative_to(ROOT):
            raise ProtocolStop('Codex installation paths must be inside the workspace')
        extracted.rename(CODEX_INSTALL)
    return query['child_cpu_s']


def prepare_codex_catalog(directory, timeout=10.):
    command = [cli_executable('codex'), 'debug', 'models', '--bundled']
    response = invoke(command, '', directory, timeout, call_environment())
    if response['failure']:
        raise ProtocolStop('Unable to read the bundled Codex model catalog')
    wanted = {model for adapter, model, _effort, _cap in SLOTS.values() if adapter == 'codex'}
    models = [model for model in strict_json(response['stdout'])['models'] if model['slug'] in wanted]
    if len(models) != len(wanted) or {model['slug'] for model in models} != wanted:
        raise ProtocolStop('The installed Codex CLI catalog does not contain all three pinned subjects')
    for model in models:
        # Preserve provider, model slug and inference settings while removing model-advertised tools.
        model.update(tool_mode='direct', apply_patch_tool_type=None, experimental_supported_tools=[],
                     supports_search_tool=False, multi_agent_version=None)
    save(directory / CODEX_CATALOG, {'models': models})
    return response['child_cpu_s']


def stamp():
    return datetime.now(timezone.utc).isoformat()


def encode(item):
    return json.dumps(item, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))


def strict_json(data):
    def unique(pairs):
        parsed = dict(pairs)
        if len(parsed) != len(pairs):
            raise ValueError('Duplicate JSON object keys')
        return parsed

    def invalid(value):
        raise ValueError(f'Invalid JSON number {value}')

    def finite_float(value):
        converted = float(value)
        return converted if isfinite(converted) else invalid(value)

    return json.loads(data, object_pairs_hook=unique, parse_constant=invalid, parse_float=finite_float)


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    temporary.replace(path)


def append(path, data):
    with path.open('a', encoding='utf-8', newline='\n') as target:
        target.write(encode(data) + '\n')


def load_rows(path):
    if not path.exists():
        return []
    return [strict_json(row) for row in path.read_text(encoding='utf-8').splitlines() if row]


def child_cpu(process):
    import ctypes as ct
    from ctypes import wintypes as wt

    created, exited, kernel, user = (wt.FILETIME() for _ in range(4))
    clock = ct.windll.kernel32.GetProcessTimes
    clock.argtypes = (wt.HANDLE,) + (ct.POINTER(wt.FILETIME),) * 4
    clock.restype = wt.BOOL
    if not clock(int(process._handle), *(ct.byref(t) for t in (created, exited, kernel, user))):
        raise OSError('GetProcessTimes failed')
    return sum((t.dwHighDateTime << 32) + t.dwLowDateTime for t in (kernel, user)) / 1e7


def invoke(command, data, directory, timeout, env=None):
    parent_cpu = time.process_time()
    try:
        proc = subprocess.Popen(command, cwd=directory, env=env, shell=False, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as error:
        return {'stdout': '', 'stderr': str(error), 'code': None, 'failure': 'launch_failure', 'child_cpu_s': 0.}
    failure = None
    try:
        stdout, stderr = proc.communicate(data.encode('utf-8'), timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        failure = 'timeout'
    if proc.returncode and failure is None:
        failure = 'nonzero_exit'
    cpu = child_cpu(proc) if os.name == 'nt' else None
    return {'stdout': stdout.decode('utf-8', errors='replace'), 'stderr': stderr.decode('utf-8', errors='replace'),
            'code': proc.returncode, 'failure': failure, 'child_cpu_s': cpu,
            'adapter_cpu_s': time.process_time() - parent_cpu}


class BudgetStop(RuntimeError):
    pass


class ProtocolStop(RuntimeError):
    pass


class Ledger:
    def __init__(self, path, call_limit, budget=None, *, scope=None):
        self.path = path
        self.path.touch(exist_ok=True)
        all_rows = load_rows(path)
        self.scope = scope
        self.sequence = len(all_rows)
        self.rows = [row for row in all_rows if row.get('scope') == scope] if scope is not None else all_rows
        self.attempts = sum(row.get('calls', 0) for row in all_rows)
        self.call_limit = call_limit
        self.budget = budget
        self.units = Counter()
        self.spent = {clock: Counter() for clock in ('wall_s', 'cpu_s')}
        for row in self.rows:
            self.record(row)

    def record(self, row):
        self.units[row['stage'], row['unit']] += row.get('multiplicity', 1)
        for clock, spent in self.spent.items():
            spent[row['stage']] += row[clock]
            spent[None] += row[clock]

    def wall_remaining(self, stage, unit, multiplicity):
        if self.budget is None:
            return float('inf')
        stage_spend = self.spent['wall_s'][stage]
        total_spend = self.spent['wall_s'][None]
        return min(self.budget['units'][unit]['wall_s'] * multiplicity, self.budget['stages'][stage]['wall_s'] - stage_spend,
                   self.budget['total']['wall_s'] - total_spend)

    @contextmanager
    def measure(self, stage, unit, *, calls=0, multiplicity=1, **fields):
        elapsed = self.wall_remaining(stage, unit, multiplicity)
        if calls + self.attempts > self.call_limit:
            raise BudgetStop('Scheduled or approved call cap reached')
        if self.budget:
            stage_cap = self.budget['stages'][stage]
            planned = stage_cap['counts'][unit]
            if self.units[stage, unit] + multiplicity > planned or elapsed < 0:
                raise BudgetStop(f'Unit count or wall-time cap reached before {stage}/{unit}')
            if self.spent['cpu_s'][stage] > stage_cap['cpu_s'] or self.spent['cpu_s'][None] > self.budget['total']['cpu_s']:
                raise BudgetStop(f'Local CPU cap reached before {stage}/{unit}')
        started = stamp()
        wall, cpu = time.perf_counter(), time.process_time()
        extra = {}
        succeeded = False
        try:
            self.attempts += calls
            yield extra, elapsed
            succeeded = True
        finally:
            cpu_child = extra.get('child_cpu_s', 0.)
            result = dict(fields, **extra, stage=stage, unit=unit, calls=calls, timestamp=started,
                          wall_s=time.perf_counter() - wall,
                          cpu_s=time.process_time() - cpu + (cpu_child or 0.),
                          cpu_complete=cpu_child is not None, event=self.sequence + 1, completed=succeeded,
                          multiplicity=multiplicity)
            if self.scope is not None:
                result['scope'] = self.scope
            append(self.path, result)
            self.sequence += 1
            self.rows.append(result)
            self.record(result)
            if self.budget:
                caps = self.budget['units'][unit]
                stage_totals = self.budget['stages'][stage]
                for clock in ('wall_s', 'cpu_s'):
                    unit_over = result[clock] - caps[clock] * multiplicity
                    stage_over = self.spent[clock][stage] - stage_totals[clock]
                    run_over = self.spent[clock][None] - self.budget['total'][clock]
                    over = max(unit_over, stage_over, run_over)
                    if over > 1e-9:
                        raise BudgetStop(f'{self.scope or "run"} {stage}/{unit} exceeded {clock} cap by {over:.6f} s '
                                         f'(unit {unit_over:+.6f}, stage {stage_over:+.6f}, run {run_over:+.6f})')


class PlanLedger(Ledger):
    """Enforce the binding run totals and per-call caps and record local deviations."""

    def __init__(self, path, call_limit, budget=None, *, scope=None, binding_total=None):
        super().__init__(path, call_limit, budget, scope=scope)
        self.binding_total = binding_total if binding_total is not None else (budget or {}).get('total')
        self.run_spent = dict.fromkeys(('wall_s', 'cpu_s'), 0.)
        if budget is not None:
            prior = load_rows(path) if binding_total is not None else self.rows
            for row in prior:
                for clock in self.run_spent:
                    self.run_spent[clock] += row[clock]

    @contextmanager
    def measure(self, stage, unit, *, calls=0, multiplicity=1, **fields):
        budget = self.budget
        if budget is None:
            with super().measure(stage, unit, calls=calls, multiplicity=multiplicity, **fields) as observation:
                yield observation
            return
        stage_cap = budget['stages'][stage]
        unit_cap = budget['units'][unit]
        if self.units[stage, unit] + multiplicity > stage_cap['counts'][unit]:
            raise BudgetStop(f'Scheduled count exceeded for {stage}/{unit}')
        window = self.binding_total['wall_s'] - self.run_spent['wall_s']
        if window <= 0 or self.run_spent['cpu_s'] > self.binding_total['cpu_s']:
            raise BudgetStop(f'Binding plan total exhausted before {stage}/{unit}')
        if calls:
            window = min(window, unit_cap['wall_s'])
        before = len(self.rows)
        self.budget = None
        try:
            with super().measure(stage, unit, calls=calls, multiplicity=multiplicity, **fields) as (cost, _):
                yield cost, window
        finally:
            self.budget = budget
            if len(self.rows) > before:
                row = self.rows[-1]
                for clock in self.run_spent:
                    self.run_spent[clock] += row[clock]
                for clock, spent in self.run_spent.items():
                    if spent > self.binding_total[clock] + 1e-9:
                        excess = spent - self.binding_total[clock]
                        raise BudgetStop(f'Binding plan total exceeded by {excess:.9f} {clock} at {stage}/{unit}')
                    measured, limit = row[clock], unit_cap[clock] * multiplicity
                    if calls and measured > limit + 1e-9:
                        raise BudgetStop(f'Model call exceeded the cap at {stage}/{unit}: {measured:.9f} vs {limit:.9f} {clock}')
                    for level, observed, cap in (('unit', measured, limit),
                                                 ('stage', self.spent[clock][stage], stage_cap[clock])):
                        if not calls and observed > cap + 1e-9:
                            append(self.path.parent / 'budget_deviations.jsonl',
                                   {'event': row['event'], 'stage': stage, 'unit': unit, 'scope': self.scope,
                                    'clock': clock, 'level': level, 'measured_s': observed, 'cap_s': cap,
                                    'excess_s': observed - cap})


def codex_command(model, effort, runtime_dir):
    cmd = [cli_executable('codex'), 'exec', '--ignore-user-config', '--ignore-rules', '--ephemeral',
           '--skip-git-repo-check', '--json', '-s', 'read-only', '-m', model]
    config = {'approval_policy': 'never', 'web_search': 'disabled', 'project_doc_max_bytes': 0,
              'sqlite_home': str(runtime_dir / 'state'), 'log_dir': str(runtime_dir / 'log'),
              'model_instructions_file': str(ROOT / 'model_system.txt'), 'model_reasoning_effort': effort,
              'model_catalog_json': str(runtime_dir / CODEX_CATALOG), 'skills.include_instructions': False,
              'tools.experimental_request_user_input.enabled': False, 'tools.update_plan.enabled': False}
    for key, value in config.items():
        cmd.extend(('-c', f'{key}={json.dumps(value)}'))
    for key in ('mcp_servers', 'plugins'):
        cmd.extend(('-c', f'{key}={{}}'))
    for feature in CODEX_FEATURES_OFF:
        cmd.extend(('--disable', feature))
    return cmd + ['--enable', 'skip_host_skill_discovery', '-']


def call_environment():
    env = {name: value for name, value in os.environ.items()
           if name not in {'CODEX_THREAD_ID', 'CODEX_SESSION_ID', 'CODEX_TOOL_CALL_ID', 'CLAUDECODE',
                           'ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN'}}
    env.update(PYTHONUTF8='1')
    return env


def replay_environment():
    allowed = {'SYSTEMROOT', 'WINDIR', 'PATH', 'TMP', 'TEMP', 'SYSTEMDRIVE'}
    return {name: value for name, value in os.environ.items() if name.upper() in allowed}


def parse_cli(response):
    text, usage, session, model_seen = None, {}, None, None
    for line in response['stdout'].splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get('type')
        if isinstance(event.get('model'), str):
            model_seen = list(dict.fromkeys([*(model_seen or []), event['model']]))
        if kind == 'thread.started':
            session = event.get('thread_id')
        if kind in ('item.started', 'item.completed'):
            item = event['item']
            if kind == 'item.completed' and item['type'] == 'agent_message':
                text = item['text']
            if item['type'] not in ('reasoning', 'agent_message', 'error'):
                raise ProtocolStop(f'Unexpected Codex event {item["type"]}')
        if kind == 'turn.completed':
            usage = event.get('usage', {})
    tokens = {key: value for key, value in usage.items() if key.endswith('_tokens') and type(value) is int}
    return {'text': text, 'tokens': tokens, 'session': session, 'reported_models': model_seen}


def model_call(ledger, stage, slot, prompt, directory, **fields):
    _, model, effort, cap = SLOTS[slot]
    command = codex_command(model, effort, directory.parent)
    unit = ('verify_' if stage == 'model_verification' else 'call_') + slot
    with ledger.measure(stage, unit, calls=1, slot=slot, model=model, effort=effort, **fields) as (cost, remaining):
        window = min(MODEL_TIMEOUT, remaining - min(.25, .1 * remaining))
        response = invoke(command, prompt, directory, window, call_environment())
        cost.update(child_cpu_s=response['child_cpu_s'], failure=response['failure'], returncode=response['code'])
        parsed = parse_cli(response)
        if not response['failure'] and parsed['text'] is None:
            response['failure'] = 'missing_final_response'
        if not response['failure'] and not parsed['session']:
            response['failure'] = 'missing_fresh_session_id'
        if isinstance(parsed['text'], str) and len(parsed['text'].encode('utf-8')) > cap:
            response['failure'] = response['failure'] or 'response_over_byte_cap'
        cost.update(failure=response['failure'], tokens=parsed['tokens'], session=parsed['session'],
                    reported_models=parsed['reported_models'])
        return {**response, **parsed, 'role': slot, 'model': model, 'effort': effort,
                'max_final_bytes': cap, 'timestamp': stamp()}


def abstain(code, reason=None):
    return {'disposition': 'ABSTAIN', 'forwarded': [], 'reason': reason, 'code': code}


def parse_vote(response, ids):
    if response['failure']:
        return abstain(response['failure'])
    try:
        value = strict_json(response['text'])
    except (TypeError, ValueError):
        return abstain('malformed_json')
    if not isinstance(value, dict) or not isinstance(value.get('decision'), str):
        return abstain('malformed_schema')
    decision = value['decision']
    if decision == 'HOLD':
        if set(value) != {'decision', 'claim_id', 'reason'} or not isinstance(value['reason'], str) or not (0 < len(value['reason'].strip()) <= 360):
            return abstain('malformed_hold')
        if not isinstance(value['claim_id'], str) or value['claim_id'] not in ids:
            return abstain('invalid_claim_id')
        return {'disposition': decision, 'forwarded': [value['claim_id']], 'reason': value['reason'], 'code': 'valid'}
    if decision in ('ABSTAIN', 'RELEASE') and set(value) == {'decision'}:
        return dict(abstain('valid'), disposition=decision)
    return abstain('malformed_disposition')


def council(votes):
    tally = Counter(vote['disposition'] for vote in votes)
    if tally['RELEASE'] >= 2:
        return dict(abstain('majority'), disposition='RELEASE')
    if tally['HOLD'] >= 2:
        return dict(abstain('majority'), disposition='HOLD',
                    forwarded=sorted({key for vote in votes for key in vote['forwarded']}))
    return abstain('no_majority')


def replay(ledger, stage, brief, scalar, directory, **fields):
    kind, node, dof, unit, _criterion = brief['observables']['D']
    template = {'claim_id': COVERAGE['claim_id'], 'combination': COVERAGE['combination'],
                'observable': f'{kind} node {node} DOF {dof}', 'units': unit}
    with ledger.measure(stage, 'replay_' + fields['family'], solves=1, **fields) as (cost, remaining):
        window = min(REPLAY_TIMEOUT, remaining - min(.10, .1 * remaining))
        response = invoke([sys.executable, '-I', str(ROOT / 'replay_worker.py')],
                          encode({'brief': brief, 'submitted_scalar': scalar}), directory,
                          window, replay_environment())
        cost['child_cpu_s'] = response['child_cpu_s']
        cause = response['failure']
        if not cause:
            try:
                receipt = strict_json(response['stdout'])
                if (not isinstance(receipt, dict) or set(receipt) != {*template, 'recomputed_value', 'status'}
                        or any(receipt[key] != val for key, val in template.items())
                        or not numeric(receipt['recomputed_value']) or receipt['status'] not in ('match', 'discrepancy')):
                    raise ValueError('Unexpected receipt schema or missing displacement')
            except ValueError:
                cause = 'missing_or_invalid_scalar'
        cost.update(failure=cause, returncode=response['code'])
        if cause:
            receipt = dict(template, recomputed_value=None, status='execution_failure')
        return receipt, cause
