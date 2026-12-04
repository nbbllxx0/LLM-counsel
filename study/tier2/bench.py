"""Tier 2 entry point using the preserved Tier 1 policy implementation."""
import argparse
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from runtime import BudgetStop, ProtocolStop


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    for name in ('hard-dev', 'hard-dry-run', 'hard-full', 'score'):
        command = actions.add_parser(name)
        if name == 'score':
            command.add_argument('--input', required=True)
        else:
            for key in ('fixture-seed', 'order-seed'):
                command.add_argument('--' + key, type=int, required=True)
            command.add_argument('--out', required=True)
        if name in ('hard-dry-run', 'score'):
            command.add_argument('--bootstrap-seed', type=int, required=True)
        if name == 'hard-dry-run':
            command.add_argument('--dev', required=True)
        if name == 'hard-full':
            command.add_argument('--freeze', required=True)
            command.add_argument('--approval', required=True)
    if Path.cwd() != HERE:
        parser.error('Run Tier 2 commands in the tier2 directory')
    args = parser.parse_args()
    if args.action == 'hard-dev':
        from hard_calibration import develop
        develop(args)
    else:
        from hard_workflow import run
        run(args)


if __name__ == '__main__':
    try:
        main()
    except (BudgetStop, ProtocolStop) as error:
        sys.exit(str(error))
