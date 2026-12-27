# This software is released under the Revised BSD License.
# See LICENSE for details
#
# Copyright (c) 2025, Ryan Chapin, https//:www.ryanchapin.com
# All rights reserved.

REMOTE_CONFIG_DIR = "/etc/syncdirector"
REMOTE_LOG_DIR = "/var/log/syncdirector"
REMOTE_SYNC_DIRECTOR_RUN_USER = "syncdirector"
REMOTE_VIRT_ENV_DIR = "/usr/local/syncdirector"

# syncdirector's default for shutdown_timeout (AppConfig in syncdirector/lib/config.py).
SYNC_DIRECTOR_SHUTDOWN_TIMEOUT_DEFAULT = 60
# syncdirector's default for metrics.linger (MetricsConfig in syncdirector/lib/config.py).
SYNC_DIRECTOR_METRICS_LINGER_DEFAULT = 30
# Added to the shutdown timeout and the linger so that systemd does not kill syncdirector while it
# is still exiting; 30 gives the 120s the syncdirector README uses as its example.
STOP_TIMEOUT_MARGIN = 30
