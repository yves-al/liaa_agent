# Architecture

This program answers two kinds of questions about US leagues (NFL, NBA, WNBA, NHL, MLB, MLS, NWSL, and
college football and basketball):

1. **Which games are on?** ("any NFL tonight?")
2. **How can I watch this game from where I live?** ("how do I watch it? I'm in 60123")

A language model understands the question and writes the answer. The facts come from **tools**:
Python functions, plus OpenAI's web search, that the model can ask for.

To install and run it, see [README.md](README.md).

## The big picture

```mermaid
flowchart TD
    User([User]) --> App["app.py<br/>the chat"]
    App --> Agent["agents/agent.py<br/>the loop"]
    Prompts["agents/prompts.py<br/>instructions"] --> Agent
    Agent <--> LLM["llm/client.py<br/>calls OpenAI"]
    LLM <--> OpenAI[("OpenAI<br/>model and web search")]
    Agent <--> Tools["tools/tools.py<br/>what the model can call"]

    Tools --> Schedule["tools/schedule.py"]
    Tools --> Watchmode["tools/watchmode.py"]
    Tools --> Options["tools/viewing_options.py"]
    Tools --> DMA["tools/dma.py"]

    Schedule --> ESPN[("ESPN<br/>schedules")]
    Watchmode --> WAPI[("Watchmode<br/>channels and streaming")]
    DMA --> Zip[("zip_to_dma<br/>ZIP code to TV market")]
```

There are four layers, and each has one job:

| Layer | Job |
|---|---|
| `app.py`, `compare.py` | talk to the person running the program |
| `agents/` | run the conversation |
| `llm/` | send requests to OpenAI |
| `tools/` | get the facts |

## The three agents

All three are the same `Agent` class. They only differ in their instructions and tools, which
`create_agent()` picks.

| Agent | Schedules from | Ways to watch from | Tools |
|---|---|---|---|
| `hybrid` (default) | ESPN | Watchmode if it has the game, otherwise the web | `search_games`, `get_viewing_options`, `web_search` |
| `watchmode` | Watchmode | Watchmode | `search_games`, `get_viewing_options` |
| `web` | the web | the web | `web_search`, `lookup_tv_market` |

## What happens when you ask a question

Example: "How do I watch Giants at Lions on December 28? I'm in 60601", with the `hybrid` agent.

```mermaid
sequenceDiagram
    actor User
    participant Agent as Agent (agent.py)
    participant Model as Model (OpenAI)
    participant Tools as Tools (tools.py)

    User->>Agent: How do I watch Giants at Lions?
    Agent->>Model: instructions + conversation + list of tools
    Model-->>Agent: please run search_games
    Agent->>Tools: search_games(NFL, Giants, Lions, Dec 28)
    Tools-->>Agent: the game, with its game_id
    Agent->>Model: here is the result
    Model-->>Agent: please run get_viewing_options
    Agent->>Tools: get_viewing_options(game_id, 60601)
    Tools-->>Agent: channels and services in Chicago
    Agent->>Model: here is the result
    Model-->>Agent: the final answer
    Agent->>User: the final answer
```

The model never runs anything itself, except web search, which OpenAI runs. It asks for a tool, and
`Agent` runs it and sends back the result. This repeats until the model answers, at most 8 times
(`MAX_STEPS`).

### How the hybrid agent finds ways to watch

```mermaid
flowchart TD
    A["get_viewing_options<br/>game and location"] --> B["Find the TV market<br/>dma.py"]
    B --> C{"Does Watchmode<br/>have this game?"}
    C -- yes --> D["Work out what is available<br/>in that market<br/>viewing_options.py"]
    C -- "no, or it failed" --> E["Return the TV market, a tip<br/>and needs_web_search"]
    E --> F["The agent makes the model<br/>search the web next"]
    D --> G["The model writes the answer"]
    F --> G
```

