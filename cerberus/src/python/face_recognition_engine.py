"""Shared YuNet detection and SFace classification for Cerberus."""

import hashlib
import json
from pathlib import Path

import cv2 as cv
import numpy as np


IDENTITIES = ('alberto', 'jessica')

def unit_vector(value):
    """Return a finite, nonzero embedding normalized to unit length."""
    value = np.asarray(value, dtype=np.float32).reshape(-1)
    magnitude = np.linalg.norm(value)
    if not np.isfinite(value).all() or magnitude < 1e-08:
        raise ValueError('Embedding non valido')
    return value / magnitude


class CerberusRecognizer:

    def __init__(self, models_dir):
        """Load the YuNet detector and SFace encoder from the model directory."""
        self.models_dir = Path(models_dir)
        self.detector_path = self.models_dir / 'face_detection_yunet_2023mar.onnx'
        self.encoder_path = self.models_dir / 'face_recognition_sface_2021dec.onnx'
        for path in (self.detector_path, self.encoder_path):
            if not path.is_file():
                raise FileNotFoundError(path)
        self.detector = cv.FaceDetectorYN.create(str(self.detector_path), '', (320, 320), 0.6)
        self.encoder = cv.FaceRecognizerSF.create(str(self.encoder_path), '')
        self.centroids = None
        self.metadata = None

    def extract_crop(self, crop):
        """Align the dominant face in a crop and return its normalized embedding."""
        if crop is None or crop.size == 0:
            raise ValueError('Ritaglio non leggibile o vuoto')
        (h, w) = crop.shape[:2]
        scale = 320 / max(h, w)
        image = cv.resize(crop, (max(1, round(w * scale)), max(1, round(h * scale))))
        image = cv.copyMakeBorder(image, 64, 64, 64, 64, cv.BORDER_CONSTANT, value=(127, 127, 127))
        (h, w) = image.shape[:2]
        self.detector.setInputSize((w, h))
        (_, faces) = self.detector.detect(image)
        if faces is None:
            raise ValueError('Nessun volto nel ritaglio')
        areas = faces[:, 2] * faces[:, 3]
        order = np.argsort(areas)[::-1]
        if len(order) > 1 and areas[order[1]] > 0.5 * areas[order[0]]:
            raise ValueError('Più rilevazioni di dimensioni comparabili nel ritaglio')
        aligned = self.encoder.alignCrop(image, faces[order[0]])
        return (unit_vector(self.encoder.feature(aligned)), aligned)

    def load(self, path):
        """Validate the gallery and model hashes, then load the reference centroids."""
        with np.load(path, allow_pickle=False) as archive:
            centroids = archive['centroids'].copy()
            metadata = json.loads(str(archive['metadata'].item()))
        if metadata['identities'] != list(IDENTITIES) or centroids.shape != (2, 128):
            raise ValueError('Galleria incompatibile')
        if not np.isfinite(centroids).all() or not np.allclose(np.linalg.norm(centroids, axis=1), 1, atol=1e-05):
            raise ValueError('Centroidi non validi')
        for key, lower, upper in [('threshold', -1, 1), ('margin', 0, 2)]:
            value = metadata[key]
            if type(value) not in (int, float) or not lower <= value <= upper:
                raise ValueError(f'Galleria: {key} deve essere un numero tra {lower} e {upper}')
        for (key, path) in [('encoder_sha256', self.encoder_path), ('detector_sha256', self.detector_path)]:
            digest = hashlib.sha256()
            with path.open('rb') as model:
                for block in iter(lambda: model.read(1024 * 1024), b''):
                    digest.update(block)
            if digest.hexdigest() != metadata[key]:
                raise ValueError('Modello diverso da quello della galleria: ricostruire e rivalidare')
        (self.centroids, self.metadata) = (centroids, metadata)
        return metadata

    def classify_embedding(self, vector):
        """Compare an embedding with the centroids using the gallery threshold and margin."""
        if self.centroids is None:
            raise ValueError('Caricare o costruire la galleria')
        scores = self.centroids @ unit_vector(vector)
        order = np.argsort(scores)[::-1]
        (first, second) = order
        (best, gap) = (float(scores[first]), float(scores[first] - scores[second]))
        name = None
        if best < self.metadata['threshold']:
            status = 'non_riconosciuto'
        elif gap < self.metadata['margin']:
            status = 'incerto'
        else:
            (status, name) = ('riconosciuto', IDENTITIES[first])
        return dict(status=status, identity=name, scores={p: float(s) for (p, s) in zip(IDENTITIES, scores)}, margin=gap)

    def recognize_crop(self, crop):
        """Classify a face crop and return its result and aligned image."""
        if self.centroids is None:
            raise ValueError('Caricare o costruire la galleria')
        try:
            (vector, aligned) = self.extract_crop(crop)
        except ValueError as exc:
            return (dict(status='non_valutabile', identity=None, reason=str(exc), scores={}), None)
        return (self.classify_embedding(vector), aligned)

    def recognize_image(self, path):
        """Read an image from disk and recognize the faces in it."""
        image = cv.imread(str(path))
        if image is None:
            raise ValueError(f'Immagine non leggibile: {path}; usare PPM/JPG/PNG')
        return self.recognize_frame(image)

    def recognize_frame(self, image: np.ndarray) -> tuple[np.ndarray, list[dict]]:
        """Detect faces in an OpenCV BGR frame and compare them with the loaded gallery.

        Returns the original image and one result dictionary per detected face.
        Each result reports the recognition status and the face box in the
        original image coordinates. If no faces are detected, the list is empty.
        """
        (h, w) = image.shape[:2]
        small = image
        if max(h, w) > 960:
            scale = 960 / max(h, w)
            small = cv.resize(image, (max(1, round(w * scale)), max(1, round(h * scale))))
        (sh, sw) = small.shape[:2]
        self.detector.setInputSize((sw, sh))
        (_, faces) = self.detector.detect(small)
        results = []
        if faces is None:
            return (image, results)
        for face in faces:
            (x, y, fw, fh) = face[:4]
            (x1, y1) = (max(0, int(np.floor(x * w / sw))), max(0, int(np.floor(y * h / sh))))
            (x2, y2) = (min(w, int(np.ceil((x + fw) * w / sw))), min(h, int(np.ceil((y + fh) * h / sh))))
            result, _ = self.recognize_crop(image[y1:y2, x1:x2])
            result.update(box=[x1, y1, x2, y2], detector_score=float(face[-1]))
            results.append(result)
        return (image, results)
