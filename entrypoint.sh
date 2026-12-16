#!/bin/sh
# The bot runs as uid 10001, not root. The /data volume was created when the bot ran as root, so the container
# starts as root only to hand /data over, then drops all privileges (setpriv is in Debian's essential util-linux).
set -e
chown -R 10001:10001 /data
exec setpriv --reuid=10001 --regid=10001 --clear-groups --no-new-privs "$@"
