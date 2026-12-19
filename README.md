# PiSky

**See which satellites your Raspberry Pi uses for a fix and which clock it trusts for time.**

PiSky is a self-hosted dashboard for **gpsd** and **Chrony**. Follow live GNSS signals, look up through a 360° sky map, and check whether your Pi is synchronized to PPS or a network time server. All three views run locally.

[Install](#install-on-raspberry-pi-os-or-ubuntu) · [Explore the sky](#ground-observer) · [Check the clock](#chrony) · [Configure](#configuration) · [Troubleshoot](#troubleshooting)

![PiSky GPS dashboard showing 17 of 22 satellites in a 3D fix, with a sky plot and a view of the geometry](docs/screenshots/gps.png)

*Screenshots show the PiSky interface with simulated receiver and timing data. Select an image to view it at full size.*

## Reading the GPS view

In the example above, the receiver reports **22 satellites** and uses **17**. The filled markers on the left identify those 17 satellites. The rays on the right show how widely their directions are spread across the sky.

| Display | What to look for |
| --- | --- |
| **Satellite sky** | North is up. The rim is the horizon, the rings mark 30° and 60° of elevation, and the center is directly overhead. Shape and color identify each satellite system. |
| **Fix geometry** | A broad spread generally gives better geometry. Each ray represents a direction from the receiver. All rays have equal length. |
| **Position and horizontal DOP** | Lower values mean the geometry contributes less uncertainty to the position or horizontal fix. Both values are unitless. |
| **Satellites** | Compare azimuth, elevation and the strongest reported C/N₀ for each satellite. A satellite without a valid direction can still appear in the table. |

### Ground observer

Imagine standing at the antenna and looking straight up. **East is on your left** in this view. Use the stars to orient yourself, then compare the satellite markers with the parts of the sky your antenna can see.

<p align="center">
  <a href="docs/screenshots/observer.png"><img src="docs/screenshots/observer.png" width="650" alt="Ground observer panorama with the zenith at center, satellite markers, Polaris, Cygnus and the Big Dipper"></a>
</p>

<details>
<summary>How the offline star chart works</summary>

PiSky uses the selected receiver’s position and UTC time. It labels the fallback when it uses the browser clock. Expand **Stars and constellations in view** below the plot for a list of visible objects.

The chart uses rounded J2000 coordinates and approximate mean sidereal time. It shows the geometric sky even in daylight and omits precession, atmospheric refraction, weather and local obstructions.

References include the [Bright Star Catalog](https://catalog.data.gov/dataset/bright-star-catalog) and the [US Naval Observatory’s sidereal time guide](https://aa.usno.navy.mil/faq/GAST).

</details>

### Chrony

Open **Chrony** or bookmark the dashboard URL with `#chrony` appended. Start with **Selected source**. In this example, PPS disciplines the clock while GPS supplies a separate reference that is marked unselectable.

![Chrony showing a synchronized stratum 1 clock, selected PPS source, reach history, offsets and tracking details](docs/screenshots/chrony.png)

- **Source selection** follows the `*` in `chronyc sources`. PiSky sorts rows by estimated error, smallest first. The selected row can appear anywhere in the table.
- **Reach** records the last eight polls in octal. `377` means eight successful replies. The newest result is on the right.
- **Unselectable** identifies a source PiSky recognizes as configured with `noselect`. For **Unusable**, check the source’s reach and last sample before drawing conclusions.
- **Names** come from the Pi’s resolver, including local hosts entries. Addresses can appear while lookups are pending or unavailable. Reference clocks keep labels such as GPS and PPS.

### History

The History tab shows what the clock, the satellites and the position did over time. Buttons switch the period, from 2 hours through 24 hours, 7 days and 1 year up to 10 years. A period appears once PiSky has stored more history than the period before it shows. Periods longer than `HISTORY_DAYS` are drawn from the long-term averages, and none is offered beyond `HISTORY_LONG_DAYS`.

![History tab showing records, a timeline of the clock source and position fix over seven days, and the clock correction chart](docs/screenshots/history.png)

- **Records** lists the most satellites used, the best position DOP, the strongest signal, and the longest unbroken 3D fix and synchronized clock.
- **Fix and clock timeline** shows when the fix changed between none, 2D and 3D, and when Chrony changed its selected source or lost synchronization, with the share of time in each state. Time when the collector was not running is marked as not recorded.
- **Clock quality** charts Chrony's clock correction, RMS offset, frequency error and skew. A gap in a line means the clock was not synchronized or the collector was not running.
- **Satellites and geometry** charts the satellites used in the fix by system against all satellites in view, and the position and horizontal DOP.
- **Time sources** compares each Chrony source: mean offset, offset range, error and reach, with a small trend of the offset.
- **Sky coverage** maps average signal strength by direction, in cells of 10° of azimuth by 5° of elevation. Directions that stay empty after a few days are blocked by buildings, trees or the antenna's surroundings.
- **Satellite tracks** draws each satellite's path across the sky over the last 24 hours, and a table lists when each satellite was first and last seen, its peak signal and its time in the fix.
- **Position scatter** shows how far fixes fall from their average, with the distances that contain half and 95% of them. It is meant for a fixed antenna and starts again if the antenna moves more than 200 m.

![Sky coverage by direction, satellite tracks over 24 hours and the scatter of position fixes around their average](docs/screenshots/history-sky.png)

The collector samples every five seconds, averages the samples and writes them once a minute, so an SD card sees one small write a minute. See [History settings](#history-settings) for retention and the database.

## Install on Raspberry Pi OS or Ubuntu

Start with a working **gpsd** receiver on `127.0.0.1:2947`, Python 3, systemd and one supported web server. Run `gpspipe -w` if available and look for `SKY` and `TPV` reports. Press Ctrl+C to exit. Chrony is optional. GPS monitoring works independently, and the **Chrony** tab and the clock parts of the **History** tab appear only when `chronyc` is installed. PiSky checks each time its service starts, so run `sudo systemctl restart pi-sky` after installing or removing Chrony.

> [!IMPORTANT]
> Anyone who can reach the dashboard or its `state.json` endpoint can read receiver coordinates and time-source addresses. Keep both on a trusted network or protect them with access controls.

### 1. Get PiSky

Use an account with repository access. If your Pi already serves a website, keep its current web server.

```bash
sudo apt update
sudo apt install git python3
git clone https://github.com/StealthCat/PiSky.git
cd PiSky
```

### 2. Choose one installation

| Host | Command | Open on the Pi’s hostname or IP |
| --- | --- | --- |
| Dedicated nginx host | `sudo ./install.sh --server nginx` | `/` |
| Existing nginx site | `sudo ./install.sh --server nginx --path /pisky` | `/pisky/` after the step below |
| lighttpd, including PiAware | `sudo ./install.sh --server lighttpd` | `/pisky/` |
| Apache | `sudo ./install.sh --server apache2` | `/pisky/` |

**Dedicated host** — Install nginx first with `sudo apt install nginx`. This mode makes PiSky the default HTTP site on port 80 for IPv4 and IPv6 and disables the packaged nginx welcome-site symlink.

**Existing nginx site** — Add this line once inside the intended `server { }` block, then run `sudo nginx -t && sudo systemctl reload nginx`.

```nginx
include snippets/pi-sky.conf;
```

**lighttpd and Apache** — The installer uses Debian’s `conf-available` and `conf-enabled` layout, checks the configuration, then restarts lighttpd or reloads Apache. Add `--path /another/path` to choose a different location.

### 3. Verify the installation

Open the path above in a browser, for example `http://your-pi.local/pisky/`. Check for **Receiving sky reports**. If you use Chrony, compare the selected source with the starred row from `chronyc sources -v`.

## Configuration

The receiver selector lists all reported devices by default. To pin one receiver or adjust how long satellites remain listed between split reports, edit `/etc/default/pi-sky` with `sudoedit`. The installer creates this file from [deploy/pi-sky.default](deploy/pi-sky.default) with every setting commented out, and later runs leave your edits alone. Uncomment only the settings you need.

```ini
# Use the exact device path reported by gpsd
GPSD_DEVICE=/dev/ttyAMA0

# Seconds to retain individual satellites between partial SKY reports
SATELLITE_HOLD=30
```

A `SATELLITE_HOLD` value that is not a number of seconds, zero or more, is ignored with a note in the service log, and the 30-second default applies.

Run `sudo systemctl restart pi-sky` after editing. A report of zero visible satellites clears the list immediately. Whole SKY and TPV reports expire independently after 20 seconds.

### History settings

History is on by default and needs no setup. It is kept in a SQLite file at `/var/lib/pi-sky/history.db`, whose size depends on retention and the number of sources. Change it in `/etc/default/pi-sky`:

```sh
# Keep clock readings, satellite and source averages, timeline, sky coverage
# and position scatter for at least one day.
HISTORY_DAYS=7

# Days of long-term averages: hourly for the clock, daily for the rest. Zero keeps none.
# Raise it for the periods beyond 1 year, up to 3650 for 10 years.
HISTORY_LONG_DAYS=365

# Where history is stored. Leave unset for the SQLite file. Use "off" to keep no history.
HISTORY_DATABASE=mysql://pisky:password@db.example.lan/pisky
```

The two-hour view uses one-minute averages for the clock, satellites, DOP and time sources. Hover a chart or timeline to compare the same time across plots. Times mark the start of each bucket. Older satellite and source values use five-minute averages. Existing five-minute data stays sparse until two hours of new readings accumulate.

A failed Chrony query appears as “Not recorded”. A successful report of lost synchronization appears as “Not synchronized”. The longest runs use the recorded timeline, so short collector restarts with the same state preserve continuity. Gaps break a run. A switch between synchronized sources keeps the clock run going.

#### Switching between SQLite and MySQL

The quickest way to change where history is kept is the menu:

```bash
sudo ./install.sh --configure
```

It shows where history is kept now and offers to store it in a MySQL or MariaDB database, in the SQLite file, or not at all, and to change how long it is kept. When you switch, the menu:

1. Asks for the server, port, user, database and password, and checks that it can connect before changing anything. If the database does not exist, the menu creates it and its tables, provided the user may do so. The user defaults to `pisky` and the database to the user name followed by the Pi's host name, in lowercase, such as `pisky_tock`. It offers to install the driver if it is missing.
2. Stops PiSky, copies the history kept so far into the new store, and starts PiSky again. The charts continue where they left off.
3. Writes the setting to `/etc/default/pi-sky`. When that file holds a database password, the menu makes it readable by root only.

The old store is left as it is, so you can switch back. Rows already in the new store stay, except where a copied row has the same key. When moving from MySQL to SQLite, only this Pi's rows are copied, because the database may hold other Pis.

#### Setting up MySQL by hand

To use a MySQL or MariaDB server instead of the SQLite file:

1. On the Pi, install the driver: `sudo apt install python3-pymysql`. For MySQL 8 or later, also install `python3-cryptography`, which its password check needs.
2. On the database server, create a database and a user that may create tables in it:

   ```sql
   CREATE DATABASE pisky;
   CREATE USER 'pisky'@'%' IDENTIFIED BY 'password';
   GRANT ALL ON pisky.* TO 'pisky'@'%';
   ```

3. Set `HISTORY_DATABASE` as shown above. Add `:3307` after the host for another port. Write special characters in the user name or password in URL form, such as `%40` for `@`.
4. The settings file now holds a password, so make it private: `sudo chmod 600 /etc/default/pi-sky`.
5. Run `sudo systemctl restart pi-sky`.

PiSky encrypts the connection with TLS whenever the server offers it, so a server set to `require_secure_transport` works without extra settings. It does not check the server's certificate. PiSky creates its tables, all named `pisky_…`, on the first connection. Every row carries the Pi's host name, so several Pis can share one database. If the database cannot be reached, the History tab says so, the rest of the dashboard keeps working, and up to a day of samples wait in memory until the database returns.

The database never holds coordinates. Position scatter is stored as counts of fixes by distance from a reference point, and that point stays on the Pi in `/var/lib/pi-sky/origins.json`.

The browser reads history from `history.json`, served next to `state.json`. It holds source names and satellite history but no coordinates. The same access advice applies.

### How data reaches the browser

The [Python collector](collector/collector.py) connects to gpsd alongside other clients such as gpsmon. The [timing module](collector/timing.py) reads local Chrony tracking and source reports every five seconds. The web server exposes the snapshot from `/run/pi-sky` as `state.json`. The browser requests it about every 1.5 seconds.

### Updating

From the checkout, run `git pull --ff-only`, then repeat **the same installer command** you chose above, including your server and path flags. Existing nginx snippet includes are detected on subsequent runs.

To move PiSky to another web server, path or mode, run the installer with the new flags. It removes the PiSky configuration that the earlier choice wrote, so a former dedicated nginx site no longer keeps the `/` URI.

### Uninstalling

From the checkout, run:

```bash
sudo ./install.sh --uninstall
```

This stops the service and removes `/opt/pi-sky`, the systemd unit and the PiSky configuration from nginx, lighttpd and Apache, then reloads the web server. On a dedicated nginx host it switches the packaged welcome site back on. Your settings in `/etc/default/pi-sky` and the history in `/var/lib/pi-sky` stay in place. To remove the history as well, run `sudo ./install.sh --uninstall --remove-history`. History in a MySQL database is never removed. If an existing nginx site includes `snippets/pi-sky.conf`, the installer empties that file and asks you to remove the `include` line.

## Troubleshooting

| Symptom | First check |
| --- | --- |
| Collector unavailable or stale | Run `systemctl status pi-sky` and `journalctl -u pi-sky -n 40 --no-pager`. |
| Waiting for a sky report | Check `gpspipe -w` for fresh `SKY` messages and compare the device path with `GPSD_DEVICE`. |
| Dashboard loads but data is missing | Open `state.json` under the same URL path as the dashboard. For a shared site, try `/pisky/state.json`. |
| History tab reports a database problem | Run `journalctl -u pi-sky -n 40 --no-pager` for the cause. For MySQL, check `HISTORY_DATABASE`, that `python3-pymysql` is installed and that the Pi can reach the server, or run `sudo ./install.sh --configure` to enter the details again. |
| No Chrony tab | Check that `chronyc` is installed, then run `sudo systemctl restart pi-sky`. PiSky looks for it when the service starts. |
| GPS works but Chrony is empty | Run `chronyc tracking` and `chronyc sources -v` on the Pi. Confirm local chronyd permits monitoring by the service user. |
| Source names appear as IP addresses | Check `getent hosts <address>` on the Pi. Failed lookups retry after one minute. Successful results refresh after five minutes. |
| Existing nginx site returns 404 | Check the snippet is inside the correct server block, test with `sudo nginx -t`, then reload nginx. |

## Development

| Folder | Contents |
| --- | --- |
| `web/` | The dashboard page, its stylesheet and scripts. The installer copies every file here to `/opt/pi-sky/www`. |
| `collector/` | The Python service that writes `state.json` and `history.json`. |
| `deploy/` | Web server configuration templates, the systemd unit and the sample settings file. |
| `tests/` | Unit tests and install tests. |
| `docs/` | Screenshots for this page. |

Run `tests/check.sh` for the unit tests and syntax checks. It needs Python 3 and Node.js and installs nothing. The `tests/install-*.sh` scripts install PiSky on each web server and remove it again. They change the system, so run them only on a throwaway machine. The GitHub workflow runs all of them.

## License

PiSky is free software under the [GNU General Public License, version 3](LICENSE).
