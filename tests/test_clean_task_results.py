# coding: utf-8
from datetime import datetime, timedelta

import pytest
from sqlalchemy import event

from scrapydweb.models import Task, TaskJobResult, TaskResult, db
from scrapydweb.utils import clean_task_results as clean_module
from scrapydweb.utils.check_app_config import check_app_config
from scrapydweb.utils.clean_task_results import clean_task_results
from scrapydweb.utils.scheduler import scheduler
from tests.utils import req


def delete_all():
    for model in (TaskJobResult, TaskResult, Task):
        model.query.delete()
    db.session.commit()


@pytest.fixture
def task_ids(app):
    with app.app_context():
        delete_all()  # The limit counts the results of all the tasks
        tasks = [Task(name=name, trigger='cron', project='p', version='v', spider='s', jobid='j',
                      settings_arguments='{}', selected_node_names='[]', year='*', month='*', day='*', week='*',
                      day_of_week='*', hour='*', minute='0', second='0', jitter=0, coalesce='True', max_instances=1)
                 for name in ('first', 'second')]
        db.session.add_all(tasks)
        db.session.commit()
        ids = [task.id for task in tasks]
    yield ids
    with app.app_context():
        db.session.rollback()
        delete_all()


def add_results(app, rows):
    """Add a result with 2 job results for each (task_id, days_ago, pass_count, fail_count), returning their IDs."""
    now = datetime.now()
    with app.app_context():
        results = []
        for task_id, days_ago, pass_count, fail_count in rows:
            result = TaskResult(task_id=task_id, execute_time=now - timedelta(days=days_ago),
                                pass_count=pass_count, fail_count=fail_count)
            result.results = [TaskJobResult(node_name=node, server='127.0.0.1:6800', status_code=200, status='ok',
                                            result='j') for node in ('a', 'b')]
            db.session.add(result)
            db.session.flush()  # One by one, for the IDs to follow the order of the rows
            results.append(result)
        db.session.commit()
        return [result.id for result in results]


def remaining(app):
    """The IDs of the results left, each of them with its 2 job results and no others."""
    with app.app_context():
        ids = [i for (i, ) in db.session.query(TaskResult.id).order_by(TaskResult.id)]
        parents = [i for (i, ) in db.session.query(TaskJobResult.task_result_id).order_by(TaskJobResult.task_result_id)]
        assert parents == [i for i in ids for __ in range(2)]
        return ids


def test_delete_by_age(app, task_ids):
    first, second = task_ids
    ids = add_results(app, [
        (first, 90, 1, 0),
        (second, 32, 0, 1),
        (first, 40, 0, 0),  # May be in progress
        (first, 30, 1, 0),
        (second, 0, 1, 1),
    ])
    clean_task_results(limit=0, days=31)
    assert remaining(app) == ids[2:]


def test_delete_over_limit(app, task_ids):
    first, second = task_ids
    ids = add_results(app, [
        (first, 0, 0, 0),  # Neither deleted nor counted
        (first, 0, 1, 0),
        (second, 0, 1, 0),
        (first, 0, 0, 1),
        (second, 0, 0, 0),
        (second, 0, 1, 0),
    ])
    for limit in (5, 4):
        clean_task_results(limit=limit, days=0)
        assert remaining(app) == ids
    clean_task_results(limit=2, days=0)
    assert remaining(app) == [ids[0]] + ids[3:]


def test_both_rules_and_none(app, task_ids):
    ids = add_results(app, [(task_ids[0], days_ago, 1, 0) for days_ago in (90, 80, 3, 2, 1)])
    clean_task_results(limit=0, days=0)
    assert remaining(app) == ids
    clean_task_results(limit=4, days=31)
    assert remaining(app) == ids[2:]


# More results than the ones deleted at once
def test_delete_in_blocks(app, task_ids, monkeypatch):
    monkeypatch.setattr(clean_module, 'BLOCK_SIZE', 600)
    ids = add_results(app, [(task_ids[0], 40, 1, 0)] * 1300 + [(task_ids[1], 1, 1, 0)] * 3)
    with app.app_context():
        assert clean_module.delete_results_older_than(31) == 1300
    assert remaining(app) == ids[1300:]


