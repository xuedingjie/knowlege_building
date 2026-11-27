"""分发配置与代码仓库身份；不把共享仓库地址写入设计规则。"""
import json
from pathlib import Path, PurePosixPath
import re
import subprocess


def defaults_path():
    directory = Path(__file__).resolve().parent
    for path in (directory / 'distribution-defaults.json', directory.parent / 'hooks/distribution-defaults.json'):
        if path.is_file():
            return path
    raise ValueError('缺少分发默认知识仓库配置，不能猜测上传目标。')


def repository_identity(project, repository_id=None, repository_path=None):
    project = Path(project).resolve()
    try:
        process = subprocess.run(['git', 'rev-parse', '--show-toplevel'], cwd=project,
                                 capture_output=True, text=True, encoding='utf-8', timeout=5)
        root = Path(process.stdout.strip()).resolve() if process.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        root = None
    if repository_id is None:
        if root is None or '__' not in root.name:
            raise ValueError('不能可靠识别代码仓库标识；请用 --repository-id 指定仓库名，例如 team__service。')
        repository_id = root.name
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,159}', repository_id):
        raise ValueError('仓库标识只能包含字母、数字、点、下划线、连字符，不能使用本机绝对路径。')
    if repository_path is None:
        repository_path = project.relative_to(root).as_posix() if root else '.'
    path = PurePosixPath(repository_path)
    if (not isinstance(repository_path, str) or '\\' in repository_path or path.is_absolute()
            or any(p in ('..', '.git') or not re.fullmatch(r'[A-Za-z0-9_.-]+', p) for p in path.parts)):
        raise ValueError('仓库内路径必须是安全相对路径；根目录使用点号。')
    relative = path.as_posix()
    return dict(repository_id=repository_id, repository_path=relative,
                project_id=repository_id + '::' + relative)


def installation_options(project, repository_id=None, repository_path=None,
                         remote=None, branch=None, prefix=None):
    defaults = json.loads(defaults_path().read_text(encoding='utf-8'))
    shared = defaults.get('shared_repository')
    if defaults.get('schema_version') != 1 or not isinstance(shared, dict):
        raise ValueError('分发知识仓库配置格式错误。')
    if set(shared) != {'remote', 'branch', 'path_prefix'}:
        raise ValueError('共享知识仓库须明确 remote、branch、path_prefix。')
    identity = repository_identity(project, repository_id, repository_path)
    if remote is None:
        if branch is not None or prefix is not None:
            raise ValueError('自定义分支/目录需同时提供 --knowledge-remote；默认共享目标由分发配置管理。')
        primary = dict(shared)
        mirrors = []
    else:
        if not branch or not prefix:
            raise ValueError('自定义知识远端还需明确 --knowledge-branch 和 --knowledge-prefix。')
        primary = dict(remote=remote, branch=branch, path_prefix=prefix)
        mirrors = [] if primary == shared else [dict(shared, role='shared')]
    return dict(primary, **identity, mirrors=mirrors, shared_repository=dict(shared))


def describe(options):
    destinations = [dict(options, role='primary'), *options.get('mirrors', [])]
    # 远端已经过知识同步配置的凭据检查；安装输出明确共享去向。
    for destination in destinations:
        print('知识Git目标：' + destination.get('role', 'shared') + ' / ' + destination['remote']
              + ' / ' + destination['branch'] + ' / ' + destination['path_prefix'])
    print('代码仓库标识：' + options['repository_id'] + '；仓库内路径：' + options['repository_path'])
