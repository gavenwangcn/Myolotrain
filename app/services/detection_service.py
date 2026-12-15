import os
import uuid
import logging
import traceback
from pathlib import Path
from typing import Dict, Any, List, Optional

from fastapi import UploadFile, HTTPException
from sqlalchemy.orm import Session

from app.core.config import settings
from app.crud import detection_task, model
from app.models.detection_task import DetectionTask
from app.schemas.detection_task import DetectionTaskCreate, DetectionTaskUpdate

logger = logging.getLogger(__name__)

VIDEO_EXTENSIONS = {'.mp4', '.avi', '.mov', '.mkv', '.webm', '.flv', '.wmv', '.m4v'}


class _DetBox:
    def __init__(self, xyxy, conf, cls_id):
        import torch
        self.xyxy = torch.tensor([[float(v) for v in xyxy]], dtype=torch.float32)
        self.conf = torch.tensor(float(conf), dtype=torch.float32)
        self.cls = torch.tensor(float(cls_id), dtype=torch.float32)


class _DetBoxes:
    def __init__(self, boxes: List[_DetBox]):
        self._boxes = boxes

    def __iter__(self):
        return iter(self._boxes)

    def __len__(self):
        return len(self._boxes)


class _DetResult:
    def __init__(self, names, boxes: List[_DetBox], image):
        self.names = names
        self.boxes = _DetBoxes(boxes) if boxes else None
        self.im0 = image

    def save(self, filename: str) -> None:
        import cv2
        cv2.imwrite(filename, self.im0)


class YoloV5Detector:
    """用 vendor/yolov5 加载官方 YOLOv5 权重。Ultralytics 打不开这类 pt。"""

    def __init__(self, weights: str):
        import sys
        import torch

        root = str(settings.YOLOV5_ROOT)
        if root not in sys.path:
            sys.path.insert(0, root)
        from models.common import DetectMultiBackend

        self.device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
        self.model = DetectMultiBackend(weights, device=self.device, fp16=False)
        self.names = self._normalize_names(self.model.names)
        stride = self.model.stride
        self.stride = int(stride.max()) if hasattr(stride, "max") else int(stride)

    @staticmethod
    def _normalize_names(names):
        if isinstance(names, dict):
            return {int(k): str(v) for k, v in names.items()}
        return {i: str(name) for i, name in enumerate(names)}

    def _infer_array(self, im0, conf: float, iou: float) -> _DetResult:
        import numpy as np
        import torch
        from utils.augmentations import letterbox
        from utils.general import non_max_suppression, scale_boxes

        boxed = letterbox(im0, 640, stride=self.stride, auto=True)[0]
        chw = boxed[:, :, ::-1].transpose(2, 0, 1)
        chw = np.ascontiguousarray(chw)
        tensor = torch.from_numpy(chw).to(self.device).float() / 255.0
        if tensor.ndimension() == 3:
            tensor = tensor.unsqueeze(0)
        prediction = self.model(tensor)
        if isinstance(prediction, (list, tuple)):
            prediction = prediction[0]
        detected = non_max_suppression(prediction, conf, iou)[0]
        boxes = []
        if detected is not None and len(detected):
            detected[:, :4] = scale_boxes(tensor.shape[2:], detected[:, :4], im0.shape).round()
            for row in detected.tolist():
                boxes.append(_DetBox(row[:4], row[4], row[5]))
        return _DetResult(self.names, boxes, self._draw(im0, boxes))

    def _draw(self, image, boxes: List[_DetBox]):
        import cv2
        import numpy as np
        from PIL import Image, ImageDraw, ImageFont

        canvas = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        picture = Image.fromarray(canvas)
        draw = ImageDraw.Draw(picture)
        font_file = settings.STATIC_DIR / "fonts" / "Arial.Unicode.ttf"
        font = ImageFont.truetype(str(font_file), 18) if font_file.exists() else ImageFont.load_default()
        for box in boxes:
            x1, y1, x2, y2 = [int(v) for v in box.xyxy.tolist()[0]]
            cls_id = int(box.cls.item())
            conf = float(box.conf.item())
            label = f"{self.names.get(cls_id, cls_id)} {conf:.2f}"
            draw.rectangle([x1, y1, x2, y2], outline=(255, 0, 0), width=2)
            draw.text((x1, max(0, y1 - 20)), label, fill=(255, 0, 0), font=font)
        return cv2.cvtColor(np.array(picture), cv2.COLOR_RGB2BGR)

    def _predict_image(self, source: str, conf: float, iou: float) -> _DetResult:
        import cv2
        image = cv2.imread(source)
        if image is None:
            raise FileNotFoundError(f"无法读取图片: {source}")
        return self._infer_array(image, conf, iou)

    def __call__(self, source, conf=0.25, iou=0.45, verbose=False, **kwargs):
        return [self._predict_image(str(source), float(conf), float(iou))]

    def predict(self, source, conf=0.25, iou=0.45, stream=False, save=False, project=None, name="annotated", **kwargs):
        path = Path(source)
        if path.suffix.lower() in VIDEO_EXTENSIONS:
            frames = self._predict_video(path, float(conf), float(iou), bool(save), project, name)
            return frames
        result = self._predict_image(str(path), float(conf), float(iou))
        return iter([result]) if stream else [result]

    def _predict_video(self, path: Path, conf: float, iou: float, save: bool, project, name: str):
        import cv2
        capture = cv2.VideoCapture(str(path))
        writer = None
        try:
            fps = capture.get(cv2.CAP_PROP_FPS) or 25
            while True:
                ok, frame = capture.read()
                if not ok:
                    break
                result = self._infer_array(frame, conf, iou)
                if save and project and writer is None:
                    out_dir = Path(project) / name
                    out_dir.mkdir(parents=True, exist_ok=True)
                    height, width = result.im0.shape[:2]
                    out_file = out_dir / f"{path.stem}.mp4"
                    writer = cv2.VideoWriter(
                        str(out_file),
                        cv2.VideoWriter_fourcc(*"mp4v"),
                        fps,
                        (width, height),
                    )
                if writer is not None:
                    writer.write(result.im0)
                yield result
        finally:
            capture.release()
            if writer is not None:
                writer.release()


