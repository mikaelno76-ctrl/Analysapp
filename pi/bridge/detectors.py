"""
Ansiktsdetektorer. Bäst först:

  1. HailoScrfdDetector – SCRFD-2.5G på Hailo-8 (snabb, hittar små ansikten)
  2. YuNetDetector      – OpenCV YuNet på Pi:ns processor (om Hailo saknas)
  3. HaarDetector       – inbyggd i OpenCV, sista utväg (sämre, men finns alltid)

create_face_detector() väljer den första som fungerar.
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass

import cv2
import numpy as np

from .config import Config

log = logging.getLogger("pi_bridge")


@dataclass
class Face:
    box: tuple[int, int, int, int]        # x1, y1, x2, y2 i bildpixlar
    score: float
    landmarks: np.ndarray | None = None   # 5 punkter (ögon, näsa, mungipor) om de finns

    @property
    def size(self) -> int:
        return min(self.box[2] - self.box[0], self.box[3] - self.box[1])


class FaceDetector(ABC):
    name = "?"

    @abstractmethod
    def detect(self, frame_bgr: np.ndarray) -> list[Face]: ...

    def close(self) -> None:
        pass


# ------------------------------------------------------------------ hjälp

def letterbox(img: np.ndarray, size: tuple[int, int]) -> tuple[np.ndarray, float, int, int]:
    """Skala in bilden i size (h, w) utan att förvränga den. Returnerar bild, skala, pad_x, pad_y."""
    th, tw = size
    h, w = img.shape[:2]
    scale = min(tw / w, th / h)
    nw, nh = int(round(w * scale)), int(round(h * scale))
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
    out = np.zeros((th, tw, 3), np.uint8)
    px, py = (tw - nw) // 2, (th - nh) // 2
    out[py:py + nh, px:px + nw] = resized
    return out, scale, px, py


def nms(faces: list[Face], iou: float = 0.4) -> list[Face]:
    if not faces:
        return []
    boxes = [[f.box[0], f.box[1], f.box[2] - f.box[0], f.box[3] - f.box[1]] for f in faces]
    keep = cv2.dnn.NMSBoxes(boxes, [f.score for f in faces], 0.0, iou)
    return [faces[i] for i in np.array(keep).flatten()]


def _sigmoid_if_logits(x: np.ndarray) -> np.ndarray:
    if x.size and (x.min() < 0.0 or x.max() > 1.0):
        return 1.0 / (1.0 + np.exp(-x))
    return x


def decode_scrfd(outputs: dict[str, np.ndarray], input_hw: tuple[int, int],
                 score_threshold: float) -> list[tuple[np.ndarray, float, np.ndarray | None]]:
    """
    Avkodar SCRFD:s råa utdata (9 tensorer: poäng/ruta/punkter för steg 8, 16, 32)
    till rutor i modellens koordinater. Tensorerna känns igen på form (H, W, C):
    C=2 poäng, C=8 rutor, C=20 ansiktspunkter (2 ankare per position).
    """
    in_h, in_w = input_hw
    by_height: dict[int, dict[int, np.ndarray]] = {}
    for arr in outputs.values():
        a = np.asarray(arr, dtype=np.float32)
        if a.ndim == 4:            # (1, H, W, C)
            a = a[0]
        if a.ndim != 3:
            continue
        by_height.setdefault(a.shape[0], {})[a.shape[2]] = a

    results = []
    for h, group in sorted(by_height.items(), reverse=True):
        if 2 not in group or 8 not in group:
            continue
        stride = in_h // h
        w = group[2].shape[1]
        scores = _sigmoid_if_logits(group[2].reshape(-1))
        bbox = group[8].reshape(-1, 4) * stride
        kps = group[20].reshape(-1, 10) * stride if 20 in group else None

        ys, xs = np.mgrid[:h, :w]
        centers = np.stack([xs, ys], axis=-1).reshape(-1, 2).astype(np.float32) * stride
        centers = np.repeat(centers, 2, axis=0)          # 2 ankare per position

        idx = np.where(scores >= score_threshold)[0]
        for i in idx:
            cx, cy = centers[i]
            l, t, r, b = bbox[i]
            box = np.array([cx - l, cy - t, cx + r, cy + b], np.float32)
            lm = None
            if kps is not None:
                lm = kps[i].reshape(5, 2) + centers[i]
            results.append((box, float(scores[i]), lm))
    return results


# --------------------------------------------------------------- Hailo-8

_VDEVICE = None
_VDEVICE_LOCK = __import__("threading").Lock()


def shared_vdevice():
    """En enda anslutning till Hailo-chippet som alla modeller delar (schemaläggaren turas om)."""
    global _VDEVICE
    with _VDEVICE_LOCK:
        if _VDEVICE is None:
            from hailo_platform import HailoSchedulingAlgorithm, VDevice
            params = VDevice.create_params()
            params.scheduling_algorithm = HailoSchedulingAlgorithm.ROUND_ROBIN
            _VDEVICE = VDevice(params)
        return _VDEVICE


class HailoModel:
    """Tunn omslutning av HailoRT:s InferModel-API (hailo_platform)."""

    def __init__(self, hef_path: str):
        from hailo_platform import FormatType

        self.vdevice = shared_vdevice()
        self.infer_model = self.vdevice.create_infer_model(hef_path)
        self.infer_model.set_batch_size(1)
        self.infer_model.input().set_format_type(FormatType.UINT8)
        for out in self.infer_model.outputs:
            out.set_format_type(FormatType.FLOAT32)   # Hailo avkvantiserar åt oss
        self._configured_cm = self.infer_model.configure()
        self.configured = self._configured_cm.__enter__()
        shape = tuple(self.infer_model.input().shape)          # (H, W, C)
        self.input_hw = (int(shape[0]), int(shape[1]))
        self.output_shapes = {o.name: tuple(o.shape) for o in self.infer_model.outputs}

    def run(self, image_rgb: np.ndarray) -> dict[str, np.ndarray]:
        buffers = {n: np.empty(s, dtype=np.float32) for n, s in self.output_shapes.items()}
        bindings = self.configured.create_bindings(output_buffers=buffers)
        bindings.input().set_buffer(np.ascontiguousarray(image_rgb))
        self.configured.run([bindings], 2000)
        return {n: bindings.output(n).get_buffer() for n in self.output_shapes}

    def close(self) -> None:
        try:
            self._configured_cm.__exit__(None, None, None)
        except Exception:  # noqa: BLE001
            pass


class HailoScrfdDetector(FaceDetector):
    name = "hailo8-scrfd"

    def __init__(self, hef_path: str, score_threshold: float):
        self.model = HailoModel(hef_path)
        self.score_threshold = score_threshold
        log.info("Hailo-8 laddad: %s, indata %s, %d utdata",
                 hef_path, self.model.input_hw, len(self.model.output_shapes))

    def detect(self, frame_bgr: np.ndarray) -> list[Face]:
        img, scale, px, py = letterbox(frame_bgr, self.model.input_hw)
        outputs = self.model.run(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
        h, w = frame_bgr.shape[:2]
        faces = []
        for box, score, lm in decode_scrfd(outputs, self.model.input_hw, self.score_threshold):
            box = (box - [px, py, px, py]) / scale
            x1, y1, x2, y2 = np.clip(box, 0, [w - 1, h - 1, w - 1, h - 1]).astype(int)
            if x2 - x1 < 4 or y2 - y1 < 4:
                continue
            if lm is not None:
                lm = (lm - [px, py]) / scale
            faces.append(Face((x1, y1, x2, y2), score, lm))
        return nms(faces)

    def close(self) -> None:
        self.model.close()


# ------------------------------------------------------------ CPU-reserv

class YuNetDetector(FaceDetector):
    name = "cpu-yunet"

    def __init__(self, onnx_path: str, score_threshold: float):
        self.det = cv2.FaceDetectorYN.create(onnx_path, "", (320, 320), score_threshold, 0.3, 200)
        self._size = (0, 0)

    def detect(self, frame_bgr: np.ndarray) -> list[Face]:
        h, w = frame_bgr.shape[:2]
        # YuNet är snabb nog i ~640 px bredd på Pi 5
        scale = min(1.0, 640 / w)
        img = cv2.resize(frame_bgr, (int(w * scale), int(h * scale))) if scale < 1 else frame_bgr
        if img.shape[1::-1] != self._size:
            self._size = img.shape[1::-1]
            self.det.setInputSize(self._size)
        _, rows = self.det.detect(img)
        faces = []
        for r in rows if rows is not None else []:
            x, y, bw, bh = r[:4] / scale
            lm = r[4:14].reshape(5, 2) / scale
            faces.append(Face((int(max(0, x)), int(max(0, y)), int(min(w - 1, x + bw)),
                               int(min(h - 1, y + bh))), float(r[14]), lm))
        return faces


class HaarDetector(FaceDetector):
    name = "cpu-haar"

    def __init__(self):
        name = "haarcascade_frontalface_default.xml"
        dirs = [getattr(getattr(cv2, "data", None), "haarcascades", ""),
                "/usr/share/opencv4/haarcascades/", "/usr/share/opencv/haarcascades/"]
        self.cascade = None
        for d in dirs:
            c = cv2.CascadeClassifier(d + name) if d else None
            if c is not None and not c.empty():
                self.cascade = c
                break
        if self.cascade is None:
            raise RuntimeError("Haar-filen saknas i OpenCV-installationen")

    def detect(self, frame_bgr: np.ndarray) -> list[Face]:
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        rects = self.cascade.detectMultiScale(gray, 1.1, 5, minSize=(24, 24))
        return [Face((int(x), int(y), int(x + w), int(y + h)), 0.8) for x, y, w, h in rects]


def create_face_detector(cfg: Config) -> FaceDetector:
    # Diagnosen vill även se svaga träffar; motorn filtrerar sedan på cfg:s gräns.
    from dataclasses import replace
    return _create(replace(cfg, face_score_threshold=min(0.3, cfg.face_score_threshold)))


def _create(cfg: Config) -> FaceDetector:
    hef = cfg.model_path(cfg.scrfd_hef)
    if cfg.use_hailo:
        if hef.exists():
            try:
                return HailoScrfdDetector(str(hef), cfg.face_score_threshold)
            except Exception as e:  # noqa: BLE001
                log.error("Hailo-8 gick inte att starta (%s) – använder CPU istället", e)
        else:
            log.warning("Saknar %s – använder CPU istället (kör setup_pi.sh)", hef)
    yunet = cfg.model_path(cfg.yunet_onnx)
    if yunet.exists():
        try:
            return YuNetDetector(str(yunet), cfg.face_score_threshold)
        except Exception as e:  # noqa: BLE001
            log.error("YuNet gick inte att ladda: %s", e)
    log.warning("Använder Haar-detektorn (sämst) – kör setup_pi.sh för bättre modeller")
    try:
        return HaarDetector()
    except RuntimeError as e:
        log.error("Ingen ansiktsdetektor fungerar: %s", e)
        return NoDetector()


class NoDetector(FaceDetector):
    """Används bara om allt annat saknas – då hittas inga ansikten alls."""
    name = "saknas"

    def detect(self, frame_bgr: np.ndarray) -> list[Face]:
        return []
