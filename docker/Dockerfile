# Engine image: VoxCPM2 speech synthesis served by nano-vllm-voxcpm, faster-whisper for
# transcription, SpeechBrain ECAPA for speaker similarity, and audio tools.
#
#   docker build -t fullcast-engine:dev docker
#   docker run --rm --gpus all -v fullcast-models:/models fullcast-engine:dev \
#       python /opt/fullcast/smoke_test.py --help
#
# fullcast-engine:dev is the image fullcast uses by default ([gpu] image in project.toml).
# Install and hardware: docs/install.md.
#
# Models are not baked in: they are downloaded on first use into /models (mount a volume
# there) at the revisions pinned in pinned_models.py.

# torch 2.8.0+cu128, Triton 3.4.0, Python 3.11. torch comes only from this image: the lock
# never installs or replaces it (tools/lock_engine_requirements.py).
FROM pytorch/pytorch:2.8.0-cuda12.8-cudnn9-devel@sha256:a7103283ea7113e10ae5d014bd2342acebda0bc53164b2f7b1dd6eb7a766bdb6

ARG SITE_PACKAGES=/opt/conda/lib/python3.11/site-packages

RUN apt-get update -qq \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Every package pinned with its hash; nothing is resolved at build time.
COPY requirements.lock /tmp/requirements.lock
RUN pip install --no-cache-dir --no-deps --require-hashes -r /tmp/requirements.lock \
    && rm /tmp/requirements.lock

# nano-vllm-voxcpm 2.0.4 (MIT, licence in patches/LICENSE.nanovllm-voxcpm) patches. The
# build fails if a target file is not the expected original or a patch no longer applies
# exactly.
# - nanovllm-lora-triton: Triton 3.4 rejects tl.dot with M == 1 in the LoRA shrink kernel.
# - nanovllm-prefix-cache-adapter: the prompt prefix cache ignored the LoRA adapter, so a
#   LoRA request reused KV computed without that LoRA.
COPY patches/ /opt/fullcast/patches/
RUN cd "$SITE_PACKAGES" \
    && printf '%s  %s\n' \
       f9be03a57cda21484df286fdc6b9c24240b37fbfd5d6b3794aa7a8e8eeae9f38 \
       nanovllm_voxcpm/lora_ops/triton_ops/lora_shrink_op.py \
       49ed926df5a6b68f75cdc32c345aa0489c0ce6603282a3d059814d4450c9d672 \
       nanovllm_voxcpm/engine/block_manager.py \
       | sha256sum --check --strict \
    && patch -p1 --forward --fuzz=0 --no-backup-if-mismatch \
       < /opt/fullcast/patches/nanovllm-lora-triton.patch \
    && patch -p1 --forward --fuzz=0 --no-backup-if-mismatch \
       < /opt/fullcast/patches/nanovllm-prefix-cache-adapter.patch

# Guard: the base torch is untouched, every installed package has its dependencies, and the
# ffmpeg from the base image's apt sources is the recorded one.
RUN python -c "import torch, triton; \
assert torch.__version__ == '2.8.0+cu128', torch.__version__; \
assert triton.__version__ == '3.4.0', triton.__version__; \
import nanovllm_voxcpm, flash_attn, faster_whisper, speechbrain, librosa, soundfile, pyloudnorm" \
    && pip check \
    && ffmpeg -hide_banner -version | head -n 1 | tee /opt/fullcast/ffmpeg-version.txt \
    && grep -q "^ffmpeg version 4.4.2-0ubuntu0.22.04.1 " /opt/fullcast/ffmpeg-version.txt

# Runtime scripts only; the benchmarks in bench/ are run with docker/ mounted.
COPY pinned_models.py smoke_test.py /opt/fullcast/
WORKDIR /opt/fullcast
CMD ["python", "/opt/fullcast/smoke_test.py", "--help"]
