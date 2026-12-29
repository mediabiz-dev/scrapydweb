# coding: utf-8
from unittest.mock import Mock

import pytest

from scrapydweb.common import session
from tests.utils import req


VERSION = 'v1'


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    # Keep the app's initial connectivity check and the deployments off real nodes
    response = Mock(status_code=200)
    response.json.side_effect = lambda: dict(status='ok', node_name='node', spiders=1)
    monkeypatch.setattr(session, 'get', Mock(return_value=response))
    monkeypatch.setattr(session, 'post', Mock(return_value=response))


@pytest.fixture(params=['projects', 'my projects'])
def add_hook(app, tmp_path, request):
    project_path = tmp_path / request.param / 'demo'
    (project_path / 'demo').mkdir(parents=True)
    (project_path / 'demo' / '__init__.py').touch()
    (project_path / 'scrapy.cfg').write_text('[settings]\ndefault = demo.settings\n[deploy]\nproject = demo\n')
    app.config['SCRAPY_PROJECTS_DIR'] = str(project_path.parent)

    def add_hook(exit_code):
        hook = project_path / 'pre_deploy_hook'
        hook.write_text('#!/bin/sh\necho "$SCRAPY_PROJECT $SCRAPY_VERSION" > hook_ran\nexit %s\n' % exit_code)
        hook.chmod(0o755)
        return project_path / 'hook_ran'
    return add_hook


def deployments():
    return [call.args[0] for call in session.post.call_args_list if 'addversion.json' in call.args[0]]


@pytest.mark.parametrize('exit_code', [0, 1])
def test_deploy_page(app, client, add_hook, exit_code):
    hook_ran = add_hook(exit_code)
    data = {'1': 'on', 'checked_amount': '1', 'folder': 'demo', 'project': 'demo', 'version': VERSION}
    failure = ['Fail to deploy project:', 'The pre_deploy_hook failed:', 'returned non-zero exit status 1']
    req(app, client, view='deploy.upload', kws=dict(node=1), data=data,
        ins=failure if exit_code else None, nos=None if exit_code else failure)
    assert hook_ran.read_text() == 'demo %s\n' % VERSION
    assert len(deployments()) == (0 if exit_code else 1)


@pytest.mark.parametrize('exit_code', [0, 1])
def test_mcp_deploy_project(app, add_hook, exit_code):
    pytest.importorskip('mcp')
    from mcp.server.mcpserver.exceptions import ToolError
    from scrapydweb.mcp_server import operations

    hook_ran = add_hook(exit_code)
    with app.app_context():
        if exit_code:
            with pytest.raises(ToolError, match='Fail to run the pre_deploy_hook of demo: .+ exit status 1'):
                operations.deploy_project(app, folder='demo', nodes=['1'], version=VERSION)
        else:
            assert operations.deploy_project(app, folder='demo', nodes=['1'], version=VERSION)['deployed'] == 1
    assert hook_ran.read_text() == 'demo %s\n' % VERSION
    assert len(deployments()) == (0 if exit_code else 1)
