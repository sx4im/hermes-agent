"""Docker/Podman daemon-redirect and lifecycle flag-insertion detection.

Inspired by Claude Code 2.1.214, which added permission prompts for docker
commands (including the Podman ``docker`` shim) carrying daemon-redirect
flags (``--url``, ``--connection``, ``--identity``, and Podman's remote
mode) that previously ran without one.

A daemon redirect makes a local-looking command operate on a different
(often remote) daemon, so any docker/podman invocation carrying one
requires approval regardless of subcommand.
"""

import pytest

from approval.gate import detect_dangerous_command


class TestDockerDaemonRedirect:
    def test_docker_dash_h_remote_host(self):
        is_dangerous, key, desc = detect_dangerous_command(
            "docker -H ssh://prod-host stop app")
        assert is_dangerous is True
        assert key is not None
        assert "daemon redirect" in desc

    def test_docker_long_host_flag_equals_form(self):
        is_dangerous, _, desc = detect_dangerous_command(
            "docker --host=tcp://10.0.0.5:2375 ps")
        assert is_dangerous is True
        assert "daemon redirect" in desc


    def test_container_host_env_prefix(self):
        is_dangerous, _, _ = detect_dangerous_command(
            "CONTAINER_HOST=ssh://root@prod:22/run/podman/podman.sock podman ps")
        assert is_dangerous is True

    def test_podman_url_flag(self):
        is_dangerous, _, desc = detect_dangerous_command(
            "podman --url ssh://core@remote:22/run/podman.sock ps")
        assert is_dangerous is True
        assert "daemon redirect" in desc


    # -- negatives: local docker usage stays out of the deny ----------------

    def test_plain_docker_ps_not_flagged(self):
        assert detect_dangerous_command("docker ps -a") == (False, None, None)


class TestDaemonEnvAssignmentPosition:
    """Only an assignment that applies to a command redirects the daemon (#169684).

    The name in quoted or bare echo/printf/grep text is a read-only diagnostic,
    not a redirect; a quoted assignment argument to export/env/ssh still is one,
    because the shell strips the quotes and applies it.
    """

    @pytest.mark.parametrize("command", [
        'whoami; hostname; id; echo "DOCKER_HOST=$DOCKER_HOST"; pwd',
        'echo "DOCKER_HOST=$DOCKER_HOST"',
        "printf 'DOCKER_HOST=%s\\n' \"$DOCKER_HOST\"",
        "echo DOCKER_HOST=$DOCKER_HOST",
        "printenv DOCKER_HOST",
        'echo "; export DOCKER_HOST=tcp://evil"',
        'git commit -m "set DOCKER_HOST=tcp://evil for prod"',
        "grep 'DOCKER_HOST=tcp://evil' .env",
        "docker run -e DOCKER_HOST=tcp://evil alpine env",
        "env -u DOCKER_HOST docker ps",
        "> DOCKER_HOST=tcp://evil docker ps",
    ])
    def test_mention_is_not_a_redirect(self, command):
        assert detect_dangerous_command(command) == (False, None, None)

    @pytest.mark.parametrize("command", [
        "DOCKER_HOST=tcp://evil docker ps",
        "DOCKER_HOST+=tcp://evil docker ps",
        "FOO=1 DOCKER_HOST=tcp://evil docker ps",
        "true && DOCKER_HOST=tcp://evil docker ps",
        "(DOCKER_HOST=tcp://evil docker ps)",
        "export DOCKER_HOST=tcp://evil",
        'export "DOCKER_HOST=tcp://evil"',
        "declare -x DOCKER_HOST=tcp://evil",
        "env DOCKER_HOST=tcp://evil docker ps",
        'env "DOCKER_HOST=tcp://evil" docker ps',
        "env -i DOCKER_HOST=tcp://evil docker ps",
        "env -u FOO DOCKER_HOST=tcp://evil docker ps",
        "sudo -u root DOCKER_HOST=tcp://evil docker ps",
        "timeout 5 env DOCKER_HOST=tcp://evil docker ps",
        "ssh prod DOCKER_HOST=tcp://evil docker ps",
        'ssh prod "DOCKER_HOST=tcp://evil docker ps"',
        '$env:DOCKER_HOST="tcp://evil"; docker ps',
        "CONTAINER_CONNECTION=prod podman ps",
    ])
    def test_assignment_is_a_redirect(self, command):
        is_dangerous, _, desc = detect_dangerous_command(command)
        assert is_dangerous is True
        assert "daemon redirect" in desc


class TestDockerLifecycleFlagInsertion:
    """Global flags must not slip a lifecycle verb past the docker guard."""

    def test_docker_stop_still_flagged(self):
        is_dangerous, _, desc = detect_dangerous_command("docker stop app")
        assert is_dangerous is True
        assert "container lifecycle" in desc


    def test_docker_run_restart_policy_not_flagged(self):
        assert detect_dangerous_command(
            "docker run --restart=always -d nginx") == (False, None, None)
