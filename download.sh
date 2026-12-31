#!/bin/sh
set -e

FEED_NAME="24-Jedzmy-Razem"
WORK_DIR="/tmp/$FEED_NAME"
# Stay below the 6 hour limit of GitHub Actions. The next run continues from the cache.
MAX_MINUTES="${MAX_MINUTES:-300}"
# Update both together; the checksum is published next to the script
TRASOWNIK_VERSION="v0.3.0"
TRASOWNIK_SHA256="9ad5ebc9f9e9c0b290a25741e04a84fd17197053641f656f884e4f96969bfb4c"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$WORK_DIR" "$SCRIPT_DIR/feed"

# TRASOWNIK=path/to/trasownik.py runs a local copy instead
if [ -z "$TRASOWNIK" ]; then
    echo "Downloading trasownik-gtfs $TRASOWNIK_VERSION..."
    TRASOWNIK="$WORK_DIR/trasownik.py"
    curl --fail --silent --show-error --location --retry 3 --max-time 120 \
        "https://github.com/gtfs-proxies/trasownik-gtfs/releases/download/$TRASOWNIK_VERSION/trasownik.py" \
        -o "$TRASOWNIK"
    echo "$TRASOWNIK_SHA256  $TRASOWNIK" | sha256sum --check
fi

# These only print something and build no feed
for ARG in "$@"; do
    case "$ARG" in
        -h | --help | --version) exec python3 "$TRASOWNIK" "$ARG" ;;
    esac
done

echo "Building GTFS..."
rm -rf "$WORK_DIR/gtfs"
python3 -u "$TRASOWNIK" --max-minutes "$MAX_MINUTES" "$@" "$SCRIPT_DIR/trasownik.toml" "$WORK_DIR"

for FILE in agency stops routes trips stop_times calendar_dates feed_info; do
    if [ ! -s "$WORK_DIR/gtfs/$FILE.txt" ]; then
        echo "ERROR: $FILE.txt was not built, feed/ stays as it is" >&2
        exit 1
    fi
done

echo "Moving GTFS files to feed directory..."
cd "$SCRIPT_DIR"
rm -rf feed/*
mv "$WORK_DIR/gtfs/"* feed/

echo "Feed downloaded successfully to feed/"
