# YOLOv5 训练脚本（调用 vendor/yolov5/train.py）
import os
import sys
import subprocess


def main():
    try:
        yolov5_root = os.environ.get("YOLOV5_ROOT", "{}")
        if not os.path.isfile(os.path.join(yolov5_root, "train.py")):
            raise FileNotFoundError("YOLOv5 train.py 不存在: " + yolov5_root)

        device_type = "{}"
        cpu_cores = {}
        dataloader_workers = {}
        gpu_memory = {}
        model_type = "{}"
        dataset_yaml = r"{}"
        epochs = {}
        batch_size = {}
        img_size = {}
        amp = {}
        output_dir = r"{}"
        weights_path = r"{}"
        resume_training = {}

        print("\n\n=== YOLOv5 训练配置 ===")
        print("模型类型:", model_type)
        print("数据集:", dataset_yaml)
        print("轮数:", epochs)
        print("批量:", batch_size)
        print("DataLoader workers:", dataloader_workers)
        print("图像大小:", img_size)
        print("AMP:", amp)
        print("输出目录:", output_dir)
        print("权重:", weights_path)
        print("恢复训练:", resume_training)

        if device_type == "gpu" and gpu_memory == -1:
            print("\n=== 自动选择 GPU ===")
        elif device_type == "gpu":
            os.environ["CUDA_VISIBLE_DEVICES"] = "0"
            print("\n=== 使用 GPU 训练 ===")
        else:
            os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
            import torch
            torch.set_num_threads(int(str(cpu_cores)))
            print("\n=== 使用 CPU 训练，线程数:", cpu_cores, "===")

        if not os.path.exists(dataset_yaml):
            raise FileNotFoundError("数据集配置文件不存在: " + dataset_yaml)
        if not os.path.exists(weights_path):
            raise FileNotFoundError("权重文件不存在: " + weights_path)

        os.makedirs(output_dir, exist_ok=True)

        device_arg = "0" if device_type == "gpu" else "cpu"
        entry_script = os.path.join(
            os.environ.get("MYOLOTRAIN_ROOT", "/app"),
            "app",
            "yolov5_train_entry.py",
        )
        cmd = [
            sys.executable,
            entry_script,
            "--data",
            dataset_yaml,
            "--weights",
            weights_path,
            "--epochs",
            str(epochs),
            "--batch-size",
            str(batch_size),
            "--imgsz",
            str(img_size),
            "--project",
            output_dir,
            "--name",
            "exp",
            "--exist-ok",
            "--device",
            device_arg,
            "--workers",
            str(dataloader_workers),
            "--cache",
            "disk",
        ]
        # YOLOv5 v7 train.py 无 --amp 参数，AMP 由 train.py 内 check_amp() 自动决定
        if amp is False:
            print("提示: UI 已关闭 AMP，但 YOLOv5 v7 仍会在 GPU 上自动检测是否启用混合精度")
        if resume_training:
            cmd.append("--resume")

        print("\n=== 启动 YOLOv5 train.py ===")
        print(" ".join(cmd))
        print("工作目录:", yolov5_root)

        env = os.environ.copy()
        env["YOLOV5_ROOT"] = yolov5_root
        env["MYOLOTRAIN_ROOT"] = os.environ.get("MYOLOTRAIN_ROOT", "/app")
        env.setdefault("PYTORCH_MULTIPROCESSING_SHARING_STRATEGY", "file_system")
        thread_cap = str(max(1, min(4, int(cpu_cores) if cpu_cores else 4)))
        env.setdefault("OMP_NUM_THREADS", thread_cap)
        env.setdefault("MKL_NUM_THREADS", thread_cap)
        env.setdefault("OPENBLAS_NUM_THREADS", thread_cap)
        # 大 batch + pin_memory 时，pin 线程可能触发 CUDA OOM（cuMemHostAlloc）
        env.setdefault("PIN_MEMORY", "false")
        proc = subprocess.run(
            cmd,
            cwd=yolov5_root,
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError("YOLOv5 训练进程退出码: " + str(proc.returncode))

        print("\n=== Training completed successfully ===")
        print("Results saved to", os.path.join(output_dir, "exp"))

    except Exception as e:
        import traceback
        print("\n=== 训练过程中出现错误 ===")
        print(str(e))
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()