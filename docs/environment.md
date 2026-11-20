# EchoMeet 环境诊断（软件 v0.1.0 / 事件协议 1.0-draft）

## Python
  - 版本: 3.12.16（要求 3.12.x）
  - 解释器: D:\EchoMeet\.venv\Scripts\python.exe
  - 版本符合: 是
  - 系统: Windows 11 ()

## 依赖
  - PySide6: 已安装（6.12.0）
  - numpy: 已安装（2.5.5）
  - scipy: 已安装（1.18.1）
  - opencv-python: 已安装（4.14.0）
  - pyserial: 已安装（3.5）
  - sounddevice: 已安装（0.5.6）
  - pytest: 已安装（8.4.2）

## 设备（只读探测；未验证不等于通过）
  - [audio] audio-input: NOT_CONNECTED
    未发现名称含 'XVF3800' 的输入设备；当前系统共 10 个音频输入端点
  - [imu] wt901c-ttl: NOT_CONNECTED
    未配置或未发现 IMU 串口（当前可用串口：COM4、COM3）；WT901C 接入与验证属 P3/G2
  - [camera] camera-0: NOT_VERIFIED
    P0 未执行摄像头打开测试；实景预览与验证属 P5（PENDING_HARDWARE）

## 磁盘与工具
  - 工程目录 D:\EchoMeet 所在磁盘剩余: 137.8 GiB / 共 275.9 GiB
  - Git: git version 2.55.0.windows.5

> 硬件验收状态：XVF3800 / WT901C / 摄像头均为 PENDING_HARDWARE（P0 未实测）。
