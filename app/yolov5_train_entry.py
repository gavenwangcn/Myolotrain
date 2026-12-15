"""在兼容补丁生效后运行 vendor/yolov5/train.py。"""
from __future__ import annotations

import os
import runpy
import sys

_APP_ROOT = os.path.abspath(os.environ.get("MYOLOTRAIN_ROOT", "/app"))


def apply_runtime_patches() -> None:
    """训练子进程不经过 FastAPI startup，须在这里补上已删除的第三方 API。"""
    from app.patches.numpy_compat import apply_patch as apply_numpy_compat_patch
    from app.patches.pillow_compat import apply_patch as apply_pillow_compat_patch
    from app.patches.torch_load_patch import apply_patch as apply_torch_load_patch

    apply_torch_load_patch()
    apply_numpy_compat_patch()
    apply_pillow_compat_patch()


def main() -> None:
    yolov5_root = os.path.abspath(os.environ.get("YOLOV5_ROOT", "/app/vendor/yolov5"))
    train_py = os.path.join(yolov5_root, "train.py")
    if not os.path.isfile(train_py):
        raise FileNotFoundError(train_py)

    # Docker 默认 /dev/shm 过小；file_system 用磁盘后备，避免 DataLoader 卡死
    import torch.multiprocessing as mp

    strategy = os.environ.get("PYTORCH_MULTIPROCESSING_SHARING_STRATEGY", "file_system")
    try:
        mp.set_sharing_strategy(strategy)
    except RuntimeError:
        pass

    # 须优先 yolov5 根目录，否则 models.common 等无法导入（/app 下无 models 包）
    for path in (yolov5_root, _APP_ROOT):
        while path in sys.path:
            sys.path.remove(path)
    sys.path.insert(0, _APP_ROOT)
    sys.path.insert(0, yolov5_root)

    apply_runtime_patches()
    os.chdir(yolov5_root)
    sys.argv = ["train.py", *sys.argv[1:]]
    runpy.run_path(train_py, run_name="__main__")


if __name__ == "__main__":
    main()