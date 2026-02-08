#!/usr/bin/env python3
"""
Scraper for Jedźmy Razem (Myszków) KiedyPrzyjedzie.pl API
Converts timetable API data into static GTFS feed.
"""

import json
import csv
import sys
import os
import time
import hashlib
from pathlib import Path
from collections import defaultdict
from datetime import date, timedelta
from urllib.request import urlopen
from urllib.error import URLError

API_BASE = "https://jedzmyrazem.kiedyprzyjedzie.pl"
MAX_STOPS_TO_QUERY = None  # Query all stops (set to number to limit)
MAX_TRIPS_PER_STOP = 100  # Limit trips per stop
STOP_RATE_LIMIT = 0.2  # Seconds between stop queries
TRIP_RATE_LIMIT = 0.05  # Seconds between trip queries
CACHE_TTL_SECONDS = 24 * 60 * 60  # Cache API responses for 24 hours


def cache_file_path(cache_dir, url):
    """Build a stable cache path for a URL."""
    url_hash = hashlib.sha256(url.encode('utf-8')).hexdigest()
    return cache_dir / f"{url_hash}.json"


def fetch_json(url, max_retries=3, cache_dir=None, use_cache=True):
    """Fetch JSON from URL with retry logic and optional caching. Returns (data, is_cache_hit)."""
    cache_path = None
    if cache_dir and use_cache:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path = cache_file_path(cache_dir, url)
        if cache_path.exists():
            age_seconds = time.time() - cache_path.stat().st_mtime
            if age_seconds <= CACHE_TTL_SECONDS:
                try:
                    with open(cache_path, 'r', encoding='utf-8') as f:
                        return json.load(f), True
                except (OSError, json.JSONDecodeError):
                    pass

    for attempt in range(max_retries):
        try:
            with urlopen(url, timeout=30) as response:
                payload = response.read().decode('utf-8')
                data = json.loads(payload)
                if cache_path:
                    try:
                        with open(cache_path, 'w', encoding='utf-8') as f:
                            f.write(payload)
                    except OSError:
                        pass
                return data, False
        except (URLError, TimeoutError) as e:
            if attempt < max_retries - 1:
                print(f"  Retry {attempt + 1}/{max_retries} after error: {e}")
                time.sleep(2)
            else:
                raise
    return None, False


def load_stops(work_dir):
    """Load stops from stops.json."""
    stops_file = Path(work_dir) / "stops.json"
    with open(stops_file, 'r', encoding='utf-8') as f:
        data = json.load(f)
    
    stops = {}
    for stop_array in data['stops']:
        stop_id = stop_array[0]
        stops[stop_id] = {
            'stop_id': stop_id,
            'stop_name': stop_array[2],
            'stop_lat': stop_array[4] / 1000000,  # Coordinates are in microdegrees
            'stop_lon': stop_array[3] / 1000000,
            'location_type': '1' if stop_array[6] == 1 else '',  # Station flag
            'wheelchair_boarding': ''
        }
    
    return stops


