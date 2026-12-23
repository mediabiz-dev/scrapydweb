# coding: utf-8
from datetime import datetime

from scrapydweb.common import handle_metadata
from scrapydweb.models import Task, db
from scrapydweb.vars import jobs_table_map
from tests.utils import cst, req


PROJECT = 'search_project'


def test_search_xhr(app, client):
    with app.app_context():
        tasks = [Task(name=name, trigger='cron', project=PROJECT, version='v', spider='s1', jobid='j',
                      settings_arguments='{}', selected_node_names=nodes, year='2036', month='*', day='*', week='*',
                      day_of_week='*', hour='*', minute='*', second='0', jitter=0, coalesce='True', max_instances=1)
                 for name, nodes in [('search_task', '["scrapydweb-fake-domain.com:443", "127.0.0.1:6800"]'),
                                     (None, '["removed-from-the-config:6800"]')]]
        db.session.add_all(tasks)
        db.session.commit()
        task_ids = [task.id for task in tasks]

    try:
        __, js = req(app, client, view='search.xhr', kws=dict(node=1), jskws=dict(status=cst.OK))
        assert js['nodes'] == ['127.0.0.1:6800', 'scrapydweb-fake-domain.com:443']
        found = {task['id']: task for task in js['tasks']}
        assert found[task_ids[0]] == dict(id=task_ids[0], name='search_task', project=PROJECT, spider='s1',
                                          nodes=[2, 1])
        assert found[task_ids[1]] == dict(id=task_ids[1], name='', project=PROJECT, spider='s1', nodes=[])
    finally:
        with app.app_context():
            Task.query.filter_by(project=PROJECT).delete()
            db.session.commit()


# The links to the jobs of a spider in the quick search
def test_only_jobs_of_spider(app, client):
    req(app, client, view='jobs', kws=dict(node=1, style='database'))  # Creates the table
    Job = jobs_table_map[1]
    with app.app_context():
        # The jobs of s1 are the oldest ones, so they would be in the last page
        for minute, (project, spider) in enumerate([(PROJECT, 's1'), (PROJECT, 's1'), ('other_project', 's1'),
                                                    (PROJECT, 's2'), (PROJECT, 's2')]):
            db.session.add(Job(project=project, spider=spider, job='job%s' % minute, status='2',
                               start=datetime(2020, 1, 1, 0, minute), finish=datetime(2020, 1, 1, 1, minute)))
        db.session.commit()

    try:
        req(app, client, view='jobs', kws=dict(node=1, only_project=PROJECT, only_spider='s1', per_page=1),
            ins=["Only the jobs of %s / s1." % PROJECT, ":total='2'", "job: 'job1',"], nos="job: 'job0',")
        req(app, client, view='jobs', kws=dict(node=1, only_project=PROJECT, only_spider='s1', per_page=1, page=2),
            ins="job: 'job0',", nos="job: 'job1',")
        req(app, client, view='jobs', kws=dict(node=1, only_spider='s1', per_page=100),
            ins=["Only the jobs of s1.", ":total='3'"], nos="spider: 's2',")
        # The values checked in the column filters don't change the jobs listed
        req(app, client, view='jobs', kws=dict(node=1, project=PROJECT, spider='s1', per_page=100),
            ins=["spider: 's1',", "spider: 's2',"], nos='Only the jobs of')

        # Listing the jobs of a spider doesn't change the style of the page
        req(app, client, view='jobs', kws=dict(node=1, style='classic'), nos='columnFiltersMixin')
        req(app, client, view='jobs', kws=dict(node=1, only_spider='s1'), ins='columnFiltersMixin')
        assert handle_metadata()['jobs_style'] == 'classic'
        req(app, client, view='jobs', kws=dict(node=1), nos='columnFiltersMixin')
    finally:
        req(app, client, view='jobs', kws=dict(node=1, style='database', per_page=100))
        with app.app_context():
            Job.query.filter(Job.project.in_([PROJECT, 'other_project'])).delete(synchronize_session=False)
            db.session.commit()
