# coding: utf-8
import json

from ...models import Task, db
from ..baseview import BaseView


class SearchXhrView(BaseView):
    """What the quick search of the web UI looks through: the nodes and the timer tasks, with their spiders."""

    def dispatch_request(self, **kwargs):
        node_names = [server.name for server in self.SCRAPYD_SERVER_OBJECTS]
        nodes = {name: node for node, name in enumerate(node_names, 1)}
        tasks = []
        for task_id, name, project, spider, selected_node_names in db.session.query(
                Task.id, Task.name, Task.project, Task.spider, Task.selected_node_names).order_by(Task.id.desc()):
            tasks.append(dict(
                id=task_id,
                name=name or '',
                project=project,
                spider=spider,
                # The nodes removed from the config since then are left out
                nodes=[nodes[node_name] for node_name in json.loads(selected_node_names) if node_name in nodes],
            ))
        return self.json_dumps(dict(status=self.OK, nodes=node_names, tasks=tasks), as_response=True)
