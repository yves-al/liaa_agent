import json
from datetime import date, timedelta
from types import SimpleNamespace as Obj

import pytest

from agents import agent as agent_module
from agents.agent import MAX_STEPS, Agent, days_around, weekend_of


def message(*texts):
    output = [Obj(type='message', content=[Obj(text=text)]) for text in texts]
    return Obj(output=output, usage=Obj(total_tokens=1))


def tool_call(**arguments):
    call = Obj(type='function_call', name='tool', arguments=json.dumps(arguments), call_id='1')
    return Obj(output=[call], usage=Obj(total_tokens=1))


@pytest.fixture
def model(monkeypatch):
    """A fake model: set model.responses, then look at model.requests."""
    fake = Obj(responses=[], requests=[])

    def call_llm(instructions, messages, tools, model, tool_choice):
        fake.requests.append(Obj(instructions=instructions, messages=list(messages), tool_choice=tool_choice))
        response = fake.responses.pop(0) if len(fake.responses) > 1 else fake.responses[0]
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(agent_module, 'call_llm', call_llm)
    return fake


def make_agent(function=lambda **arguments: arguments, zip_code=None):
    return Agent('{now} {weekend} {location}', {function: {'name': 'tool'}}, zip_code, 'model')


def tool_result(model):
    return json.loads(model.requests[1].messages[-1]['output'])


def test_tool_result_goes_back_to_the_model(model):
    model.responses = [tool_call(x=1), message('done')]
    assert make_agent().ask('hi') == 'done'
    assert tool_result(model) == {'x': 1}


def test_tool_error_goes_back_to_the_model(model):
    def fail(**arguments):
        raise ValueError('bad date')
    model.responses = [tool_call(x=1), message('sorry')]
    make_agent(fail).ask('hi')
    assert tool_result(model) == {'error': 'bad date'}


def test_tool_can_ask_for_a_web_search_next(model):
    model.responses = [tool_call(needs_web_search=True), message('done')]
    make_agent().ask('hi')
    assert model.requests[1].tool_choice == {'type': 'web_search'} and tool_result(model) == {}


def test_model_has_to_answer_on_the_last_step(model):
    model.responses = [tool_call(x=1)]
    make_agent().ask('hi')
    assert len(model.requests) == MAX_STEPS and model.requests[-1].tool_choice == 'none'


def test_failed_question_is_not_kept(model):
    model.responses = [RuntimeError('down')]
    agent = make_agent()
    with pytest.raises(RuntimeError):
        agent.ask('hi')
    assert agent.messages == []


@pytest.mark.parametrize('location, question, zip_code, allowed', [
    ('10001', 'how do i watch it, im in 10001', None, True),
    ('10001', 'how do i watch it', '10001', True),
    ('Portland, OR', 'my buddy in portland', None, True),
    ('10001', 'how do i watch it', None, False),
    ('10001', 'how do i watch it', '90210', False),
    ('', 'how do i watch it', None, False),
    (None, 'how do i watch it', None, False),
])
def test_location_must_come_from_the_user(model, location, question, zip_code, allowed):
    model.responses = [tool_call(location=location), message('ok')]
    make_agent(zip_code=zip_code).ask(question)
    assert ('error' not in tool_result(model)) == allowed


def test_location_is_remembered_for_the_next_question(model):
    agent = make_agent()
    assert agent.location is None
    model.responses = [tool_call(location='10001'), message('ok')]
    agent.ask('how do i watch the knicks, im in 10001')
    agent.ask('and the giants?')
    assert 'not given yet' in model.requests[0].instructions
    assert model.requests[-1].instructions.endswith('10001')


def test_location_that_does_not_work_is_not_remembered(model):
    def fail(**arguments):
        raise ValueError('No TV market')
    model.responses = [tool_call(location='99999'), message('sorry')]
    agent = make_agent(fail, zip_code='10001')
    agent.ask('how do i watch it in 99999')
    assert agent.location == '10001'


@pytest.mark.parametrize('leak', ['', ' citeturn0search0', ' \ue200cite\ue202turn0search0\ue202turn1news12\ue201'])
def test_answer_is_the_last_message_without_citation_codes(model, leak):
    model.responses = [message('draft', '8:00 PM ET.' + leak)]
    assert make_agent().ask('hi') == '8:00 PM ET.'


def test_web_search_without_details_is_logged(model):
    response = message('done')
    response.output.insert(0, Obj(type='web_search_call', action=None))
    model.responses = [response]
    agent = make_agent()
    agent.ask('hi')
    assert agent.tool_calls == ['web_search()']


@pytest.mark.parametrize('today, expected', [
    (date(2026, 12, 30), '2027-01-01 to 2027-01-03'),
    (date(2027, 1, 2), '2027-01-02 to 2027-01-03'),
    (date(2027, 1, 3), '2027-01-03 to 2027-01-03'),
])
def test_weekend(today, expected):
    assert weekend_of(today) == expected


def test_calendar():
    past, today, future = days_around(date(2026, 12, 31)).split('. ')
    assert past.startswith('Last 7 days: Thursday 2026-12-24') and 'Monday 2026-12-28' in past
    assert today == 'Today: Thursday 2026-12-31'
    assert 'Monday 2027-01-04' in future and future.endswith('Thursday 2027-01-07')


@pytest.mark.parametrize('days_away, user_gives_year, warned', [
    (300, False, True), (-400, False, True), (300, True, False), (100, False, False), (0, False, False),
])
def test_warns_about_a_year_the_user_did_not_give(model, days_away, user_gives_year, warned):
    day = (date.today() + timedelta(days=days_away)).isoformat()
    model.responses = [tool_call(start_date=day), message('ok')]
    make_agent().ask(f'any games {day if user_gives_year else "then"}?')
    assert ('check_the_year' in tool_result(model)) == warned


def test_null_written_as_text(model):
    model.responses = [tool_call(league='null', teams=['Knicks']), message('ok')]
    make_agent().ask('hi')
    assert tool_result(model) == {'league': None, 'teams': ['Knicks']}
