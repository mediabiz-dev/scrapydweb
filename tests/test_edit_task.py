# coding: utf-8
import json
import re
from unittest.mock import Mock

import pytest

from scrapydweb.common import session
from scrapydweb.models import Task, db
from scrapydweb.utils.scheduler import scheduler
from tests.utils import req


FORM = dict(project='edit_project', _version='v1', spider='s', jobid='j', name='edited', hour='3', trigger='cron',
            action='add_pause')
DEFAULTS = dict(additional='', misfire_grace_time='600')


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    # Keep the app's initial connectivity check off real nodes
    response = Mock(status_code=200)
    response.json.return_value = dict(status='ok', node_name='node')
    monkeypatch.setattr(session, 'get', Mock(return_value=response))


@pytest.fixture
def save_task(app, client):
    def save(**form):
        __, js = req(app, client, view='schedule.check', kws=dict(node=1), data=dict(FORM, **form))
        req(app, client, view='schedule.run', kws=dict(node=1), data=dict(filename=js['filename']), location='/1/tasks/')
        with app.app_context():
            return db.session.query(db.func.max(Task.id)).filter(Task.project == FORM['project']).scalar()

    yield save
    with app.app_context():
        for task in Task.query.filter_by(project=FORM['project']):
            if scheduler.get_job(str(task.id)):
                scheduler.remove_job(str(task.id))
            db.session.delete(task)
        db.session.commit()


# Saving the edit form unchanged keeps the task as it is
@pytest.mark.parametrize('form', [
    dict(additional='-d setting=FEED_URI=s3://b/x?a=b\r\n-d setting=LOG_LEVEL=INFO\r\n-d url=http://c/?d=e\r\n'),
    dict(misfire_grace_time='0'),  # Saved as None, for no limit
    dict(misfire_grace_time='60'),
])
def test_edit_task_unchanged(app, client, save_task, form):
    def saved():
        with app.app_context():
            task = Task.query.get(task_id)
            return json.loads(task.settings_arguments), task.misfire_grace_time

    form = dict(DEFAULTS, **form)
    task_id = save_task(**form)
    before = saved()
    assert before[1] == (int(form['misfire_grace_time']) or None)

    text, __ = req(app, client, view='schedule', kws=dict(node=1, task_id=task_id), ins='run spider - ScrapydWeb')
    in_page = dict(
        additional=re.search(r"\sadditional: '(.*)',", text).group(1).replace('\\r\\n', '\r\n'),
        misfire_grace_time=re.search(r'\smisfire_grace_time: (\d+),', text).group(1))
    assert in_page == form

    assert save_task(task_id=task_id, **in_page) == task_id
    assert saved() == before
    assert scheduler.get_job(str(task_id)).misfire_grace_time == before[1]
