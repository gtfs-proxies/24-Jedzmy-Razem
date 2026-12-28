# Jedźmy Razem (Myszków area)

Unofficial GTFS feed for the buses of Związek Powiatowo-Gminny „Jedźmy razem!” in Myszków, Śląskie voivodeship. It is built from the timetables at <http://jedzmyrazem.trasownik.net/>.

## How it works

`trasownik.py` reads the line, stop and trip pages and rebuilds every trip. Each trip is read twice, from the stop pages and from its own page, and both must agree.

If the script finds anything it does not recognise, such as a new footnote or day type, it lists the problems and writes no feed. The last published feed then stays in place.

The site asks for 10 seconds between requests. Pages are cached, and a line is only downloaded again when the date of its timetable changes, so most runs need two requests. A run without a cache takes many hours. It stops after `MAX_MINUTES` (300 by default) and the next run continues from the cache. To avoid that, the workflow first looks for saved pages in the draft release `page-cache`.

## Usage

Python 3 is enough, there are no other dependencies.

```bash
./download.sh                                    # all lines, into feed/
python3 trasownik.py --lines 1,4 /tmp/test       # some lines, into /tmp/test/gtfs
python3 trasownik.py --offline /tmp/test         # cached pages only
```

## Maintenance

- **Every summer:** update `SCHOOL_BREAKS` and `SUMMER_BREAK` for the next school year, and move `SCHOOL_CALENDAR_START` and `SCHOOL_CALENDAR_END` in `trasownik.py`. Some trips only run on school days. The script stops working 14 days before the calendar ends.
- **Unknown wording:** add new day types to `DAY_TYPES`, and new footnotes to `INFO_NOTE` or `parse_note`.

## Limitations

- Changes made on the site without a new timetable date are not noticed.
- Where the site does not say which of several poles a bus uses, the feed uses one of them.
- There are no route shapes or fares.
