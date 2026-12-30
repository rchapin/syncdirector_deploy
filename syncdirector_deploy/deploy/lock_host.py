# This software is released under the Revised BSD License.
# See LICENSE for details
#
# Copyright (c) 2026, Ryan Chapin, https//:www.ryanchapin.com
# All rights reserved.

import posixpath
import shlex
import sys
from argparse import ArgumentDefaultsHelpFormatter, Namespace
from logging import Logger
from pathlib import Path
from typing import List

from fabric import Config, Connection
from paramiko import RejectPolicy

from syncdirector_deploy.argparser import ArgParser
from syncdirector_deploy.deploy.linux import LinuxDistro
from syncdirector_deploy.deploy.ssh import Ssh
from syncdirector_deploy.deploy.utils import Utils

CHECK_LOGIN_TIMEOUT = 10

CHECK_LOGIN_HINTS = """\
Check, on the lock host:
  - the lock user's password field (in /etc/shadow) starts with '!' and sshd runs without PAM
    ('sshd -T | grep -i usepam'): sshd then takes the account as locked and refuses even key logins;
  - the lock user's login shell is an executable shell;
  - AllowUsers, AllowGroups, DenyUsers, or a Match block in the sshd config excludes the user;
  - with StrictModes, the ownership and modes of the user's home directory, ~/.ssh, and
    ~/.ssh/authorized_keys;
  - the public key for the private key is in ~/.ssh/authorized_keys, has no from= that excludes this
    host, and is of a type sshd accepts;
  - sshd's log for the refused login.
If the host key is unknown or changed: compare the lock host's fingerprint ('ssh-keygen -lf' on its
host public key) with 'ssh-keyscan -p <port> <lock-host> | ssh-keygen -lf -' run here, then add it
to this host's ~/.ssh/known_hosts under the name given to --installation-host."""


