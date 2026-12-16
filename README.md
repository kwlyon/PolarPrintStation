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

The **Offline G-code export** tools use a local CuraEngine installation and compatible Cura definitions. Its parameters apply to the offline export. Onboard jobs use the firmware configuration selected above. The printer queue accepts STL only.

In **Maintenance**, select eligible queue rows and choose **Delete Permanently**, or choose **Clear Finished Jobs** for the completed, canceled and failed entries. The confirmation shows how many history records will be removed. Local models and printer-stored STL files are kept. Reconcile **Needs review** jobs before deleting them.

## Live operation and development

- [Deployment and backups](docs/DEPLOYMENT.md)
- [Hardware commissioning](docs/HARDWARE_TESTING.md)
- [Native printer protocol](docs/PRINTER_PROTOCOL.md)
- [Development status and resume instructions](PROJECT_STATUS.md)

With the project installed, use `python -m unittest discover -s tests -v` or install `.[test]` and run `python -m pytest -q`. The automated suite uses mock printers or loopback and skips the corresponding dependency-specific tests when dependencies are absent.
