"""YOLOv5 训练辅助（官方 ultralytics/yolov5 仓库 train.py）。"""
from __future__ import annotations

import logging
import urllib.request
from pathlib import Path
from typing import Optional

from app.core.config import settings

logger = logging.getLogger(__name__)

YOLOV5_RELEASE_TAG = "v7.0"
YOLOV5_WEIGHT_MIRRORS = [
    f"https://github.com/ultralytics/yolov5/releases/download/{YOLOV5_RELEASE_TAG}",
    f"https://ghfast.top/https://github.com/ultralytics/yolov5/releases/download/{YOLOV5_RELEASE_TAG}",
]


def is_yolov5_model(model_type: str) -> bool:
    name = (model_type or "").lower().strip()
    return name.startswith("yolov5") or name in {"yolo5n", "yolo5s", "yolo5m", "yolo5l", "yolo5x"}


def normalize_yolov5_type(model_type: str) -> str:
    name = (model_type or "yolov5s").lower().strip()
    if name.startswith("yolo5") and not name.startswith("yolov5"):
        name = "yolov5" + name[4:]
    if not name.startswith("yolov5"):
        name = f"yolov5{name}"
    allowed = {"yolov5n", "yolov5s", "yolov5m", "yolov5l", "yolov5x"}
    if name not in allowed:
        return "yolov5s"
    return name


def yolov5_root() -> Path:
    return Path(settings.YOLOV5_ROOT)


def ensure_yolov5_repo() -> Path:
    root = yolov5_root()
    train_py = root / "train.py"
    if not train_py.is_file():
        raise FileNotFoundError(
            f"未找到 YOLOv5 训练代码: {train_py}。请重新构建 GPU 镜像（含 vendor/yolov5）。"
        )
    return root


def download_yolov5_weights(model_type: str, models_dir: Optional[Path] = None) -> Path:
    """下载 YOLOv5 预训练权重到 models/ 目录。"""
    model_type = normalize_yolov5_type(model_type)
    dest_dir = Path(models_dir or "models")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{model_type}.pt"
    if dest.is_file() and dest.stat().st_size > 1024 * 1024:
        return dest.resolve()

    errors = []
    for base in YOLOV5_WEIGHT_MIRRORS:
        url = f"{base}/{model_type}.pt"
        try:
            logger.info("Downloading YOLOv5 weights from %s", url)
            req = urllib.request.Request(url, headers={"User-Agent": "myolotrain-yolov5"})
            with urllib.request.urlopen(req, timeout=300) as resp:
                data = resp.read()
            if len(data) < 1024 * 1024:
                raise RuntimeError(f"file too small ({len(data)} bytes)")
            dest.write_bytes(data)
            logger.info("YOLOv5 weights saved: %s (%s bytes)", dest, len(data))
            return dest.resolve()
        except Exception as exc:
            errors.append(f"{url}: {exc}")
    raise RuntimeError("YOLOv5 权重下载失败:\n" + "\n".join(errors))


def resolve_dataloader_workers(cpu_cores) -> int:
    """DataLoader 进程数。未指定 CPU 核数时为 4；核数多时最多 8。"""
    cores = int(cpu_cores) if cpu_cores else 4
    # 多 worker 依赖 /dev/shm；compose 已设 16gb，4~8 较稳
    return min(8, max(4, cores if cores <= 8 else max(4, cores // 2)))


def render_yolov5_train_script(
    *,
    device_type: str,
    cpu_cores: int,
    gpu_memory: int,
    model_type: str,
    dataset_yaml: Path,
    epochs: int,
    batch_size: int,
    img_size: int,
    amp_enabled: bool,
    output_dir: Path,
    weights_path: Path,
    resume_training: bool = False,
) -> str:
    """根据模板生成 YOLOv5 训练子进程脚本内容。"""
    template_path = settings.BASE_DIR / "app" / "templates" / "train_script_template_yolov5.py"
    content = template_path.read_text(encoding="utf-8")
    yolov5_root_str = str(settings.YOLOV5_ROOT).replace("\\", "/")
    workers = resolve_dataloader_workers(cpu_cores)
    return content.format(
        yolov5_root_str,
        device_type,
        cpu_cores,
        workers,
        gpu_memory,
        model_type,
        str(dataset_yaml).replace("\\", "/"),
        epochs,
        batch_size,
        img_size,
        "True" if amp_enabled else "False",
        str(output_dir).replace("\\", "/"),
        str(weights_path).replace("\\", "/"),
        "True" if resume_training else "False",
    )