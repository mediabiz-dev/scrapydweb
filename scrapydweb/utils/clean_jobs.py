# coding: utf-8
from datetime import datetime, timedelta
import logging
import re
import traceback

from flask import current_app

from ..common import chunks, session
from ..models import db
from ..servers import scrapyd_auth
from ..vars import STRICT_NAME_PATTERN, jobs_table_map


logger = logging.getLogger(__name__)

STATUS_FINISHED = '2'  # See also scrapydweb/views/dashboard/jobs.py
NOT_DELETED = '0'
# Give recent snapshots a day of grace even if a job has disappeared from Scrapyd.
KEEP_UPDATED_WITHIN_DAYS = 1
READ_BLOCK_SIZE = 10000


def listed_job_keys(Job):
    """Return all job identities on this table's node, or raise if the listing can't be verified."""
    servers = [server for server in current_app.config['SCRAPYD_SERVER_OBJECTS']
               if re.sub(STRICT_NAME_PATTERN, '_', '%s:%s' % (server.ip, server.port)) == Job.__tablename__]
    if len(servers) != 1:
        raise ValueError("Cannot identify a unique Scrapyd server for %s" % Job.__tablename__)
    server = servers[0]
    response = session.get(server.url() + '/listjobs.json', auth=scrapyd_auth(server), timeout=10,
                           allow_redirects=False)
    if response.status_code != 200:
        raise ValueError("listjobs.json returned HTTP %s" % response.status_code)
    data = response.json()
    if data.get('status') != 'ok':
        raise ValueError("Scrapyd failed to list jobs")

    keys = set()
    for state in ('pending', 'running', 'finished'):
        if not isinstance(data.get(state), list):
            raise ValueError("Invalid or missing %s list in listjobs.json" % state)
        for job in data[state]:
            key = (job['project'], job['spider'], job['id'])
            if not all(isinstance(value, str) and value for value in key):
                raise ValueError("Invalid job identity in listjobs.json")
            keys.add(key)
    return keys


def clean_jobs(days):
    """Delete the jobs finished more than KEEP_JOBS_WITHIN_DAYS days ago from the database, on all the nodes."""
    for node, Job in sorted(jobs_table_map.items()):
        with db.app.app_context():
            try:
                count = delete_old_jobs(Job, days)
            except Exception:
                db.session.rollback()
                logger.error("Fail to delete the old jobs of node #%s: %s", node, traceback.format_exc())
            else:
                if count:
                    logger.info("Deleted %s jobs of node #%s that finished over %s days ago", count, node, days)


def delete_old_jobs(Job, days):
    if type(days) is not int or days <= 0:
        return 0
    now = datetime.now()
    # The jobs hidden with the Delete button (deleted='1') are kept, since Scrapyd may still list them:
    # without their record, they would show up again
    old = [
        Job.status == STATUS_FINISHED,
        Job.deleted == NOT_DELETED,
        Job.start <= Job.finish,
        Job.finish < now - timedelta(days=days),
        Job.update_time < now - timedelta(days=KEEP_UPDATED_WITHIN_DAYS),
    ]
    count = 0
    last_id = 0
    listed = None
    while True:
        rows = (db.session.query(Job.id, Job.project, Job.spider, Job.job)
                .filter(Job.id > last_id, *old).order_by(Job.id).limit(READ_BLOCK_SIZE).all())
        if not rows:
            return count
        # A stale update_time can also mean snapshots were disabled or failed.
        if listed is None:
            listed = listed_job_keys(Job)
        last_id = rows[-1].id
        ids = [row.id for row in rows if (row.project, row.spider, row.job) not in listed]
        for chunk in chunks(ids):
            count += Job.query.filter(Job.id.in_(chunk), *old).delete(synchronize_session=False)
            db.session.commit()  # One by one, to not keep the snapshots waiting
