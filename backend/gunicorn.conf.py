# Gunicorn reads this file from its working directory (backend/), so it applies without a change to
# the Render start command. Flags on that command still win.
# Two workers, so one export doesn't hold up every other request. They stay the default sync
# workers, which --timeout kills when a request or a stalled client runs too long.
workers = 2
