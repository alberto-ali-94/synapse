#!/usr/bin/env python3
"""Analyze a camera frame and send its face results to Cerberus on stdout."""

import argparse
from pathlib import Path
import sys

import cv2 as cv


def main():
    """Recognize faces in a still image and print one status line per face."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path, help='Camera frame in PPM format')
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root / 'src'))
    from face_recognition_engine import CerberusRecognizer

    models_dir = root / 'models'
    try:
        engine = CerberusRecognizer(models_dir)
        engine.load(models_dir / 'sface_gallery_centroid_v1.npz')
        _, faces = engine.recognize_image(args.image)
    except (OSError, ValueError, KeyError, cv.error) as exc:
        print(f'Face recognition failed: {exc}', file=sys.stderr)
        return 1

    # stdout is reserved for the C caller. On success, each face has one line.
    status_lines = {
        'non_riconosciuto': 'UNKNOWN',
        'incerto': 'UNCERTAIN',
        'non_valutabile': 'UNUSABLE',
    }
    lines = []
    for face in faces:
        if face['status'] == 'riconosciuto':
            lines.append(f"RECOGNIZED {face['identity'].upper()}")
        else:
            lines.append(status_lines[face['status']])
    print('\n'.join(lines) if lines else 'NO_FACE', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
