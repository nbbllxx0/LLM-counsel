"""Fresh service solve. The only case input is the brief and submitted scalar."""
import json
from math import isfinite
from pathlib import Path
import sys


def isolate(event, _arguments):
    if event in {'open', 'os.listdir', 'os.scandir', 'os.chdir', 'os.system'} or event.startswith(('socket.', 'subprocess.')):
        raise PermissionError('The replay worker accepts only stdin and emits only stdout')


def run(brief, submitted):
    deps = Path(__file__).resolve().parent / '.deps'
    if deps.is_dir():
        sys.path.insert(0, str(deps))
    import openseespy.opensees as ops

    sys.addaudithook(isolate)

    ops.wipe()
    ops.model('basic', '-ndm', 2, '-ndf', 3)
    for key, xy in brief['nodes_m'].items():
        ops.node(int(key), *xy)
    for key, locks in brief['restrained_dofs'].items():
        ops.fix(int(key), *locks)
    ops.geomTransf('Linear', 1)
    for key, (start, end, modulus, area, inertia) in brief['members'].items():
        ops.element('elasticBeamColumn', int(key), start, end, area, modulus, inertia, 1)
    ops.timeSeries('Linear', 1)
    ops.pattern('Plain', 1, 1)
    for case, scale in brief['combinations']['SVC'].items():
        loading = brief['load_cases'][case]
        for node, load in loading['nodal'].items():
            ops.load(int(node), *(scale * component for component in load))
        for member, (axial, transverse) in loading['uniform'].items():
            ops.eleLoad('-ele', int(member), '-type', '-beamUniform', scale * transverse, scale * axial)
    ops.constraints('Plain')
    ops.numberer('Plain')
    ops.system('FullGeneral')
    ops.algorithm('Linear')
    ops.integrator('LoadControl', 1.)
    ops.analysis('Static')
    if ops.analyze(1):
        raise RuntimeError('Service solver returned nonzero')
    kind, node, dof, unit, _criterion = brief['observables']['D']
    if kind != 'displacement' or unit != 'mm':
        raise ValueError('Replay extraction map and brief disagree')
    value = ops.nodeDisp(node, dof) * 1000
    if not isfinite(value):
        raise ValueError('Missing finite displacement')
    ops.wipe()
    return {'claim_id': 'SVC-D', 'combination': 'SVC', 'observable': f'{kind} node {node} DOF {dof}',
            'units': unit, 'recomputed_value': value,
            'status': 'match' if abs(value - submitted) <= max(.005, .005 * abs(value)) else 'discrepancy'}


if __name__ == '__main__':
    payload = json.load(sys.stdin)
    if set(payload) != {'brief', 'submitted_scalar'}:
        raise ValueError('Unexpected replay input fields')
    print(json.dumps(run(payload['brief'], payload['submitted_scalar']), allow_nan=False))
