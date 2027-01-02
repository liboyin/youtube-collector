"""Check the dev containers' creation hook with stubbed external commands, in test-owned directories."""

import json
import os
import shutil
import subprocess
from pathlib import Path

DEVCONTAINER = Path(__file__).resolve().parents[2] / '.devcontainer'
HOOK_TIMEOUT_SECONDS = 30
# Each stub records its arguments. curl answers only GitHub's metadata request. git fails, because the hook
# must not run it.
STUBS = {
    'uv': 'exit 0\n',
    'sudo': 'printf "%s\\n" "$*" >> "$CALLS/sudo"\n',
    'curl': (
        'printf "%s\\n" "$*" >> "$CALLS/curl"\n'
        'case "$*" in *api.github.com/meta*) echo \'{"ssh_keys":["owned-key"]}\';; esac\n'
    ),
    'git': 'printf "%s\\n" "$*" >> "$CALLS/git"\nexit 1\n',
}
# Stands in for the synced installer, which agent-workflow-common tests. It records what the earlier steps
# left for it, because Codex installs into CODEX_HOME and a failure here must not hide another step.
INSTALLER_STUB = (
    '#!/bin/bash\nset -eu\n'
    'stat -c "%a %n" "$CLAUDE_CONFIG_DIR" "$CODEX_HOME" "$GH_CONFIG_DIR" > "$CALLS/installer"\n'
    'ls "$HOME/.ssh/known_hosts" "$CALLS/sudo" >> "$CALLS/installer"\n'
    'exit "$INSTALLER_STATUS"\n'
)
# The hook's only download. The shared installer makes the others.
METADATA_REQUEST = '-fsSL https://api.github.com/meta'


def run_hook(tmp_path, installer_status=0):
    """Run a copy of the hook whose workspace parent is under ``tmp_path``; return it and the call log.

    The stub of the shared installer exits with ``installer_status``.
    """
    workspace = tmp_path / 'workspaces'
    project = workspace / 'youtube-collector'
    scripts = project / '.devcontainer'
    scripts.mkdir(parents=True)
    for name in ('postCreateCommand.sh', 'setup-github-ssh.sh'):
        text = (DEVCONTAINER / name).read_text(encoding='utf-8')
        (scripts / name).write_text(text.replace('/workspaces', str(workspace)), encoding='utf-8')
    installer = project / 'scripts/install-agent-clis.sh'
    installer.parent.mkdir()
    installer.write_text(INSTALLER_STUB, encoding='utf-8')
    installer.chmod(0o755)
    stubs, calls, home = tmp_path / 'bin', tmp_path / 'calls', tmp_path / 'home'
    for directory in (stubs, calls, home):
        directory.mkdir()
    for name, body in STUBS.items():
        stub = stubs / name
        stub.write_text('#!/bin/bash\nset -eu\n' + body, encoding='utf-8')
        stub.chmod(0o755)
    bash = shutil.which('bash')
    assert bash is not None, 'bash is required to run the creation hook'
    # The child sees only this environment, never the dev container's own state directories.
    env = {
        'PATH': os.pathsep.join([str(stubs), os.defpath]),
        'HOME': str(home),
        'TMPDIR': str(tmp_path),
        'LC_ALL': 'C.UTF-8',
        'CALLS': str(calls),
        'INSTALLER_STATUS': str(installer_status),
        'CLAUDE_CONFIG_DIR': str(home / 'persist/claude'),
        'CODEX_HOME': str(home / 'persist/codex'),
        'GH_CONFIG_DIR': str(home / 'persist/gh'),
    }
    result = subprocess.run(
        [bash, str(scripts / 'postCreateCommand.sh')], cwd=project, env=env, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=HOOK_TIMEOUT_SECONDS, check=False,
    )
    return result, workspace, calls


def test_the_hook_changes_only_the_workspace_parent_and_clones_nothing(tmp_path):
    """The hook's one sudo call is a non-recursive chown of the workspace parent, and it runs no git command."""
    result, workspace, calls = run_hook(tmp_path)
    assert result.returncode == 0, result.stderr
    assert (calls / 'sudo').read_text().splitlines() == [f'chown ubuntu:ubuntu {workspace}']
    assert not (calls / 'git').exists()
    assert (calls / 'installer').exists()
    assert (calls / 'curl').read_text().splitlines() == [METADATA_REQUEST]
    assert (tmp_path / 'home/.ssh/known_hosts').read_text() == 'github.com owned-key\n'
    for state_dir in ('claude', 'codex', 'gh'):
        path = tmp_path / 'home/persist' / state_dir
        assert path.is_dir() and path.stat().st_mode & 0o777 == 0o700


def test_the_hook_ends_with_the_shared_installer_and_reports_its_failure(tmp_path):
    """The installer runs once every other step is done, its failure fails the hook, and nothing else installs."""
    result, _, calls = run_hook(tmp_path, installer_status=1)
    assert result.returncode == 1, result.stderr
    home = tmp_path / 'home'
    assert (calls / 'installer').read_text().splitlines() == [
        *(f'700 {home}/persist/{name}' for name in ('claude', 'codex', 'gh')),
        *sorted([f'{home}/.ssh/known_hosts', f'{calls}/sudo']),
    ]
    assert (calls / 'curl').read_text().splitlines() == [METADATA_REQUEST]


def test_both_dev_containers_run_the_executable_hook():
    """Both variants start the hook directly, which works only while Git tracks it as executable."""
    for name in ('devcontainer.json', 'real-data/devcontainer.json'):
        text = '\n'.join(
            line for line in (DEVCONTAINER / name).read_text(encoding='utf-8').splitlines()
            if not line.lstrip().startswith('//')
        )
        assert json.loads(text)['postCreateCommand'] == './.devcontainer/postCreateCommand.sh'
    assert os.access(DEVCONTAINER / 'postCreateCommand.sh', os.X_OK)
