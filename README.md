# SyncDirector Deployment

A command line program that installs [`syncdirector`](https://github.com/rchapin/syncdirector) on an instance host: Python, the `syncdirector` package, and one or more `syncdirector@<id>` `systemd` instances.

It prepares the instance host and, with `syncdirector lock-host`, its lock hosts (see [Preparing a lock host](https://github.com/rchapin/syncdirector_deploy#preparing-a-lock-host)), and only for a clean install. Validating a config, and a dry-run after deploying (see the syncdirector README's [Dry-run](https://github.com/rchapin/syncdirector#dry-run)), are left to the operator.

## Install SyncDirector Deployment

### Create a Virtual Environment
1. Ensure that there is a compatible version of Python installed. See `pyproject.toml` for details.

1. Export the path to the Python interpreter and the path to the virtenv and create and source the virtenv.
    ```bash
    export PYTHON_PATH=<path-to-your-interpreter> && export VIRT_ENV_PATH=<path-to-virt-env-parent-dir>
    ```

    ```bash
    $PYTHON_PATH -mvenv $VIRT_ENV_PATH
    . $VIRT_ENV_PATH/bin/activate
    ```

### Install from PyPi or build and install from the `.whl` file.

#### From PyPi
```bash
pip install syncdirector_deploy
```

#### Build and Install from Wheel

1.  Build
    ```bash
    pip install -r ./requirements_dev.txt && \
    rm -rf build dist && \
    python -m build && \
    twine check dist/*
    ```

1. Install the wheel file
    ```bash
    export VERSION=<version>
    ```

    ```bash
    pip install ./dist/syncdirector_deploy-$VERSION-py3-none-any.whl
    ```

1. Run `syncdirector_deploy -h` to confirm installation and to see details on how to run it.

### Distribute SSH Keys
The `syncdirector_deploy` program uses the Python [Fabric](https://www.fabfile.org/) library which depends on the Python [Paramiko](https://www.paramiko.org/) library for the core SSH protocol implementation to run commands on the remote hosts over SSH.  SSH connections are currently authenticated using passphrase-less SSH keys.

1. Distribute public SSH keys for the user under which you will run the deployment program on your localhost to the `root` user on the hosts on which you want to install `syncdirector`.

## Deploying SyncDirector to an Instance Host

This assumes that you have done [Install SyncDirector Deployment](https://github.com/rchapin/syncdirector_deploy#install-syncdirector-deployment) and [Distribute SSH Keys](https://github.com/rchapin/syncdirector_deploy#distribute-ssh-keys), and activated the virtual environment.

Each step names the required command. Run that command with `-h` and choose its options before running it.

The run user (`-u`, `syncdirector` by default) is the user the `systemd` unit runs `syncdirector` as. Every step that takes `-u` must be given the same run user. It MUST be able to do everything its jobs' commands do, such as reading all of the data to be synced. See the syncdirector README's [Writing local commands](https://github.com/rchapin/syncdirector#writing-local-commands).

1. Write a `syncdirector` config. See the annotated [example config file](https://github.com/rchapin/syncdirector/blob/main/syncdirector/resources/syncdirector.yaml).

1. If the instance host already has a Python version that `syncdirector` supports (see `requires-python` in its [pyproject.toml](https://github.com/rchapin/syncdirector/blob/main/pyproject.toml)), skip this step. Otherwise, compile and install Python on the instance host, under `/usr/local/python-<python-version>`.
    ```bash
    syncdirector_deploy python
    ```

1. Install the config, the run user, and the `systemd` and `logrotate` files (see [What is installed](https://github.com/rchapin/syncdirector_deploy#what-is-installed)). If the config has a `local` lock and the run user is not root, give the lock directory's group with `--lock-group`: it is created if it is missing, and the run user is added to it.
    ```bash
    syncdirector_deploy syncdirector configs
    ```

1. Install the `syncdirector` application into a virtual environment, from a wheel:
    ```bash
    syncdirector_deploy syncdirector install wheel
    ```

    or from a package index:
    ```bash
    syncdirector_deploy syncdirector install package-index
    ```

1. Prepare each lock host, including the instance host for a `local` lock. See [Preparing a lock host](https://github.com/rchapin/syncdirector_deploy#preparing-a-lock-host).

1. If the config has `hosts` entries, prepare SSH access to each lock host. See [Adding lock host keys](https://github.com/rchapin/syncdirector_deploy#adding-lock-host-keys).

1. Start the instance, and enable it to start on boot. `SERVICE_ID` is the `configs` step's service instance identifier, which names the `systemd` instance, `syncdirector@$SERVICE_ID`.
    ```bash
    export INSTALL_HOST=<instance-host> && export SERVICE_ID=<service-instance-identifier>
    ```

    ```bash
    ssh root@$INSTALL_HOST "systemctl start syncdirector@$SERVICE_ID.service && systemctl enable syncdirector@$SERVICE_ID.service"
    ```

One host can run several instances, each with its own config and service instance identifier.

### Adding lock host keys

`syncdirector` never adds a host key, so each lock host's key must already be in the run user's `~/.ssh/known_hosts` (see the syncdirector README's [Preparing SSH access to a lock host](https://github.com/rchapin/syncdirector#preparing-ssh-access-to-a-lock-host)). `syncdirector_deploy syncdirector ssh add-known-host-keys` scans each host from the instance host, prints its fingerprints, and asks you to confirm them before it removes the host's existing entries and writes the new ones. Before answering `yes`, compare them with the lock host's own (`ssh-keygen -lf` on its host public keys). Give each host as the `address` of its `hosts` entry, exactly as the config writes it, and the entry's `port`.

Setting up the run user's key is outside this tool. `lock-host create-lock-user --authorized-keys` adds its public key to the lock user's `authorized_keys` (see [Preparing a lock host](https://github.com/rchapin/syncdirector_deploy#preparing-a-lock-host)). Then check the login as the syncdirector README's [Preparing SSH access to a lock host](https://github.com/rchapin/syncdirector#preparing-ssh-access-to-a-lock-host) describes.

### Preparing a lock host

The lock host must meet the syncdirector README's [Lock host requirements](https://github.com/rchapin/syncdirector#lock-host-requirements). Two commands set up the users and the lock directory those requirements describe, with `-o` naming the lock host. Each idempotently creates the lock group if it is missing.

1. For remote instances, create the lock user. Give it the `user` of the instances' `hosts` entries, and the lock group. It creates the user with a login shell, which the lock scripts run through, and adds it to the group.
    ```bash
    syncdirector_deploy syncdirector lock-host create-lock-user
    ```

    - `--authorized-keys` adds each instance host run user's public key to the lock user's `authorized_keys`.
    - `--check-login` with `--check-login-private-key` then logs in as the lock user with that key, the way `syncdirector` does, from the host running `syncdirector_deploy`. The lock host's key must already be in that host's `~/.ssh/known_hosts`, under the name given to `-o`, and `--check-login-port` is the `hosts` entry's `port`. On failure it lists what to check on the lock host.

1. Create the lock directory, the parent of the lock paths. It gives the directory the lock group, the setgid bit, and no sticky bit, and makes the files already in it group-writable, as the syncdirector README's [Preparing a lock directory](https://github.com/rchapin/syncdirector#preparing-a-lock-directory) describes.
    ```bash
    syncdirector_deploy syncdirector lock-host create-lock-dir
    ```

The user setup uses `useradd` and `usermod`, so it does not work on a lock host without them, such as a stock Alpine.

### What is installed

| Path | Owner | Mode |
|---|---|---|
| `/etc/syncdirector` | `root:` | 755 |
| `/etc/syncdirector/<config>.yaml`, `/etc/syncdirector/syncdirector-<id>.env` | `root:` | 644 |
| `/etc/syncdirector/syncdirector-<instance_id>.pid`, when the config's `pid_file_dir` is absent or is `/etc/syncdirector` | run user | 644 |
| the config's `pid_file_dir`, when it is another directory | run user | 755 |
| `/var/log/syncdirector` | run user | 755 |
| `/etc/logrotate.d/syncdirector-<id>` | `root:` | 644 |
| `/etc/systemd/system/syncdirector@.service` | `root:` | 644 |
| `/etc/systemd/system/syncdirector@<id>.service.d/timeout.conf` | `root:` | 644 |

`<id>` is `--service-instance-identifier`, and `<instance_id>` is the config's `instance_id`, which `syncdirector` uses to name its pid file. `/etc/syncdirector` is root-owned so that the run user cannot change its own config or env file.

The env file sets only `SYNCDIRECTOR_CONFIG`. The unit runs `/usr/local/syncdirector/bin/syncdirector` with `KillMode=mixed` (see the syncdirector README's [Running under a service manager](https://github.com/rchapin/syncdirector#running-under-a-service-manager)). Each instance's `timeout.conf` sets `TimeoutStopSec` to the config's `shutdown_timeout` plus its `metrics.linger` plus 30, so that `systemd` does not kill `syncdirector` while it lingers. See the syncdirector [example config](https://github.com/rchapin/syncdirector/blob/main/syncdirector/resources/syncdirector.yaml) for both keys.

### Logs

An instance does not log to the journal. Its stdout and stderr go to `/var/log/syncdirector/syncdirector-<id>.log` and `/var/log/syncdirector/syncdirector-<id>.err`, which `logrotate` rotates and compresses. To search a log and its rotated copies, use `zgrep`, which reads compressed and plain files alike.

## Development

This assumes that you have done [Create a Virtual Environment](https://github.com/rchapin/syncdirector_deploy#create-a-virtual-environment) and activated it.

1. Install the dependencies:
    ```bash
    pip install -r requirements.txt -r requirements_dev.txt
    ```

1. Open the repository root in VSCode and select the virtual environment's interpreter.

1. Create `.vscode/launch.json` with one configuration per command you want to debug. `args` is the command line that follows `syncdirector_deploy`, one item per word. For example, for the `configs` step:
    ```json
    {
      "version": "0.2.0",
      "configurations": [
        {
          "name": "syncdirector configs",
          "type": "debugpy",
          "request": "launch",
          "module": "syncdirector_deploy.main",
          "cwd": "${workspaceFolder}",
          "args": [
            "syncdirector", "configs",
            "-o", "<instance-host>",
            "-p", "/usr/local/python-<python-version>/bin/python3",
            "-i", "<service-instance-identifier>",
            "-c", "<local-path-to-config>"
          ]
        }
      ]
    }
    ```

1. Select the configuration in the Run and Debug view and start it.