If ESPN fails, `search_games` tries Watchmode. It then also searches the web if Watchmode found nothing or is on the free plan, which misses most games.

### What the agent remembers

| What | Where | Until |
|---|---|---|
| The conversation, including tool results | `Agent.messages` | the program stops |
| The location last used | `Agent.location` | another location is used |
| Games found so far | `watchmode_ids`, `espn_games` in the tools | the program stops |

The model itself remembers nothing, so the agent sends the whole conversation with every request.

## What each file does

Names starting with `_` are helpers that are only used inside their own file.

### `app.py`: the chat

| Function | What it does |
|---|---|
| `main()` | reads the command line options, creates an agent, and passes it each question |

### `compare.py`: all agents side by side

| Function | What it does |
|---|---|
| `main()` | asks every agent the same questions and writes a report in `results/` |
| `run()` | has one conversation with one agent and returns it as Markdown |

### `agents/agent.py`: the loop

| Function | What it does |
|---|---|
| `create_agent()` | **start reading here**: picks the instructions and tools for an agent |
| `Agent.ask()` | **the heart of the program**: answers one question by running the loop above |
| `Agent._instructions()` | fills in today's date, the dates around it and the location |
| `Agent._run_tool()` | runs a tool, remembers the location, and turns errors into a message for the model |
| `Agent._check_location()` | rejects a location the user never gave, because models sometimes make one up |
| `Agent._check_year()` | adds a hint when the model picked a far-away year that the user didn't mention |
| `Agent._log_web_searches()`, `Agent._log()` | keep a list of tool calls, shown with `-v` |
| `weekend_of()`, `days_around()` | work out this weekend's dates, and the weekdays of the days around today |
| `_user_text()` | everything the user has written so far |
| `_final_text()` | takes the answer out of the model's response and cleans it up |

### `agents/prompts.py`: the instructions

This file has only text. Each agent's instructions are built from shared parts:

| Part | About | hybrid | watchmode | web |
|---|---|---|---|---|
| `COMMON` | understanding questions, dates, locations, how to answer | yes | yes | yes |
| `VIEWING_OPTIONS` | how to look up ways to watch | yes | yes | |
| `WEB_SEARCH` | how to search the web | yes | | yes |

`HYBRID_AGENT`, `WATCHMODE_AGENT` and `WEB_AGENT` join these parts and add a few rules of their own.

### `llm/client.py`: OpenAI

| Function | What it does |
|---|---|
| `call_llm()` | sends the instructions, conversation and tools to the model |
| `get_client()` | creates the OpenAI connection once and reuses it |

### `tools/tools.py`: what the model can call

| Name | What it does |
|---|---|
| `WatchmodeTools.search_games()` | finds games on Watchmode |
| `WatchmodeTools.get_viewing_options()` | finds ways to watch a game on Watchmode |
| `HybridTools.search_games()` | finds games on ESPN |
| `HybridTools.get_viewing_options()` | uses Watchmode if it has the game, otherwise asks for a web search |
| `HybridTools._find_on_watchmode()` | finds the same game on Watchmode by comparing names |
| `lookup_tv_market()` | finds the TV market, for the `web` agent |
| `_us_league()` | rejects leagues that aren't covered, such as the Premier League |
| `_from_today()` | works out dates such as "10 days ago" or "in 3 weeks", so the model only passes -10 or 21 |
| `_dates()` | turns the model's dates into a valid range |
| `_public()`, `_summary()` | keep only the facts about a game that the model needs |
| `_market_note()` | reminds the model to say which TV market it used for a city |
| `_describe()` | builds a tool's description for the model |

`HybridTools` is based on `WatchmodeTools`, so it can fall back to it. The descriptions the model
sees (`SEARCH_GAMES`, `GET_VIEWING_OPTIONS`, `LOOKUP_TV_MARKET`, `WEB_SEARCH`) are at the bottom of
the file. `WATCH_TIPS` has extra advice for each league.

