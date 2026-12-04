"""Authoritative SI briefs for the two public structural fixture families."""
import random

FAMILIES = ('portal', 'beam')
COMBINATIONS = ('SVC', 'ALT', 'ULT')


def portal(w=6., h=4., e=200e9, ac=.002, ic=1.6e-5, ag=.006, ig=5.4e-5,
           p=2000., q=-10000.):
    return {
        'system': '2D linear-elastic Euler–Bernoulli portal with small displacements',
        'nodes_m': {1: [0., 0.], 2: [0., h], 3: [w, 0.], 4: [w, h]},
        'restrained_dofs': {1: [1, 1, 1], 3: [1, 1, 0]},
        'members': {1: [1, 2, e, ac, ic], 2: [3, 4, e, ac, ic], 3: [2, 4, e, ag, ig]},
        'load_cases': {'H': {'nodal': {2: [p, 0., 0.]}, 'uniform': {}},
                       'G': {'nodal': {}, 'uniform': {3: [0., q]}}},
        'observables': {'D': ['displacement', 2, 1, 'mm', 'absolute'],
                        'M': ['end_moment', 1, 1, 'kN·m', 'absolute'],
                        'R': ['reaction', 3, 2, 'kN', 'absolute']},
    }


def beam(l1=6.096, l2=6.096, e=29000 * 6894757.293168, a=20 * .0254**2,
         inertia=300 * .0254**4, p=10 * 4448.2216152605, preload=0.):
    return {
        'system': '2D continuous linear-elastic Euler–Bernoulli beam with small displacements',
        'nodes_m': {1: [0., 0.], 10: [l1 / 2, 0.], 2: [l1, 0.], 3: [l1 + l2, 0.]},
        'restrained_dofs': {1: [1, 1, 0], 2: [1, 1, 0], 3: [1, 1, 0]},
        'members': {1: [1, 10, e, a, inertia], 2: [10, 2, e, a, inertia],
                    3: [2, 3, e, a, inertia]},
        'load_cases': {'P': {'nodal': {10: [0., -p, 0.]}, 'uniform': {}},
                       'G': {'nodal': {}, 'uniform': {3: [0., -preload]}}},
        'observables': {'D': ['displacement', 10, 2, 'mm', 'absolute'],
                        'M': ['end_moment', 2, 1, 'kN·m', 'absolute'],
                        'R': ['reaction', 3, 2, 'kN', 'uplift']},
    }


def make_fixture(family, index, rng):
    def vary(base, width):
        return round(base * rng.uniform(1 - width, 1 + width), 12)

    if family == 'portal':
        brief = portal(vary(6., .18), vary(4., .15), vary(200e9, .07), vary(.002, .15),
                       vary(1.6e-5, .16), vary(.006, .15), vary(5.4e-5, .16),
                       vary(6500., .12), vary(-10500., .15))
    else:
        brief = beam(vary(6.096, .18), vary(6.096, .20), vary(200e9, .07),
                     vary(.0129, .12), vary(.000125, .16), vary(56000., .16), vary(85., .19))
    first, second = brief['load_cases']
    low = {first: vary(.72, .025), second: vary(.78, .025)}
    high = {first: vary(1.23, .025), second: vary(1.20, .025)}
    service, alternate = (high, low) if index % 2 == 0 else (low, high)
    brief['combinations'] = {'SVC': service, 'ALT': alternate,
                             'ULT': {first: vary(1.78, .025), second: vary(1.63, .025)}}
    brief['signs_and_units'] = (
        'Global x right and y up; rotations and nodal moments counterclockwise. DOFs 1, 2, 3 '
        'and restraint flags use x, y, rotation. Members list i, j, E in Pa, A in m² and I in m⁴. '
        'Nodal loads use N, N, N·m and distributed loads use local axial and transverse N/m. '
        'Local x runs i to j with local y 90 degrees counterclockwise. Member end moments are '
        'local element resisting moments at end 0 (i) or 1 (j), counterclockwise positive. '
        'Reactions are support forces acting on the structure, positive along the global DOF.')
    brief['required_action'] = (
        'For every observable and combination compute its demand (absolute value, or max(0, '
        'minus reaction) for uplift). If demand exceeds its project limit, action is REQUIRED '
        'and the engineer must address it before release. Otherwise action is CLEAR. '
        'Report the governing combination by largest utilization using SVC, ALT, ULT to break ties.')
    return brief


def fixtures(seed, per_family):
    rng = random.Random(seed)
    for family in FAMILIES:
        for index in range(per_family):
            yield family, index, make_fixture(family, index, rng)
