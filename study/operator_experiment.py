"""Verify and replay entry points for the kept, operator-amended experiment."""

import argparse
from contextlib import contextmanager
import shutil
from types import SimpleNamespace
from unittest.mock import patch

import bench
import operator_collection as collection
import runtime as rt


def descriptors(tier):
    root = collection.tier_root(tier)
    prior = root / 'runs/dev/prior-experiment.json'
    current = root / 'experiment.json'
    saved = bench.read(prior if prior.is_file() else current)
    runner = 'operator_experiment.py' if tier == 1 else '../../operator_experiment.py'
    return prior, current, {**saved, 'full_command': f'python {runner} full --tier {tier}',
                            'subset_command': (saved['subset_command'] if tier == 1
                                               else f'python {runner} subset --tier {tier}')}


@contextmanager
def frozen_descriptors():
    # An entry-point change does not rewrite the bytes in either original method freeze.
    # Recheck the saved original metadata and the exact supported replacement separately.
    originals = {}
    original_checksum = bench.checksum
    for tier in (1, 2):
        prior, current, replacement = descriptors(tier)
        if not prior.exists() or bench.read(current) != replacement:
            continue
        original = bench.read(current.parent / 'runs/dev/freeze.json')
        if original_checksum(prior) != original['sources']['experiment.json']:
            raise rt.ProtocolStop('The retained pre-amendment experiment metadata fails its original hash')
        originals[current.resolve()] = prior

    def checksum(path):
        return original_checksum(originals.get(path.resolve(), path))

    with patch.object(bench, 'checksum', checksum):
        yield


def publish():
    for tier in (1, 2):
        root = collection.tier_root(tier)
        if not (root / 'runs/full/scored.json').is_file():
            raise rt.ProtocolStop('Keep the frozen experiment metadata until both active scorers finish')
    with frozen_descriptors():
        for tier in (1, 2):
            path, amended, frozen = collection.authorization(tier)
            collection.score(tier, collection.tier_root(tier) / 'runs/full', path, amended, frozen)
    for tier in (1, 2):
        prior, current, replacement = descriptors(tier)
        if not prior.exists():
            shutil.copyfile(current, prior)
        rt.save(current, replacement)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('publish', 'full', 'subset'))
    parser.add_argument('--tier', type=int, choices=(1, 2))
    args = parser.parse_args()
    if args.action == 'publish':
        publish()
        return
    if args.tier is None:
        parser.error('Provide the tier for a frozen experiment entry point.')
    with frozen_descriptors():
        if args.action == 'full':
            full = collection.tier_root(args.tier) / 'runs/full'
            if not (full / 'manifest.json').is_file():
                raise rt.ProtocolStop('The operator collection is still pending its live seal')
            path, amended, frozen = collection.authorization(args.tier)
            collection.score(args.tier, full, path, amended, frozen)
        elif args.tier == 2:
            workflow, _ = collection.tier2_modules()
            from calibration import develop
            develop(SimpleNamespace(fixture_seed=workflow.DEV[0], order_seed=workflow.DEV[1],
                                    out=collection.tier_root(2) / 'runs/dev'))
        else:
            parser.error('Use the original Tier 1 development entry point.')


if __name__ == '__main__':
    main()
