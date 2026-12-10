# 🧑‍💼 Attendance AI: Face-Recognition Attendance on NVIDIA DeepStream

Automatic office attendance from IP cameras, running on a single NVIDIA Jetson. Employees are checked in as soon as they appear on camera, with no badge or manual sign-in. Face detection, tracking and face embedding all run on the GPU inside one DeepStream pipeline; a small consumer matches faces in Qdrant and records attendance.

![DeepStream](https://img.shields.io/badge/DeepStream-6.3-76B900?logo=nvidia&logoColor=white)
![TensorRT](https://img.shields.io/badge/TensorRT-FP16-76B900?logo=nvidia&logoColor=white)
![YOLOv11](https://img.shields.io/badge/YOLOv11-face-111F68)
![Qdrant](https://img.shields.io/badge/Qdrant-vector_search-DC244C)
![Redis](https://img.shields.io/badge/Redis-Streams-DC382D?logo=redis&logoColor=white)

## Highlights

- **Several cameras on one Jetson.** RTSP streams are batched by `nvstreammux` (four cameras in the reference setup).
- **Two models in one pipeline.** YOLOv11n-face finds faces (primary `nvinfer`) and ArcFace `w600k_r50` turns each face into a 512-d embedding (secondary `nvinfer`), both as TensorRT FP16 engines.
- **Tracking instead of per-frame work.** The NvDCF tracker gives every person a track ID; the detector runs on every fifth frame, and each track sends a new embedding at most every 3 seconds.
- **Reliable check-ins.** A person is confirmed only when at least 3 of the last 5 matches of a track agree on the same identity, which filters out errors from side-on or blurred faces. A per-person cooldown (60 s by default) stops duplicate check-ins.
- **Easy integration.** Each check-in is published to the Redis Stream `attendance:events` for any backend to consume.
- **Dashboard.** A Flask web page on port 8888 shows the annotated live video, the attendance list in real time, and face management: register a person by uploading a photo, list and delete registered faces.
- **Self-healing.** One container runs the pipeline, the consumer and the dashboard under a supervisor that checks their health and restarts them if they stop. The annotated video is also served over RTSP.

## How it works

```mermaid
flowchart LR
    CAM[IP cameras<br/>RTSP] --> MUX[nvstreammux<br/>batch]
    MUX --> PGIE[nvinfer<br/>YOLOv11n-face]
    PGIE --> TRK[nvtracker<br/>NvDCF]
    TRK --> SGIE[nvinfer<br/>ArcFace w600k_r50]
    SGIE --> PROBE[pad probe<br/>embedding per track]
    PROBE -->|Redis queue| CONS[AI consumer]
    CONS --> QD[(Qdrant<br/>face vectors)]
    CONS -->|attendance:events| RS[(Redis Stream)]
    SGIE --> OSD[tiler + OSD<br/>names on boxes]
    OSD --> OUT[RTSP :8554]
    OUT --> DASH[Dashboard :8888]
```

1. DeepStream decodes the camera streams, detects faces, tracks them and computes embeddings on the GPU.
2. A pad probe reads the embeddings from the tensor metadata and queues them in Redis, one per track every few seconds.
3. The consumer searches Qdrant, applies the 3-of-5 rule and the cooldown, publishes the check-in, and writes the recognized name back so the video overlay can show it.

## Getting started

**Requirements:** NVIDIA Jetson with JetPack 5 (DeepStream 6.3), Docker with the NVIDIA container runtime, a Qdrant server, and the two ONNX models (YOLOv11n-face and InsightFace ArcFace `w600k_r50`, not included).

1. **Configure.**

   ```bash
   cp .env.example .env                                         # Qdrant URL and key, etc.
   cp src/configs/cameras.example.json src/configs/cameras.json # your cameras (git-ignored)
   ```

2. **Build the YOLO output parser** from [DeepStream-Yolo](https://github.com/marcoslucianops/DeepStream-Yolo) and copy it next to the nvinfer configs:

   ```bash
   git clone https://github.com/marcoslucianops/DeepStream-Yolo
   CUDA_VER=11.4 make -C DeepStream-Yolo/nvdsinfer_custom_impl_Yolo
   mkdir -p src/modules/deepstream/configs/nvdsinfer_custom_impl_Yolo
   cp DeepStream-Yolo/nvdsinfer_custom_impl_Yolo/libnvdsinfer_custom_impl_Yolo.so \
      src/modules/deepstream/configs/nvdsinfer_custom_impl_Yolo/
   ```

3. **Build the TensorRT engines** (FP16):

   ```bash
   /usr/src/tensorrt/bin/trtexec \
     --onnx=models/onnx/yolov11n-face/yolov11n-face.onnx \
     --saveEngine=models/trt-engines/yolo11n-face/yolov11n-face.onnx_b4_gpu0_fp16.engine \
     --fp16 --minShapes=images:1x3x640x640 --optShapes=images:4x3x640x640 --maxShapes=images:8x3x640x640

   /usr/src/tensorrt/bin/trtexec \
     --onnx=models/onnx/w600k_r50/w600k_r50.onnx \
     --saveEngine=models/trt-engines/w600k_r50/w600k_r50.engine \
     --fp16 --minShapes=input.1:1x3x112x112 --optShapes=input.1:4x3x112x112 --maxShapes=input.1:8x3x112x112
   ```

   `src/scripts/onnx_add_norm.py` can bake L2 normalization into the ArcFace ONNX model before conversion.

4. **Start everything.**

   ```bash
   sudo nvpmodel -m 0 && sudo jetson_clocks   # maximum Jetson performance
   docker compose up -d --build
   docker logs -f icare_deepstream
   ```

5. **Register people.** Put photos in `test_faces/<person>/` (git-ignored), then:

   ```bash
   docker exec -it icare_deepstream python3 src/scripts/register_face.py --all /app/test_faces
   docker exec -it icare_deepstream python3 src/scripts/register_face.py --list
   ```

   Or use the face management tab of the dashboard.

6. **Open the dashboard** at `http://<jetson-ip>:8888`, or watch the annotated stream at `rtsp://<jetson-ip>:8554/ds-output`.

## Tuning

| Setting | Where | Default | Effect |
|---|---|---|---|
| `batch-size` | `config_infer_primary_yolov11.txt` | 4 | Number of cameras batched together |
| `interval` | `config_infer_primary_yolov11.txt` | 4 | Frames skipped between detections (tracker fills the gaps) |
| `RECOGNITION_THRESHOLD` | environment | 0.4 | Minimum Qdrant similarity for a match |
| `CHECKIN_COOLDOWN` | environment | 60 | Seconds before the same person can check in again |

## Project structure

```
src/entrypoint.py         supervisor: starts, health-checks and restarts the three processes
src/modules/deepstream/   pipeline, camera sources, pad probe, nvinfer and tracker configs
src/modules/consumer/     Qdrant matching, 3-of-5 confirmation, cooldown, Redis Stream events
src/modules/web_dashboard/ Flask dashboard
src/scripts/              face registration, ONNX L2-norm, start/stop/monitor helpers
src/core/                 shared settings and model utilities
docker/                   DeepStream 6.3 image
```

## Notes and credits

- This is my DeepStream edge version of a team attendance product, shared as a portfolio sample. Photos, camera addresses and credentials have been removed.
- YOLO output parser: [DeepStream-Yolo](https://github.com/marcoslucianops/DeepStream-Yolo) (MIT). Face recognition model: [InsightFace](https://github.com/deepinsight/insightface) ArcFace. Parts of `src/core` are adapted from [InsightFace-REST](https://github.com/SthPhoenix/InsightFace-REST).
