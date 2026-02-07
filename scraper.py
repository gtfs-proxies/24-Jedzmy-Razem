#!/usr/bin/env python3
"""
Scraper for Jedźmy Razem (Myszków) KiedyPrzyjedzie.pl API
Converts live API data into static GTFS feed.
"""

import json
import csv
import sys
import os
import time
from pathlib import Path
from collections import defaultdict
from datetime import date, timedelta
from urllib.request import urlopen
from urllib.error import URLError

API_BASE = "https://jedzmyrazem.kiedyprzyjedzie.pl"
MAX_STOPS_TO_QUERY = 50  # Limit to avoid overwhelming the API


def fetch_json(url, max_retries=3):
    """Fetch JSON from URL with retry logic."""
    for attempt in range(max_retries):
        try:
            with urlopen(url, timeout=30) as response:
                return json.loads(response.read().decode('utf-8'))
        except (URLError, TimeoutError) as e:
            if attempt < max_retries - 1:
                print(f"  Retry {attempt + 1}/{max_retries} after error: {e}")
                time.sleep(2)
            else:
                raise
    return None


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


def fetch_directions_and_routes(stops):
    """Fetch route/direction data from a sample of stops."""
    routes = {}
    directions = {}
    
    print(f"Sampling {min(MAX_STOPS_TO_QUERY, len(stops))} stops for route discovery...")
    
    stop_ids = list(stops.keys())[:MAX_STOPS_TO_QUERY]
    
    for i, stop_id in enumerate(stop_ids, 1):
        if i % 10 == 0:
            print(f"  Processed {i}/{len(stop_ids)} stops...")
        
        try:
            url = f"{API_BASE}/api/departures/{stop_id}"
            data = fetch_json(url)
            
            if not data:
                continue
            
            # Extract routes from departures
            for departure in data.get('rows', []):
                line_name = departure.get('line_name')
                vehicle_type = departure.get('vehicle_type', 0)
                direction_id = str(departure.get('direction_id', ''))
                
                if line_name and line_name not in routes:
                    routes[line_name] = {
                        'route_id': line_name,
                        'route_short_name': line_name,
                        'route_long_name': f"Linia {line_name}",
                        'route_type': str(vehicle_type_to_gtfs(vehicle_type)),
                        'agency_id': 'JR'
                    }
                
                # Store direction info
                if direction_id and direction_id not in directions:
                    direction_name = data['directions'].get(direction_id, '')
                    if direction_name:
                        directions[direction_id] = {
                            'line_name': line_name,
                            'headsign': direction_name
                        }
            
            time.sleep(0.1)  # Rate limiting
            
        except Exception as e:
            print(f"  Error fetching {stop_id}: {e}")
            continue
    
    print(f"Discovered {len(routes)} routes and {len(directions)} directions")
    return routes, directions


def vehicle_type_to_gtfs(vehicle_type):
    """Convert KiedyPrzyjedzie vehicle type to GTFS route_type."""
    type_map = {
        0: 3,   # bus
        1: 3,   # electric bus (still bus in GTFS)
        2: 11,  # trolleybus
        3: 3,   # minibus
        4: 0,   # tram
        5: 4,   # ferry
        7: 2,   # train
    }
    return type_map.get(vehicle_type, 3)


def write_gtfs(work_dir, stops, routes):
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
    
    # trips.txt and stop_times.txt - Empty stubs
    # (Real-time only API, no static schedules available)
    with open(gtfs_dir / "trips.txt", 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=['route_id', 'service_id', 'trip_id', 'trip_headsign', 'direction_id'])
        writer.writeheader()
    
    with open(gtfs_dir / "stop_times.txt", 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=['trip_id', 'arrival_time', 'departure_time', 'stop_id', 'stop_sequence'])
        writer.writeheader()
    
    print(f"GTFS files written to {gtfs_dir}")


def main():
    if len(sys.argv) < 2:
        print("Usage: scraper.py <work_dir>")
        sys.exit(1)
    
    work_dir = sys.argv[1]
    
    print("Loading stops...")
    stops = load_stops(work_dir)
    print(f"Loaded {len(stops)} stops")
    
    print("Fetching route information...")
    routes, directions = fetch_directions_and_routes(stops)
    
    print("Writing GTFS files...")
    write_gtfs(work_dir, stops, routes)
    
    print("Done!")


if __name__ == '__main__':
    main()
