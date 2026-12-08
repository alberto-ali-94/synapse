#!/usr/bin/env python3
"""Recognize faces in sampled video frames and report the results as JSON."""

import argparse
import json
import math
import sys
from pathlib import Path

import cv2 as cv

from face_recognition_engine import CerberusRecognizer


def recognize_video(video_path, requested_frames, engine):
    """Sample a video and return recognition results and timestamps for those frames."""
    capture = cv.VideoCapture(str(video_path))
    try:
        if not capture.isOpened():
            raise OSError(f'Could not open video: {video_path}')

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

        fps = capture.get(cv.CAP_PROP_FPS)
        has_fps = math.isfinite(fps) and fps > 0
        sample_count = min(requested_frames, total_frames)
        sample_indices = {index * total_frames // sample_count for index in range(sample_count)}

        frames = []
        for frame_index in range(max(sample_indices) + 1):
            ok, frame = capture.read()
            if not ok:
                raise OSError(f'Could not read frame {frame_index} from {video_path}')
            if frame_index not in sample_indices:
                continue

            _, faces = engine.recognize_frame(frame)
            frames.append({
                'frame_index': frame_index,
                'timestamp_seconds': round(frame_index / fps, 3) if has_fps else None,
                'faces': faces,
            })
        return frames
    finally:
        capture.release()


def main():
    """Run recognition for a saved video and write one JSON result to stdout."""
    parser = argparse.ArgumentParser(description='Recognize faces in sampled video frames')
    parser.add_argument('video', type=Path, help='Video file to analyze')
    parser.add_argument('--frames', type=int, default=5, help='Number of frames to sample (default: 5)')
    args = parser.parse_args()
    if args.frames < 1:
        parser.error('--frames must be a positive integer')

    models_dir = Path(__file__).resolve().parent.parent / 'models'
    try:
        engine = CerberusRecognizer(models_dir)
        engine.load(models_dir / 'sface_gallery_centroid_v1.npz')
        frames = recognize_video(args.video, args.frames, engine)
        response = json.dumps({'video': str(args.video), 'frames': frames}, allow_nan=False)
    except (OSError, ValueError, KeyError, cv.error) as error:
        print(f'Video face recognition failed: {error}', file=sys.stderr)
        return 1

    print(response, flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