### `tools/schedule.py`: ESPN

| Function | What it does |
|---|---|
| `get_games()` | gets the games in some leagues between two dates, optionally for certain teams |
| `format_time()` | writes a time as "Mon Dec 28 2026, 08:15 PM ET" |
| `_fetch()` | downloads one day or month of a league's schedule |
| `_read_game()` | turns ESPN's data into a simple game |
| `_involves()` | checks whether a team or city is part of a game |

### `tools/watchmode.py`: Watchmode

| Function | What it does |
|---|---|
| `WatchmodeClient.search_events()` | finds games in one US league or in all of them, and leaves out other countries' leagues |
| `WatchmodeClient.get_event()` | gets one game with all its channels and streaming services |
| `WatchmodeClient.is_free_plan` | whether the key is on the free plan, which has only sample games |
| `WatchmodeClient.get_json()` | sends a request, and retries if Watchmode has a problem |
| `WatchmodeClient._get_events()` | reads every page of results |

Problems are raised as `WatchmodeError`.

### `tools/viewing_options.py`: what works where

Watchmode returns the options for the whole country. This file works out which of them apply in one
TV market. It only calculates; it doesn't call any service.

| Function | What it does |
|---|---|
| `get_options()` | returns the TV channels and streaming services for one market |
| `_availability()` | **the main rules**: `available`, `check` or `not available`, and why |
| `_tv_channels()` | lists the channels for people with cable, satellite or an antenna |
| `_streaming_option()` | describes one streaming service: type, plans, link, availability |
| `_service_type()` | says whether it is a subscription, a live TV bundle or needs a TV provider login |
| `_station()` | finds the local station's name, such as WLS-TV for ABC in Chicago |
| `_network()`, `_dmas()` | read a channel's name and its TV markets |

### `tools/dma.py`: TV markets

A **DMA** is a TV market: an area that gets the same local channels. For example, ZIP code 60123
(Elgin, Illinois) is in the Chicago market.

| Function | What it does |
|---|---|
| `find_user_market()` | finds the market for what the user wrote; a ZIP code always decides. For a state alone or a ZIP code that doesn't exist, it tells the model to ask |
| `find_market()` | turns a ZIP code or city, and optionally a state, into a TV market |
| `_cities()` | splits a market name such as "DALLAS - FT. WORTH" into its cities |
| `_letters_only()` | simplifies names so they can be compared |

### `tools/states.py`: US states

| Function | What it does |
|---|---|
| `find_state()` | recognizes a state's name or abbreviation |
| `state_of_zip()` | tells which state a ZIP code is in |

`dma.py` uses these to tell Portland, Maine from Portland, Oregon.

### `tests/`

| File | What it tests |
|---|---|
| `test_agent.py` | the loop, using a fake model |
| `test_tools.py` | the tools, using fake ESPN and Watchmode servers |

