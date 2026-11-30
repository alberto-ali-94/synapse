# Cerberus

Cerberus is the Raspberry Pi acquisition module in [Project Synapse](../README.md). It captures a camera frame when a PIR sensor reports motion, then detects and recognizes faces using a local reference gallery.

## Hardware and runtime

- Raspberry Pi 3 B+ running Linux with GPIO character-device API v2.
- Raspberry Pi Camera Module 3 NoIR, accessed through libcamera.
- HC-SR501 PIR sensor, currently configured with its jumper in L mode.
- C application logic with a C++20 libcamera backend exposed through `include/camera.h`.

The current Raspberry Pi installation is console-only. Face detection and recognition use headless OpenCV.

The configured sensor connections are:

| HC-SR501 | Raspberry Pi connection |
|---|---|
| VCC | 5 V, physical pin 2 |
| GND | Ground, physical pin 6 |
| OUT | BCM GPIO18, physical pin 12 |

BCM numbering and physical header positions are different numbering schemes. These connections describe the HC-SR501 used in this build; verify the pin labels on the actual module before wiring. The earlier thermistor/button/LED circuit is documented separately in [Control Center](../docs/control-center.md).

## Build

The camera targets require GCC, a C++20-capable G++, Make, `pkg-config`, libcamera development headers and a working libcamera camera stack. The application also needs permission to access the camera and `/dev/gpiochip0`.

From `cerberus/`:

```sh
make camera-check
make cerberus
mkdir -p images/captured
```

Plain `make` builds the earlier `control_center` target from `legacy/control_center/` and the shared GPIO and I/O sources. Select `cerberus` explicitly for motion-triggered capture.

## Motion-triggered capture

```sh
./cerberus
```

The application requests both edges on BCM GPIO18 and waits using `poll`. A rising edge calls `acquire_and_save_frame` and starts recognition after the file is saved. A falling edge leaves the frame in place.

The default output is `images/captured/camera-frame.ppm`, a 640×480 RGB P6 PPM. Each capture overwrites the previous file. Supply a single output-path argument to choose another destination:

```sh
./cerberus images/motion.ppm
```

Relative paths are resolved from the working directory, and the destination directory must exist. Capture, save or recognition failures terminate the acquisition loop with a nonzero exit status. Stop the program with Ctrl+C or SIGTERM.

Capture, saving and recognition are synchronous. The GPIO loop waits for them to finish before reading another event. Latency, event backlog behavior and sustained operation have not yet been benchmarked. An already-high sensor output does not generate a retroactive rising edge when the program starts.

The application defaults libcamera logging to errors unless `LIBCAMERA_LOG_LEVELS` is already set. For camera diagnostics:

```sh
LIBCAMERA_LOG_LEVELS='*:INFO' ./cerberus
```

## Manual capture

The standalone executable takes one frame without waiting for the PIR:

```sh
make acquire_frame
./acquire_frame images/manual.ppm
```

Without a path argument, it writes `camera-frame.ppm` in the working directory. The camera API returns RGB bytes; the capture helpers write the PPM file. The default frame contains 921,600 pixel-data bytes plus the PPM header.

## Face detection

The script is [experiments/face_detection.py](experiments/face_detection.py), using OpenCV's `FaceDetectorYN` and `models/face_detection_yunet_2023mar.onnx`. Input and generated images are excluded from Git; provide an image to analyze.

Its current workflow is:

1. Load the image supplied as the first command-line argument.
2. Configure YuNet with the image width and height and a score threshold of 0.6.
3. Detect faces and bound crop coordinates to the image dimensions.
4. Copy each valid crop from the unannotated image.
5. Draw rectangles on a separate image and save JPEG outputs.

Output files are `face_1.jpg`, `face_2.jpg`, and so on, plus `yunet_result.jpg` for the annotated image, all inside the directory supplied as the second argument. A new run reuses these names; files left by a run with more faces are not removed automatically. No output is written when no faces are detected.

The script uses `opencv-python-headless` on the Pi; the installed version in the current setup is 4.14.0. No TensorFlow or Keras runtime is needed for this detector. From `cerberus/`, activate the Python environment and pass an input image and output directory:

```sh
python experiments/face_detection.py images/test_multiple_faces.jpeg images
```

Single-face and five-person photos have been checked on Mac. Detection, annotated-image saving and individual crop saving have also been run on the Raspberry Pi, with output transferred to the Mac for inspection. A large portrait initially produced partial detections; reducing the image to 25% resolved that case. Resizing is currently a manual experiment, not an automatic scale-selection pipeline.

Both arguments are required; relative paths use the working directory. The output directory must already exist, while the model is located relative to the script. An unreadable input or failed save returns a nonzero exit status; a completed analysis with no faces returns zero.

## Face recognition

After saving a frame, `cerberus` runs [src/face_recognition.py](src/face_recognition.py) with the image path. The script uses YuNet to locate faces and SFace to compare them with the reference gallery. It writes one result per detected face to stdout. The C program prints each line with the prefix `[C RECEIVED]`. Possible results are `RECOGNIZED <name>`, `UNKNOWN`, `UNCERTAIN` and `UNUSABLE`. A frame with no detected faces returns `NO_FACE`.

The Python environment needs NumPy and `opencv-python-headless` with `FaceDetectorYN` and `FaceRecognizerSF`. Launch from `cerberus/`. The current Pi configuration calls `/home/pi/projects/synapse/cerberus/.venv/bin/python`.

Keep `face_detection_yunet_2023mar.onnx`, `face_recognition_sface_2021dec.onnx` and the local `sface_gallery_centroid_v1.npz` in `models/`. The gallery must match the two ONNX models. The gallery, photos, datasets and generated face data are excluded from Git. Experimental models and alternate galleries are stored in `models/others/`.

To inspect recognition on a saved frame, run the [offline probe](experiments/face_recognition_probe.py) from `cerberus/`:

```sh
.venv/bin/python experiments/face_recognition_probe.py images/captured/camera-frame.ppm
```

The probe saves an annotated JPEG and a JSON report under `images/face_recognition/`. Pass `--gallery` with the path to an alternate gallery to test it with the same models.

## Next steps

- Validate the integrated capture and recognition workflow on the Raspberry Pi with the Camera Module 3 NoIR.
- Collect a face dataset across separate sessions and train a Keras recognizer with known/unknown evaluation.
- Add bounded frame history, event clips and Atlas event delivery.

The current implementation captures and analyzes still images.
