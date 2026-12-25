#!/usr/bin/env bash
set -euo pipefail
root="$HOME/hailo-audio-test"
mkdir -p "$root/diarization"
cd "$root"
fetch() { if [ ! -s "$1" ]; then curl -fL -o "$1.tmp" "$2" && mv "$1.tmp" "$1"; fi; }
fetch yamnet.hef https://hailo-model-zoo.s3.eu-west-2.amazonaws.com/ModelZoo/Compiled/v2.20.0/hailo8/yamnet.hef
fetch labels.csv https://raw.githubusercontent.com/tensorflow/models/master/research/audioset/yamnet/yamnet_class_map.csv
cd diarization
[ -d .venv ] || python3 -m venv .venv
if [ ! -x .venv/bin/sherpa-onnx-offline-speaker-diarization ]; then
  .venv/bin/python -m pip install sherpa-onnx==2.0.4 sherpa-onnx-bin==2.0.4
fi
if [ ! -s sherpa-onnx-pyannote-segmentation-3-0/model.int8.onnx ]; then
  fetch segmentation.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2
  tar -xjf segmentation.tar.bz2
fi
fetch embedding.onnx https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx
echo 'Ljudlabbets modeller finns nu i' "$root"
