# coding: utf-8
from datetime import datetime, timedelta
import logging
import traceback

from ..common import chunks
from ..models import db
from ..vars import jobs_table_map


logger = logging.getLogger(__name__)

STATUS_FINISHED = '2'  # See also scrapydweb/views/dashboard/jobs.py
NOT_DELETED = '0'
# Every snapshot of the Jobs page updates the jobs that Scrapyd still lists, and adds back the ones deleted here.
# So only the jobs that no snapshot has updated for a day are deleted.
KEEP_UPDATED_WITHIN_DAYS = 1
READ_BLOCK_SIZE = 10000


def clean_jobs(days):
    """Delete the jobs finished more than KEEP_JOBS_WITHIN_DAYS days ago from the database, on all the nodes."""
    with db.app.app_context():
        for node, Job in sorted(jobs_table_map.items()):
            try:
                count = delete_old_jobs(Job, days)
            except Exception:
                db.session.rollback()
                logger.error("Fail to delete the old jobs of node #%s: %s", node, traceback.format_exc())
            else:
                if count:
                    logger.info("Deleted %s jobs of node #%s that finished over %s days ago", count, node, days)


def delete_old_jobs(Job, days):
    now = datetime.now()
    # The jobs hidden with the Delete button (deleted='1') are kept, since Scrapyd may still list them:
    # without their record, they would show up again
    old = [
        Job.status == STATUS_FINISHED,
        Job.deleted == NOT_DELETED,
        Job.finish < now - timedelta(days=days),
        Job.update_time < now - timedelta(days=KEEP_UPDATED_WITHIN_DAYS),
    ]
    count = 0
    last_id = 0
    while True:
        ids = [i for (i, ) in db.session.query(Job.id).filter(Job.id > last_id, *old).order_by(
            Job.id).limit(READ_BLOCK_SIZE)]
        if not ids:
            return count
        last_id = ids[-1]
        for chunk in chunks(ids):
            count += Job.query.filter(Job.id.in_(chunk), *old).delete(synchronize_session=False)
            db.session.commit()  # One by one, to not keep the snapshots waiting
