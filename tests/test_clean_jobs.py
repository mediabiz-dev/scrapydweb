# coding: utf-8
from datetime import datetime, timedelta

import pytest

from scrapydweb.models import db
from scrapydweb.utils import clean_jobs as clean_jobs_module
from scrapydweb.utils.check_app_config import check_app_config
from scrapydweb.utils.clean_jobs import clean_jobs
from scrapydweb.utils.scheduler import scheduler
from scrapydweb.vars import jobs_table_map
from tests.utils import req


PROJECT = 'clean_project'
PENDING, RUNNING, FINISHED = '0', '1', '2'


@pytest.fixture
def Job(app, client):
    req(app, client, view='jobs', kws=dict(node=1, style='database'))  # Creates the table
    Job = jobs_table_map[1]
    yield Job
    with app.app_context():
        Job.query.filter_by(project=PROJECT).delete()
        db.session.commit()


def add_jobs(app, Job, rows):
    now = datetime.now()
    with app.app_context():
        for name, status, finished_days_ago, updated_days_ago, deleted in rows:
            finish = now - timedelta(days=finished_days_ago) if finished_days_ago is not None else None
            db.session.add(Job(project=PROJECT, spider='s', job=name, status=status, deleted=deleted,
                               start=None if status == PENDING else now - timedelta(days=100), finish=finish,
                               update_time=now - timedelta(days=updated_days_ago)))
        db.session.commit()


def remaining_jobs(app, Job):
    with app.app_context():
        return sorted(job.job for job in Job.query.filter_by(project=PROJECT))


def test_clean_jobs(app, Job):
    add_jobs(app, Job, [
        # name, status, finished_days_ago, updated_days_ago, deleted
        ('old', FINISHED, 31, 31, '0'),
        ('old_too', FINISHED, 90, 2, '0'),
        ('recent', FINISHED, 29, 29, '0'),
        ('still_listed_by_scrapyd', FINISHED, 90, 0, '0'),
        ('hidden_in_the_jobs_page', FINISHED, 90, 90, '1'),
        ('running', RUNNING, None, 90, '0'),
        ('pending', PENDING, None, 90, '0'),
    ])
    clean_jobs(days=30)
    assert remaining_jobs(app, Job) == ['hidden_in_the_jobs_page', 'pending', 'recent', 'running',
                                        'still_listed_by_scrapyd']


# More jobs than the ones read and deleted at once
def test_clean_jobs_in_blocks(app, Job, monkeypatch):
    monkeypatch.setattr(clean_jobs_module, 'READ_BLOCK_SIZE', 600)
    add_jobs(app, Job, [('old%s' % i, FINISHED, 40, 40, '0') for i in range(1300)] + [('new', FINISHED, 1, 1, '0')])
    with app.app_context():
        assert clean_jobs_module.delete_old_jobs(Job, days=30) == 1300
    assert remaining_jobs(app, Job) == ['new']


def test_clean_jobs_goes_on_after_a_failure(app, Job, monkeypatch):
    add_jobs(app, Job, [('old', FINISHED, 40, 40, '0')])
    monkeypatch.setitem(jobs_table_map, 0, None)  # Fails first
    clean_jobs(days=30)
    assert remaining_jobs(app, Job) == []


def test_keep_jobs_within_days(app, client):
    app.config['ENABLE_MONITOR'] = False

    def check():
        app.config['SCRAPYD_SERVERS'] = app.config['_SCRAPYD_SERVERS']  # Replaced by check_app_config()
        check_app_config(app.config)

    check()
    assert app.config['KEEP_JOBS_WITHIN_DAYS'] == 0
    assert scheduler.get_job('clean_jobs') is None  # Off by default
    req(app, client, view='settings', kws=dict(node=1), ins='KEEP_JOBS_WITHIN_DAYS = 0')

    for value in [-1, True, '30']:
        app.config['KEEP_JOBS_WITHIN_DAYS'] = value
        with pytest.raises(AssertionError, match='KEEP_JOBS_WITHIN_DAYS should be a non-negative integer'):
            check()

    app.config['KEEP_JOBS_WITHIN_DAYS'] = 30
    check()
    try:
        job = scheduler.get_job('clean_jobs', jobstore='memory')
        assert (job.func, job.kwargs, job.trigger.interval) == (clean_jobs, dict(days=30), timedelta(hours=1))
    finally:
        scheduler.remove_job('clean_jobs', jobstore='memory')
