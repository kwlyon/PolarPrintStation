# Deployment

## Debian 13 and XFCE

Run maintenance as the station account (`eshop`). The account needs write access to the checkout, persistent data and backup directories. Debian needs Python with venv support, Git, the Qt X11 runtime libraries and the mounted `/data` disk.

| Station item | Permanent path |
| --- | --- |
| Git checkout | `/data/Applications/PolarPrintStation` |
| Active virtual environment | `/data/Applications/PolarPrintStation/.venv` |
| Application data root | `/data/Printing/PolarPrintStation` |
| Automatic backups | `/data/Printing/PolarPrintStation-backups` |
| Student projects | `/data/StudentProjects` |

For a first install, use a Git checkout containing the committed release:

```sh
cd /data/Applications/PolarPrintStation
sh scripts/install-debian.sh
.venv/bin/polarprintstation --demo --data-dir /data/Printing/PolarPrintStation
```

The installer adds missing XFCE application menu entries for **PolarPrintStation** and **Update PolarPrintStation**. Existing application menu entries, desktop shortcuts and XFCE autostart entries are preserved. They continue to invoke the stable `.venv/bin/polarprintstation` path with `--data-dir /data/Printing/PolarPrintStation`. The first managed update parks the original virtual environment for rollback. Later installations switch the `.venv` symlink between versioned environments. Sudo is only relevant to separate system package provisioning.

To import the four planned addresses as disabled registry entries:

```sh
.venv/bin/polarprintstation --data-dir /data/Printing/PolarPrintStation \
    --import-printers profiles/printers.example.json
```

Use **Enter maintenance → Manage printers** to add or enable an individual printer, then verify identity and firmware. Existing addresses or serials are preserved when importing. The default subnet is `192.168.10.0/24`. Override it explicitly with `--printer-network` for a different isolated printer subnet. The university Wi-Fi path stays independent of Ethernet. The app does no discovery scans.

In **Manage Printers**, select the unit and choose **Commission Printer**. The dialog discovers its live status and onboard profiles and saves the approved record to the existing data root. See [HARDWARE_TESTING.md](HARDWARE_TESTING.md) for verification and editing.

## Update the station

### From inside PolarPrintStation

On a managed Debian installation, enter maintenance mode and choose **Check for Updates**. The app checks the configured Git upstream in the background and displays the installed and available versions and commits. When the printers are idle and background work is finished, choose **Update & Restart**.

A separate updater window waits for PolarPrintStation to exit, then runs the same backups, printer checks, automated tests and database migration as the terminal updater. If the upstream commit changes before installation, check again to approve the new commit. When printer status cannot be verified, inspect the printers in person before confirming in the updater window. The app reopens with the same data directory, network and live or demo mode. If the update stops before cutover or rolls back successfully, the previous app reopens and the updater window shows the failure. The latest in-app update log is `update.log` in the station data root.

### From XFCE or a terminal

Use this route when installing the release that adds the in-app button, or when the station needs recovery.

1. Finish any prints, reconcile any unresolved queue entries, and quit the live station and demo. Keep all printers idle for the maintenance window, including prints started outside PolarPrintStation.
2. Open **Update PolarPrintStation** from the XFCE application menu, or run the equivalent command:

   ```sh
   cd /data/Applications/PolarPrintStation
   sh scripts/update-debian.sh
   ```

3. Read the target Git commit and type `UPDATE` when prompted. If the updater cannot establish that all configured printers are idle, inspect them in person and type `PRINTERS IDLE` only after confirming. It may repeat the check after staging. Known queue or printer activity blocks the update. The updater queries configured addresses for identity and status. For an installation using a different printer subnet, pass its matching `--printer-network`. If the database still records a finished print as active, start the current app and reconcile that job before retrying.
4. Wait for the backup, staged dependency installation, offscreen tests and migration check. Reopen the app with its usual shortcut and confirm **About** shows the expected version and Git commit.

An update fetches the branch's configured Git upstream and accepts a fast-forward only. It stops on tracked local edits or a diverged branch. Once the repository is hosted, configure the remote and upstream manually:

```sh
git remote add origin <repository-url>
git fetch origin
git branch --set-upstream-to=origin/main main
```

