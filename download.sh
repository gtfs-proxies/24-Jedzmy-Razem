#!/bin/sh
set -e

FEED_NAME="24-Jedzmy-Razem"
WORK_DIR="/tmp/$FEED_NAME"
# Stay below the 6 hour limit of GitHub Actions. The next run continues from the cache.
MAX_MINUTES="${MAX_MINUTES:-300}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "Building GTFS from trasownik.net..."
rm -rf "$WORK_DIR/gtfs"
python3 -u "$SCRIPT_DIR/trasownik.py" --max-minutes "$MAX_MINUTES" "$WORK_DIR"

echo "Moving GTFS files to feed directory..."
cd "$SCRIPT_DIR"
rm -rf feed/*
mv "$WORK_DIR/gtfs/"* feed/

echo "Feed downloaded successfully to feed/"
