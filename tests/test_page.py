# coding: utf-8
from flask import url_for

from tests.utils import cst, req, switch_scrapyd


# Location: http://127.0.0.1:5000/1/jobs/?ui=mobile
def test_index(app, client):
    with app.test_request_context():
        for __, headers in cst.HEADERS_DICT.items():
            req(app, client, view='index', kws=dict(ui='mobile'), headers=headers,
                location=url_for('jobs', node=1, ui='mobile'))

        for key in ['Chrome', 'iPad']:
            req(app, client, view='index', kws={}, headers=cst.HEADERS_DICT[key],
                location=url_for('servers', node=1))

        for key in ['iPhone', 'Android']:
            req(app, client, view='index', kws={}, headers=cst.HEADERS_DICT[key],
                location=url_for('jobs', node=1, ui='mobile'))


def test_check_browser(app, client):
    req(app, client, view='servers', kws=dict(node=2), headers=cst.HEADERS_DICT['IE'], ins='checkBrowser();')
    req(app, client, view='servers', kws=dict(node=2), headers=cst.HEADERS_DICT['EDGE'], ins='checkBrowser();')


def test_dropdown_for_mobile_device(app, client):
    req(app, client, view='servers', kws=dict(node=2), headers=cst.HEADERS_DICT['Chrome'],
        ins='dropdown.css', nos=['dropdown_mobileui.css', 'handleDropdown();'])
    req(app, client, view='servers', kws=dict(node=2), headers=cst.HEADERS_DICT['iPhone'],
        nos='dropdown.css', ins=['dropdown_mobileui.css', 'handleDropdown();'])
    req(app, client, view='servers', kws=dict(node=2), headers=cst.HEADERS_DICT['iPad'],
        nos='dropdown.css', ins=['dropdown_mobileui.css', 'handleDropdown();'])


def test_check_update(app, client):
    @app.context_processor
    def inject_variable():
        return dict(CHECK_LATEST_VERSION_FREQ=1)

    req(app, client, view='servers', kws=dict(node=2),
        ins='<script>setTimeout("checkLatestVersion(', nos='<!-- <script>setTimeout("checkLatestVersion(')

    # DEBUG defaults to True (default_settings.py), and in debug mode Flask refuses
    # @app.context_processor once a request was handled, so register it directly
    app.template_context_processors[None].append(lambda: dict(CHECK_LATEST_VERSION_FREQ=100))

    req(app, client, view='servers', kws=dict(node=2), nos='<script>setTimeout("checkLatestVersion(')


def test_page(app, client):
    for view, title in cst.VIEW_TITLE_MAP.items():
        req(app, client, view=view, kws=dict(node=1), ins=title)

    # When v*p*n is globally enabled for testing Telegram, got 500 Internal Privoxy Error
    ins = ['fail - ScrapydWeb', 'status_code: -1']
    for view in ['jobs', 'logs', 'items']:
        req(app, client, view=view, kws=dict(node=2), ins=ins)

    switch_scrapyd(app)

    for view, title in cst.VIEW_TITLE_MAP.items():
        req(app, client, view=view, kws=dict(node=2), ins=title)


def test_select_multinode_checkbox(app, client):
    for view in ['deploy', 'schedule']:
        req(app, client, view=view, kws=dict(node=2), ins='CheckAll / UncheckAll')


def test_items(app, client):
    try:
        req(app, client, view='items', kws=dict(node=1), ins='Directory listing for /items/')
    except AssertionError:
        req(app, client, view='items', kws=dict(node=1), ins='No Such Resource')


def test_switch_node_skip(app, client):
    req(app, client, view='servers', kws=dict(node=1),
        ins=['1 / 2', 'onclick="switchNode(1);', 'id="skip_nodes_checkbox"', 'oninput="filterNodes(this.value);"'])
    req(app, client, view='servers', kws=dict(node=2),
        ins=['2 / 2', 'onclick="switchNode(-1);', 'id="skip_nodes_checkbox"', 'oninput="filterNodes(this.value);"'])


# The columns of the Timer Tasks and Jobs tables filtered from their header,
# the Vue template of the filter coming through Jinja untouched.
# The values checked are kept in the query of the URL by column-key, the views ignoring them.
def test_column_filters(app, client):
    ins = ['<span class="column-filter">{{label}}<el-popover', '{{option}}</el-checkbox>',
           'columnFiltersMixin(FILTER_COLUMNS),', ':data="filteredTableData"']
    column = 'column-key="%s" :filters="[]" :render-header="renderFilterHeader"'
    req(app, client, view='tasks', kws=dict(node=1, spider='s', hour='09h'),
        ins=ins + [column % key for key in ['task', 'name', 'project', 'spider', 'node', 'hour']])
    req(app, client, view='jobs', kws=dict(node=1, style='database', spider='s', job='j'),
        ins=ins + [column % key for key in ['project', 'spider', 'job', 'start', 'finish']] + ['deleteRow(scope.row)'])


# The count of the rows selected, the bulk actions and the dialog with their results
def test_bulk_actions(app, client):
    ins = ['<span class="bulk-count">{{selectedLabel}}</span>', '@selection-change="handleSelectionChange"',
           ':reserve-selection="true"', '<bulk-results v-if="bulk"', '<span class="bulk-name">{{entry.name}}</span>']
    button = '''@click="bulkAction('%s')"'''
    req(app, client, view='tasks', kws=dict(node=1),
        ins=ins + [button % key for key in ['resume', 'pause', 'recreate', 'remove', 'fire', 'delete']] + [
            "fetch('/1/tasks/xhr/query/?' + query)"])
    req(app, client, view='jobs', kws=dict(node=1, style='database'),
        ins=ins + ['row-key="id"'] + [button % key for key in ['stop', 'delete']])


def test_quick_search(app, client):
    ins = ['onclick="quickSearch.open();"', '<p v-if="!results.length">{{message}}</p>', "search: '/2/search/xhr/',",
           "jobs: '/2/jobs/',", "tasks: '/2/tasks/',", "schedule: '/2/schedule/',"]
    for view in ['servers', 'tasks', 'schedule', 'settings']:
        req(app, client, view=view, kws=dict(node=2), ins=ins)
    req(app, client, view='jobs', kws=dict(node=1, ui='mobile'), nos='quickSearch', mobileui=True)


# <span>Cluster Reports</span>
# <el-tab-pane label="Get Reports" name="getreports">
def test_cluster_reports_exists(app, client):
    ins = ['<span>Cluster Reports</span>', '<el-tab-pane label="Get Reports"']
    req(app, client, view='servers', kws=dict(node=1), ins=ins)
