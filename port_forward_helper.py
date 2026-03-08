#!/usr/bin/env python3
"""
Port Forward Helper - Manage SSH local port forwards
"""

import argparse
import json
import os
import select
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

CONFIG_DIR = Path.home() / ".port-forward-helper"
CONFIG_FILE = CONFIG_DIR / "forwards.json"
PID_DIR = CONFIG_DIR / "pids"

MIN_PORT = 1
MAX_PORT = 65535
PRIVILEGED_PORT_MAX = 1023
DEFAULT_CONNECTION_TIMEOUT = 30


def ensure_config_dir():
    """Create config directories if they don't exist."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    PID_DIR.mkdir(parents=True, exist_ok=True)


def load_forwards():
    """Load existing forwards from config file."""
    if not CONFIG_FILE.exists():
        return {}
    with open(CONFIG_FILE, "r") as f:
        return json.load(f)


def save_forwards(forwards):
    """Save forwards to config file."""
    ensure_config_dir()
    with open(CONFIG_FILE, "w") as f:
        json.dump(forwards, f, indent=2)


def validate_port(port, port_name="Port"):
    """Validate that a port number is within valid range.

    Args:
        port: The port number to validate
        port_name: Name of the port for error messages (e.g., 'Local port', 'Remote port')

    Returns:
        tuple: (is_valid, error_message or None)
    """
    if port < MIN_PORT:
        return False, f"{port_name} {port} is invalid: must be at least {MIN_PORT}"

    if port > MAX_PORT:
        return False, f"{port_name} {port} is invalid: must be at most {MAX_PORT}"

    if port <= PRIVILEGED_PORT_MAX:
        return False, f"{port_name} {port} is a privileged port (1-1023): requires root privileges"

    return True, None


def is_port_available(port):
    """Check if a local port is available."""
    try:
        result = subprocess.run(
            ["ss", "-tln", f"( sport = :{port} )"],
            capture_output=True,
            text=True,
            timeout=5
        )
        return result.returncode != 0 or not result.stdout.strip()
    except (subprocess.TimeoutExpired, FileNotFoundError):
        try:
            result = subprocess.run(
                ["lsof", "-i", f":{port}"],
                capture_output=True,
                text=True,
                timeout=5
            )
            return result.returncode != 0
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return True


def wait_for_connection(process, timeout):
    """Wait for SSH connection to establish or fail within timeout.

    Args:
        process: The subprocess.Popen object for the SSH connection
        timeout: Maximum seconds to wait for connection

    Returns:
        tuple: (success, error_message or None)
    """
    start_time = time.time()

    while True:
        elapsed = time.time() - start_time
        if elapsed >= timeout:
            return False, f"Connection timed out after {timeout}s"

        exit_code = process.poll()
        if exit_code is not None:
            return False, f"Connection failed with exit code {exit_code}"

        time.sleep(0.2)

        try:
            result = subprocess.run(
                ["ss", "-tln"],
                capture_output=True,
                text=True,
                timeout=2
            )
            if result.returncode == 0:
                break
        except (subprocess.TimeoutExpired, FileNotFoundError):
            pass

    return True, None


def start_forward(name, local_port, remote_host, remote_port, ssh_user=None, ssh_opts="", timeout=None):
    """Start a new port forward.

    Args:
        name: Name for this forward
        local_port: Local port number
        remote_host: Remote host to connect to
        remote_port: Remote port number
        ssh_user: SSH username (optional)
        ssh_opts: Additional SSH options (optional)
        timeout: Connection timeout in seconds (default: 30s)
    """
    ensure_config_dir()
    forwards = load_forwards()

    if name in forwards:
        print(f"Error: Forward '{name}' already exists")
        return False

    valid, error = validate_port(local_port, "Local port")
    if not valid:
        print(f"Error: {error}")
        return False

    valid, error = validate_port(remote_port, "Remote port")
    if not valid:
        print(f"Error: {error}")
        return False

    if not is_port_available(local_port):
        print(f"Error: Local port {local_port} is already in use")
        return False

    if timeout is None:
        timeout = DEFAULT_CONNECTION_TIMEOUT

    remote = f"{remote_host}:{remote_port}"
    if ssh_user:
        remote = f"{ssh_user}@{remote_host}"

    ssh_command = f"ssh -o ConnectTimeout={timeout} {ssh_opts} -N -L {local_port}:{remote_host}:{remote_port} {remote}"

    try:
        process = subprocess.Popen(
            shlex.split(ssh_command),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True
        )
        pid = process.pid

        success, error = wait_for_connection(process, timeout)
        if not success:
            try:
                os.killpg(os.getpgid(pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
            print(f"Error: {error}")
            return False

        forwards[name] = {
            "local_port": local_port,
            "remote_host": remote_host,
            "remote_port": remote_port,
            "ssh_user": ssh_user,
            "ssh_opts": ssh_opts,
            "pid": pid,
            "status": "running",
            "timeout": timeout
        }
        save_forwards(forwards)

        pid_file = PID_DIR / f"{name}.pid"
        with open(pid_file, "w") as f:
            f.write(str(pid))

        print(f"Started forward '{name}': localhost:{local_port} -> {remote}")
        return True

    except Exception as e:
        print(f"Error starting forward: {e}")
        return False


def stop_forward(name):
    """Stop an existing port forward."""
    forwards = load_forwards()

    if name not in forwards:
        print(f"Error: Forward '{name}' not found")
        return False

    forward = forwards[name]
    pid = forward.get("pid")

    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except PermissionError:
            print(f"Warning: Cannot kill process {pid} (permission denied)")

    pid_file = PID_DIR / f"{name}.pid"
    if pid_file.exists():
        pid_file.unlink()

    del forwards[name]
    save_forwards(forwards)

    print(f"Stopped forward '{name}'")
    return True


def list_forwards():
    """List all configured forwards."""
    forwards = load_forwards()

    if not forwards:
        print("No forwards configured")
        return

    print(f"\n{'Name':<15} {'Local':<12} {'Remote':<25} {'Status':<10}")
    print("-" * 62)

    for name, config in forwards.items():
        local = f"localhost:{config['local_port']}"
        remote = f"{config['remote_host']}:{config['remote_port']}"
        status = check_forward_status(name, config)
        print(f"{name:<15} {local:<12} {remote:<25} {status:<10}")

    print()


def check_forward_status(name, config):
    """Check if a forward is actually running."""
    pid = config.get("pid")
    if not pid:
        return "unknown"

    try:
        os.kill(pid, 0)
        return "running"
    except ProcessLookupError:
        forwards = load_forwards()
        if name in forwards:
            forwards[name]["status"] = "stopped"
            save_forwards(forwards)
        return "stopped"
    except PermissionError:
        return "running"


def restart_forward(name):
    """Restart an existing forward."""
    forwards = load_forwards()

    if name not in forwards:
        print(f"Error: Forward '{name}' not found")
        return False

    config = forwards[name]
    stop_forward(name)

    time.sleep(0.3)

    timeout = config.get("timeout", DEFAULT_CONNECTION_TIMEOUT)

    return start_forward(
        name,
        config["local_port"],
        config["remote_host"],
        config["remote_port"],
        config.get("ssh_user"),
        config.get("ssh_opts", ""),
        timeout
    )


class PortRangeAction(argparse.Action):
    """Custom argparse action to validate port ranges."""

    def __call__(self, parser, namespace, values, option_string=None):
        try:
            port = int(values)
        except ValueError:
            raise argparse.ArgumentError(self, f"Invalid port value: {values}")

        valid, error = validate_port(port, "Port")
        if not valid:
            raise argparse.ArgumentError(self, error)

        setattr(namespace, self.dest, port)


def main():
    parser = argparse.ArgumentParser(
        description="Manage SSH local port forwards",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s add db 5432 db.example.com 5432 -u admin
  %(prog)s start db
  %(prog)s list
  %(prog)s stop db
  %(prog)s restart db
        """
    )

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    add_parser = subparsers.add_parser("add", help="Add a new port forward")
    add_parser.add_argument("name", help="Name for this forward")
    add_parser.add_argument("local_port", type=int, action=PortRangeAction,
                           help="Local port number (1024-65535)")
    add_parser.add_argument("remote_host", help="Remote host to connect to")
    add_parser.add_argument("remote_port", type=int, action=PortRangeAction,
                           help="Remote port number (1024-65535)")
    add_parser.add_argument("-u", "--user", help="SSH username")
    add_parser.add_argument("-o", "--ssh-opts", default="", help="Additional SSH options")
    add_parser.add_argument("-t", "--timeout", type=int, default=DEFAULT_CONNECTION_TIMEOUT,
                           help=f"Connection timeout in seconds (default: {DEFAULT_CONNECTION_TIMEOUT})")

    subparsers.add_parser("start", help="Start a forward (alias for add)")
    subparsers.add_parser("stop", help="Stop a forward").add_argument("name")
    subparsers.add_parser("list", help="List all forwards")
    subparsers.add_parser("restart", help="Restart a forward").add_argument("name")

    remove_parser = subparsers.add_parser("remove", help="Remove a forward config")
    remove_parser.add_argument("name")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    if args.command in ("add", "start"):
        if hasattr(args, "name") and hasattr(args, "local_port"):
            start_forward(
                args.name,
                args.local_port,
                args.remote_host,
                args.remote_port,
                args.user,
                args.ssh_opts,
                args.timeout if hasattr(args, 'timeout') else None
            )
        else:
            print("Usage: port-forward-helper add <name> <local_port> <remote_host> <remote_port> [-u user]")
            sys.exit(1)

    elif args.command == "stop":
        stop_forward(args.name)

    elif args.command == "list":
        list_forwards()

    elif args.command == "restart":
        restart_forward(args.name)

    elif args.command == "remove":
        forwards = load_forwards()
        if args.name in forwards:
            stop_forward(args.name)
            print(f"Removed forward '{args.name}'")
        else:
            print(f"Error: Forward '{args.name}' not found")
            sys.exit(1)


if __name__ == "__main__":
    main()
