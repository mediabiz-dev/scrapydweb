# coding: utf-8
from unittest.mock import Mock

import pytest

from scrapydweb.common import session
from scrapydweb.models import db
from scrapydweb.vars import jobs_table_map
from tests.utils import req


PROJECT = 'jobs_project'
RUNNING = '1'
JOBS_PAGE = """<h1>Jobs</h1><table>
<tr><td>%s</td><td>s</td><td>new</td><td>1234</td><td>2026-01-01 00:00:02</td><td>0:02:36</td><td></td>
<td><a href='/logs/%s/s/new.log'>Log</a></td><td></td></tr>
</table>""" % (PROJECT, PROJECT)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    # Keep the app's initial connectivity check off real nodes
    response = Mock(status_code=200)
    response.json.return_value = dict(status='ok', node_name='node')
    monkeypatch.setattr(session, 'get', Mock(return_value=response))


@pytest.fixture
def Job(app, client, monkeypatch):
    from scrapydweb.views.dashboard.jobs import JobsView

    monkeypatch.setattr(JobsView, 'make_request', lambda *args, **kwargs: (200, '<h1>Jobs</h1>'))
    req(app, client, view='jobs', kws=dict(node=1, style='database'))  # Creates the table
    Job = jobs_table_map[1]
    monkeypatch.setattr(JobsView, 'make_request', lambda *args, **kwargs: (200, JOBS_PAGE))
    yield Job
    with app.app_context():
        Job.query.filter_by(project=PROJECT).delete()
        db.session.commit()


# The jobs snapshot, the Jobs page and the MCP server may refresh the same node at the same time
def test_new_job_inserted_by_a_concurrent_request(app, client, Job, monkeypatch):
    add_all = db.session.add_all
    calls = []

    def add_all_after_the_other_request(records):
        if not calls:  # Not found by the lookup of this request, but there when it commits
            db.get_engine(app, 'jobs').execute(Job.__table__.insert(), project=PROJECT, spider='s', job='new',
                                               status=RUNNING)
        calls.append(len(records))
        add_all(records)

    monkeypatch.setattr(db.session, 'add_all', add_all_after_the_other_request)
    req(app, client, view='jobs', kws=dict(node=1, style='database'), ins='columnFiltersMixin',
        nos='Fail to persist jobs in database')
    assert calls == [1, 1]
    with app.app_context():
        assert [(job.job, job.pid, job.runtime) for job in Job.query.filter_by(project=PROJECT)] == [
            ('new', 1234, '0:02:36')]


def test_failure_does_not_change_the_style(app, client, Job):
    req(app, client, view='jobs', kws=dict(node=1, raise_exception='True'),
        ins=['Fail to persist jobs in database', 'class="table wrap"'], nos='columnFiltersMixin')
    req(app, client, view='metadata', kws=dict(node=1), jskws=dict(jobs_style='database'))
    req(app, client, view='jobs', kws=dict(node=1), ins='columnFiltersMixin', nos='class="table wrap"')
