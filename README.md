# Sports viewing agent

Answers which games are on, and how to watch a game from a given US ZIP code. There are three
implementations to compare:

- `hybrid` (default): ESPN's scoreboard feed for schedules, Watchmode for viewing options where it
  has the game, web search otherwise
- `watchmode`: Watchmode API only
- `web`: OpenAI web search only. It often gives Pacific start times labelled as Eastern

## Setup

    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

`.env` needs `OPENAI_API_KEY` and `WATCHMODE_API_KEY`. `LLM_MODEL` is optional (default `gpt-5.4-mini`; `gpt-4o-mini` was seen inventing channels).

## Use

    .venv/bin/python app.py                                # chat; asks for a ZIP or city when needed
    .venv/bin/python app.py --agent web --zip 60601 -v     # -v shows tool calls
    .venv/bin/python compare.py                            # every agent, report in results/
    .venv/bin/python -m pytest

## Evals

    .venv/bin/python evals/run.py

This asks the `watchmode` agent 48 test conversations, 3 times each, on `gpt-5.4-mini` and `gpt-4o-mini`.
It needs Node.js and uses OpenAI credits, but no Watchmode credits. It takes about 3 minutes.

- `evals/tests.yaml`: the test cases and how each one is graded
- `evals/results.json`: the pass and pass^3 rates overall, by category and by test case, then every answer
- `evals/results_before.json`: the same from before the agent was improved, to compare with
- `evals/promptfooconfig.yaml`: the models and the judge
- `evals/evaluators.py`: checks on which game and TV market the agent looked up
- `evals/provider.py`: runs the real agent, with Watchmode's data recorded and the date fixed, usually at December 31, 2026

To add a model, copy an entry under `providers` in `promptfooconfig.yaml`. To browse the answers
next to each other, run `npx promptfoo@0.128.0 view`.

## How it works

`app.py` creates an `Agent` and passes it each question. The agent lets the model call tools until
it can answer. All three agents are the same class with a different prompt and different tools.
See [ARCHITECTURE.md](ARCHITECTURE.md) for diagrams and what each function does.

| File | What it does |
|---|---|
| `agents/agent.py` | the loop, and `create_agent`, which picks the prompt and tools |
| `agents/prompts.py` | the instructions for the model |
| `llm/client.py` | the call to OpenAI |
| `tools/tools.py` | the tools the model can call; start here to change what the agents can do |
| `tools/schedule.py` | schedules from ESPN (undocumented, so it could change; web search is the fallback) |
| `tools/watchmode.py` | requests to Watchmode |
| `tools/viewing_options.py` | which of a game's channels and services work in a TV market |
| `tools/dma.py` | ZIP code or city to TV market, from `zip_to_dma` |
| `tools/states.py` | US states and their ZIP codes |

## Watchmode plan limits

The free plan only has a shared sample of about 25 games. Startup covers 7 days either side of
today; Business covers all dates. `/live-coverage` shows what the key can access. Filtering by
DMA on Watchmode's side needs Business, so it is done locally from the DMA data in each response.
