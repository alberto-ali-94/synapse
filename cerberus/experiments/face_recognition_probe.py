#!/usr/bin/env python3
"""Offline YuNet/SFace recognition probe. No training, GUI, or network access.

Requires numpy and one OpenCV package exposing FaceDetectorYN/FaceRecognizerSF.
The saved gallery is private biometric data; keep it outside public repositories.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
import time

import cv2 as cv

def main():
    """Recognize a still image or crop and save an annotated JPEG and a JSON report."""
    root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path, help='Input PPM/JPG/PNG image')
    parser.add_argument('--models-dir', type=Path, default=root / 'models')
    parser.add_argument('--gallery', type=Path, default=None)
    parser.add_argument('--output-dir', type=Path, default=root / 'images/face_recognition')
    parser.add_argument('--crop', action='store_true', help='Input is an existing single-face crop')
    args = parser.parse_args()

    sys.path.insert(0, str(root / 'src'))
    from face_recognition_engine import CerberusRecognizer

    for api in ('FaceDetectorYN', 'FaceRecognizerSF'):
        if not hasattr(cv, api):
            parser.error(f'OpenCV {cv.__version__} does not provide {api}')
    gallery_path = args.gallery or args.models_dir / 'sface_gallery_centroid_v1.npz'
    try:
        started = time.perf_counter()
        engine = CerberusRecognizer(args.models_dir)
        metadata = engine.load(gallery_path)
        loaded = time.perf_counter()
        if args.crop:
            image = cv.imread(str(args.image))
            if image is None:
                raise ValueError(f'Cannot read image: {args.image}')
            result, _ = engine.recognize_crop(image)
            h, w = image.shape[:2]
            result['box'] = [0, 0, w, h]
            results = [result]
        else:
            image, results = engine.recognize_image(args.image)
        finished = time.perf_counter()
        args.output_dir.mkdir(parents=True, exist_ok=True)
        name = args.image.stem + '-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        image_out = args.output_dir / (name + '.jpg')
        json_out = args.output_dir / (name + '.json')
        annotated = image.copy()
        for row in results:
            x1, y1, x2, y2 = row['box']
            color = (0, 180, 0) if row['identity'] else (0, 150, 255)
            text = row['identity'] or row['status']
            if row.get('scores'):
                text += f" {max(row['scores'].values()):.3f}"
            cv.rectangle(annotated, (x1,y1), (x2,y2), color, 2)
            cv.putText(annotated, text, (x1,max(20,y1-8)), cv.FONT_HERSHEY_SIMPLEX, .65, color, 2)
        if not cv.imwrite(str(image_out), annotated):
            raise OSError(f'Cannot save annotated image: {image_out}')
        report = {
            'status': 'completed' if results else 'no_faces',
            'image': str(args.image), 'opencv_version': cv.__version__,
            'mode': 'crop' if args.crop else 'full_image',
            'gallery_counts': metadata['gallery_counts'],
            'threshold': metadata['threshold'], 'minimum_margin': metadata['margin'],
            'load_seconds': round(loaded-started, 4),
            'inference_seconds': round(finished-loaded, 4),
            'faces': results, 'annotated_image': str(image_out),
            'report_file': str(json_out),
            'limitations': 'Exploratory configuration; non_riconosciuto means no identity accepted, not proof of an unknown person. Scores are not probabilities. No liveness detection.'
        }
        with json_out.open('x', encoding='utf-8') as stream:
            json.dump(report, stream, indent=2, ensure_ascii=False)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, cv.error) as exc:
        print(json.dumps({'status':'error','message':str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
