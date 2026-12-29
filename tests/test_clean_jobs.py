# coding: utf-8
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from scrapydweb.common import session
from scrapydweb.models import db
from scrapydweb.utils import clean_jobs as clean_jobs_module
from scrapydweb.utils.check_app_config import check_app_config
from scrapydweb.utils.clean_jobs import clean_jobs
from scrapydweb.utils.scheduler import scheduler
from scrapydweb.vars import jobs_table_map
from tests.utils import req


PROJECT = 'clean_project'
PENDING, RUNNING, FINISHED = '0', '1', '2'


@pytest.fixture(autouse=True)
def listing(monkeypatch):
    # Keep both the app's initial connectivity check and Jobs page requests off real nodes.
    response = Mock(status_code=200, text='<h1>Jobs</h1>')
    response.json.return_value = dict(status='ok', pending=[], running=[], finished=[])
    monkeypatch.setattr(session, 'get', Mock(return_value=response))
    return response


@pytest.fixture
def Job(app, client, monkeypatch):
    if 1 not in jobs_table_map:
        req(app, client, view='jobs', kws=dict(node=1, style='database'))  # Creates the table
    Job = jobs_table_map[1]
    session.get.reset_mock()
    monkeypatch.setattr(clean_jobs_module, 'jobs_table_map', {1: Job})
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
        ('missing_finish', FINISHED, None, 90, '0'),
        ('missing_start', FINISHED, 90, 90, '0'),
        ('reversed_times', FINISHED, 101, 90, '0'),
        ('running_with_old_finish', RUNNING, 90, 90, '0'),
        ('pending_with_old_finish', PENDING, 90, 90, '0'),
    ])
    with app.app_context():
        Job.query.filter_by(project=PROJECT, job='missing_start').update(dict(start=None))
        db.session.commit()
    clean_jobs(days=30)
    assert remaining_jobs(app, Job) == ['hidden_in_the_jobs_page', 'missing_finish', 'missing_start', 'pending',
                                        'pending_with_old_finish', 'recent', 'reversed_times', 'running',
                                        'running_with_old_finish', 'still_listed_by_scrapyd']


@pytest.mark.parametrize('days', [0, -1, True, 0.5, '30', None])
def test_invalid_or_disabled_cleanup(app, Job, days):
    add_jobs(app, Job, [('old', FINISHED, 90, 90, '0')])
    with app.app_context():
        assert clean_jobs_module.delete_old_jobs(Job, days) == 0
    clean_jobs(days)
    assert remaining_jobs(app, Job) == ['old']
    session.get.assert_not_called()


def test_clean_jobs_checks_scrapyd_after_missed_snapshots(app, Job, listing, monkeypatch):
    # The first block is entirely protected. Cleanup must still reach the next block.
    monkeypatch.setattr(clean_jobs_module, 'READ_BLOCK_SIZE', 3)
    states = ['pending', 'running', 'finished']
    for state in states:
        listing.json.return_value[state].append(dict(project=PROJECT, spider='s', id=state))
    listing.json.return_value['finished'].append(dict(project='other', spider='s', id='gone'))
    add_jobs(app, Job, [(name, FINISHED, 90, 90, '0') for name in states + ['gone']])
    clean_jobs(days=30)
    assert remaining_jobs(app, Job) == sorted(states)
    assert session.get.call_count == 1


@pytest.mark.parametrize('error', ['offline', 'http', 'json', 'status', 'missing', 'malformed', 'invalid_id'])
def test_unverified_node_is_skipped(app, Job, listing, error):
    add_jobs(app, Job, [('old', FINISHED, 90, 90, '0')])
    if error == 'offline':
        session.get.side_effect = TimeoutError()
    elif error == 'http':
        listing.status_code = 503
    elif error == 'json':
        listing.json.side_effect = ValueError()
    elif error == 'status':
        listing.json.return_value['status'] = 'error'
    elif error == 'missing':
        del listing.json.return_value['finished']
    elif error == 'malformed':
        listing.json.return_value['running'] = {}
    else:
        listing.json.return_value['pending'] = [dict(project=PROJECT, spider='s', id=None)]
    clean_jobs(days=30)
    assert remaining_jobs(app, Job) == ['old']