The tests need no internet and use no credits. See
[What the tests take into account](#what-the-tests-take-into-account).

### `evals/`

Grades the `watchmode` agent's answers with [promptfoo](https://promptfoo.dev). `run.py` starts it and writes
`results.json`. See [README.md](README.md#evals).

## What the tests take into account

There are two kinds of tests, because two different things can go wrong:

| | Unit tests (`tests/`) | Evals (`evals/`) |
|---|---|---|
| Question | Does the code work? | Are the answers good? |
| Model | fake | real |
| ESPN and Watchmode | fake | Watchmode recorded, ESPN not used |
| Result | always the same | can change from run to run |
| Takes | under a second, free | about 3 minutes, uses OpenAI credits |

### Unit tests: does the code work?

- **Mistakes that models make:** a made-up location, a wrong year, a wrong league, or "null" as text.
- **Places that are easy to mix up:** cities with the same name in different states, a state without a
  city, ZIP codes that don't exist, and spellings such as "D.C.".
- **What is available where:** local stations, regional channels, blackouts, and services that only
  look free.
- **Services that fail:** Watchmode errors and retries, ESPN being down, and results on several pages.
- **Missing data:** an empty result on the free plan isn't reported as "no games", and finished games
  say that the score is missing.
- **Only US leagues:** other leagues can't be searched, and don't show up in results.
- **The conversation:** the location is remembered only if it worked, a failed question isn't kept, and
  the model has to answer in the end.

### Evals: are the answers good?

There are 48 conversations, 8 in each category:

| Category | What it covers |
|---|---|
| schedules | several sports and leagues, "10 days ago", weekdays, slang, other time zones, incomplete lists |
| viewing options | antenna, local fans, fans elsewhere, blackouts, questions in Spanish, Spanish-language channels |
| locations | suburbs, nicknames, cities with the same name, only a state, no location, a ZIP code that doesn't exist |
| conversations | remembering the location, a friend's city, travelling, follow-up questions, off-topic requests |
| relative dates | "45 days ago", "in 20 days", "two weeks from today", "the next 10 days" |
| missing data | games not in the plan, leagues that aren't covered, scores, users pushing for a guess |

How they are kept fair:

- **The right answers don't change.** The date is fixed, usually at December 31, 2026, and Watchmode's games are
  recorded. Otherwise "10 days ago" would mean another day tomorrow.
- **Expected facts come from the recorded data**, not from anyone's memory.
- **Each check fits what it checks.** Plain text checks are for facts such as a channel or time. Code
  checks that the right game and TV market were looked up. A larger model judges wording and behavior.
- **Every case runs 3 times**, because a model can answer the same question differently. The pass^3 rate
  counts only the cases that passed all 3 times.
- **Two models are compared**, so it is clear whether a problem comes from the model or from the code.

### What the tests don't cover

- **`hybrid` and `web` have no evals.** Their answers were only checked by hand on a few questions.
- **Only 7 recorded games from US leagues**, all finished. Three cases set an earlier date, so that a
  recorded game is still to come. No live game is tested, and there are no MLB, MLS, NWSL or college
  football games.
- **Whether Watchmode is right.** The evals check that answers match its data, not that the data is true.
- **New kinds of questions.** The cases were also used to improve the agent, so a high score mostly shows
  that known problems stay fixed. When you find a wrong answer, add it to `evals/tests.yaml`.

## Four ideas that explain most of the code

- **Errors go back to the model.** If a tool raises `ValueError` or `WatchmodeError`, the model gets
  the message as the tool's result. It can then correct itself or ask the user.
- **`needs_web_search`.** A tool adds this to its result when it couldn't find enough. The agent then
  makes the model search the web, because models often stop too early.
- **The model isn't trusted with facts.** The code rejects locations and game ids that the model made
  up, and questions its dates if the year looks wrong. Results also say what is missing, such as
  the score, because models otherwise fill the gap. The instructions also tell it to use only what the tools return.
- **"No data" isn't "no games".** On Watchmode's free plan an empty result may only mean that the
  game isn't in the sample, so the tool returns `NO_DATA`.

## Where to change things

| To change | Go to |
|---|---|
| how the agent talks or understands questions | `agents/prompts.py` |
| which tools an agent has | `create_agent()` in `agents/agent.py` |
| what a tool does, or to add one | `tools/tools.py` |
| the rules for blackouts and local channels | `_availability()` in `tools/viewing_options.py` |
| the leagues covered | `LEAGUES` in `tools/schedule.py` and `LEAGUE_IDS` in `tools/watchmode.py` |
| the default model | `LLM_MODEL` in `.env` |

## Known limits

- Watchmode's free plan has only about 25 sample games, so `watchmode` often has no data.
- ESPN's feed is undocumented, so ESPN could change or block it.
- `hybrid` sometimes searches the web without trying Watchmode first, which gives a less complete
  answer.
- `web` often gives Pacific start times labelled as Eastern.
