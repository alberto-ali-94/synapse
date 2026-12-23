<p align="center">
  <img src="../docs/images/cerberus.png" width="160" height="160" alt="The three-headed guardian in gold and ember red">
</p>

<h1 align="center">CERBERUS</h1>

Cerberus records motion events on a Raspberry Pi. The recorder combines RTSP video with ONVIF notifications from a SONOFF CAM-PT2, archives each MP4 and runs face recognition locally. A separate uploader delivers the clip and its metadata to an HTTPS endpoint such as [Atlas](../atlas/README.md#upload-contract).

[Install](#installation) · [Build and test](#build-and-test) · [Connect a camera](#camera-setup-and-launch) · [Analyze a clip](#face-analysis) · [Event storage and recovery](docs/event-store.md)

## How capture works

![Clip timeline with the last available segment before motion and the next three selected segments](../docs/images/clip-timing.svg)

The diagram shows a warm buffer. See [clip start time](#clip-start-time) for the first event after connecting.

1. **RTSP video.** FFmpeg reads the camera stream over TCP, copies the video track into MPEG-TS segments and writes their timestamps to a CSV index. The segments live in a temporary session under `/dev/shm/cerberus/`.
2. **Motion events.** A Python listener subscribes to ONVIF notifications, renews the subscription and sends a `MOTION` line to the C process through a pipe.
3. **Clip assembly.** Cerberus keeps recent segments in a circular buffer. On motion it selects one available segment from before the event and the next three. FFmpeg joins the selected segments in chronological order without re-encoding. The segment counts are defined in [`include/video/segment_buffer.h`](include/video/segment_buffer.h).
4. **Archive.** Cerberus writes the clip to a temporary file in the event directory and publishes it as `clip.mp4` after FFmpeg finishes. It then returns to listening.
5. **Face recognition.** Capture continues while Cerberus starts a separate Python process for each clip, one at a time in FIFO order. Cerberus requests seven frames per clip and validates the Python result before forwarding its original bytes to stdout.
6. **Local persistence.** The recorder commits the validated JSON and its pending delivery in one SQLite transaction.
7. **Delivery.** After `recognition_commit()` succeeds, the recorder sends a single byte to `/run/cerberus/uploader.sock` over a nonblocking Unix datagram socket. The uploader reads the event from `data/cerberus.db` and sends the metadata and video together.

### Delivery and recovery

![The recorder commits to SQLite and wakes the uploader by datagram. The uploader reads queued events, uploads via HTTPS and records the result.](../docs/images/delivery.svg)

SQLite holds the queue. The datagram wakes the uploader so it can check for work immediately. The uploader also checks at startup and on a timer, so a missed notification leaves the event queued. It schedules the next check from pending events, scheduled retries and expiring upload reservations, waking at least every five minutes while idle.

| Upload result | Queue action |
|---|---|
| HTTP 2xx | Mark the event `DELIVERED` |
| Transfer error, HTTP 408, 429 or 5xx | Schedule `RETRY` with exponential backoff from 5 seconds to 5 minutes |
| Other HTTP response | Mark the event `FAILED` and store the response status |

After an interrupted upload, the uploader recovers the reservation when it expires. [Atlas recognizes identical retries](../atlas/README.md#what-happens-on-a-retry).

### Clip start time

`started_at` estimates when the first segment in the FFmpeg concat list began.
This includes the pre-event segment when available. If motion arrives before
any segment has closed, the first newly selected segment sets the start.
The archive directory can be created earlier, even at program startup.

FFmpeg targets one second per segment, but stream copy cuts at keyframes.
The CSV times are relative to the media timeline. Cerberus subtracts the
first selected segment's CSV duration (`end_s - start_s`) from that file's
last write time on the Pi, then truncates to whole UTC seconds
(e.g. `2026-12-19T14:02:00Z`). Each queued clip keeps its own value.
This avoids counting RTSP connection setup, FFmpeg startup, CSV processing
delays or time spent waiting for recognition.

Keep the Pi's clock synchronized so archived events share a consistent UTC timeline.

## Source layout

The [Makefile](Makefile) builds separate entry points for the [recorder](src/cerberus.c) and [uploader](src/cerberus_uploader.c). The following modules have matching headers under [`include/`](include/).

| Module | Responsibility |
|---|---|
| [`uploader_notification`](src/core/uploader_notification.c) | Notify the uploader after a successful commit |
| [`upload_client`](src/network/upload_client.c) | Send multipart PUT requests with libcurl |
| [`cerberus_config`](src/core/cerberus_config.c) | Load and validate the private configuration, including the HTTPS upload URL via libcurl |
| [`ffmpeg_video`](src/video/ffmpeg_video.c) | Start FFmpeg, parse the CSV index, write the concat list and estimate the clip start |
| [`segment_buffer`](src/video/segment_buffer.c) | Maintain the circular buffer and pin segments for the current clip |
| [`event_store`](src/storage/event_store.c) | Configure SQLite, initialize the schema, look up events and commit events with their deliveries |
| [`event_delivery`](src/storage/event_delivery.c) | Reserve delivery attempts, record outcomes and recover expired reservations |
| [`recognition_recovery`](src/storage/recognition_recovery.c) | Track clips across publication, recognition and database commit |
| [`archive_manager`](src/storage/archive_manager.c) | Create event directories, wait for the segment index and clean up temporary files |
| [`child_process`](src/core/child_process.c) | Start, stop and reap child processes and manage the FIFO of recognition jobs |
| [`io`](src/core/io.c) | Read recognition output from the pipe and handle terminal I/O |
| [`metadata_validator`](src/metadata/metadata_validator.c) | Validate the recognition JSON against the clip and the version 1 contract using cJSON |
| [`shutdown_signals`](src/core/shutdown_signals.c) | Receive SIGINT and SIGTERM through a Linux signal file descriptor |

The Python entry points are [`onvif_motion.py`](src/python/onvif_motion.py) for motion notifications and [`face_recognition_video.py`](src/python/face_recognition_video.py) for clip analysis. The latter uses [`face_recognition_engine.py`](src/python/face_recognition_engine.py) for detection and matching.

The model paths in the video script are relative to the project root, two
levels above `src/python/`. Keep the ONNX files and the NPZ gallery together
under `models/`. Start the application from `cerberus/` so that relative
paths to the private configuration, Python interpreter and scripts resolve.

## Installation

Use a Raspberry Pi running Raspberry Pi OS with Python 3.10 or later and a SONOFF CAM-PT2 on the same local network. Enable RTSP and ONVIF on the camera and have its stream URL and ONVIF connection details ready.

From `cerberus/`, install the system packages listed in
[`apt-packages.txt`](apt-packages.txt). This includes the C toolchain, FFmpeg,
Python virtual-environment support, libcurl for upload URL validation,
`libcjson-dev` for metadata validation and `libsqlite3-dev` for the event store.
SQLite must provide `json_valid()`. The uploader uses libcurl for HTTPS transfers.

```sh
sudo apt update
xargs -r -a apt-packages.txt sudo apt install -y
```

In the same `cerberus/` directory, create the Python environment.

```sh
python3 -m venv --prompt cerberus .venv
.venv/bin/python -m pip install -r requirements.txt
```

[`requirements.txt`](requirements.txt) installs [`onvif-python`](https://pypi.org/project/onvif-python/0.4.7/) for the motion listener, and NumPy and `opencv-python-headless` for face analysis.

For a replacement SD card, follow [Raspberry Pi recovery](docs/raspberry-pi-recovery.md).
Keep system dependencies in the APT lists and Python dependencies in
`requirements.txt` whenever a new dependency is introduced.

## Build and test

Run GNU Make from `cerberus/`. The recorder uses Linux inotify and signalfd.
The default target builds only the recorder, linking libcurl, cJSON, libm and SQLite.

```sh
make -j4 cerberus cerberus_uploader
make test               # metadata and event store suites
make test-notification  # Linux Unix socket tests
```

The C11 build mirrors source directories under `build/`. For example,
`src/video/segment_buffer.c` produces `build/video/segment_buffer.o` and
`build/video/segment_buffer.d`. The compiler generates header dependencies
with `-MMD -MP`. GNU Make rebuilds affected objects and relinks their executables.
The recorder and the standalone tests share the validator and event store objects.
Running `make test` again reruns the tests even when compilation is up to date.

Use `CC`, `CPPFLAGS`, `CFLAGS`, `LDFLAGS` and `LDLIBS` to customize the build.
Run `make clean` before switching compilers or flags. It removes the listed
objects, dependency files and executables, leaving application data and
unrelated files in place. Older executables in the project root are outside
this build. Use the binaries in `bin/`.

| Component | Build command | Output |
|---|---|---|
| RTSP recorder | `make cerberus` | `bin/cerberus` |
| SQLite event store suite | `make test-event-store` | `bin/test_event_store`, then runs the tests |
| Metadata regression suite | `make test-metadata` | `bin/test_metadata_validator`, then runs the tests |
| [Event uploader](src/cerberus_uploader.c) | `make cerberus_uploader` | `bin/cerberus_uploader` |
| [Upload CLI](tests/upload_client_cli.c) | `make upload_client` | `bin/upload_client`, built separately with libcurl |
| Notification test | `make test-notification` | Runs `bin/test_uploader_notification` with a temporary Unix socket |

### Test an Atlas upload

With [Atlas](../atlas/README.md#quick-start)
running on the same machine, use a test clip and an unused event ID.
The CLI sends unversioned motion metadata and writes a real event.

```sh
make upload_client
./bin/upload_client http://127.0.0.1:8000/events/evt-1002 /path/to/test.mp4
```

## Camera setup and launch

At startup, `main()` calls `load_cerberus_config()` to populate a `CerberusConfig` structure.
[`include/core/cerberus_config.h`](include/core/cerberus_config.h) defines `CERBERUS_CONFIG_PATH` as
`.private/cerberus.conf`, relative to the working directory. Run Cerberus from
`cerberus/` so it can also find `.venv/bin/python` and the Python scripts.

On a new installation, create the private configuration from the example. Run these commands from `cerberus/` as the user who will run Cerberus.

```sh
install -d -m 700 .private
if [ ! -e .private/cerberus.conf ]; then
  install -m 600 cerberus.conf.example .private/cerberus.conf
fi
```

Open `.private/cerberus.conf` in a text editor and set the device, camera and upload server fields. Use one `KEY=value` per line without shell quotes. The local file is excluded from Git. Keep it owned by the account that runs Cerberus and readable only by that account.

| Field | Value |
|---|---|
| `DEVICE_ID` | Stable device identifier, e.g. `cerberus-01` |
| `CAMERA_ID` | Camera identifier and archive subdirectory, e.g. `main_camera` |
| `UPLOAD_URL` | HTTPS base URL of the upload server, e.g. `https://upload.local:8000`. Embedded credentials are rejected. |
| `RTSP_URL` | Full stream URL starting with `rtsp://` |
| `ONVIF_HOST` and `ONVIF_PORT` | Camera address and ONVIF service port (1–65535) |
| `ONVIF_USERNAME` and `ONVIF_PASSWORD` | ONVIF username and password |

All settings are required exactly once, including `UPLOAD_URL`. Existing configurations may use the former `ATLAS_URL` key instead. Both IDs must
contain 1–23 ASCII letters, digits, hyphens or underscores. The loader rejects unknown keys, empty values and symbolic links. Restart Cerberus after editing the file.

**Upgrading an existing installation.** If you have `.private/camera.conf`, copy its RTSP and ONVIF values into the new `.private/cerberus.conf` and set both IDs and the HTTPS URL. Use `CAMERA_ID=main_camera` to keep the previous archive layout. Rebuild with `make cerberus` to pick up the renamed `cerberus_config` module.

Only [`cerberus.conf.example`](cerberus.conf.example), which contains placeholders, belongs in the repository.

### Start the uploader and recorder

Run both processes from `cerberus/` under the same account. Set `UPLOAD_URL` to the private HTTPS base URL, omitting the trailing slash and event path. The uploader appends `/events/{event_id}`. For Atlas, route this URL to the [local listener](../atlas/README.md#quick-start) through an HTTPS reverse proxy.

In the first terminal, prepare the runtime directory after each boot and start the uploader.

```sh
make cerberus cerberus_uploader
sudo install -d -m 700 -o "$(id -un)" -g "$(id -gn)" /run/cerberus
./bin/cerberus_uploader
```

In the second terminal, start capture.

```sh
./bin/cerberus
```

<details>
<summary>Recognize the recorder at startup</summary>

<p align="center">
  <img src="../docs/images/cerberus.svg" width="144" alt="The block-character silhouette printed by the recorder, rendered in four shades">
</p>

The recorder prints the three-headed dog above the word CERBERUS. This rendering uses the character rows from [`print_cerberus_logo()`](src/core/io.c). The same silhouette inspired the module icon.

</details>

The default archive path is `events/YYYYMMDD/<CAMERA_ID>/evt-YYYYMMDDhhmmss/clip.mp4`. The day directory uses local time and the event ID uses UTC. Pass an archive root to keep the same layout on another disk.

```sh
./bin/cerberus /mnt/ssd/cerberus/events
```

Press **Ctrl+C** in each terminal or send **SIGTERM** to each process. The recorder cleans up the capture session and the uploader removes its socket.

## Face analysis

Cerberus launches [`src/python/face_recognition_video.py`](src/python/face_recognition_video.py) after saving each clip. The version 1 JSON includes `device_id`, `camera_id`, `type`, `started_at`, `duration_ms` and `recognition`. Observation timestamps are relative to the clip. When running manually, supply both IDs and the clip start in UTC. The standalone script defaults to five frames.

YuNet locates faces. The recognition engine aligns each face, extracts an SFace embedding and compares it with the reference centroids in a local gallery.

The two ONNX models are in `models/`. Place your matching `sface_gallery_centroid_v1.npz` in that directory to enable recognition. The engine checks that the gallery was built with those exact detector and encoder files. Keep the gallery and reference images local.

Run a manual analysis from `cerberus/` with the actual capture time and camera identifiers.

```sh
.venv/bin/python src/python/face_recognition_video.py --frames 7 --device-id cerberus-01 \
  --camera-id main_camera --started-at 2026-12-19T14:02:00Z -- path/to/clip.mp4
```

### Recognition metadata validation

After Python closes stdout and exits successfully, Cerberus checks the collected
output against the current FIFO entry before releasing it. The response must
contain one UTF-8 JSON object with unique contract keys.

| Required fields | Accepted values |
|---|---|
| `schema_version`, `type` | Numeric `1` and the string `"motion"` |
| `device_id`, `camera_id`, `started_at` | Exact matches for the configured IDs and the queued clip's UTC start |
| `duration_ms` | A positive finite integer or `null` when duration is unknown |
| `recognition.status` | `"completed"` or `"failed"` |
| `recognition.observations` | An array of objects. It may be empty and must be empty for `"failed"`. |

Each observation requires a nonempty `face` string and two equally sized,
nonempty arrays. Each `frame_index` entry is a finite nonnegative integer.
The corresponding `timestamp_seconds` entry is a finite nonnegative number
relative to the clip or `null` when timing is unavailable. Numeric checks use
cJSON's double-precision representation.

Cerberus forwards valid results unchanged alongside its normal console output.
On a child process failure or invalid result, it logs the error to stderr,
keeps the archived MP4 and advances the queue. The recorder can recover unfinished recognition jobs on restart.

### Validator regression tests

From `cerberus/`, run the [standalone tests](tests/test_metadata_validator.c)
with a C11 compiler and cJSON installed. No camera, models or Python environment
are required. Negative cases intentionally print diagnostics to stderr.
The final line reports the check and failure counts.

```sh
make test-metadata
# Optional, when the compiler and runtime support both sanitizers
make clean
make test-metadata CFLAGS="-g -fsanitize=address,undefined -fno-sanitize-recover=all"
make clean
```

## Proposed implementations

- [ ] Add a command to inspect delivery counts, retry times and the last error for each failed event.
- [ ] Add an operator command to requeue a failed delivery using its original clip and metadata.
