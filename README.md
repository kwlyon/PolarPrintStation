# PolarPrintStation

A local Qt workstation for legacy Polar3D printers in the Physics Electronics Shop. The dashboard, model preparation, and persistent queue share a common printer interface. Demo mode runs three independent printers in-process and uses a separate database.

## Launch the demo

From the shop's Debian checkout at `/data/Applications/PolarPrintStation`:

```sh
sh scripts/install-debian.sh
.venv/bin/polarprintstation --demo --data-dir /data/Printing/PolarPrintStation
```

From Windows PowerShell with Python installed:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\polarprintstation.exe --demo
```

### Try a print

1. Open **Model preparation** and import an STL or OBJ. Use **Update model preview** after adjusting rotation, scale or position. Select a commissioned onboard profile and add the model to the queue. The demo printers have fictional build dimensions.
2. Select the queue entry and click **Confirm plate & start**. After confirmation the station validates geometry, uploads the STL, verifies it appears in the stored file list, and requests onboard slicing.
3. Open the selected printer to watch its state and use Pause, Resume, Cold pause or Stop. Each demo print runs in about 18 seconds without pauses.
4. After completion, open **Simulation controls** on that printer and **Clear completed demo plate**. Use the same dialog to simulate network loss, malformed data, interrupted uploads, slow responses or a controller that is still connecting.

**Confirm plate & start** is always available in the queue. If the station cannot start your selection, clicking it shows the current requirements. When the printer clears a tracked job without confirming its result, the queue records **Ended**. Inspect the part and clear the plate before dispatching the next job.

For printers commissioned with either blank progress or `Idle` at status 0, both reports work with regular Start. Blank progress still requires native print enable.

The **Offline G-code export** tools use a local CuraEngine installation and compatible Cura definitions. Its parameters apply to the offline export. Onboard jobs use the firmware configuration selected above. The printer queue accepts STL only.

## Maintenance mode

Select **Enter maintenance** and set and confirm a station password the first time. On later visits, enter that password. While signed in, select **Change password** to set a new one.

The built-in master password is **`Polar3D1064`**. Enter it in the ordinary Maintenance password prompt. It always grants access and leaves the station password as it was. After signing in with it, you can choose **Change password**. The master password is public in the default release, so anyone who knows it can enter Maintenance mode.

To customize the master password for your deployment, edit `MASTER_PASSWORD` in [`src/polarprintstation/maintenance_password.py`](src/polarprintstation/maintenance_password.py), then rebuild or install from that checkout. Keep the change in your own Git branch or fork and include it when building future updates.

On a printer's detail page, use **Open printer web controls** for temperature, homing, calibration and other manual adjustments. **Change Filament** is available on the same page in Maintenance during a print when the control has been commissioned. Use **Resume** after loading filament.

In the print queue, select one or more records and choose **Delete Permanently**, including active or unresolved jobs. **Clear Finished Jobs** removes completed, canceled, failed and ended entries. **Reconcile** lets you record an outcome for one selected job even if the printer is offline. These actions update queue history. Any physical print continues, and local and printer-stored STL files stay in place. Continue to verify the printer and clear the plate before starting another job.

Choose **Print Anyway** for a queued job if its only dispatch blocker is an unfamiliar status-0 idle label. Confirm at the printer that it is idle and that the plate is clear. The override applies to the selected job and current printer connection. Native print permission, current telemetry, an empty active-model field, the approved profile and queue checks are required.

## Live operation and development

- [Deployment and backups](docs/DEPLOYMENT.md)
- [Hardware commissioning](docs/HARDWARE_TESTING.md)
- [Native printer protocol](docs/PRINTER_PROTOCOL.md)
- [Development status and resume instructions](PROJECT_STATUS.md)

With the project installed, use `python -m unittest discover -s tests -v` or install `.[test]` and run `python -m pytest -q`. The automated suite uses mock printers or loopback and skips the corresponding dependency-specific tests when dependencies are absent.
