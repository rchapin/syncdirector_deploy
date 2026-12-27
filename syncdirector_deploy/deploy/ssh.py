# This software is released under the Revised BSD License.
# See LICENSE for details
#
# Copyright (c) 2025, Ryan Chapin, https//:www.ryanchapin.com
# All rights reserved.

import os
import shlex
import sys
from argparse import ArgumentParser, Namespace, ArgumentDefaultsHelpFormatter
from fabric import Connection
from io import StringIO
from logging import Logger
from pathlib import Path
from syncdirector_deploy.argparser import ArgParser
from syncdirector_deploy.deploy.utils import Utils
from typing import Tuple


class Ssh(ArgParser):

    parser = None

    def __init__(self):
        super().__init__()

    @staticmethod
    def add_args(subparsers, parents=[]):
        parent_args = parents.copy()

        # Add args common to all Ssh sub parsers
        hosts_arg = ArgumentParser(add_help=False)
        hosts_arg.add_argument(
            "--hosts",
            "-g",
            type=str,
            nargs="+",
            required=True,
            help=(
                "A space-separated list of hosts, each the address of a syncdirector hosts entry "
                "written exactly as the config writes it"
            ),
        )
        parent_args.append(hosts_arg)

        Ssh.parser = subparsers.add_parser(
            "ssh",
            help="Setup SSH configurations for syncdirector users",
            formatter_class=ArgumentDefaultsHelpFormatter,
        )

        # Create subparsers for different ssh operations.
        ssh_subparsers = Ssh.parser.add_subparsers(
            dest="ssh_configs", help="Choose ssh configuration operation", required=True
        )

        add_known_host_keys = ssh_subparsers.add_parser(
            "add-known-host-keys",
            help="Add ssh keys from remote hosts to the syncdirector user's ssh known_hosts file",
            parents=parent_args,
            formatter_class=ArgumentDefaultsHelpFormatter,
        )
        add_known_host_keys.add_argument(
            "--type",
            "-t",
            type=str,
            nargs="+",
            required=True,
            help=(
                "Specify the type of the key to fetch from the scanned host.  'all', will "
                "retreive all keys from the host: example rsa, ed25519, etc."
            ),
        )
        add_known_host_keys.add_argument(
            "--port",
            "-r",
            type=str,
            required=False,
            default="22",
            help="Specify an alternate SSH port",
        )
        add_known_host_keys.set_defaults(func=Ssh.add_known_host_keys)

    @staticmethod
    def help(_args: Namespace, _logger: Logger) -> None:
        print("run with -h for details on how to use ssh commands")

    @staticmethod
    def add_known_host_keys(args: Namespace, logger: Logger) -> None:
        logger.info("Ssh.add_known_host_keys")
        conn = Utils.get_connection(args.installation_host, args.installation_user)
        user = args.remote_syncdirector_run_user
        installation_host = args.installation_host

        opts = [f"-p {shlex.quote(args.port)}"]
        if not (len(args.type) == 1 and args.type[0] == "all"):
            opts.append(f"-t {shlex.quote(','.join(args.type))}")
        opts = " ".join(opts)

        # Every host's keys are confirmed before any are written, so that rejecting one host's keys
        # leaves known_hosts unchanged.
        host_keys = {}
        for host in args.hosts:
            cmd = f"ssh-keyscan {opts} -H {shlex.quote(host)}"
            result = conn.sudo(cmd, user=user, warn=True, hide=True)
            if not result.ok:
                raise Exception(f"executing ssh-keyscan; cmd={cmd}, result={result}")
            keys = [line for line in result.stdout.splitlines() if line.strip() != ""]
            if not keys:
                raise Exception(f"empty key return from ssh-keyscan; cmd={cmd}, result={result}")

            result = conn.run(
                "ssh-keygen -lf -", in_stream=StringIO("\n".join(keys) + "\n"), warn=True, hide=True
            )
            if not result.ok:
                raise Exception(f"getting fingerprints; host={host}, result={result}")
            print(f"\nhost keys for host={host}, port={args.port}:")
            print(result.stdout, flush=True)

            # Compared with `ssh-keygen -lf` on the host's own public keys, as the syncdirector
            # README's "Preparing SSH access to a lock host" asks.
            confirmation = (
                input(
                    f"Do these fingerprints match {host}'s own host keys? Existing entries for "
                    f"{host} in {user}@{installation_host}'s known_hosts will be REMOVED. "
                    "(yes/no): "
                )
                .lower()
                .strip()
            )
            if confirmation != "yes":
                logger.info(
                    f"Exiting without adding known host keys; {user}@{installation_host} "
                    f"hosts={args.hosts}"
                )
                sys.exit(0)
            host_keys[host] = keys

        home = Ssh.get_home(conn, installation_host, user)
        ssh_dir = os.path.join(os.path.sep, home, ".ssh")
        known_hosts_path = os.path.join(ssh_dir, "known_hosts")
        # A new user has no ~/.ssh, and ssh-keygen -R fails on a missing known_hosts.
        conn.sudo(f"mkdir -p -m 700 {shlex.quote(ssh_dir)}", user=user)
        conn.sudo(f"touch {shlex.quote(known_hosts_path)}", user=user)

        for host, keys in host_keys.items():
            # A non-22 port's key is stored under the bracketed name.
            name = host if args.port == "22" else f"[{host}]:{args.port}"
            conn.sudo(
                f"ssh-keygen -f {shlex.quote(known_hosts_path)} -R {shlex.quote(name)}", user=user
            )
            for key in keys:
                conn.sudo(f"echo {shlex.quote(key)} >> {shlex.quote(known_hosts_path)}", user=user)

    @staticmethod
    def get_home(conn: Connection, host: str, user: str) -> str:
        result = conn.run(f"getent passwd {user}", warn=True, hide=True)
        if not result.ok:
            raise Exception(f"getent passwd {user}; result={result}")
        stdout = result.stdout.strip()
        stdout_tokens = stdout.split(":")
        if len(stdout_tokens) < 6:
            raise Exception(
                f"invalid value returned attmpting to parse result of getent; stdout={stdout}, stdout_tokens={stdout_tokens}"
            )
        return stdout_tokens[5]