Until then, transfer the committed changes to the Debian Git checkout and run `sh scripts/update-debian.sh --local`. This also installs the **Update PolarPrintStation** entry on an existing deployment. With no upstream, the updater uses the committed local checkout. Running again at the installed commit checks the station and fills in any missing menu entries. When a local fast-forward or transfer is needed, update the checkout before running `--local`.

For an offline station, prepare a wheelhouse on a matching Debian and Python system. From the release checkout, run `python -m pip wheel -w wheelhouse . 'setuptools>=68'` and transfer the wheelhouse. Use `--local --wheelhouse /path/to/wheelhouse` with the installer or updater. The normal update installs from committed source into a new venv and uses the release's dependency declarations.

## Rollback and interrupted updates

Close the app and finish or reconcile active prints before rolling back:

```sh
cd /data/Applications/PolarPrintStation
sh scripts/update-debian.sh --rollback
```

The rollback backs up current data first and reactivates the previous installed environment. It keeps the live databases if the previous release supports their schema. If the schema is newer, it restores only the incompatible databases from the pre-update snapshot. This can return queue history, printer registry and SQLite preferences to that earlier checkpoint. The pre-rollback backup retains newer records for review, and model and commissioning files remain in the data directory. Rollback leaves the Git checkout at its current commit. Use **About** to check the actual installed build.

If an update fails during cutover, the script attempts to restore the previous environment and databases automatically. If power was lost or the recovery did not finish, keep the app closed and run:

```sh
sh scripts/update-debian.sh --recover
```

Approve recovery after checking printer activity. The recovery record and retained artifacts are required until this succeeds. Keep `.station-releases/` and the relevant backups available. Failed builds before cutover leave the installed environment in service; retry after correcting the reported error. A future database schema change must add a numbered transaction in `migrations.py`, increase the supported schema version, and include migration tests. The updater rehearses those changes on copies before applying them to live and demo databases.

## Local data and backup

Live data defaults to `${XDG_DATA_HOME:-$HOME/.local/share}/polarprintstation/live` on Linux or `%LOCALAPPDATA%\polarprintstation\live` on Windows. `--data-dir /path/to/root` selects a different parent for the isolated `live` and `demo` directories. Start the app with the same argument after moving the data. The queued models store absolute paths, so restore to the original location when retaining old queue entries, or requeue model backups after a location change.

The updater takes a full snapshot of the custom data root, including both profiles, commissioning settings, models and preferences. SQLite snapshots include consistent committed WAL data. Backups stay on the station disk and accumulate until an operator archives them. For disk failure protection, keep a separate copy off that disk. `/data/StudentProjects` is a separate directory and is outside the application's backup scope. Model paths stored in job records refer to their original locations, so a full manual restore should use the same data root while the app is closed.

The station keeps a small rotating `station.log` beside the database. Use the printer detail view for live raw telemetry and recent native command responses.

On first entering Maintenance mode, set a local password. The station stores a salted password hash in its existing SQLite database. The public master password and instructions for customizing it are in the [README](../README.md#maintenance-mode). A shared Linux account still has its filesystem and Ethernet permissions. For enforced separation, administratively restrict maintenance files and printer-network access to a trusted Linux account or an authenticated broker service on a dedicated host. Students need no administrator password.

## Offline slicing

Set the CuraEngine executable and select a machine definition matching the installed CuraEngine version. Add the matching extruder definition if the machine requires it. If inherited resources cannot be found, start the app with `CURA_ENGINE_SEARCH_PATH` set to Cura's definitions and extruders directories. Cura packages differ in binary and resource paths. Use the CuraEngine version already installed on the station. Exported G-code is a local file; this workflow has no native printer submission route.

## Troubleshooting

- **No printers.** Enable a registered address from maintenance mode. Verify the expected Ethernet address and subnet with shop IT.
- **Online but unavailable.** Open diagnostics. Controller readiness is independent of the Pi and Socket.IO connection. Verify telemetry and commission the specific unit.
- **Cannot start.** Check current status, expected serial, the approved native profile, the measured build envelope, and any queue item needing review.
- **Qt platform plugin fails.** Verify the host's Qt X11 runtime requirements, then rerun `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests -v` for an offscreen test.
- **Camera unavailable.** Verify port 8080 on the configured printer and whether its stream is enabled. Camera failures leave the printer session running.
- **CuraEngine fails.** Match the machine and extruder resource versions to the executable and consult the failure output in the app.
