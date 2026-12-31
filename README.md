# Jedźmy Razem (Myszków area)

Unofficial GTFS feed for the buses of Związek Powiatowo-Gminny „Jedźmy razem!” in Myszków, Śląskie voivodeship. It is built from the timetables at <http://jedzmyrazem.trasownik.net/>.

[Download the latest feed](https://github.com/gtfs-proxies/24-Jedzmy-Razem/releases/latest/download/24-Jedzmy-Razem.zip)

### Experimental feed with shapes from OpenStreetMap

[24-Jedzmy-Razem-osm-experimental.zip](https://github.com/gtfs-proxies/24-Jedzmy-Razem/releases/latest/download/24-Jedzmy-Razem-osm-experimental.zip) has the same trips, times and stops as the normal feed, and also route shapes along the roads of [OpenStreetMap](https://www.openstreetmap.org/copyright).

- The site does not publish the routes, only the stops. The shapes are the most likely way between them, so some take the wrong road.
- It is an experiment and may change or disappear.
- It is added to a release a few minutes after the normal feed. If it could not be built, the link above does not work until a later run adds it.
- It is built again every day. If a change in OpenStreetMap changes it, the file in the latest release is replaced. Its `feed_version` stays the same then.
- Its shapes are data from OpenStreetMap contributors under the [ODbL](https://opendatacommons.org/licenses/odbl/1-0/). The normal feed has no data from OpenStreetMap.

## How it works

[trasownik-gtfs](https://github.com/gtfs-proxies/trasownik-gtfs) reads the line, stop and trip pages and rebuilds every trip, with the settings in `trasownik.toml`. Each trip is read twice, from the stop pages and from its own page, and both must agree.

If the script finds anything it does not recognise, such as a new footnote or day type, it lists the problems and writes no feed. The last published feed then stays in place.

The site asks for 10 seconds between requests. Pages are cached, and a line is only downloaded again when the date of its timetable changes, so most runs need two requests. A run without a cache takes many hours. It stops after `MAX_MINUTES` (300 by default) and the next run continues from the cache. To avoid that, the workflow first looks for saved pages in the draft release `page-cache`.

For the experimental feed, the workflow takes the published feed and the current extract of Śląskie from [Geofabrik](https://download.geofabrik.de/europe/poland/slaskie.html). [gtfs-feed-builder](https://github.com/gtfs-proxies/gtfs-feed-builder) finds the way from stop to stop, with the settings in `feed.toml`. `compare-feeds.py` then checks that no trip has changed.

Both tools are pinned by version and checksum: the scraper in `download.sh`, the builder in the workflow. To update one, change both values.

### Corrections

The timetables ignore some of the operator's [notices](http://jedzmyrazem.trasownik.net/komunikaty.html), and the stop map has mistakes. `closed_stops` and `positions` in `trasownik.toml` correct them. They were checked against the positions of buses from 28 to 30 December 2026:

- **Plac Dworcowy in Myszków** has been closed since 14 April 2026. Trips call at 3 Maja MDK instead. Line 281 keeps it, because it is not certain where its buses stop.
- **11 Listopada I and II in Zawiercie** have not been served since 20 July 2026, because of a detour. Lines 282, 284 and 285 leave them out.
- **Łutowiec and Suliszowice Podlesie** are 1.4 km and 430 m away from where the map has them.

## Usage

Python 3.11 or newer and curl are enough.

```bash
./download.sh                                           # all lines, into feed/
./download.sh --offline                                 # cached pages only
TRASOWNIK=../trasownik-gtfs/trasownik.py ./download.sh  # with a local copy of the scraper
```

## Maintenance

- **Every summer:** update trasownik-gtfs to a version with the next school year. Some trips only run on school days. The script stops working 14 days before the last year it knows ends.
- **Corrections:** remove a stop from `closed_stops` when a notice says that it is open again. The scraper does not read the notices.
- **Unknown wording:** add new day types and footnotes to `trasownik.toml`. The README of trasownik-gtfs explains the values.

## Limitations

- Changes made on the site without a new timetable date are not noticed.
- Where the site does not say which of several poles a bus uses, the feed uses one of them.
- There are no fares. Only the experimental feed has route shapes.