def fetch_timetables_and_trips(stops, cache_dir=None, use_cache=True, query_date=None):
    """Fetch timetable data and trip information from stops."""
    routes = {}
    trips = {}
    trip_stop_times = {}
    cache_hits = 0
    cache_misses = 0
    
    if query_date is None:
        today = date.today()
        query_date = today.strftime('%Y-%m-%d')
    
    stop_ids = list(stops.keys())
    if MAX_STOPS_TO_QUERY:
        stop_ids = stop_ids[:MAX_STOPS_TO_QUERY]
    
    print(f"Fetching timetables from {len(stop_ids)} stops...")
    
    trip_ids_seen = set()
    
    for i, stop_id in enumerate(stop_ids, 1):
        if i % 50 == 0:
            print(f"  Processed {i}/{len(stop_ids)} stops, found {len(trip_ids_seen)} trips, {len(routes)} routes...")
        
        try:
            # Fetch timetable for this stop (all lines with "NA")
            url = f"{API_BASE}/api/timetable/{stop_id}/NA?date={query_date}"
            data, timetable_cached = fetch_json(url, cache_dir=cache_dir, use_cache=use_cache)
            
            if timetable_cached:
                cache_hits += 1
            else:
                cache_misses += 1
            
            if not data or 'departures' not in data:
                continue
            
            # Extract route info
            main_direction = data.get('main_direction', {}).get('name', '')
            
            # Process each departure to collect trip IDs
            for departure in data['departures'][:MAX_TRIPS_PER_STOP]:
                line = departure.get('line', '')
                trip_id = departure.get('trip_id')
                
                if not trip_id or trip_id in trip_ids_seen:
                    continue
                
                trip_ids_seen.add(trip_id)
                
                # Add route if new
                if line and line not in routes:
                    routes[line] = {
                        'route_id': line,
                        'route_short_name': line,
                        'route_long_name': f"Linia {line}",
                        'route_type': '3',  # Bus
                        'agency_id': 'JR'
                    }
                
                # Fetch full trip data
                stop_index = departure.get('index', 0)
                try:
                    trip_url = f"{API_BASE}/api/trip/{trip_id}/{stop_index}"
                    trip_data, trip_cached = fetch_json(trip_url, cache_dir=cache_dir, use_cache=use_cache)
                    
                    if trip_cached:
                        cache_hits += 1
                    else:
                        cache_misses += 1
                    
                    if trip_data and 'times' in trip_data:
                        times = trip_data['times']
                        if times:
                            # Store trip
                            trips[trip_id] = {
                                'route_id': line,
                                'service_id': 'DAILY',
                                'trip_id': str(trip_id),
                                'trip_headsign': times[-1]['stop_name'] if times else main_direction,
                                'direction_id': '0'
                            }
                            
                            # Store stop times
                            trip_stop_times[trip_id] = []
                            for stop_time in times:
                                trip_stop_times[trip_id].append({
                                    'trip_id': str(trip_id),
                                    'arrival_time': stop_time['departure_time'] + ':00',
                                    'departure_time': stop_time['departure_time'] + ':00',
                                    'stop_id': stop_time['place_id'],
                                    'stop_sequence': str(stop_time['index'])
                                })
                    
                    if not trip_cached:
                        time.sleep(TRIP_RATE_LIMIT)  # Rate limiting for trip queries
                    
                except Exception as e:
                    print(f"  Error fetching trip {trip_id}: {e}")
                    continue
            
            if not timetable_cached:
                time.sleep(STOP_RATE_LIMIT)  # Rate limiting between stops
            
        except Exception as e:
            print(f"  Error fetching timetable for {stop_id}: {e}")
            continue
    
    total_requests = cache_hits + cache_misses
    cache_pct = round(100 * cache_hits / total_requests) if total_requests > 0 else 0
    print(f"Cache: {cache_hits}/{total_requests} hits ({cache_pct}%)")
    print(f"Discovered {len(routes)} routes, {len(trips)} trips with {sum(len(st) for st in trip_stop_times.values())} stop times")
    return routes, trips, trip_stop_times


