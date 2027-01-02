# Gunicorn reads this file from its working directory (backend/), so it applies without a change to
# the Render start command. Flags on that command still win.
# Threads keep one slow export from blocking every other request (see MAX_CONCURRENT_REQUESTS).
worker_class = "gthread"
threads = 4
