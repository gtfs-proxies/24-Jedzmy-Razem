#!/bin/sh
set -e

FEED_NAME="24-Jedzmy-Razem"
WORK_DIR="/tmp/$FEED_NAME"
API_BASE="https://jedzmyrazem.kiedyprzyjedzie.pl"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

mkdir -p "$WORK_DIR"
cd "$WORK_DIR"

echo "Fetching stops data..."
wget -q -O stops.json "$API_BASE/stops"

echo "Building GTFS from API..."
python3 "$SCRIPT_DIR/scraper.py" "$WORK_DIR"

echo "Moving GTFS files to feed directory..."
cd "$SCRIPT_DIR"
rm -rf feed/*
mv "$WORK_DIR/gtfs/"* feed/

echo "Feed downloaded successfully to feed/"