def write_gtfs(work_dir, stops, routes, trips, trip_stop_times):
    """Write GTFS files."""
    gtfs_dir = Path(work_dir) / "gtfs"
    gtfs_dir.mkdir(exist_ok=True)
    
    # agency.txt
    with open(gtfs_dir / "agency.txt", 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=['agency_id', 'agency_name', 'agency_url', 'agency_timezone', 'agency_lang'])
        writer.writeheader()
        writer.writerow({
            'agency_id': 'JR',
            'agency_name': 'Jedźmy Razem',
            'agency_url': 'https://jedzmyrazem.kiedyprzyjedzie.pl',
            'agency_timezone': 'Europe/Warsaw',
            'agency_lang': 'pl'
        })
    
    # stops.txt
    with open(gtfs_dir / "stops.txt", 'w', newline='', encoding='utf-8-sig') as f:
        fieldnames = ['stop_id', 'stop_name', 'stop_lat', 'stop_lon', 'location_type', 'wheelchair_boarding']
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for stop in sorted(stops.values(), key=lambda x: x['stop_id']):
            writer.writerow(stop)
    
    # routes.txt
    with open(gtfs_dir / "routes.txt", 'w', newline='', encoding='utf-8-sig') as f:
        fieldnames = ['route_id', 'agency_id', 'route_short_name', 'route_long_name', 'route_type']
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for route in sorted(routes.values(), key=lambda x: x['route_id']):
            writer.writerow(route)
    
    # calendar.txt - Create a service covering next 90 days
    today = date.today()
    end_date = today + timedelta(days=90)
    
    with open(gtfs_dir / "calendar.txt", 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=['service_id', 'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday', 'start_date', 'end_date'])
        writer.writeheader()
        writer.writerow({
            'service_id': 'DAILY',
            'monday': '1',
            'tuesday': '1',
            'wednesday': '1',
            'thursday': '1',
            'friday': '1',
            'saturday': '1',
            'sunday': '1',
            'start_date': today.strftime('%Y%m%d'),
            'end_date': end_date.strftime('%Y%m%d')
        })
    
    # feed_info.txt
    with open(gtfs_dir / "feed_info.txt", 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=['feed_publisher_name', 'feed_publisher_url', 'feed_lang', 'feed_version'])
        writer.writeheader()
        writer.writerow({
            'feed_publisher_name': 'GTFS Proxies (unofficial)',
            'feed_publisher_url': 'https://github.com/gtfs-proxies/gtfs-proxies-org',
            'feed_lang': 'pl',
            'feed_version': today.strftime('%Y%m%d')
        })
    
    # trips.txt
    with open(gtfs_dir / "trips.txt", 'w', newline='', encoding='utf-8-sig') as f:
        fieldnames = ['route_id', 'service_id', 'trip_id', 'trip_headsign', 'direction_id']
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for trip in sorted(trips.values(), key=lambda x: x['trip_id']):
            writer.writerow(trip)
    
    # stop_times.txt
    with open(gtfs_dir / "stop_times.txt", 'w', newline='', encoding='utf-8-sig') as f:
        fieldnames = ['trip_id', 'arrival_time', 'departure_time', 'stop_id', 'stop_sequence']
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for trip_id in sorted(trip_stop_times.keys(), key=lambda x: int(x) if str(x).isdigit() else 0):
            for stop_time in trip_stop_times[trip_id]:
                writer.writerow(stop_time)
    
    print(f"GTFS files written to {gtfs_dir}")
    print(f"  Stops: {len(stops)}")
    print(f"  Routes: {len(routes)}")
    print(f"  Trips: {len(trips)}")
    print(f"  Stop times: {sum(len(st) for st in trip_stop_times.values())}")


def parse_args(argv):
    """Parse CLI args and return (work_dir, use_cache, days_ahead, explicit_date)."""
    work_dir = None
    use_cache = True
    days_ahead = 0
    explicit_date = None
    for arg in argv:
        if arg == "--no-cache":
            use_cache = False
        elif arg.startswith("--days-ahead="):
            value = arg.split("=", 1)[1]
            try:
                days_ahead = int(value)
            except ValueError:
                print("Usage: scraper.py [--no-cache] [--days-ahead=N] [--date=YYYY-MM-DD] <work_dir>")
                sys.exit(1)
        elif arg.startswith("--date="):
            explicit_date = arg.split("=", 1)[1]
        elif arg.startswith("-"):
            print("Usage: scraper.py [--no-cache] [--days-ahead=N] [--date=YYYY-MM-DD] <work_dir>")
            sys.exit(1)
        else:
            work_dir = arg

    if not work_dir:
        print("Usage: scraper.py [--no-cache] [--days-ahead=N] [--date=YYYY-MM-DD] <work_dir>")
        sys.exit(1)

    return work_dir, use_cache, days_ahead, explicit_date


def main():
    work_dir, use_cache, days_ahead, explicit_date = parse_args(sys.argv[1:])
    cache_dir = Path(work_dir) / "cache"

    if explicit_date:
        query_date = explicit_date
    else:
        query_date = (date.today() + timedelta(days=days_ahead)).strftime('%Y-%m-%d')
    
    print("Loading stops...")
    stops = load_stops(work_dir)
    print(f"Loaded {len(stops)} stops")
    
    print("Fetching timetables and trip data...")
    routes, trips, trip_stop_times = fetch_timetables_and_trips(
        stops,
        cache_dir=cache_dir,
        use_cache=use_cache,
        query_date=query_date,
    )
    
    print("Writing GTFS files...")
    write_gtfs(work_dir, stops, routes, trips, trip_stop_times)
    
    print("Done!")


if __name__ == '__main__':
    main()
