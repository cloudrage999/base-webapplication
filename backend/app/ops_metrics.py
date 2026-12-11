"""Operational gauges that need a look at files: TLS certificate expiry and the age of the newest backup.

Both are read at scrape time (Gauge.set_function), so there is no background task. If the folder is not mounted into this
container the gauge reports -1 and the alert rules ignore it."""
from __future__ import annotations

import glob
import os
import time

from prometheus_client import Gauge

CERT_GLOB = os.getenv("OPS_CERT_GLOB", "/certs/*.crt")
BACKUP_DIR = os.getenv("OPS_BACKUP_DIR", "/backups/auto")


def cert_seconds_left() -> float:
    """Seconds until the soonest-expiring certificate in OPS_CERT_GLOB expires (negative = expired, -1 sentinel = none found)."""
    try:
        from cryptography import x509
        left = []
        for f in glob.glob(CERT_GLOB):
            with open(f, "rb") as fh:
                c = x509.load_pem_x509_certificate(fh.read())
            exp = getattr(c, "not_valid_after_utc", None) or c.not_valid_after.replace(tzinfo=__import__("datetime").timezone.utc)
            left.append(exp.timestamp() - time.time())
        return min(left) if left else -1.0
    except Exception:
        return -1.0


def backup_age_seconds() -> float:
    """Age of the newest file under OPS_BACKUP_DIR (-1 = folder missing or empty)."""
    try:
        newest = 0.0
        for root, _d, files in os.walk(BACKUP_DIR):
            for n in files:
                try:
                    newest = max(newest, os.path.getmtime(os.path.join(root, n)))
                except OSError:
                    pass
        return time.time() - newest if newest else -1.0
    except Exception:
        return -1.0


CERT_LEFT = Gauge("marketsim_tls_cert_seconds_left", "Seconds until the soonest TLS certificate expires (-1 = unknown)")
BACKUP_AGE = Gauge("marketsim_backup_age_seconds", "Age of the newest backup file (-1 = unknown)")
CERT_LEFT.set_function(cert_seconds_left)
BACKUP_AGE.set_function(backup_age_seconds)
