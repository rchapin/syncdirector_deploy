# SyncDirector Deployment

A command line program that installs [`syncdirector`](https://github.com/rchapin/syncdirector) on an instance host: Python, the `syncdirector` package, and one or more `syncdirector@<id>` `systemd` instances.

It prepares only the instance host, and only for a clean install. Lock hosts, and the lock directories on the instance host, are prepared as the syncdirector README's [Lock host requirements](https://github.com/rchapin/syncdirector#lock-host-requirements) describes. Validating a config, and a dry-run after deploying (see the syncdirector README's [Dry-run](https://github.com/rchapin/syncdirector#dry-run)), are left to the operator.

## Install SyncDirector Deployment

### Create a Virtual Environment
1. Ensure that there is a compatible version of Python installed. See `pyproject.toml` for details.

1. Export the path to the Python interpreter and the path to the virtenv and create and source the virtenv.
    ```
    export PYTHON_PATH=<path-to-your-interpreter> && export VIRT_ENV_PATH=<path-to-virt-env-parent-dir>
    ```

    ```
    $PYTHON_PATH -mvenv $VIRT_ENV_PATH
    . $VIRT_ENV_PATH/bin/activate
    ```

### Install from PyPi or build and install from the `.whl` file.

#### From PyPi
```
pip install syncdirector_deploy
```

#### Build and Install from Wheel

1.  Build
    ```
    pip install -r ./requirements_dev.txt && \
    python -m build && \
    twine check dist/*
    ```

1. Install the wheel file
    ```
    export VERSION=<version>
    ```

    ```
    pip install ./dist/syncdirector_deploy-$VERSION-py3-none-any.whl
    ```

1. Run `syncdirector_deploy -h` to confirm installation and to see details on how to run it.

### Distribute SSH Keys
The `syncdirector_deploy` program uses the Python [Fabric](https://www.fabfile.org/) library which depends on the Python [Paramiko](https://www.paramiko.org/) library for the core SSH protocol implementation to run commands on the remote hosts over SSH.  SSH connections are currently authenticated using passphrase-less SSH keys.

1. Distribute public SSH keys for the user under which you will run the deployment program on your localhost to the `root` user on the hosts on which you want to install `syncdirector`.

## Deploying SyncDirector to an Instance Host

This assumes that you have done [Install SyncDirector Deployment](#install-syncdirector-deployment) and [Distribute SSH Keys](#distribute-ssh-keys), and activated the virtual environment. Each command's `-h` lists all of its options.

The user under which `syncdirector` runs, `syncdirector` by default, MUST be able to do everything its jobs' commands do, such as reading all of the data to be synced. See the syncdirector README's [Writing local commands](https://github.com/rchapin/syncdirector#writing-local-commands).

1. Write a `syncdirector` config. See the annotated [example config file](https://github.com/rchapin/syncdirector/blob/main/syncdirector/resources/syncdirector.yaml).

1. Export the values used by the following steps. `SERVICE_ID` names the `systemd` instance, `syncdirector@$SERVICE_ID`. One host can run several, each with its own config. `PYTHON_BIN` is the Python interpreter on the instance host: one already installed there, or `/usr/local/python-<python-version>/bin/python3` if the next step installs it.
    ```
    export INSTALL_HOST=<instance-host> && export SERVICE_ID=<service-instance-identifier> && export CONFIG_PATH=<local-path-to-config> && export PYTHON_BIN=<instance-host-python-path>
    ```

1. If the instance host already has a Python version that `syncdirector` supports (see `requires-python` in its [pyproject.toml](https://github.com/rchapin/syncdirector/blob/main/pyproject.toml)), skip this step. Otherwise, compile and install Python on the instance host, under `/usr/local/python-$PYTHON_VERSION`:
    ```
    export PYTHON_URL=<python-source-tarball-url> && export PYTHON_MD5=<python-source-tarball-md5sum> && export PYTHON_VERSION=<python-version>
    ```

    ```
    syncdirector_deploy python -o $INSTALL_HOST -u $PYTHON_URL -m $PYTHON_MD5
    ```

1. Install the config, the run user, and the `systemd` and `logrotate` files (see [What is installed](#what-is-installed)). `--clear-existing-configs` (`-k`) first removes everything in `/etc/syncdirector` except `*.pid` files.
    ```
    syncdirector_deploy syncdirector configs -o $INSTALL_HOST -p $PYTHON_BIN -i $SERVICE_ID -c $CONFIG_PATH
    ```

1. Install the `syncdirector` application into a virtual environment at `/usr/local/syncdirector`, from a wheel:
    ```
    export WHL_PATH=<local-path-to-syncdirector-wheel>
    ```

    ```
    syncdirector_deploy syncdirector install wheel -o $INSTALL_HOST -p $PYTHON_BIN -w $WHL_PATH
    ```

    or from a package index (`-h` lists the index URL, credentials, and version options):
    ```
    syncdirector_deploy syncdirector install package-index -o $INSTALL_HOST -p $PYTHON_BIN
    ```

1. If the config has `hosts` entries, prepare SSH access to each lock host. See [Adding lock host keys](#adding-lock-host-keys).

1. Start the instance, and enable it to start on boot:
    ```
    ssh root@$INSTALL_HOST "systemctl start syncdirector@$SERVICE_ID.service && systemctl enable syncdirector@$SERVICE_ID.service"
    ```

### Adding lock host keys

`syncdirector` never adds a host key, so each lock host's key must already be in the service user's `~/.ssh/known_hosts` (see the syncdirector README's [Preparing SSH access to a lock host](https://github.com/rchapin/syncdirector#preparing-ssh-access-to-a-lock-host)). `ssh add-known-host-keys` scans each host from the instance host, prints its fingerprints, and asks you to confirm them before it removes the host's existing entries and writes the new ones. Before answering `yes`, compare them with the lock host's own (`ssh-keygen -lf` on its host public keys).

This assumes the values exported in [Deploying SyncDirector to an Instance Host](#deploying-syncdirector-to-an-instance-host). Give each host as the `address` of its `hosts` entry, exactly as the config writes it, and the entry's `port`:

```
export LOCK_ADDRESSES=<space-separated-hosts-entry-addresses> && export LOCK_PORT=<hosts-entry-port>
```

```
syncdirector_deploy syncdirector ssh add-known-host-keys -o $INSTALL_HOST -g $LOCK_ADDRESSES -r $LOCK_PORT -t all
```

Setting up the service user's key and the lock host's `authorized_keys` is outside this tool. Then check the login as the syncdirector README's [Preparing SSH access to a lock host](https://github.com/rchapin/syncdirector#preparing-ssh-access-to-a-lock-host) describes.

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

This assumes that you have done [Create a Virtual Environment](#create-a-virtual-environment) and activated it.

1. Install the dependencies:
    ```
    pip install -r requirements.txt -r requirements_dev.txt
    ```

1. Open the repository root in VSCode and select the virtual environment's interpreter.

1. Create `.vscode/launch.json` with one configuration per command you want to debug. `args` is the command line that follows `syncdirector_deploy` in [Deploying SyncDirector to an Instance Host](#deploying-syncdirector-to-an-instance-host), one item per word, with the exported values written in. For example, for the `configs` step:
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
