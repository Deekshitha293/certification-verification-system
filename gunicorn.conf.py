"""Optional: Gunicorn settings for a Linux server (python run.py is enough on a laptop).

The background worker runs inside each Gunicorn worker; jobs are claimed with a
lease in the database, so several workers never check the same batch twice.
"""

import os

bind = os.environ.get("BIND", "127.0.0.1:8000")
workers = int(os.environ.get("WEB_WORKERS", "1"))
threads = int(os.environ.get("WEB_THREADS", "8"))
timeout = 120
graceful_timeout = 30
accesslog = "-"
errorlog = "-"
forwarded_allow_ips = os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1")