def load_for_detection(model_type: str, model_path: str):
    from app.services.yolov5_service import is_yolov5_model
    if is_yolov5_model(model_type or ""):
        return YoloV5Detector(model_path)
    from ultralytics import YOLO
    return YOLO(model_path)


def _is_video_file(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTENSIONS


def _boxes_to_detections(result) -> List[Dict[str, Any]]:
    detections = []
    boxes = result.boxes
    if boxes is None:
        return detections
    for box in boxes:
        detections.append({
            'class': int(box.cls.item()),
            'class_name': result.names[int(box.cls.item())],
            'confidence': float(box.conf.item()),
            'bbox': box.xyxy.tolist()[0],
        })
    return detections


def _save_image_results(results, output_dir: Path) -> None:
    import json
    for i, result in enumerate(results):
        result_path = output_dir / f"result_{i}.jpg"
        result.save(filename=str(result_path))
        json_path = output_dir / f"result_{i}.json"
        with open(json_path, 'w', encoding='utf-8') as f:
            json.dump(_boxes_to_detections(result), f, indent=2)


def _run_video_detection(
    yolo_model,
    input_path: Path,
    output_dir: Path,
    conf: float,
    iou: float,
    task_id: str,
) -> Dict[str, Any]:
    import json

    logger.info(
        "Detection task %s: video file %s, starting frame-by-frame inference",
        task_id, input_path.name,
    )

    frame_count = 0
    total_detections = 0
    sample_frames: List[Dict[str, Any]] = []

    results = yolo_model.predict(
        source=str(input_path),
        conf=conf,
        iou=iou,
        stream=True,
        save=True,
        project=str(output_dir),
        name="annotated",
        exist_ok=True,
        verbose=False,
    )

    for result in results:
        frame_count += 1
        detections = _boxes_to_detections(result)
        total_detections += len(detections)

        if frame_count == 1 or frame_count % 100 == 0:
            logger.info(
                "Detection task %s: video progress %d frames processed, current frame objects=%d",
                task_id, frame_count, len(detections),
            )

        if frame_count == 1 or frame_count % 500 == 0:
            sample_frames.append({
                "frame_index": frame_count,
                "detections": detections,
                "count": len(detections),
            })

    annotated_videos = [
        p for p in output_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS and p.name != input_path.name
    ]
    annotated_videos.sort(key=lambda p: p.stat().st_mtime, reverse=True)

    video_url = None
    if annotated_videos:
        video_rel_path = annotated_videos[0].relative_to(settings.STATIC_DIR)
        video_url = f"/static/{video_rel_path.as_posix()}"

    summary = {
        "media_type": "video",
        "frame_count": frame_count,
        "total_detections": total_detections,
        "sample_frames": sample_frames[:20],
        "video_url": video_url,
    }
    with open(output_dir / "video_summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    logger.info(
        "Detection task %s: video completed, frames=%d, total_objects=%d, output=%s",
        task_id, frame_count, total_detections, video_url or "none",
    )
    return summary

async def create_detection_task(
    db: Session,
    model_id: str,
    file: UploadFile,
    parameters: Dict[str, Any]
) -> DetectionTask:
    """
    Create a new detection task
    """
    # Check if model exists
    db_model = model.get(db, id=model_id)
    if not db_model:
        raise HTTPException(
            status_code=404,
            detail="Model not found",
        )

    # Generate unique ID for the detection task
    task_id = str(uuid.uuid4())

    # Create input and output directories
    input_dir = settings.UPLOADS_DIR / task_id
    output_dir = settings.RESULTS_DIR / task_id
    os.makedirs(input_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    # Save the uploaded file
    file_extension = Path(file.filename).suffix
    input_path = input_dir / f"input{file_extension}"
    with open(input_path, "wb") as buffer:
        content = await file.read()
        buffer.write(content)

    # Create detection task with all required fields
    obj_in_data = {
        "model_id": model_id,
        "parameters": parameters,
        "input_path": str(input_path),
        "output_path": str(output_dir),
        "status": "pending"
    }

    # 使用create_with_fields方法创建完整的记录
    db_task = detection_task.create_with_fields(db, obj_in=obj_in_data)

    # 在实际实现中，这将由后台任务处理
    # 现在，我们将执行实际的检测过程
    try:
        model_path = db_model.path
        logger.info("Detection task %s: loading model %s for file %s", task_id, model_path, input_path)
        if not os.path.exists(model_path):
            raise FileNotFoundError(
                "模型记录还在，但权重文件已经不在: "
                + str(model_path)
                + "。该文件原来放在训练目录里，删除训练任务时目录会被清掉。请重新训练并登记模型后再检测。"
            )

        yolo_model = load_for_detection(db_model.type, model_path)

        conf = parameters.get('conf_thres', 0.25)
        iou = parameters.get('iou_thres', 0.45)
        is_video = _is_video_file(input_path)
        media_type = 'video' if is_video else 'image'
        logger.info(
            "Detection task %s: running inference media=%s conf=%s iou=%s",
            task_id, media_type, conf, iou,
        )

        if is_video:
            summary = _run_video_detection(yolo_model, input_path, output_dir, conf, iou, task_id)
            updated_parameters = {
                **parameters,
                "media_type": "video",
                "frame_count": summary["frame_count"],
                "total_detections": summary["total_detections"],
            }
        else:
            results = yolo_model(str(input_path), conf=conf, iou=iou, verbose=False)
            _save_image_results(results, output_dir)
            updated_parameters = {**parameters, "media_type": "image"}

        db_task = detection_task.update(db, db_obj=db_task, obj_in={
            "status": "completed",
            "parameters": updated_parameters,
        })
        logger.info("Detection task %s: completed successfully", task_id)
    except Exception as e:
        error_msg = f"{type(e).__name__}: {e}"
        logger.error("Detection task %s failed: %s", task_id, error_msg)
        logger.error(traceback.format_exc())
        db_task = detection_task.update(db, db_obj=db_task, obj_in={
            "status": "failed",
            "parameters": {**parameters, "error": error_msg}
        })
        raise HTTPException(
            status_code=500,
            detail=f"Detection failed: {error_msg}",
        )

    return db_task

def get_detection_task(db: Session, task_id: str) -> DetectionTask:
    """
    Get a detection task by ID
    """
    db_task = detection_task.get(db, id=task_id)
    if not db_task:
        raise HTTPException(
            status_code=404,
            detail="Detection task not found",
        )
    return db_task

def get_detection_tasks(db: Session, skip: int = 0, limit: int = 100) -> List[DetectionTask]:
    """
    Get all detection tasks
    """
    return detection_task.get_multi(db, skip=skip, limit=limit)

def get_detection_result(db: Session, task_id: str) -> Dict[str, Any]:
    """
    Get the detection result for a task
    """
    # 获取任务信息
    db_task = detection_task.get(db, id=task_id)
    if not db_task:
        raise HTTPException(
            status_code=404,
            detail="Detection task not found",
        )

    # 检查任务状态
    if db_task.status != "completed":
        return {
            "status": db_task.status,
            "message": f"Detection task is {db_task.status}",
            "results": None
        }

    # 获取输出目录
    output_dir = Path(db_task.output_path)
    if not output_dir.exists():
        return {
            "status": "error",
            "message": "Output directory not found",
            "results": None
        }

    # 视频结果
    summary_path = output_dir / "video_summary.json"
    if summary_path.exists():
        import json
        with open(summary_path, 'r', encoding='utf-8') as f:
            summary = json.load(f)

        results = [{
            "media_type": "video",
            "video_url": summary.get("video_url"),
            "frame_count": summary.get("frame_count", 0),
            "total_detections": summary.get("total_detections", 0),
            "sample_frames": summary.get("sample_frames", []),
            "count": summary.get("total_detections", 0),
        }]
        return {
            "status": "completed",
            "message": f"Video detection completed: {summary.get('frame_count', 0)} frames processed",
            "results": results,
            "input_image": str(Path(db_task.input_path).name),
            "media_type": "video",
        }

    # 图片结果
    result_images = list(output_dir.glob("result_*.jpg"))
    result_jsons = list(output_dir.glob("result_*.json"))

    if not result_images or not result_jsons:
        return {
            "status": "error",
            "message": "No detection results found",
            "results": None
        }

    # 构建结果对象
    results = []
    for i, (img_path, json_path) in enumerate(zip(sorted(result_images), sorted(result_jsons))):
        # 读取JSON结果
        try:
            import json
            with open(json_path, 'r') as f:
                detections = json.load(f)

            # 构建相对URL路径
            img_rel_path = img_path.relative_to(settings.STATIC_DIR)
            img_url = f"/static/{img_rel_path.as_posix()}"

            results.append({
                "image_url": img_url,
                "detections": detections,
                "count": len(detections)
            })
        except Exception as e:
            print(f"Error loading detection result {json_path}: {e}")

    return {
        "status": "completed",
        "message": "Detection completed successfully",
        "results": results,
        "input_image": str(Path(db_task.input_path).name)
    }
