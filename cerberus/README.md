# Cerberus

Cerberus is the camera acquisition module in [Project Synapse](../README.md). It runs on a Raspberry Pi, listens for motion events from a SONOFF CAM-PT2 and archives the video around each event as an MP4. Cerberus then runs local face recognition on the saved clips.

## How capture works

1. **RTSP video.** FFmpeg reads the camera stream over TCP, copies the video track into MPEG-TS segments and writes their timestamps to a CSV index. The segments live in a temporary session under `/dev/shm/cerberus/`.
2. **Motion events.** A Python listener subscribes to ONVIF notifications, renews the subscription and sends a `MOTION` line to the C process through a pipe.
3. **Clip assembly.** Cerberus keeps recent segments in a circular buffer. On motion it selects one available segment from before the event and the next three. FFmpeg joins the selected segments in chronological order without re-encoding. The segment counts are defined in [`include/buf_seg_mgr.h`](include/buf_seg_mgr.h).
4. **Archive.** Cerberus writes the clip to a temporary file in the event directory and publishes it as `clip.mp4` after FFmpeg finishes. It then returns to listening.
5. **Face recognition.** Cerberus queues each saved clip for a Python process and keeps capturing while it runs. The script analyzes five sampled frames by default and writes one JSON record per clip to stdout.

## Installation

Use a Raspberry Pi running Raspberry Pi OS with Python 3.10 or later and a SONOFF CAM-PT2 on the same local network. Enable RTSP and ONVIF on the camera and have its stream URL and ONVIF connection details ready.

Install the C toolchain, FFmpeg and Python virtual-environment support on the Pi.

```sh
sudo apt update
sudo apt install build-essential ffmpeg python3 python3-venv
```

From the repository root, create the Python environment in `cerberus/`.

```sh
cd cerberus
python3 -m venv --prompt cerberus .venv
.venv/bin/python -m pip install -r requirements.txt
```

[`requirements.txt`](requirements.txt) installs [`onvif-python`](https://pypi.org/project/onvif-python/0.4.7/) for the motion listener, and NumPy and `opencv-python-headless` for face analysis.

## Camera setup and launch

On a new installation, create the private configuration from the example. Run these commands from `cerberus/` as the user who will run Cerberus.

```sh
install -d -m 700 .private
install -m 600 camera.conf.example .private/camera.conf
```

Open `.private/camera.conf` in a text editor and set the fields for your camera. Use one `KEY=value` per line without shell quotes. The local file is excluded from Git. Keep it owned by the account that runs Cerberus and readable only by that account.

| Field | Value |
|---|---|
| `RTSP_URL` | Full RTSP URL of the video stream |
| `ONVIF_HOST` and `ONVIF_PORT` | Camera address and ONVIF service port |
| `ONVIF_USERNAME` and `ONVIF_PASSWORD` | ONVIF username and password |

Only [`camera.conf.example`](camera.conf.example), which contains placeholders, belongs in the repository.

From `cerberus/`, build and run the program.

```sh
make cerberus
./cerberus
```

The default archive path is `events/YYYYMMDD/main_camera/evt-YYYYMMDDhhmmss/clip.mp4`. The day directory uses local time and the event ID uses UTC. Pass an archive root to keep the same layout on another disk.

```sh
./cerberus /mnt/ssd/cerberus/events
```

Press **Ctrl+C** or send **SIGTERM** to stop capture and clean up the temporary session.

## Face analysis

Cerberus launches [`src/face_recognition_video.py`](src/face_recognition_video.py) after saving each clip. The JSON includes the video path, sampled frame indices, estimated timestamps and face results. The same script can be run manually, along with the still-image and detection commands. YuNet locates faces. The recognition engine aligns each face, extracts an SFace embedding and compares it with the reference centroids in a local gallery.

The two ONNX models are in `models/`. Place your matching `sface_gallery_centroid_v1.npz` in that directory to enable recognition. The engine checks that the gallery was built with those exact detector and encoder files. Keep the gallery and reference images local.

From `cerberus/`, use the command for the output you need.

| Command | Output |
|---|---|
| [`experiments/face_detection.py`](experiments/face_detection.py) | Sampled frames, annotated JPEGs and face crops |
| [`src/face_recognition_video.py`](src/face_recognition_video.py) | JSON with sampled frame indices, estimated timestamps and face results |
| [`experiments/face_recognition.py`](experiments/face_recognition.py) | A line of recognition output per face in a still image |
| [`experiments/face_recognition_probe.py`](experiments/face_recognition_probe.py) | An annotated still image and a JSON report |

```sh
.venv/bin/python experiments/face_detection.py path/to/clip.mp4 images/face_detection/sonoff --frames 5
.venv/bin/python src/face_recognition_video.py path/to/clip.mp4 --frames 5
.venv/bin/python experiments/face_recognition.py path/to/frame.jpg
.venv/bin/python experiments/face_recognition_probe.py path/to/frame.jpg
```

## Manual CSI capture

The separate CSI utility captures a single RGB frame and saves it as a PPM. On a Pi with a working CSI camera stack, install `libcamera-dev` and `pkg-config`, then build and run it from `cerberus/`. [CSI capture API](docs/camera-c-api.md)

```sh
sudo apt install libcamera-dev pkg-config
make acquire_frame
mkdir -p images
./acquire_frame images/manual.ppm
```
