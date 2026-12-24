#!/usr/bin/env bash
# Optional, local dog/cat detector. Source: chuanqi305/MobileNet-SSD (VOC).
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p models
base=https://raw.githubusercontent.com/chuanqi305/MobileNet-SSD/bb17b6c3eef36d80be441ae8e5339be66e8e3b7a
download() {
    if [ ! -s "models/$2" ]; then
        curl --fail --location --retry 2 -o "models/$2.tmp" "$base/$1"
        mv "models/$2.tmp" "models/$2"
    fi
}
download deploy.prototxt pet_deploy.prototxt
download mobilenet_iter_73000.caffemodel pet_mobilenet.caffemodel
.venv/bin/python -c 'import cv2; cv2.dnn.readNetFromCaffe("models/pet_deploy.prototxt", "models/pet_mobilenet.caffemodel"); print("Husdjursmodell klar")'
