"""Ask every agent the same questions and write the answers side by side in results/.

    python compare.py
    python compare.py --cases my.json    # [{"zip_code": "10001", "questions": ["..."]}, ...]
"""

import argparse
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from agents.agent import AGENT_NAMES, create_agent
from llm.client import DEFAULT_MODEL

# Watchmode's free plan has the Knicks and Giants games below, but no upcoming US ones.
CASES = [
    {'questions': ['What NBA games are on December 31, 2026?']},
    {'questions': ['Any NFL on December 31, 2026?', 'How do I watch Ravens Bengals?', '60123']},
    {'questions': ['How could I watch Knicks at Cavaliers on December 21, 2026?', '10001']},
    {'questions': ['How could I watch Knicks at Cavaliers on December 21, 2026?'], 'zip_code': '90210'},
    {'questions': ['How could I watch Giants at Lions on December 28, 2026?'], 'zip_code': '60601'},
]


def run(agent_name: str, case: dict, model: str) -> str:
    """Have one conversation and return it as Markdown."""
    start = time.monotonic()
    lines = []
    try:
        agent = create_agent(agent_name, case.get('zip_code'), model)
        for question in case['questions']:
            lines.append(f'**User:** {question}\n\n{agent.ask(question)}\n')
        calls = ''.join(f'\n- `{call}`' for call in agent.tool_calls)
        lines.append(f'*{time.monotonic() - start:.1f}s, {agent.tokens} tokens, tool calls:*\n{calls}\n')
    except Exception as e:  # one failure shouldn't lose the other results
        lines.append(f'**Failed:** {type(e).__name__}: {e}\n')
    return f'### {agent_name}\n\n' + '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--cases', type=Path)
    parser.add_argument('--model', default=DEFAULT_MODEL)
    args = parser.parse_args()
    cases = json.loads(args.cases.read_text()) if args.cases else CASES

    with ThreadPoolExecutor(4) as pool:
        runs = [[pool.submit(run, name, case, args.model) for name in AGENT_NAMES] for case in cases]
        report = f'# Agent comparison ({args.model})\n'
        for case, results in zip(cases, runs):
            report += f"\n## {case['questions'][0]} (ZIP: {case.get('zip_code', 'not given')})\n\n"
            report += '\n'.join(result.result() for result in results)

    path = Path(__file__).parent / 'results' / f'{datetime.now():%Y%m%d-%H%M%S}-{args.model}.md'
    path.parent.mkdir(exist_ok=True)
    path.write_text(report)
    print(f'Wrote {path}')


if __name__ == '__main__':
    main()
