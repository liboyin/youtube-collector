"""Check the dev containers' creation hook with stubbed external commands, in test-owned directories."""

import json
import os
import shutil
import subprocess
from pathlib import Path

DEVCONTAINER = Path(__file__).resolve().parents[2] / '.devcontainer'
HOOK_TIMEOUT_SECONDS = 30
# Each stub records its arguments. curl answers only GitHub's metadata request, so the native installers
# that the hook pipes to a shell receive empty scripts. git fails, because the hook must not run it.
STUBS = {
    'uv': 'exit 0\n',
    'sudo': 'printf "%s\\n" "$*" >> "$CALLS/sudo"\n',
    'curl': (
        'printf "%s\\n" "$*" >> "$CALLS/curl"\n'
        'case "$*" in *api.github.com/meta*) echo \'{"ssh_keys":["owned-key"]}\';; esac\n'
    ),
    'git': 'printf "%s\\n" "$*" >> "$CALLS/git"\nexit 1\n',
}


def run_hook(tmp_path):
    """Run a copy of the hook whose workspace parent is under ``tmp_path``; return it and the call log."""
    workspace = tmp_path / 'workspaces'
    project = workspace / 'youtube-collector'
    scripts = project / '.devcontainer'
    scripts.mkdir(parents=True)
    for name in ('postCreateCommand.sh', 'setup-github-ssh.sh'):
        text = (DEVCONTAINER / name).read_text(encoding='utf-8')
        (scripts / name).write_text(text.replace('/workspaces', str(workspace)), encoding='utf-8')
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
    assert (tmp_path / 'home/.ssh/known_hosts').read_text() == 'github.com owned-key\n'
    for state_dir in ('claude', 'codex', 'gh'):
        path = tmp_path / 'home/persist' / state_dir
        assert path.is_dir() and path.stat().st_mode & 0o777 == 0o700


def test_both_dev_containers_run_the_executable_hook():
    """Both variants start the hook directly, which works only while Git tracks it as executable."""
    for name in ('devcontainer.json', 'real-data/devcontainer.json'):
        text = '\n'.join(
            line for line in (DEVCONTAINER / name).read_text(encoding='utf-8').splitlines()
            if not line.lstrip().startswith('//')
        )
        assert json.loads(text)['postCreateCommand'] == './.devcontainer/postCreateCommand.sh'
    assert os.access(DEVCONTAINER / 'postCreateCommand.sh', os.X_OK)
