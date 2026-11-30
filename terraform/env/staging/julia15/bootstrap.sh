#!/bin/sh
set -eu

mkdir -p /work/tmp /work/site
python -m pip --isolated install --no-cache-dir --disable-pip-version-check \
  --only-binary=:all: --target=/work/site \
  'torch @ https://download-r2.pytorch.org/whl/cpu/torch-2.9.1%2Bcpu-cp312-cp312-manylinux_2_28_aarch64.whl#sha256=3bf9b442a51a2948e41216a76d7ab00f0694cfcaaa51b6f9bcab57b7f89843e6' \
  tokenizers==0.22.2 safetensors==0.7.0 numpy==2.2.6

python /bootstrap/download.py
