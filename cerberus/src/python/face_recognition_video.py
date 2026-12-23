#!/usr/bin/env python3
"""Recognize faces in sampled video frames and report the results as JSON."""

import argparse
import json
import math
import sys
from pathlib import Path

import cv2 as cv

if __package__:
    from .face_recognition_engine import CerberusRecognizer
else:
    from face_recognition_engine import CerberusRecognizer


def recognize_video(video_path, requested_frames, engine):
    """Sample a video and return recognition results and timestamps for those frames."""
    capture = cv.VideoCapture(str(video_path))
    try:
        if not capture.isOpened():
            raise OSError(f'Could not open video: {video_path}')

        # Calculate how many frames are in the video
        frame_count = capture.get(cv.CAP_PROP_FRAME_COUNT)
        total_frames = int(frame_count) if math.isfinite(frame_count) else 0
        if total_frames <= 0:
            total_frames = 0
            while capture.grab():
                total_frames += 1
            if not total_frames:
                raise OSError(f'No readable frames in video: {video_path}')
            if not capture.open(str(video_path)):
                raise OSError(f'Could not reopen video: {video_path}')

        # Calculate how many Frame per Second are in the video
        fps = capture.get(cv.CAP_PROP_FPS)
        has_fps = math.isfinite(fps) and fps > 0
        duration_ms = round(total_frames/fps*1000) if has_fps else None
        sample_count = min(requested_frames, total_frames)
        sample_indices = set() # empty set

        for index in range(sample_count):
            # Distribute the sampling of the number of frames across the whole video
            frame_index = (index * total_frames) // sample_count
            sample_indices.add(frame_index)


        categories = {
            "non_riconosciuto": "Unknown",
            "incerto": "Uncertain",
            "non_valutabile": "Unusable",
        }
        responses = []
        faces_found = []
        # Check all the frames
        for frame_index in range(max(sample_indices) + 1):
            ok, frame = capture.read()
            if not ok:
                raise OSError(f'Could not read frame {frame_index} from {video_path}')

            # If selected frame is one of those to be selected
            if frame_index not in sample_indices:
                continue


            _, faces = engine.recognize_frame(frame) # Returns the original image and the list of results

            # Check if no faces have been found
            if not faces:
                continue

            for face in faces:
                name = face["identity"]
                # if there is no name, no face has been recognize
                # there are 3 possibilities: unkwown face, uncertain face, unusable face
                # use the status returned from the recognizer to determine the possibility
                if name is None:
                    name = categories[face["status"]]
                timestamp = round(frame_index / fps, 3) if has_fps else None

                # if the current face is not already found before
                if name not in faces_found:
                    faces_found.append(name)
                    responses.append({
                        "face": name,
                        "frame_index": [frame_index],
                        "timestamp_seconds": [timestamp],
                    })
                else:
                    for response in responses:
                        if response["face"] == name:
                            response["frame_index"].append(frame_index)
                            response["timestamp_seconds"].append(timestamp)
                            break

        return responses, duration_ms
    finally:
        capture.release()


def main():
    """Run recognition for a saved video and write one JSON result to stdout."""
    parser = argparse.ArgumentParser(description='Recognize faces in sampled video frames')
    parser.add_argument('video', type=Path, help='Video file to analyze')
    parser.add_argument('--frames', type=int, default=5, help='Number of frames to sample (default: 5)')
    parser.add_argument('--device-id', type=str, required=True, help='Unique identifier of the Cerberus device')
    parser.add_argument('--camera-id', type=str, required=True,help='Unique identifier of Cerberus camera')
    parser.add_argument('--started-at', type=str, required=True, help='Timestamp of beginning of the video')
    args = parser.parse_args()
    if args.frames < 1:
        parser.error('--frames must be a positive integer')

    models_dir = Path(__file__).resolve().parents[2] / 'models'
    try:
        engine = CerberusRecognizer(models_dir)
        engine.load(models_dir / 'sface_gallery_centroid_v1.npz')
        observations, duration_ms = recognize_video(args.video, args.frames, engine)

        metadata = {
            "schema_version": 1,
            "device_id": args.device_id,
            "camera_id": args.camera_id,
            "type": "motion",
            "started_at": args.started_at,
            "duration_ms": duration_ms,
            "recognition": {
                "status": "completed",
                "observations": observations
            }
        }
        response = json.dumps(metadata, allow_nan=False)

    except (OSError, ValueError, KeyError, cv.error) as error:
        print(f'Video face recognition failed: {error}', file=sys.stderr)
        return 1

    print(response, flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())




""" {
    "video": "events/20261208/main_camera/evt-20261208163434/clip.mp4",
    "frames": [
        {
            "face": "alberto",
            "frame_index": [30, 60, 90, 180],
            "timestamp_seconds": [1.0, 2.0, 3.0, 6.0]
        },
        {
            "face": "jessica",
            "frame_index": [90, 120],
            "timestamp_seconds": [3.0, 4.0]
        },
        {
            "face": "Unknown",
            "frame_index": [150, 180],
            "timestamp_seconds": [5.0, 6.0]
        }
    ]
} """