def test_strict_cutoffs(app, Job, monkeypatch):
    now = datetime(2026, 12, 1, 12)
    monkeypatch.setattr(clean_jobs_module, 'datetime', Mock(now=lambda: now))
    with app.app_context():
        for name, age, last_update in [('at_finish_limit', 30, 2), ('at_update_limit', 31, 1), ('older', 31, 2)]:
            db.session.add(Job(project=PROJECT, spider='s', job=name, status=FINISHED,
                               start=now - timedelta(days=60), finish=now - timedelta(days=age),
                               update_time=now - timedelta(days=last_update)))
        db.session.commit()
    clean_jobs(days=30)
    assert remaining_jobs(app, Job) == ['at_finish_limit', 'at_update_limit']


def test_rechecks_eligibility_when_deleting(app, Job, monkeypatch):
    add_jobs(app, Job, [(name, FINISHED, 90, 90, '0') for name in ['hidden', 'refreshed', 'running', 'old']])

    def change_after_selection(ids):
        Job.query.filter_by(project=PROJECT, job='hidden').update(dict(deleted='1'))
        Job.query.filter_by(project=PROJECT, job='refreshed').update(dict(update_time=datetime.now()))
        Job.query.filter_by(project=PROJECT, job='running').update(dict(status=RUNNING))
        db.session.commit()
        yield ids

    monkeypatch.setattr(clean_jobs_module, 'chunks', change_after_selection)
    clean_jobs(days=30)
    assert remaining_jobs(app, Job) == ['hidden', 'refreshed', 'running']


@pytest.mark.parametrize('offline', [False, True])
def test_pending_cleanup_requires_confirmed_absence(app, client, Job, listing, monkeypatch, offline):
    from scrapydweb.views.dashboard.jobs import JobsView

    add_jobs(app, Job, [
        ('gone', PENDING, None, 2, '0'),
        ('listed', PENDING, None, 2, '0'),
        ('refreshed', PENDING, None, 2, '0'),
        ('started', PENDING, None, 2, '0'),
        ('hidden', PENDING, None, 2, '1'),
        ('has_finish', PENDING, 2, 2, '0'),
        ('missing_start', FINISHED, 2, 2, '0'),
    ])
    with app.app_context():
        Job.query.filter_by(project=PROJECT, job='missing_start').update(dict(start=None))
        db.session.commit()
    # The Jobs page alone can be incomplete, even with a successful HTTP response.
    monkeypatch.setattr(JobsView, 'make_request', lambda *args, **kwargs: (200, '<h1>Jobs</h1>'))
    listing.json.return_value['running'].append(dict(project=PROJECT, spider='s', id='listed'))

    def during_check(*args, **kwargs):
        if offline:
            raise TimeoutError()
        Job.query.filter_by(project=PROJECT, job='refreshed').update(dict(update_time=datetime.now()))
        Job.query.filter_by(project=PROJECT, job='started').update(dict(status=RUNNING, start=datetime.now()))
        db.session.commit()
        return listing

    session.get.side_effect = during_check
    req(app, client, view='jobs', kws=dict(node=1, style='database'), ins='columnFiltersMixin')
    expected = ['has_finish', 'hidden', 'listed', 'missing_start', 'refreshed', 'started']
    if offline:
        expected.append('gone')
    assert remaining_jobs(app, Job) == sorted(expected)


def running_page(*names):
    row = ("<tr><td>%s</td><td>s</td><td>%s</td><td>1234</td><td>2026-01-01 00:00:02</td><td>0:02:36</td><td></td>"
           "<td><a href='/logs/x.log'>Log</a></td><td></td></tr>")
    return '<h1>Jobs</h1>' + ''.join(row % (PROJECT, name) for name in names)