class LockHost(ArgParser):

    parser = None

    def __init__(self):
        super().__init__()

    @staticmethod
    def add_args(subparsers, parents=[]):
        LockHost.parser = subparsers.add_parser(
            "lock-host",
            help=(
                "Prepare a lock host: the --installation-host is the lock host. See the "
                "syncdirector README's 'Lock host requirements'"
            ),
            formatter_class=ArgumentDefaultsHelpFormatter,
        )
        lock_host_subparsers = LockHost.parser.add_subparsers(
            dest="lock_host", help="Choose lock host operation", required=True
        )

        create_lock_user = lock_host_subparsers.add_parser(
            "create-lock-user",
            help=(
                "Create the user that remote instances take locks as, and add it to the lock group"
            ),
            parents=parents,
            formatter_class=ArgumentDefaultsHelpFormatter,
        )
        create_lock_user.add_argument(
            "--lock-user", type=str, required=True, help="The user to create, if it is missing"
        )
        create_lock_user.add_argument(
            "--lock-group",
            type=str,
            required=True,
            help="The group that owns the lock directory; created if it is missing",
        )
        create_lock_user.add_argument(
            "--authorized-keys",
            type=str,
            nargs="+",
            required=False,
            help=(
                "Paths on this host to public key files, each key of which is added to the lock "
                "user's ~/.ssh/authorized_keys if it is not already there"
            ),
        )
        create_lock_user.add_argument(
            "--check-login",
            action="store_true",
            help=(
                "Log in to the lock host as the lock user, the way syncdirector does, with "
                "--check-login-private-key. The lock host's key must already be in this host's "
                "~/.ssh/known_hosts. It does not check that the instances' hosts entries name "
                "the lock user: an entry that names another user logs in, but its jobs get "
                "ERROR PERM"
            ),
        )
        create_lock_user.add_argument(
            "--check-login-private-key",
            type=str,
            required=False,
            help="Path on this host to the private key for --check-login",
        )
        create_lock_user.add_argument(
            "--check-login-port",
            type=int,
            default=22,
            help="The lock host's SSH port for --check-login, as its hosts entry has it",
        )
        create_lock_user.set_defaults(func=LockHost.create_lock_user)

        create_lock_dir = lock_host_subparsers.add_parser(
            "create-lock-dir",
            help=(
                "Create a lock directory owned by the lock group, with the setgid bit and no "
                "sticky bit, and make the files already in it group-writable"
            ),
            parents=parents,
            formatter_class=ArgumentDefaultsHelpFormatter,
        )
        create_lock_dir.add_argument(
            "--lock-dir",
            type=str,
            required=True,
            help="The parent directory of the lock paths, absolute and normalized",
        )
        create_lock_dir.add_argument(
            "--lock-group",
            type=str,
            required=True,
            help="The group that owns the lock directory; created if it is missing",
        )
        create_lock_dir.set_defaults(func=LockHost.create_lock_dir)

    @staticmethod
    def create_lock_user(args: Namespace, logger: Logger) -> None:
        logger.info("LockHost.create_lock_user")
        if args.check_login and not args.check_login_private_key:
            print("--check-login requires --check-login-private-key", file=sys.stderr)
            sys.exit(1)
        keys = LockHost.read_public_keys(args.authorized_keys or [])

        conn = Utils.get_connection(args.installation_host, args.installation_user)
        LinuxDistro.create_lock_user(conn, args.lock_user, args.lock_group)
        logger.info(f"lock user created/verified; user={args.lock_user}, group={args.lock_group}")

        if keys:
            # The keys are written as the lock user, so that root never follows a link the user
            # may have put in its own home directory.
            distro = LinuxDistro.get_linux_distro(conn)
            LinuxDistro.install_packages(conn, distro, ["sudo"])
            home = Ssh.get_home(conn, args.installation_host, args.lock_user)
            ssh_dir = posixpath.join(home, ".ssh")
            authorized_keys = posixpath.join(ssh_dir, "authorized_keys")
            LockHost.run_as(
                conn,
                args.lock_user,
                f"mkdir -p -m 700 {shlex.quote(ssh_dir)} && touch {shlex.quote(authorized_keys)} "
                f"&& chmod 600 {shlex.quote(authorized_keys)}",
            )
            for key in keys:
                LockHost.run_as(
                    conn,
                    args.lock_user,
                    f"grep -qxF -- {shlex.quote(key)} {shlex.quote(authorized_keys)} "
                    f"|| printf '%s\\n' {shlex.quote(key)} >> {shlex.quote(authorized_keys)}",
                )
            logger.info(f"authorized keys added/verified; count={len(keys)}")
        conn.close()

        if args.check_login:
            LockHost.check_login(args, logger)

    @staticmethod
    def check_login(args: Namespace, logger: Logger) -> None:
        conn = Connection(
            host=args.installation_host,
            user=args.lock_user,
            port=args.check_login_port,
            # No Fabric, Invoke, or SSH config file is loaded, as in syncdirector.
            config=Config(lazy=True),
            connect_kwargs=dict(
                key_filename=args.check_login_private_key,
                allow_agent=False,
                look_for_keys=False,
                timeout=CHECK_LOGIN_TIMEOUT,
                banner_timeout=CHECK_LOGIN_TIMEOUT,
                auth_timeout=CHECK_LOGIN_TIMEOUT,
                channel_timeout=CHECK_LOGIN_TIMEOUT,
            ),
        )
        if conn is None or conn.client is None:
            raise Exception("getting connection for check_login return None")
        # Fabric loads no host keys and accepts unknown ones, which would let the check pass
        # against the wrong host.
        conn.client.load_system_host_keys()
        conn.client.set_missing_host_key_policy(RejectPolicy())
        try:
            result = conn.run("true", warn=True, hide=True, in_stream=False)
        except Exception as e:
            print(
                f"login check failed; user={args.lock_user}, host={args.installation_host}, "
                f"port={args.check_login_port}, error={type(e).__name__}: {e}\n{CHECK_LOGIN_HINTS}",
                file=sys.stderr,
            )
            sys.exit(1)
        finally:
            conn.close()
        if not result.ok:
            print(
                f"login check ran 'true' and it failed; user={args.lock_user}, "
                f"host={args.installation_host}, exit={result.exited}, "
                f"stderr={result.stderr.strip()}\n{CHECK_LOGIN_HINTS}",
                file=sys.stderr,
            )
            sys.exit(1)
        logger.info(f"login check passed; user={args.lock_user}, host={args.installation_host}")

    @staticmethod
    def create_lock_dir(args: Namespace, logger: Logger) -> None:
        logger.info("LockHost.create_lock_dir")
        lock_dir = args.lock_dir
        if (
            not posixpath.isabs(lock_dir)
            or posixpath.normpath(lock_dir) != lock_dir
            or lock_dir == "/"
        ):
            print(
                f"--lock-dir must be absolute and normalized, and not /; lock_dir={lock_dir}",
                file=sys.stderr,
            )
            sys.exit(1)
        dir_q = shlex.quote(lock_dir)
        group_q = shlex.quote(args.lock_group)

        conn = Utils.get_connection(args.installation_host, args.installation_user)
        LinuxDistro.create_lock_group(conn, args.lock_group)
        # 2770 also clears a sticky bit, under which one user cannot rename the temp file that
        # another user's interrupted acquire left.
        for cmd in (
            f"mkdir -p {dir_q}",
            f"chown root:{group_q} {dir_q}",
            f"chmod 2770 {dir_q}",
        ):
            result = conn.run(cmd, warn=True, hide=True)
            if not result.ok:
                raise Exception(f"preparing lock directory; cmd={cmd}, result={result}")

        # Files created before syncdirector made its lock files group-writable keep their owner's
        # mode, and every other user in the group gets ERROR PERM on those locks.
        cmd = (
            f"find {dir_q} -mindepth 1 -maxdepth 1 -type f -print "
            f"-exec chgrp {group_q} {{}} + -exec chmod g+rw {{}} +"
        )
        result = conn.run(cmd, warn=True, hide=True)
        if not result.ok:
            raise Exception(f"updating existing lock files; cmd={cmd}, result={result}")
        for path in result.stdout.splitlines():
            logger.info(f"existing file made group-writable; path={path}")
        conn.close()
        logger.info(
            f"lock directory created/verified; lock_dir={lock_dir}, group={args.lock_group}"
        )

    @staticmethod
    def read_public_keys(paths: List[str]) -> List[str]:
        keys = []
        for path in paths:
            for line in Path(path).read_text().splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    keys.append(line)
        return keys

    @staticmethod
    def run_as(conn: Connection, user: str, cmd: str) -> None:
        # Wrapped in sh -c so that the redirections run as the user, not in root's shell.
        result = conn.sudo(f"sh -c {shlex.quote(cmd)}", user=user, warn=True, hide=True)
        if not result.ok:
            raise Exception(f"running as user; user={user}, cmd={cmd}, result={result}")
