"""Run the evals and write evals/results.json.

    .venv/bin/python evals/run.py                                  # everything
    .venv/bin/python evals/run.py --filter-pattern portland        # extra options go to promptfoo
    .venv/bin/python evals/run.py --report-only                    # rebuild results.json from the last run

A test case is a conversation, and each one is run 3 times. A run passes if all its checks pass.
- pass rate: the share of all runs that passed.
- pass^3 rate: the share of test cases that passed all 3 times, which shows how reliable it is.
"""

import json
import os
import subprocess
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROMPTFOO = 'promptfoo@0.128.0'
RAW, REPORT = HERE / 'output' / 'promptfoo.json', HERE / 'results.json'


def main():
    extra = sys.argv[1:]
    if extra != ['--report-only']:
        RAW.unlink(missing_ok=True)
        subprocess.run(  # exits with an error code if any test fails, so check for its output instead
            ['npx', '--yes', PROMPTFOO, 'eval', '-c', str(HERE / 'promptfooconfig.yaml'), '--env-file', str(HERE.parent / '.env'),
             '-o', str(RAW), '--no-cache', '--no-table', '--no-share', *extra],
            env={**os.environ, 'PROMPTFOO_PYTHON': sys.executable, 'PROMPTFOO_DISABLE_TELEMETRY': '1'},
        )
    if not RAW.exists():
        sys.exit('promptfoo did not write any results. See the messages above.')
    report = build_report(json.loads(RAW.read_text()))
    REPORT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    print_report(report)


def build_report(raw: dict) -> dict:
    runs = {provider['label']: defaultdict(list) for provider in raw['config']['providers']}  # by test case
    for result in sorted(raw['results']['results'], key=lambda result: result['testIdx']):
        runs[result['provider']['label']][result['testCase']['description']].append(read_run(result))

    models = {}
    for model, cases in runs.items():
        cases = [
            {'id': name, 'category': case[0]['category'], 'conversation': case[0]['conversation'],
             'passed': sum(r['passed'] for r in case), 'runs': len(case), 'pass_3': all(r['passed'] for r in case),
             'results': [{k: v for k, v in r.items() if k not in ('category', 'conversation')} for r in case]}
            for name, case in cases.items()
        ]
        categories = dict.fromkeys(case['category'] for case in cases)
        models[model] = {
            'overall': rates(cases),
            'by_category': {c: rates([case for case in cases if case['category'] == c]) for c in categories},
            'test_cases': cases,
        }
    return {
        'created': datetime.now().isoformat(timespec='seconds'),
        'agent': 'watchmode',
        'judge': raw['config']['defaultTest']['options']['provider'],
        'definitions': {
            'pass_rate': 'passed runs / all runs',
            'pass_3_rate': 'test cases that passed all of their runs / all test cases',
        },
        'comparison': compare(models),
        'models': models,
    }


def read_run(result: dict) -> dict:
    checks = (result.get('gradingResult') or {}).get('componentResults') or []
    response = result.get('response') or {}
    return {
        'category': result['testCase']['metadata']['category'],
        'conversation': result['vars']['conversation'].strip().splitlines(),
        'passed': result['success'],
        'error': response.get('error') or (None if checks else result.get('error')),
        'failed_checks': [
            {'check': check['assertion']['type'], 'reason': check['reason']} for check in checks if not check['pass']
        ],
        'seconds': round(result['latencyMs'] / 1000, 1),
        'tokens': (response.get('tokenUsage') or {}).get('total'),
        'tool_calls': (response.get('metadata') or {}).get('tool_calls'),
        'answer': response.get('output'),
    }


def rates(cases: list[dict]) -> dict:
    results = [result for case in cases for result in case['results']]
    passed, reliable = sum(r['passed'] for r in results), sum(case['pass_3'] for case in cases)
    return {
        'pass_rate': round(passed / len(results), 3),
        'pass_3_rate': round(reliable / len(cases), 3),
        'runs_passed': f'{passed}/{len(results)}',
        'cases_passed_every_time': f'{reliable}/{len(cases)}',
        'errors': sum(bool(r['error']) for r in results),  # counted as not passed
        'average_seconds': round(sum(r['seconds'] for r in results) / len(results), 1),
        'average_tokens': round(sum(r['tokens'] or 0 for r in results) / len(results)),
    }


def compare(models: dict) -> dict:
    """The same numbers, arranged to compare the models."""
    def row(get) -> dict:
        return {model: {key: get(data)[key] for key in ('pass_rate', 'pass_3_rate')} for model, data in models.items()}
    first = next(iter(models.values()))
    return {
        'overall': row(lambda data: data['overall']),
        'by_category': {c: row(lambda data, c=c: data['by_category'][c]) for c in first['by_category']},
        'by_test_case': {
            case['id']: {model: f"{data['test_cases'][i]['passed']}/{data['test_cases'][i]['runs']}"
                         for model, data in models.items()}
            for i, case in enumerate(first['test_cases'])
        },
    }


def print_report(report: dict) -> None:
    comparison, models = report['comparison'], list(report['models'])
    print(f"\n{'pass rate / pass^3 rate':34}" + ''.join(f'{model:>18}' for model in models))
    for name, row in [('OVERALL', comparison['overall']), *comparison['by_category'].items()]:
        print(f'{name:34}' + ''.join(f"{row[m]['pass_rate']:>10.0%} /{row[m]['pass_3_rate']:>5.0%} " for m in models))
    print(f"\n{'runs passed per test case':34}")
    for name, row in comparison['by_test_case'].items():
        print(f'{name:34}' + ''.join(f'{row[m]:>18}' for m in models))
    errors = sum(data['overall']['errors'] for data in report['models'].values())
    if errors:
        print(f'\n{errors} runs had an error, such as a failed request, and count as not passed.')
    print(f'\nWrote {REPORT}')


if __name__ == '__main__':
    main()