# E.g. lost by a restart of Scrapyd, they would show up as running forever
@pytest.mark.parametrize('error', [None, 'offline', 'missing'])
def test_unlisted_running_jobs_are_finished(app, client, Job, listing, monkeypatch, error):
    from scrapydweb.views.dashboard.jobs import JobsView

    seen = datetime(2026, 1, 1, 1, 2, 3, 456789)
    start = datetime(2026, 1, 1)
    refreshed = datetime(2026, 1, 1, 2)
    with app.app_context():
        for name, start_ in [('gone', start), ('listed', start), ('refreshed', start), ('finished', start),
                             ('node_clock_ahead', datetime(2026, 1, 1, 9))]:
            db.session.add(Job(project=PROJECT, spider='s', job=name, status=RUNNING, pid=1, start=start_,
                               update_time=seen))
        db.session.commit()
    # The Jobs page alone can be incomplete, even with a successful HTTP response.
    monkeypatch.setattr(JobsView, 'make_request', lambda *args, **kwargs: (200, '<h1>Jobs</h1>'))
    listing.json.return_value['running'].append(dict(project=PROJECT, spider='s', id='listed'))
    if error == 'missing':
        del listing.json.return_value['finished']

    def during_check(*args, **kwargs):
        if error == 'offline':
            raise TimeoutError()
        Job.query.filter_by(project=PROJECT, job='refreshed').update(dict(update_time=refreshed))
        Job.query.filter_by(project=PROJECT, job='finished').update(dict(status=FINISHED, finish=refreshed))
        db.session.commit()
        return listing

    session.get.side_effect = during_check
    req(app, client, view='jobs', kws=dict(node=1, style='database'), ins='columnFiltersMixin')
    assert session.get.call_count == 1
    with app.app_context():
        jobs = {job.job: (job.status, job.finish) for job in Job.query.filter_by(project=PROJECT)}
        update_time = Job.query.filter_by(project=PROJECT, job='gone').one().update_time
        assert update_time.replace(microsecond=0) == seen.replace(microsecond=0)  # MySQL doesn't store them
    assert jobs == {
        'gone': (RUNNING, None) if error else (FINISHED, datetime(2026, 1, 1, 1, 2, 3)),
        'listed': (RUNNING, None),
        'refreshed': (RUNNING, None),
        'finished': (RUNNING, None) if error == 'offline' else (FINISHED, refreshed),
        # Otherwise clean_jobs() would keep it forever, see 'reversed_times' above
        'node_clock_ahead': (RUNNING, None) if error else (FINISHED, datetime(2026, 1, 1, 9)),
    }
    session.get.side_effect = None
    clean_jobs(days=30)
    assert ('gone' in remaining_jobs(app, Job)) == bool(error)


@pytest.mark.parametrize('deleted', ['0', '1'])
def test_job_listed_again_recovers(app, client, Job, monkeypatch, deleted):
    from scrapydweb.views.dashboard.jobs import JobsView

    def refresh(page):
        monkeypatch.setattr(JobsView, 'make_request', lambda *args, **kwargs: (200, page))
        req(app, client, view='jobs', kws=dict(node=1, style='database'), ins='columnFiltersMixin')
        with app.app_context():
            job = Job.query.filter_by(project=PROJECT).one()
            return job.status, bool(job.finish), job.deleted

    assert refresh(running_page('job')) == (RUNNING, False, '0')
    assert refresh('<h1>Jobs</h1>') == (FINISHED, True, '0')
    with app.app_context():
        Job.query.filter_by(project=PROJECT).update(dict(deleted=deleted))  # With the Delete button
        db.session.commit()
    assert refresh(running_page('job')) == (RUNNING, False, '0')


# More jobs than the ones read and deleted at once
def test_clean_jobs_in_blocks(app, Job, monkeypatch):
    monkeypatch.setattr(clean_jobs_module, 'READ_BLOCK_SIZE', 600)
    add_jobs(app, Job, [('old%s' % i, FINISHED, 40, 40, '0') for i in range(1300)] + [('new', FINISHED, 1, 1, '0')])
    with app.app_context():
        assert clean_jobs_module.delete_old_jobs(Job, days=30) == 1300
    assert remaining_jobs(app, Job) == ['new']


def test_clean_jobs_goes_on_after_a_failure(app, client, Job, listing, monkeypatch):
    req(app, client, view='jobs', kws=dict(node=2, style='database'))
    OtherJob = jobs_table_map[2]
    monkeypatch.setitem(clean_jobs_module.jobs_table_map, 2, OtherJob)
    for table in (Job, OtherJob):
        add_jobs(app, table, [('old', FINISHED, 40, 40, '0')])
    try:
        session.get.reset_mock()
        session.get.side_effect = [TimeoutError(), listing]
        clean_jobs(days=30)
        assert remaining_jobs(app, Job) == ['old']
        assert remaining_jobs(app, OtherJob) == []
        assert [call.args[0] for call in session.get.call_args_list] == [
            server.url() + '/listjobs.json' for server in app.config['SCRAPYD_SERVER_OBJECTS']]
    finally:
        with app.app_context():
            OtherJob.query.filter_by(project=PROJECT).delete()
            db.session.commit()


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
        app.config['KEEP_JOBS_WITHIN_DAYS'] = 0
        check()
        assert scheduler.get_job('clean_jobs', jobstore='memory') is None
    finally:
        if scheduler.get_job('clean_jobs', jobstore='memory'):
            scheduler.remove_job('clean_jobs', jobstore='memory')
