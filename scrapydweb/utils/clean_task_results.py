# coding: utf-8
from datetime import datetime, timedelta
import logging
import traceback

from sqlalchemy import func, or_

from ..models import TaskJobResult, TaskResult, db


logger = logging.getLogger(__name__)

# The counts are saved at the end of a run, so the results without any may belong to a run in progress
COMPLETED = or_(TaskResult.pass_count != 0, TaskResult.fail_count != 0)
BLOCK_SIZE = 1000


def clean_task_results(limit, days):
    """Delete the timer task results past KEEP_TASK_RESULT_LIMIT or KEEP_TASK_RESULT_WITHIN_DAYS from the database."""
    with db.app.app_context():
        try:
            over_limit = delete_results_over_limit(limit)
            outdated = delete_results_older_than(days)
        except Exception:
            db.session.rollback()
            logger.error("Fail to delete the old timer task results: %s", traceback.format_exc())
        else:
            if over_limit or outdated:
                logger.info("Deleted %s timer task results over the latest %s, and %s executed over %s days ago",
                            over_limit, limit, outdated, days)


def delete_results_over_limit(limit):
    """Keep the latest results only, counting the ones of all the tasks together."""
    if not limit:
        return 0
    first = db.session.query(TaskResult.id).filter(COMPLETED).order_by(
        TaskResult.id.desc()).offset(limit).limit(1).scalar()
    return delete_results(TaskResult.id <= first) if first else 0


def delete_results_older_than(days):
    if not days:
        return 0
    return delete_results(TaskResult.execute_time <= datetime.now() - timedelta(days=days))


def delete_results(condition):
    count = 0
    last_id = 0
    while True:
        # Delete by range of IDs instead of listing them: Flask-SQLAlchemy may record every query with its parameters
        # until the end of the app context, which adds up to hundreds of MB when there are millions of results
        block = db.session.query(TaskResult.id).filter(TaskResult.id > last_id, COMPLETED, condition).order_by(
            TaskResult.id).limit(BLOCK_SIZE).subquery()
        block_end = db.session.query(func.max(block.c.id)).scalar()
        if block_end is None:
            return count
        in_block = [TaskResult.id > last_id, TaskResult.id <= block_end, COMPLETED, condition]
        # The foreign key has no ON DELETE CASCADE, and a bulk delete skips the cascade of the relationship
        TaskJobResult.query.filter(TaskJobResult.task_result_id.in_(
            db.session.query(TaskResult.id).filter(*in_block))).delete(synchronize_session=False)
        # A run that has just completed still has its job results, it's left for the next time
        count += TaskResult.query.filter(~TaskResult.results.any(), *in_block).delete(synchronize_session=False)
        db.session.commit()  # One by one, to not keep the timer tasks waiting
        last_id = block_end
