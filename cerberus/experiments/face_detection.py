import argparse
import sys
from pathlib import Path

import cv2 as cv


def save_image(path, image):
    """Write an image and raise an error if OpenCV cannot save it."""
    if not cv.imwrite(str(path), image):
        raise OSError(f"Could not save image: {path}")


def save_frame_outputs(detector, frame, output_dir, frame_index):
    """Save a sampled frame, any valid face crops and the annotated frame."""
    stem = f"frame_{frame_index:04d}"
    save_image(output_dir / f"{stem}.jpg", frame)

    height, width = frame.shape[:2]
    detector.setInputSize((width, height))
    _, faces = detector.detect(frame)
    if faces is None:
        return 0

    annotated_frame = frame.copy()
    face_count = 0
    for face in faces:
        x, y, face_width, face_height = face[:4]
        x1 = max(0, min(width, int(x)))
        y1 = max(0, min(height, int(y)))
        x2 = max(0, min(width, int(x + face_width)))
        y2 = max(0, min(height, int(y + face_height)))
        if x2 <= x1 or y2 <= y1:
            continue

        face_count += 1
        save_image(output_dir / f"{stem}_face_{face_count}.jpg", frame[y1:y2, x1:x2])
        cv.rectangle(annotated_frame, (x1, y1), (x2, y2), (0, 255, 0), 2)

    if face_count:
        save_image(output_dir / f"{stem}_annotated.jpg", annotated_frame)
    return face_count


def main():
    """Run YuNet on sampled video frames and write the resulting JPEG files."""
    parser = argparse.ArgumentParser(description="Detect faces in sampled video frames")
    parser.add_argument("input_video", type=Path, help="Video to analyze")
    parser.add_argument("output_dir", type=Path, help="Output folder")
    parser.add_argument("--frames", type=int, default=5, help="Number of frames to sample (default: 5)")
    args = parser.parse_args()
    if args.frames < 1:
        parser.error("--frames must be a positive integer")

    capture = cv.VideoCapture(str(args.input_video))
    try:
        if not capture.isOpened():
            raise OSError(f"Could not open video: {args.input_video}")

        total_frames = int(capture.get(cv.CAP_PROP_FRAME_COUNT))
        if total_frames <= 0:
            total_frames = 0
            while capture.grab():
                total_frames += 1
            if total_frames <= 0:
                raise OSError(f"No readable frames in video: {args.input_video}")
            if not capture.open(str(args.input_video)):
                raise OSError(f"Could not reopen video: {args.input_video}")

        sample_count = min(args.frames, total_frames)
        sample_indices = {index * total_frames // sample_count for index in range(sample_count)}

        model = Path(__file__).resolve().parent.parent / "models" / "face_detection_yunet_2023mar.onnx"
        detector = cv.FaceDetectorYN.create(
            model=str(model), config="", input_size=(320, 320), score_threshold=0.6
        )
        args.output_dir.mkdir(parents=True, exist_ok=True)

        for frame_index in range(max(sample_indices) + 1):
            ok, frame = capture.read()
            if not ok:
                raise OSError(f"Could not read frame {frame_index} from {args.input_video}")
            if frame_index in sample_indices:
                face_count = save_frame_outputs(detector, frame, args.output_dir, frame_index)
                print(f"Frame {frame_index}: {face_count} face(s)")

        print(f"Saved {sample_count} sampled frame(s) to {args.output_dir}")
        return 0
    except (OSError, cv.error) as error:
        print(str(error), file=sys.stderr)
        return 1
    finally:
        capture.release()


if __name__ == "__main__":
    sys.exit(main())