# Its job results were not deleted along with the others of the block, so it must be left with them
def test_run_completed_during_the_cleanup(app, task_ids):
    ids = add_results(app, [(task_ids[0], 40, 1, 0), (task_ids[0], 40, 0, 0), (task_ids[0], 40, 1, 0)])

    def complete_run(conn, cursor, statement, *args):
        if statement.startswith('DELETE FROM task_job_result'):
            cursor.execute('UPDATE task_result SET pass_count = 1 WHERE id = %d' % ids[1])

    with app.app_context():
        engine = db.engine
    event.listen(engine, 'after_cursor_execute', complete_run)
    try:
        clean_task_results(limit=0, days=31)
    finally:
        event.remove(engine, 'after_cursor_execute', complete_run)
    assert remaining(app) == [ids[1]]

    clean_task_results(limit=0, days=31)
    assert remaining(app) == []


def test_failure_is_logged_and_rolled_back(app, task_ids, monkeypatch, caplog):
    monkeypatch.setattr(clean_module, 'BLOCK_SIZE', 500)
    ids = add_results(app, [(task_ids[0], 40, 1, 0)] * 600)
    commit = db.session.commit
    commits = []

    def fail_on_second_commit():
        commits.append(1)
        if len(commits) == 2:
            raise RuntimeError('database is locked')
        commit()

    with monkeypatch.context() as m:
        m.setattr(db.session, 'commit', fail_on_second_commit)
        m.setattr(clean_module.logger, 'propagate', True)
        clean_task_results(limit=0, days=31)
    assert 'database is locked' in caplog.text
    assert remaining(app) == ids[500:]  # The first block was already committed

    clean_task_results(limit=0, days=31)
    assert remaining(app) == []


def test_xhr_delete(app, client, task_ids):
    ids = add_results(app, [(task_ids[0], days_ago, 1, 0) for days_ago in (90, 80, 3, 2, 1)])
    app.config.update(KEEP_TASK_RESULT_LIMIT=4, KEEP_TASK_RESULT_WITHIN_DAYS=31)
    __, js = req(app, client, view='tasks.xhr', kws=dict(node=1, action='delete'), jskws=dict(status='ok'))
    assert js['amount_limit'] == dict(KEEP_TASK_RESULT_LIMIT=4, count_before=5, count_after=4)
    assert js['day_limit'] == dict(KEEP_TASK_RESULT_WITHIN_DAYS=31, count_before=4, count_after=3)
    assert remaining(app) == ids[2:]


def test_schedule_cleanup(app):
    app.config['ENABLE_MONITOR'] = False

    def check(**kwargs):
        app.config.update(kwargs)
        app.config['SCRAPYD_SERVERS'] = app.config['_SCRAPYD_SERVERS']  # Replaced by check_app_config()
        check_app_config(app.config)
        return scheduler.get_job('delete_task_result', jobstore='memory')

    try:
        job = check()
        assert (job.func, job.kwargs) == (clean_task_results, dict(limit=1000, days=31))
        assert job.trigger.interval == timedelta(seconds=300)
        assert job.max_instances == 1

        job = check(CHECK_TASK_RESULT_INTERVAL=3600, KEEP_TASK_RESULT_LIMIT=0, KEEP_TASK_RESULT_WITHIN_DAYS=100)
        assert (job.kwargs, job.trigger.interval) == (dict(limit=0, days=100), timedelta(hours=1))

        assert check(CHECK_TASK_RESULT_INTERVAL=0) is None
        assert check(CHECK_TASK_RESULT_INTERVAL=300, KEEP_TASK_RESULT_WITHIN_DAYS=0) is None
    finally:
        if scheduler.get_job('delete_task_result', jobstore='memory'):
            scheduler.remove_job('delete_task_result', jobstore='memory')
