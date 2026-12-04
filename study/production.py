"""Linear OpenSeesPy production solve. Inputs and solver responses use SI."""
from pathlib import Path
import sys


def engine():
    local = Path(__file__).resolve().parent / '.deps'
    if local.is_dir() and str(local) not in sys.path:
        sys.path.insert(0, str(local))
    import openseespy.opensees as ops
    return ops


def solve(brief, factors):
    ops = engine()
    ops.wipe()
    try:
        ops.model('basic', '-ndm', 2, '-ndf', 3)
        for node, point in brief['nodes_m'].items():
            ops.node(int(node), *point)
        for node, locks in brief['restrained_dofs'].items():
            ops.fix(int(node), *locks)
        ops.geomTransf('Linear', 1)
        for member, (i, j, e, a, inertia) in brief['members'].items():
            ops.element('elasticBeamColumn', int(member), i, j, a, e, inertia, 1)
        for tag, (case, factor) in enumerate(factors.items(), 1):
            ops.timeSeries('Constant', tag, '-factor', factor)
            ops.pattern('Plain', tag, tag)
            for node, force in brief['load_cases'][case]['nodal'].items():
                ops.load(int(node), *force)
            for member, (qx, qy) in brief['load_cases'][case]['uniform'].items():
                ops.eleLoad('-ele', int(member), '-type', '-beamUniform', qy, qx)
        ops.constraints('Transformation')
        ops.numberer('RCM')
        ops.system('BandGeneral')
        ops.algorithm('Linear')
        ops.integrator('LoadControl', 1.)
        ops.analysis('Static')
        status = ops.analyze(1)
        if status:
            raise RuntimeError(f'OpenSees production analyze returned {status}')
        ops.reactions()
        return {
            'displacement': {int(n): ops.nodeDisp(int(n)) for n in brief['nodes_m']},
            'reaction': {int(n): ops.nodeReaction(int(n)) for n in brief['restrained_dofs']},
            'end_moment': {int(m): [ops.eleResponse(int(m), 'localForce')[i] for i in (2, 5)]
                           for m in brief['members']},
        }
    finally:
        ops.wipe()
