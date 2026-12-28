# This software is released under the Revised BSD License.
# See LICENSE for details
#
# Copyright (c) 2025, Ryan Chapin, https//:www.ryanchapin.com
# All rights reserved.

from __future__ import annotations

import os
import posixpath
import re
import shlex
import string
import sys
from argparse import ArgumentDefaultsHelpFormatter, Namespace
from io import StringIO
from logging import Logger
from pathlib import Path
from typing import Dict

from fabric import Connection

from syncdirector_deploy.argparser import ArgParser
from syncdirector_deploy.consts import (
    REMOTE_CONFIG_DIR,
    REMOTE_LOG_DIR,
    STOP_TIMEOUT_MARGIN,
    SYNC_DIRECTOR_METRICS_LINGER_DEFAULT,
    SYNC_DIRECTOR_SHUTDOWN_TIMEOUT_DEFAULT,
)
from syncdirector_deploy.deploy.linux import LinuxDistro
from syncdirector_deploy.deploy.utils import Utils


class Configs(ArgParser):

    parser = None

    def __init__(self):
        super().__init__()

    @staticmethod
    def add_args(subparsers, parents=[]):
        Configs.parser = subparsers.add_parser(
            "configs",
            help=(
                "Deploy the configurations and required directories and systemd configurations "
                "to run the application"
            ),
            parents=parents,
            formatter_class=ArgumentDefaultsHelpFormatter,
        )

        Configs.parser.set_defaults(func=Configs.install)
        Configs.parser.add_argument(
            "--service-instance-identifier",
            "-i",
            type=str,
            required=True,
            help=(
                "Deployment configurations allow for multiple instances of the syncdirector to be "
                "running on an individual host at the same time.  This is achieved through the use of "
                "a systemd service template.  This configuration defines the systemd serivce instance "
                "for this deployment."
            ),
        )
        Configs.parser.add_argument(
            "--local-syncdirector-config-file-path",
            "-c",
            type=str,
            required=True,
            help="Path on the local host to the syncdirector config file to be deployed to the installation host",
        )

        Configs.parser.add_argument(
            "--clear-existing-configs",
            "-k",
            action="store_true",
            help="Will clear any existing configs in the /etc/syncdirector dir on the installation host",
        )
        Configs.parser.add_argument(
            "--lock-group",
            "-l",
            type=str,
            required=False,
            help=(
                "The group that owns a lock directory on the installation host, for an instance "
                "whose non-root run user takes a local lock. Created if missing, and the run user "
                "is added to it. See the syncdirector README's 'Lock host requirements'"
            ),
        )

    @staticmethod
    def install(args: Namespace, logger: Logger):
        logger.info("Configs.install")
        run_user = args.remote_syncdirector_run_user
        instance = args.service_instance_identifier

        # Everything read from the config is checked before anything is written to the host.
        syncdirector_config = Utils.load_yaml_file(args.local_syncdirector_config_file_path)
        if not isinstance(syncdirector_config, dict):
            raise Exception(
                f"config is not a mapping; path={args.local_syncdirector_config_file_path}"
            )
        timeout_stop_sec = Configs.get_timeout_stop_sec(syncdirector_config)
        pid_file_dir = syncdirector_config.get("pid_file_dir", REMOTE_CONFIG_DIR)
        if not isinstance(pid_file_dir, str):
            raise Exception(f"pid_file_dir is not a string; pid_file_dir={pid_file_dir!r}")
        pid_file_dir = posixpath.normpath(pid_file_dir)
        pid_file_path = None
        if pid_file_dir == REMOTE_CONFIG_DIR:
            pid_file_path = posixpath.join(
                REMOTE_CONFIG_DIR,
                f"syncdirector-{Configs.get_instance_id(syncdirector_config)}.pid",
            )

        conn = Utils.get_connection(args.installation_host, args.installation_user)

        if args.clear_existing_configs:
            Configs.clear_existing_configs(conn, logger, args.installation_host)

        # Ensure that logrotate is installed.
        distro = LinuxDistro.get_linux_distro(conn)
        LinuxDistro.install_packages(conn, distro, ["logrotate", "sudo"])
        logger.info("logrotate installed/verified")

        # Figure out the path to this file so that we can load the require config template files.
        current_file_path = Path(__file__).resolve()
        module_dir = current_file_path.parent.parent
        configs_dir = module_dir / "configs"

        # Confirm that python is already installed
        result = conn.run(f"stat {args.remote_python_path}", warn=True, hide=True)
        if not result.ok:
            raise Exception(f"python is not installed; expected_path={args.remote_python_path}")

        LinuxDistro.create_run_user(conn, run_user)
        # Root ignores file permissions, so it needs no lock group.
        if args.lock_group and run_user != "root":
            LinuxDistro.create_lock_group(conn, args.lock_group)
            LinuxDistro.add_user_to_group(conn, run_user, args.lock_group)

        # The config dir is root-owned so that the run user cannot change its own config or env
        # file, and so that no other user can plant a symlink at the pid file path.
        remote_dirs = [(REMOTE_CONFIG_DIR, "root:"), (REMOTE_LOG_DIR, f"{run_user}:")]
        if pid_file_path is None:
            remote_dirs.append((pid_file_dir, f"{run_user}:"))
        for dir, user_group in remote_dirs:
            conn.run(f"mkdir -p {shlex.quote(dir)}")
            conn.run(f"chown {user_group} {shlex.quote(dir)}")
            conn.run(f"chmod 755 {shlex.quote(dir)}")

        # syncdirector opens its pid file with O_CREAT, which it cannot do in the root-owned config
        # dir. touch keeps the pid of an instance that is already running.
        if pid_file_path is not None:
            conn.run(f"touch {shlex.quote(pid_file_path)}")
            conn.run(f"chown {run_user}: {shlex.quote(pid_file_path)}")
            conn.run(f"chmod 644 {shlex.quote(pid_file_path)}")

        files = []

        config_file_name = Path(args.local_syncdirector_config_file_path).name
        remote_config_path = os.path.join(os.sep, REMOTE_CONFIG_DIR, config_file_name)
        files.append(
            {
                "data": Utils.load_file(args.local_syncdirector_config_file_path),
                "remote_path": remote_config_path,
                "user_group": "root:",
                "perms": "644",
            }
        )

        # Load, hydrate, and deploy configuration files. Some files have a
        # 'service_instance_identifier' added to it.  This enables us to run multiple instances of
        # the syncdirector, each with different configs via the same systemd unit file.
        env_tmpl_path = configs_dir / "etc" / "syncdirector" / "syncdirector.env.tmpl"
        env_hydrated = Configs.load_and_hydrate_tmpl(
            env_tmpl_path, {"config_path": remote_config_path}
        )
        files.append(
            {
                "data": env_hydrated,
                "remote_path": os.path.join(
                    os.sep,
                    REMOTE_CONFIG_DIR,
                    f"syncdirector-{instance}.env",
                ),
                "user_group": "root:",
                "perms": "644",
            }
        )

        logrotate_tmpl_path = configs_dir / "etc" / "logrotate.d" / "syncdirector.tmpl"
        logrotate_hydrated = Configs.load_and_hydrate_tmpl(logrotate_tmpl_path, {"id": instance})
        files.append(
            {
                "data": logrotate_hydrated,
                "remote_path": os.path.join(
                    os.sep,
                    "etc",
                    "logrotate.d",
                    f"syncdirector-{instance}",
                ),
                "user_group": "root:",
                "perms": "644",
            }
        )

        unit_file_tmpl_path = (
            configs_dir / "etc" / "systemd" / "system" / "syncdirector@.service.tmpl"
        )
        unit_file_hydrated = Configs.load_and_hydrate_tmpl(
            unit_file_tmpl_path,
            {
                "user": run_user,
                "group": run_user,
                "virt_env_dir": args.remote_virt_env_dir,
            },
        )
        files.append(
            {
                "data": unit_file_hydrated,
                "remote_path": os.path.join(
                    os.path.sep, "etc", "systemd", "system", "syncdirector@.service"
                ),
                "user_group": "root:",
                "perms": "644",
            }
        )

        drop_in_tmpl_path = (
            configs_dir
            / "etc"
            / "systemd"
            / "system"
            / "syncdirector@.service.d"
            / "timeout.conf.tmpl"
        )
        drop_in_hydrated = Configs.load_and_hydrate_tmpl(
            drop_in_tmpl_path, {"timeout_stop_sec": timeout_stop_sec}
        )
        drop_in_dir = os.path.join(
            os.path.sep, "etc", "systemd", "system", f"syncdirector@{instance}.service.d"
        )
        conn.run(f"mkdir -p {drop_in_dir}")
        files.append(
            {
                "data": drop_in_hydrated,
                "remote_path": os.path.join(drop_in_dir, "timeout.conf"),
                "user_group": "root:",
                "perms": "644",
            }
        )

        for file in files:
            remote_path = file["remote_path"]
            user_group = file["user_group"]
            perms = file["perms"]
            conn.put(StringIO(file["data"]), remote_path)
            conn.run(f"chown {user_group} {remote_path}")
            conn.run(f"chmod {perms} {remote_path}")
        conn.run("systemctl daemon-reload")
        conn.run("systemctl restart logrotate")
        conn.close()

        print(
            f"\nsyncdirector config installation on host [{args.installation_host}] is complete\n"
            f"run 'systemctl start syncdirector@{instance}.service' to start\n"
            f"and 'systemctl enable syncdirector@{instance}.service' to ensure it will start on boot",
            flush=True,
        )

    @staticmethod
    def get_timeout_stop_sec(syncdirector_config: Dict) -> int:
        shutdown_timeout = syncdirector_config.get(
            "shutdown_timeout", SYNC_DIRECTOR_SHUTDOWN_TIMEOUT_DEFAULT
        )
        # bool is a subclass of int, and syncdirector rejects it.
        if (
            not isinstance(shutdown_timeout, int)
            or isinstance(shutdown_timeout, bool)
            or shutdown_timeout < 1
        ):
            raise Exception(
                "shutdown_timeout is not a whole number of at least 1; "
                f"shutdown_timeout={shutdown_timeout!r}"
            )
        metrics = syncdirector_config.get("metrics", {})
        if not isinstance(metrics, dict):
            raise Exception(f"metrics is not a mapping; metrics={metrics!r}")
        linger = metrics.get("linger", SYNC_DIRECTOR_METRICS_LINGER_DEFAULT)
        if not isinstance(linger, int) or isinstance(linger, bool) or linger < 0:
            raise Exception(
                f"metrics.linger is not a whole number of at least 0; linger={linger!r}"
            )
        return shutdown_timeout + linger + STOP_TIMEOUT_MARGIN

    @staticmethod
    def get_instance_id(syncdirector_config: Dict) -> str:
        instance_id = syncdirector_config.get("instance_id")
        # syncdirector's Id pattern (syncdirector/lib/config.py); it names the pid file.
        if not isinstance(instance_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", instance_id):
            raise Exception(f"instance_id is missing or invalid; instance_id={instance_id!r}")
        return instance_id

    @staticmethod
    def load_and_hydrate_tmpl(tmpl_file_path: Path, data: Dict) -> str:
        tmpl_str = Utils.load_file(tmpl_file_path)
        tmpl = string.Template(tmpl_str)
        return tmpl.substitute(data)

    @staticmethod
    def clear_existing_configs(conn: Connection, logger: Logger, host: str) -> None:
        # DO NOT remove any .pid files if they are in this dir.
        result = conn.run(f"ls -1 {REMOTE_CONFIG_DIR}/* | grep -v '.pid'", warn=True, hide=True)
        if result is None:
            raise Exception(f"unable to get listing of [{REMOTE_CONFIG_DIR}] on installation host")

        stdout = (result.stdout or "").strip()
        # If the command exited non-zero but produced no output, treat this as "no non-pid files"
        # and proceed without raising, since there is nothing to delete.
        if not result.ok and stdout == "":
            logger.info(
                f"No non-pid config files found in [{REMOTE_CONFIG_DIR}] on installation host; "
                "skipping deletion of existing configs."
            )
            return

        if not result.ok:
            raise Exception(f"unable to get listing of [{REMOTE_CONFIG_DIR}] on installation host")
        print("deleting existing config files:")
        for line in result.stdout.splitlines():
            print(line)

        confirmation = (
            input(
                f"Running install configs with --clear-existing-configs flag. "
                f"This will clean all existing config files from the [{REMOTE_CONFIG_DIR}] "
                f"directory on host [{host}], you could suffer data loss. "
                "Do you want to continue? (yes/no): "
            )
            .lower()
            .strip()
        )
        if confirmation == "yes":
            # Delete all entries in the config dir except for any .pid files.
            # Using find avoids relying on shell glob behavior when the directory is empty.
            result = conn.run(
                f"find {REMOTE_CONFIG_DIR} -mindepth 1 -maxdepth 1 ! -name '*.pid' -exec rm -f {{}} +"
            )
            if not result.ok:
                raise Exception("deleting existing config files; " f"path={REMOTE_CONFIG_DIR}")
        else:
            logger.info(
                "Exiting installation. Not deleting existing config files from "
                f"remote dir [{REMOTE_CONFIG_DIR}]."
            )
            sys.exit(0)
