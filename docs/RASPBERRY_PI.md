# PolarPrintStation on Raspberry Pi 4

This deployment uses the v0.4.4 application source with Raspberry Pi OS 64-bit on Debian 13 (Trixie). Run commands on the Pi unless a step names the existing workstation. Keep the printer Ethernet cable disconnected during installation and the demo test.

## Install

From a terminal in the Pi desktop, as the user who will run the station:

```sh
cd "$HOME"
curl --fail --location --output install-raspberry-pi.sh \
  https://raw.githubusercontent.com/kwlyon/PolarPrintStation/pi-arm64-v0.4.4-r2/scripts/install-raspberry-pi.sh
sh install-raspberry-pi.sh
```

The installer checks the OS and ARM64 userland, installs dependencies through APT, clones the `pi-arm64` channel, and runs the managed installation and its full offscreen test gate. Dependency validation checks the application's installed dependency graph, including inherited packages such as Qt and SIP. Sudo is used for package installation and for new directory ownership. The application and its updates run under the desktop user. A busy application, another maintenance operation, or active printing blocks installation or update.

| Purpose | Path |
| --- | --- |
| Checkout | `/data/Applications/PolarPrintStation` |
| Active Python environment | `/data/Applications/PolarPrintStation/.venv` |
| Station data | `/data/Printing/PolarPrintStation` |
| Station backups | `/data/Printing/PolarPrintStation-backups` |
| Student projects | `/data/StudentProjects` |

The installer reports which filesystem backs `/data`. On a normal microSD or USB SSD boot it creates directories on the root filesystem. An existing filesystem mounted at `/data` also works. If `/etc/fstab` declares a missing `/data` mount, mount it first. The installer leaves device formatting, partitioning, mount configuration and existing directory ownership alone. Use a Linux filesystem that supports Unix permissions and symlinks for the managed runtime. Keep off-device backups, especially on microSD.

```sh
cd /data/Applications/PolarPrintStation
.venv/bin/polarprintstation --demo --data-dir /data/Printing/PolarPrintStation
```

