"""Chat with an agent: python app.py [question] [--agent hybrid] [--zip 10001] [-v]"""

import argparse
import logging

from openai import OpenAIError

from agents.agent import AGENT_NAMES, create_agent
from llm.client import DEFAULT_MODEL


def main():
    parser = argparse.ArgumentParser(description='Ask which games are on and how to watch them.')
    parser.add_argument('question', nargs='?', help='ask one question and exit; leave out to chat')
    parser.add_argument('--agent', choices=AGENT_NAMES, default='hybrid')
    parser.add_argument('--zip', dest='zip_code', help='your ZIP code; you can also mention it in the chat')
    parser.add_argument('--model', default=DEFAULT_MODEL)
    parser.add_argument('-v', '--verbose', action='store_true', help='show tool calls')
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING, format='  [%(message)s]')
    if args.verbose:
        logging.getLogger('agents').setLevel(logging.INFO)

    agent = create_agent(args.agent, args.zip_code, args.model)
    if args.question:
        print(agent.ask(args.question))
        return

    print(f'{args.agent} agent. Ask about games and how to watch them. Ctrl-D to quit.')
    if args.agent == 'watchmode':
        print('On the free Watchmode plan it only knows about 25 sample games. The hybrid agent knows the rest.')
    while True:
        try:
            question = input('\n> ').strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if question:
            try:
                print(f'\n{agent.ask(question)}')
            except OpenAIError as e:
                print(f'\nThe language model request failed: {e}')


if __name__ == '__main__':
    main()
