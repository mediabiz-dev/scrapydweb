# coding: utf-8
from unittest.mock import Mock

import pytest
import requests

from scrapydweb.common import session
from scrapydweb.models import Task, TaskResult, db
from scrapydweb.views.operations import execute_task as execute_task_module
from scrapydweb.views.operations import schedule as schedule_module
from scrapydweb.views.operations.execute_task import execute_task


PROJECT = 'execute_project'


class Scrapyd(object):
    """Answers the requests to schedule.json as told, one by one, and lists the jobs it accepted."""

    def __init__(self):
        self.answers = []
        self.jobs = []
        self.submitted = []
        self.list_requests = 0
        self.list_answers = []  # Empty for the default ones

    @staticmethod
    def response(js=None, status_code=200, text=''):
        response = Mock(status_code=status_code, text=text)
        response.json = Mock(return_value=js) if js is not None else Mock(side_effect=ValueError(text))
        return response

    def accept(self, data):
        self.jobs.append(dict(project=data['project'], spider=data['spider'], id=data['jobid']))

    def post(self, url, data=None, **kwargs):
        assert url.endswith('/schedule.json')
        self.submitted.append(data['jobid'])
        answer = self.answers.pop(0)
        if answer == 'refused':
            requests.post('http://127.0.0.1:1/schedule.json', timeout=60)  # For the actual exception
        elif answer == 'rejected':
            return self.response(dict(status='error', message="spider 's' not found"))
        elif answer == 'unauthorized':
            return self.response(status_code=401, text='Unauthorized')
        elif answer == 'timeout_lost':
            raise requests.exceptions.ReadTimeout('Read timed out. (lost)')
        self.accept(data)
        if answer == 'timeout_accepted':
            raise requests.exceptions.ReadTimeout('Read timed out. (accepted)')
        elif answer == 'reset_accepted':
            raise requests.exceptions.ConnectionError('Connection aborted.')
        elif answer == 'proxy_timeout_accepted':
            return self.response(status_code=504, text='<h1>Gateway Timeout</h1>')
        assert answer == 'ok'
        return self.response(dict(status='ok', jobid=data['jobid']))

    def get(self, url, **kwargs):
        if '/listjobs.json' not in url:  # The app's initial connectivity check
            return self.response(dict(status='ok', node_name='node'))
        assert url.endswith('/listjobs.json?project=%s' % PROJECT)
        self.list_requests += 1
        answer = self.list_answers.pop(0) if self.list_answers else None
        if answer == 'timeout':
            raise requests.exceptions.ReadTimeout('Read timed out.')
        js = dict(status='ok', pending=[], running=list(self.jobs), finished=[])
        if answer == 'too_early':
            js.update(running=[])
        elif answer == 'incomplete':
            js = dict(status='ok', pending=[], running=[])
        elif answer == 'error':
            js = dict(status='error', message='database is locked')
        elif answer == 'others':  # The same jobid may be used by another spider
            js.update(running=[dict(job, spider='other') for job in self.jobs])
        return self.response(js)


@pytest.fixture
def scrapyd(monkeypatch):
    scrapyd = Scrapyd()
    monkeypatch.setattr(session, 'get', scrapyd.get)
    monkeypatch.setattr(session, 'post', scrapyd.post)
    for module in (execute_task_module, schedule_module):
        monkeypatch.setattr(module, 'time', Mock(), raising=False)
    return scrapyd


@pytest.fixture
def run_task(scrapyd, app):
    with app.app_context():
        task = Task(name='run', trigger='cron', project=PROJECT, version='v', spider='s', jobid='j',
                    settings_arguments='{"setting": []}', selected_node_names='["1"]', year='*', month='*', day='*',
                    week='*', day_of_week='*', hour='*', minute='0', second='0', jitter=0, coalesce='True',
                    max_instances=1)
        db.session.add(task)
        db.session.commit()
        task_id = task.id

    def run():
        execute_task(task_id)
        with app.app_context():
            result, = TaskResult.query.filter_by(task_id=task_id)
            job_result, = result.results
            return result.pass_count, result.fail_count, job_result.status, job_result.result

    yield run
    with app.app_context():
        db.session.delete(Task.query.get(task_id))
        db.session.commit()


@pytest.mark.parametrize('answers, list_answers, submitted, listed', [
    (['ok'], [], 1, 0),
    # Scrapyd has the job, which must not start again
    (['timeout_accepted'], [], 1, 1),
    (['reset_accepted'], [], 1, 1),
    (['proxy_timeout_accepted'], [], 1, 1),
    # The job was still waiting to be accepted when Scrapyd listed the others
    (['timeout_accepted'], ['too_early'], 1, 2),
    # Scrapyd doesn't have the job
    (['timeout_lost', 'ok'], [], 2, 2),
    (['refused', 'ok'], [], 2, 0),
    (['rejected', 'ok'], [], 2, 0),
    (['unauthorized', 'ok'], [], 2, 0),
    # The last attempt
    (['refused', 'timeout_accepted'], [], 2, 1),
    (['timeout_lost', 'timeout_accepted'], [], 2, 3),
])
def test_job_accepted_once(scrapyd, run_task, answers, list_answers, submitted, listed):
    scrapyd.answers, scrapyd.list_answers = list(answers), list(list_answers)
    pass_count, fail_count, status, result = run_task()
    assert (pass_count, fail_count, status) == (1, 0, 'ok')
    assert [job['id'] for job in scrapyd.jobs] == [result]
    assert (scrapyd.submitted, scrapyd.list_requests) == ([result] * submitted, listed)


@pytest.mark.parametrize('answers, list_answers, submitted, message', [
    # It can't be known whether Scrapyd has the job
    (['timeout_accepted'], ['timeout'], 1, 'was not submitted again since it may be running'),
    (['timeout_lost'], ['incomplete'], 1, 'was not submitted again since it may be running'),
    (['timeout_accepted'], ['too_early', 'error'], 1, 'database is locked'),
    (['refused', 'timeout_accepted'], ['timeout'], 2, 'was not submitted again since it may be running'),
    # Scrapyd doesn't have the job
    (['refused', 'refused'], [], 2, 'refused'),
    (['rejected', 'rejected'], [], 2, "spider 's' not found"),
    (['timeout_lost', 'timeout_lost'], [], 2, 'Read timed out. (lost)'),
    (['timeout_accepted', 'rejected'], ['others', 'others'], 2, "spider 's' not found"),
])
def test_failed_run(scrapyd, run_task, answers, list_answers, submitted, message):
    scrapyd.answers, scrapyd.list_answers = list(answers), list(list_answers)
    pass_count, fail_count, status, result = run_task()
    assert (pass_count, fail_count, status) == (0, 1, 'error')
    assert message in result
    assert len(scrapyd.submitted) == submitted
