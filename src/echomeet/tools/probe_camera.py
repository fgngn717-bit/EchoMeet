"""摄像头探测与单帧截图 CLI（P5/G4）。

用途：验证摄像头是否真的可读，并把**一帧真实画面**存成 PNG 作为验收证据。

诚实性：
- 打不开就是打不开，报告里写清失败原因，**不生成任何占位图**；
- 只有真正读到非全黑帧才写图片；
- 报告明确记录分辨率、后端、取帧耗时。

用法::

    .venv\\Scripts\\python.exe -m echomeet.tools.probe_camera
    .venv\\Scripts\\python.exe -m echomeet.tools.probe_camera --index 0 --snapshot
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import date
from pathlib import Path

from echomeet import __version__
from echomeet.devices.camera.device import (
    CameraDevice,
    enumerate_cameras,
    is_frame_black,
)
from echomeet.devices.camera.device import _import_cv2


def probe(index: int, want_snapshot: bool, out_dir: Path) -> tuple[int, str]:
    """返回 (退出码, Markdown 报告)。"""
    lines = [
        "# 摄像头能力探测报告（P5/G4）",
        "",
        f"> 日期：{date.today().isoformat()}；软件 v{__version__}",
        "",
        "## 1. 枚举",
        "",
    ]
    cameras, detail = enumerate_cameras(max_index=4)
    lines.append(f"- {detail}")
    for cam in cameras:
        lines.append(f"  - {cam.describe()}")
    if not cameras:
        lines += [
            "",
            "**结论：本机无可读摄像头。** 实景预览将保持空状态，不使用伪装画面。",
            "",
        ]
        return 1, "\n".join(lines)

    lines += ["", "## 2. 打开与取帧", ""]
    device = CameraDevice(index=index, backend="auto")
    started = time.monotonic()
    try:
        device.open()
    except Exception as exc:  # noqa: BLE001
        lines.append(f"- **打开失败**：{exc}")
        lines.append("")
        return 2, "\n".join(lines)
    open_ms = (time.monotonic() - started) * 1000
    lines.append(f"- 打开耗时：{open_ms:.0f} ms")

    # 连续读 10 帧，统计成功率（真实设备常有首帧丢弃/自动曝光期黑帧）
    ok_count = 0
    black_count = 0
    first_good = None
    read_started = time.monotonic()
    for _ in range(10):
        result = device.read()
        if result.ok:
            ok_count += 1
            if first_good is None:
                first_good = result
        elif result.frame is not None:
            black_count += 1
    elapsed = time.monotonic() - read_started
    lines += [
        f"- 连续读取 10 帧：成功 {ok_count}，全黑 {black_count}，"
        f"耗时 {elapsed * 1000:.0f} ms（≈{10 / max(elapsed, 1e-6):.1f} fps）",
        f"- 诊断：{device.diagnostics.describe()}",
    ]

    exit_code = 0
    if first_good is None:
        lines += [
            "",
            "**结论：设备可打开但无法读到有效画面**（可能被其他程序占用）。",
            "实景预览必须显示错误状态，不使用伪装画面。",
            "",
        ]
        exit_code = 3
    else:
        lines += [
            f"- 有效帧分辨率：{first_good.width}×{first_good.height}",
        ]
        if want_snapshot and first_good.frame is not None:
            cv2 = _import_cv2()
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / "camera_snapshot.png"
            if cv2 is not None:
                cv2.imwrite(str(path), first_good.frame)
                lines.append(f"- 证据截图：`{path}`")
                lines.append(
                    f"  - 全黑判定：{is_frame_black(first_good.frame)}"
                    f"（均值 {float(first_good.frame.mean()):.1f}）"
                )
        lines += [
            "",
            "**结论：本机存在可读摄像头，实景预览可用。**",
            "注意：这只证明「能取到画面」，与声学定位能力无关。",
            "",
        ]
    device.close()
    return exit_code, "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="摄像头探测与单帧截图（P5/G4）")
    parser.add_argument("--index", type=int, default=0, help="摄像头索引")
    parser.add_argument(
        "--snapshot", action="store_true", help="保存一帧真实画面到 reports/ 作为证据"
    )
    parser.add_argument("--output", default=None, help="报告输出目录（默认 reports/）")
    args = parser.parse_args(argv)

    out_dir = Path(args.output) if args.output else Path("reports")
    exit_code, report = probe(args.index, args.snapshot, out_dir)
    print(report)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "camera_probe.md"
    path.write_text(report + "\n", encoding="utf-8")
    print(f"[提示] 报告已写入：{path}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