Open a simulated printer, stage a small STL and try the demo queue. Close the demo before opening the live station. The application menu, executable shortcut in the XDG Desktop directory and XDG autostart entry under `${XDG_CONFIG_HOME:-$HOME/.config}/autostart` use the same live data directory. Existing launchers are preserved. On Raspberry Pi OS, open **Preferences → Control Centre → System**, set **Boot** to the desktop, and turn on **Desktop Auto Login** for the station user. In **Display**, turn off **Screen Blanking**. Reboot to verify the login and launcher. [Raspberry Pi configuration documentation](https://www.raspberrypi.com/documentation/computers/configuration.html)

### Retry an r1 install stopped at dependency validation

If r1 failed before activating `.venv`, run the following on the Pi as the desktop user. Leave its existing checkout, candidate environments, backups and station data in place. The corrected installer stages a new candidate.

```sh
cd /data/Applications/PolarPrintStation &&
git fetch origin tag pi-arm64-v0.4.4-r2 &&
git merge --ff-only pi-arm64-v0.4.4-r2 &&
sh scripts/install-raspberry-pi.sh
```

If a different failure interrupted the cutover and the installer reports a recovery journal, first run `sh scripts/update-debian.sh --recover` and follow the prompts. The dependency validation failure occurs before that journal is created.

## Move the workstation data

1. Let active jobs finish and resolve any **Needs review** records on the Debian workstation. Close both application modes and finish any running update or recovery. Keep the source checkout and data available for fallback.
2. On the workstation, archive the data as its station user. Transfer the resulting archive over trusted storage or an authorized connection. It contains the local password hash, job information and models, so keep it private.

   ```sh
   umask 077
   tar --exclude='*/station.lock' -C /data/Printing -czf "$HOME/PolarPrintStation-data.tar.gz" PolarPrintStation
   ```

3. On the Pi, close the station. Preserve any existing Pi data before extracting the workstation copy. Use the same absolute original path so queued STL paths still resolve.

   ```sh
   cd /data/Printing
   mv -- PolarPrintStation "PolarPrintStation-before-migration-$(date +%s)"
   tar --no-same-owner --no-same-permissions -xzf "$HOME/PolarPrintStation-data.tar.gz"
   ```

4. `live/station.sqlite3` contains the registered names, addresses, queue/history and password. `live/commissioned.json` contains commissioning records. `live/models/` contains staged files. Preserve the rest of the data root, including demo data if desired. Transfer `/data/StudentProjects` separately. Leave the old checkout and its x86-64 venv and release folders on the old host.
5. Verify the restored registry, approved profiles and serials in Maintenance after connecting the Pi to the isolated switch. Use only one station to dispatch jobs during handover, because the two hosts have separate queue databases.

## Connect the isolated printer network

The workstation project records `enp0s31f6` at `192.168.10.100/24`, with no Ethernet gateway or DNS, and forwarding disabled. The inventory below is the operator's current list. Inspect the actual workstation before moving DHCP. The repository does not contain its live configuration or all MAC reservations.

| Printer | IPv4 address | Serial |
| --- | --- | --- |
| Polar1 | 192.168.10.101 | P3D02412 |
| Polar2 | 192.168.10.102 | P3D05429 |
| Polar3 | 192.168.10.103 | P3D02413 |
| Polar4 | 192.168.10.104 | P3D01032 |

On the workstation, read its configuration as the operator:

```sh
ip -br address
ip -4 route
ip neigh show dev enp0s31f6
sudo ss -ulpn 'sport = :67'
systemctl list-units --type=service | grep -Ei 'dnsmasq|kea|dhcp'
nmcli -f NAME,TYPE,DEVICE connection show --active
```

Use the DHCP service identified on the workstation to find its active reservations, lease time, interface binding and any DHCP classes or client IDs. Inspect its systemd unit with `systemctl cat SERVICE` and the configuration it names. Neighbor entries are a cross-check, not proof of a reservation. Leave printers on their existing configs. Keep the workstation's DHCP running if it remains the server.

On the Pi, run `nmcli device status` to identify the isolated Ethernet device. For a side-by-side trial, select an unused address outside the DHCP pool, such as `192.168.10.110` **only after confirming it is free**. Use `192.168.10.100` for the Pi only when the old host is disconnected or no longer uses that address. The examples assume Ethernet is `eth0`:

```sh
sudo nmcli connection add type ethernet ifname eth0 con-name polar-printers \
  ipv4.method manual ipv4.addresses 192.168.10.110/24 \
  ipv4.never-default yes ipv6.method disabled
sudo nmcli connection up polar-printers
ip -4 route show default
ip -4 route get 192.168.10.104
sysctl net.ipv4.ip_forward net.ipv6.conf.all.forwarding
```

The default route should use Wi-Fi and the printer route should use Ethernet. Set the printer profile to autoconnect if an existing automatic **Wired connection** competes with it. Never use NetworkManager's `shared` mode or bridge the two interfaces. If forwarding is enabled on the dedicated Pi, disable both sysctls and persist the settings in `/etc/sysctl.d` before connecting the printer switch. [NetworkManager IPv4 settings](https://networkmanager.dev/docs/api/latest/settings-ipv4.html)

Only transfer DHCP if the Pi is replacing the DHCP server. Physically disconnect the old host's Ethernet or stop its DHCP service on that segment before starting the new one. For a simple reservations-only setup, install `dnsmasq-base` on the Pi and add the following to a dedicated config such as `/etc/polarprintstation/dnsmasq.conf`. Replace the interface and copy only the observed reservations, including any client-ID matching the existing server requires:

```ini
port=0
interface=eth0
bind-interfaces
dhcp-range=192.168.10.0,static,255.255.255.0
dhcp-option=option:router
dhcp-option=option:dns-server
# Add one dhcp-host=MAC,192.168.10.104 line with the verified Polar4 reservation.
```

Validate with `sudo dnsmasq --test --conf-file=/etc/polarprintstation/dnsmasq.conf`. On the isolated network with the old DHCP server off, test with `sudo dnsmasq --keep-in-foreground --conf-file=/etc/polarprintstation/dnsmasq.conf`. Verify existing addresses and service logs at renewal. Once verified, configure a dedicated systemd service with that foreground command and start it after networking is ready. Keep the no-router and no-DNS options and the fixed interface. During fallback, stop the Pi's DHCP service before reconnecting the old host. [dnsmasq manual](https://thekelleys.org.uk/dnsmasq/docs/dnsmasq-man.html)

## Slicing and display

The installer provisions Debian's native `CuraEngine` and the matching Cura resource package. Onboard printer profiles and native dispatch work the same way as on the workstation. Offline export still requires an appropriate machine definition JSON and, if needed, an extruder definition JSON. Cura's packaged files are under `/usr/share/cura/resources/`. Bring any verified custom machine and extruder definitions from the workstation and select them in the existing export form. Inspect the export before adopting it. The station does not send offline G-code to the printers.

If the menu launcher fails, run it from the logged-in desktop terminal to see Qt's message. Check `echo "$XDG_SESSION_TYPE"` and `echo "$WAYLAND_DISPLAY"`. Native Wayland uses Debian's `qtwayland5`. If a Wayland plugin issue occurs, test with `QT_QPA_PLATFORM=xcb` in the desktop terminal and confirm XWayland is available. For headless tests use:

```sh
cd /data/Applications/PolarPrintStation
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v
```

If login launch is missing, check the XDG autostart entry and the exact venv/data paths it contains. Review `/data/Printing/PolarPrintStation/live/station.log` for app startup and printer errors. If a printer is offline, verify its Ethernet address and camera port 8080 from the Pi. Verify the default browser opens the printer's native interface from Maintenance.

## Update and roll back

For optional print completion emails, follow the [Raspberry Pi email setup guide](EMAIL_NOTIFICATIONS.md).

```sh
git -C /data/Applications/PolarPrintStation branch -vv
```

The Pi checkout must track `origin/pi-arm64`. The workstation continues to track `origin/main`. Both update buttons follow their configured Git upstream rather than GitHub's latest-release listing or release assets. The Pi launcher uses the existing Debian staging, backup, active-print check, full tests, migration, and restart. Choose **Enter maintenance → Check for Updates → Update & Restart** when the printers are idle. See [Deployment](DEPLOYMENT.md#rollback-and-interrupted-updates) for the original recovery procedure. A Pi release tag begins with `pi-arm64-` and its installer provisions native dependencies on the Pi.

If you build a Pi wheelhouse for offline use, include the `packaging` wheel used by the deployment dependency validator. Keep the Pi's APT-provided PyQt5 and SIP packages installed.

## Compatibility audit

| Area | Pi deployment |
| --- | --- |
| Python | Debian Trixie Python and the release's existing Socket.IO, Engine.IO and Requests pins. ARM64 PyQt5 5.15.11 comes from APT and is visible in the managed venv through system site packages. No change to application dependency declarations. |
| GUI and models | PyQt5 Widgets and QPainter use the existing raster viewer. STL/OBJ parsing, transforms, geometry checks and toolpath parsing are Python. Qt image plugins decode the existing HTTP MJPEG or JPEG snapshots. |
| Slicing | Existing external CuraEngine workflow uses the distro's ARM64 binary and matching resource package. The application bundles no executables or native libraries. |
| Printer communication | Existing configured private IPv4 addresses, Socket.IO polling, HTTP uploads and browser handoff. Commissioning still probes registered printers. There is no LAN scanning. |
| Data | Existing SQLite schema and JSON commissioning data. Migrate both from the closed workstation. The runtime and application binaries are built locally. |
| Desktop and updates | APT Qt Wayland and XWayland packages, standard desktop entries and XDG login autostart. The Pi branch's deploy script checks the platform, update upstream and storage before cutover. |

[PyQt5 package files](https://packages.debian.org/trixie/arm64/python3-pyqt5/filelist) · [PyQt5 PyPI releases](https://pypi.org/project/PyQt5/5.15.11/#files) · [Debian ARM64 CuraEngine](https://packages.debian.org/trixie/arm64/cura-engine)

On the physical Pi 4, verify the desktop and login flow, display blanking, storage behavior on the chosen boot medium, camera performance, isolated routing and lease renewal, live printer identity and a supervised small print. Verify offline export with the workstation's approved Cura definitions and a second update/restart when another Pi channel commit is available.
