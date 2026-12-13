# Pi Sky

Live, local GNSS dashboard for a Raspberry Pi running gpsd. Requires Python 3, systemd and nginx, lighttpd or Apache. The collector connects to the existing gpsd at 127.0.0.1:2947 alongside gpsmon. PiSky is the default nginx site on HTTP port 80 over IPv4 and IPv6. Any client with access to that port can see receiver coordinates.

## Install on Raspberry Pi OS or Ubuntu

On the Pi, clone the repository using an account with access and run the installer. It disables the packaged nginx welcome-site symlink and checks the configuration before reloading nginx.

```sh
sudo apt install git nginx python3
git clone https://github.com/StealthCat/PiSky.git
cd PiSky
sudo ./install.sh
```

Open `http://<pi-hostname>/` or use the Pi's LAN IP address. To update, run `git pull --ff-only && sudo ./install.sh` from the checkout.

### Install under a path on an existing nginx server

To add PiSky to a server that already uses nginx for something else, such as PiAware, pass a path:

```sh
sudo ./install.sh --path /pisky
```

This mode leaves the existing sites, the `/` URI and the nginx welcome site untouched. It writes the PiSky locations to `/etc/nginx/snippets/pi-sky.conf` and does not reload nginx on the first run. Add this line inside the `server { }` block of the existing site, once:

```nginx
include snippets/pi-sky.conf;
```

Then run `sudo nginx -t && sudo systemctl reload nginx` and open `http://<pi-hostname>/pisky/`. Later runs with `--path` detect the include, check the configuration and reload nginx themselves. Rerun with a different path to move PiSky.

### Install on an existing lighttpd server

On a server that uses lighttpd, such as a stock PiAware image, run:

```sh
sudo ./install.sh --server lighttpd
```

PiSky is then at `http://<pi-hostname>/pisky/`. Add `--path /other` to choose another path. The installer writes `/etc/lighttpd/conf-available/88-pi-sky.conf`, enables it, checks the configuration and restarts lighttpd, with no manual step. The existing site and its `/` URI stay as they are. The installer picks lighttpd by itself when nginx is not installed, and expects the Debian layout under `/etc/lighttpd`.

### Install on an existing Apache server

On a server that uses Apache, run:

```sh
sudo ./install.sh --server apache2
```

PiSky is then at `http://<pi-hostname>/pisky/`, or at the path given with `--path`. The installer writes `/etc/apache2/conf-available/pi-sky.conf`, enables it, checks the configuration and reloads Apache, with no manual step. The existing sites and their `/` URI stay as they are, and no Apache modules are switched on. The installer picks Apache by itself when neither nginx nor lighttpd is installed, and expects the Debian layout under `/etc/apache2`.

The browser tab title starts with the Pi's short host name in title case, such as `Piaware · PiSky`, so several servers are easy to tell apart. The same name appears to the right of the page heading.

Each satellite system has its own colour and outline in the plots and the table: GPS is a blue circle, GLONASS an orange square, Galileo a teal triangle, BeiDou a yellow diamond, SBAS a pink plus and QZSS a violet inverted triangle. A legend under the sky plot lists the systems in view. Filled marks are used in the fix. When satellites sit close together, their labels move to a free side of the mark, or further out on a thin leader line, so every label stays readable.

Receivers that track many satellites often split the sky across several reports. PiSky keeps each satellite listed until it has gone unreported for 30 seconds, so the list stays steady. To change the hold time, set SATELLITE_HOLD to a number of seconds in /etc/default/pi-sky and restart pi-sky. A report of zero visible satellites clears the list at once.

Multiple receivers appear in the selector. To restrict collection, set GPSD_DEVICE=/dev/ttyAMA0 (or the exact gpsd-reported path) in /etc/default/pi-sky and restart pi-sky.

## GPS and Chrony tabs

GPS opens by default. Use `#chrony` to bookmark the timing view. PiSky reads local `chronyc -n -c tracking` and `chronyc -n -c sources` reports every five seconds. The Chrony tab requires the chronyc executable and a local chronyd that permits monitoring by the service user. GPS continues independently when Chrony is unavailable.

The selected source corresponds to the star in `chronyc sources`. Tracking supplies synchronization status and the system stratum. Reach shows the octal register with eight poll results, newest on the right. Green bars indicate valid replies. The poll column shows elapsed time per poll. The source table is sorted by error, smallest first, and sources without a measurement come last. Reference time uses UTC. Source addresses are visible to dashboard users.

The selected source and source table use the Pi's local reverse resolver, including `/etc/hosts` and DNS according to the host's lookup order. IPv4 and IPv6 addresses appear while a lookup is pending or unavailable. Successful lookups refresh after five minutes and failed lookups retry after one minute. Reference clocks keep their Chrony labels, such as PPS and GPS.

A source that Chrony's configuration marks `noselect` shows the state Unselectable. PiSky reads `/etc/chrony/chrony.conf` or `/etc/chrony.conf`, including `include`, `confdir` and `sourcedir` files, and matches servers by address or configured name and reference clocks by refid. Sources added at runtime with chronyc keep the state that Chrony reports.

## Reading the plots

The outer ring is the horizon. The inner rings are 30° and 60° elevation. The center is directly overhead. Multiple signals from one identified satellite share a marker and the table shows its strongest reported C/N₀. Satellites lacking a valid above-horizon direction appear only in the table.

The oblique view shows unit line-of-sight vectors for satellites flagged as used. Widely separated directions generally yield better geometry. GNSS solves for position and clock offset using pseudoranges. Normal SKY and TPV messages provide the directions and the receiver solution, so this view does not depict measured range spheres. Position and horizontal dilution of precision (DOP) are dimensionless.

## Ground observer view

The panorama shows the entire visible hemisphere at once. The zenith (90° elevation) is at the exact center, the inner rings mark 60° and 30°, and the outer circle is the horizon in every direction. North is at the top and east is on the left, as seen looking up. The chart uses the selected receiver's position and UTC time. When receiver time is missing, it labels the browser-clock fallback. Green squares show satellites, cream points show bright stars and blue lines trace six familiar star patterns. The Big Dipper traces part of Ursa Major. Expand the list below the chart for names in crowded areas.

The star chart is an offline geometric reference, including during daylight. It uses rounded J2000 coordinates and approximate mean sidereal time. It omits precession, refraction, weather, and local obstructions. References: [Bright Star Catalog](https://catalog.data.gov/dataset/bright-star-catalog) and [US Naval Observatory sidereal time](https://aa.usno.navy.mil/faq/GAST).

## Diagnostics

Check `systemctl status pi-sky`, `journalctl -u pi-sky -n 40`, and `curl http://127.0.0.1/state.json`. If connected but waiting for satellites, check for SKY reports using `gpspipe -w`. The collector expires sky and fix reports independently after 20 seconds and reconnects after a gpsd disconnect. Snapshots live in /run. Adjust the expiry in collector.py for unusually slow receivers.
