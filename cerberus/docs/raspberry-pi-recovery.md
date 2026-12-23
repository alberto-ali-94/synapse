# Restore Cerberus on a replacement SD card

These steps describe the dependencies identified from the current source and
installation guide. A clean SD-card restore has not been tested yet.
Use the same Raspberry Pi OS release and CPU architecture as the working Pi.
Package versions available from APT and unpinned Python dependencies can change;
the lists are installation manifests, not a fully locked system image.

## Keep a backup outside the SD card

- The repository, including changes that have not been committed or pushed.
- The OS release and architecture: save the output of `cat /etc/os-release` and
  `uname -m` alongside the backup.
- The private Cerberus configuration, `cerberus/.private/cerberus.conf`.
- The face gallery and matching ONNX detector and encoder files in
  `cerberus/models/`. The gallery must match those exact models.
- The MP4 archive and the complete local `cerberus/data/` directory, including
  recovery tickets, `cerberus.db` and any WAL or shared-memory sidecars.
  Stop all writers and close database connections before copying the directory.
  Copying only the main file during operation can omit committed changes.

Keep credentials and the face gallery in a private backup, outside GitHub.
Reinstalling packages does not restore configuration, recognition data or clips.

## Restore the software

Install Raspberry Pi OS, restore networking and copy the repository backup onto
the Pi. If cloning a repository instead, install Git first with
`sudo apt update` followed by `sudo apt install git`, then use your repository URL.

Restore the complete source layout, including `Makefile`, `src/`, `include/` and
`tests/`. Use Python 3.10 or
later. Rebuild `build/` and `bin/` on the Pi from source. If an old build was
copied, run `make clean` before compiling. Update any local launcher to run
`./bin/cerberus` with `cerberus/` as its working directory. See the
[build targets](../README.md#build-and-test) for optional components.

From the restored repository's `cerberus/` directory:

```sh
sudo apt update
xargs -r -a apt-packages.txt sudo apt install -y
python3 -m venv --prompt cerberus .venv
.venv/bin/python -m pip install -r requirements.txt
make -j4 cerberus
```

The system manifest covers:

| Purpose | Packages |
|---|---|
| Build C programs | `build-essential` |
| Capture and assemble video | `ffmpeg` |
| Run Python and create its environment | `python3`, `python3-venv` |
| Validate recognition metadata | `libcjson-dev` |
| Store events and inspect the local delivery queue | `libsqlite3-dev`, `sqlite3` |
| Validate the configured upload URL | `libcurl4-openssl-dev` |
| HTTPS trust and repository retrieval | `ca-certificates`, `git` |

APT resolves the dependencies of these packages. Do not copy an old `.venv`
onto the new installation; create it again using the commands above.

## Restore private files and verify

Restore `.private/cerberus.conf` as the account that runs Cerberus. If the
backup only contains `camera.conf`, follow the [configuration instructions](../README.md#camera-setup-and-launch)
to create the new file from `cerberus.conf.example` and transfer the RTSP and
ONVIF settings. Restore the original `DEVICE_ID` and `CAMERA_ID` where possible
to preserve device identity and archive layout. Both IDs require 1–23 ASCII
letters, digits, underscores or hyphens. Set `UPLOAD_URL` to an HTTPS URL
without embedded credentials, even when running locally.

Check permissions and confirm that the system clock is synchronized before capture.

```sh
chmod 700 .private
chmod 600 .private/cerberus.conf
timedatectl status
date -u
```

Restore the gallery, models and archive at their original absolute paths.
Restore `data/` to local storage under `cerberus/`. Keep its contents private
and writable by the recorder. Check the original archive mount before startup.
See [restart recovery](event-store.md#clip-paths-and-restart-recovery) for
incomplete tickets, missing timestamps and clips awaiting recognition.
Then check the installed tools:

```sh
make test
.venv/bin/python src/python/face_recognition_video.py --help
.venv/bin/python src/python/onvif_motion.py --help
curl-config --version
ffmpeg -version
.venv/bin/python -m pip check
.venv/bin/python -c "import onvif, numpy, cv2; print('Python dependencies import successfully')"
```

The [validator tests](../README.md#validator-regression-tests) include invalid inputs.
Expect stderr diagnostics and a final summary with zero failures.

With the camera available, run `./bin/cerberus`, trigger an event, verify the saved
MP4 under the configured camera ID and stop with Ctrl+C after recognition.
Check both IDs in the JSON and compare `started_at` with the estimated UTC
start of the clip including pre-event footage. Allow for stream latency and
whole-second precision. See [clip timing](../README.md#clip-start-time). Tool checks alone do not
validate acquisition or recognition. Event upload requires its client to be
implemented and tested separately.

When adding an APT or Python dependency, update the corresponding manifest and
this guide as needed. Keep the manifests with the repository backup so they are
available even if the SD card fails before changes reach GitHub.
