#!/usr/bin/env python3
"""
Train local face recognizer (LBPH) from face_data/<name>/*.jpg images.
Run after adding photos:  python train_face_recognizer.py
Output: face_models/lbph_model.yml and face_models/labels.txt
Requires: opencv-contrib-python (for cv2.face).
"""

import os
import sys
import cv2
import numpy as np

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
FACE_DATA_DIR = os.path.join(SCRIPT_DIR, "face_data")
FACE_MODELS_DIR = os.path.join(SCRIPT_DIR, "face_models")
FACE_SIZE = (100, 100)

try:
    from cv2 import face
except (ImportError, AttributeError):
    print("ERROR: opencv-contrib-python is required for face recognition.")
    print("Install with: pip install opencv-contrib-python")
    sys.exit(1)


def _cascade_path():
    for p in [
        os.path.join(os.path.dirname(cv2.__file__), "data", "haarcascade_frontalface_default.xml"),
        getattr(cv2.data, "haarcascades", "") + "haarcascade_frontalface_default.xml",
        "/usr/share/opencv4/data/haarcascades/haarcascade_frontalface_default.xml",
        "/usr/share/opencv/haarcascades/haarcascade_frontalface_default.xml",
    ]:
        if p and os.path.isfile(p):
            return p
    return cv2.data.haarcascades + "haarcascade_frontalface_default.xml"


def collect_faces_and_labels():
    """Scan face_data/<name>/*.jpg, detect face in each, return (faces_gray_list, labels_list, id_to_name)."""
    cascade = cv2.CascadeClassifier(_cascade_path())
    if cascade.empty():
        print("ERROR: Could not load Haar cascade.")
        sys.exit(1)

    faces_list = []
    labels_list = []
    id_to_name = {}
    current_id = 0

    if not os.path.isdir(FACE_DATA_DIR):
        print(f"ERROR: {FACE_DATA_DIR} not found. Create it and add subfolders per person (e.g. face_data/sharath/).")
        sys.exit(1)

    for name in sorted(os.listdir(FACE_DATA_DIR)):
        dir_path = os.path.join(FACE_DATA_DIR, name)
        if not os.path.isdir(dir_path):
            continue
        id_to_name[current_id] = name
        count = 0
        for fname in os.listdir(dir_path):
            if not fname.lower().endswith((".jpg", ".jpeg", ".png")):
                continue
            path = os.path.join(dir_path, fname)
            img = cv2.imread(path)
            if img is None:
                continue
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
            rects = cascade.detectMultiScale(
                gray, scaleFactor=1.1, minNeighbors=5, minSize=(80, 80)
            )
            for (x, y, w, h) in rects:
                roi = gray[y : y + h, x : x + w]
                roi = cv2.resize(roi, FACE_SIZE, interpolation=cv2.INTER_LINEAR)
                faces_list.append(roi)
                labels_list.append(current_id)
                count += 1
        if count > 0:
            print(f"  {name}: {count} face(s)")
        current_id += 1

    return faces_list, labels_list, id_to_name


def main():
    print("Collecting faces from", FACE_DATA_DIR)
    faces_list, labels_list, id_to_name = collect_faces_and_labels()
    if not faces_list:
        print("ERROR: No faces found. Add images to face_data/<name>/*.jpg (e.g. face_data/sharath/).")
        sys.exit(1)

    os.makedirs(FACE_MODELS_DIR, exist_ok=True)
    labels_path = os.path.join(FACE_MODELS_DIR, "labels.txt")
    with open(labels_path, "w", encoding="utf-8") as f:
        for idx, name in sorted(id_to_name.items()):
            f.write(f"{idx} {name}\n")
    print("Labels saved to", labels_path)

    recognizer = face.LBPHFaceRecognizer_create()
    recognizer.train(faces_list, np.array(labels_list))
    model_path = os.path.join(FACE_MODELS_DIR, "lbph_model.yml")
    recognizer.save(model_path)
    print("Model saved to", model_path)
    print("Done. Restart main.py to use the new model.")


if __name__ == "__main__":
    main()
