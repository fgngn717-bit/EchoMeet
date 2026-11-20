# 声遇 EchoMeet

面向听障/听力障碍群体的户外多模态声源可视化与交流辅助系统 —— 科研基础版（V1.0 路线）。

> **当前阶段：P0 工程初始化（V0.1 架构基础）。**
> 本仓库目前只有可运行的工程骨架：双窗口 UI 外壳、设备探测接口、统一配置/日志、测试入口。
> **尚未实现**：事件协议（P1）、真实音频/IMU/摄像头采集（P2/P3/P5）、GCC-PHAT 定位（P4）、
> 实验录制与回放（P6）、账号体系（P7）、NPC/字幕/AI 助手（V2.0+）。
> 所有硬件能力当前均为 **未连接 / 未验证（PENDING_HARDWARE）**，不存在任何"实测通过"的结论。

## 1. 环境要求

- Windows 11（Windows 10 理论可用，未验证）
- Python **3.12**（`>=3.12,<3.13`，其他版本会被拒绝）
- 无需任何硬件即可启动（模拟模式）

## 2. 一键安装 / 启动 / 诊断

在工程根目录（本 README 所在目录）双击或命令行执行：

| 脚本 | 作用 |
|---|---|
| `install.bat` | 创建 `.venv`（Python 3.12）并以开发模式安装全部依赖 |
| `start.bat` | 启动科研控制台 + 眼镜模拟器双窗口（缺环境时自动先安装） |
| `doctor.bat` | 输出真实环境诊断：Python、依赖、音频输入、COM 口、磁盘、Git |

脚本均使用 UTF-8（`chcp 65001`），支持含空格/中文的路径，不依赖固定盘符。

若 `py -3.12` 启动器不可用，可先设置环境变量指定解释器再安装：

```bat
set ECHOMEET_PYTHON=D:\path\to\python312\python.exe
install.bat
```

若 PyPI 官方源下载缓慢，可设置国内镜像后安装（本机实测中科大镜像较快）：

```bat
set ECHOMEET_PIP_INDEX=https://mirrors.ustc.edu.cn/pypi/simple
install.bat
```

等价的 PowerShell / 手动命令：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m echomeet.app.main      # 启动双窗口
.\.venv\Scripts\python.exe -m echomeet.tools.doctor  # 环境诊断
.\.venv\Scripts\python.exe -m pytest                 # 运行测试
```

## 3. 无硬件启动说明

- 启动后控制台顶部显示 **“模拟模式 SIMULATED”** 横幅；设备面板对未接入设备如实显示
  `NOT_CONNECTED` / `NOT_VERIFIED`，绝不显示绿色"通过"。
- 眼镜模拟器（HUD）独立窗口：左侧圆形雷达占位（无伪造方向点），右侧字幕区仅保留布局并标注
  "尚未启用（V2.0 计划）"；背景不使用 Unity/虚拟 3D 场景。
- 两个窗口共享同一个应用上下文（配置、设备状态、日志）。统一事件总线与 `session_id`
  生命周期在 P1 实现，当前会话显示"未开始"。

## 4. 目录结构

```text
EchoMeet/
├── pyproject.toml            # 工程与依赖定义（src layout，Python 3.12）
├── install.bat / start.bat / doctor.bat
├── configs/
│   ├── default.toml          # 统一默认配置（不含任何密钥）
│   └── examples/             # 通道映射/IMU 装配示例（均为未验证占位）
├── src/echomeet/
│   ├── app/                  # 组合根：bootstrap（应用上下文）、main（双窗口入口）
│   ├── core/                 # 配置、日志、错误、设备状态/源模式、协议版本常量
│   ├── devices/              # 设备适配层（不依赖 UI）
│   │   ├── audio/            #   音频端点探测（P2 才做通道验证/采集）
│   │   ├── imu/              #   串口枚举（P3 才做 WIT 协议解析）
│   │   └── camera/           #   摄像头接口占位（P5 实测）
│   ├── sources/              # live/replay/simulated 统一数据源（P1 实现）
│   ├── algorithms/           # doa / motion（P4 实现，无 Qt 依赖）
│   ├── experiments/          # 实验仓库/manifest/回放（P6 实现）
│   ├── accounts/             # 管理员/成员双角色（P7 实现）
│   ├── services/             # 未来 AI 服务器/眼镜端接口合同（仅 Protocol 预留）
│   ├── ui/                   # console 科研控制台 + hud 眼镜模拟器 + 主题
│   └── tools/                # doctor 环境诊断 CLI
├── tests/                    # unit / integration / fixtures（pytest）
├── docs/                     # 需求规格、架构、路线图、提示词、环境与验收记录
├── logs/                     # 运行时日志（不入库）
└── experiments/              # 实验数据（运行时生成，不入库，原始数据只读保护）
```

依赖方向：`core` 不依赖任何上层；`devices/algorithms/experiments` 不依赖 UI；
`services` 仅预留协议，V1.0 禁止反向依赖；`app` 负责组合，`ui` 只消费状态。

## 5. 测试

```bat
.venv\Scripts\python.exe -m pytest -v
```

- `tests/unit`：配置加载/校验、版本号与协议版本区分、设备状态语义、无硬件探测诚实性。
- `tests/integration`：应用上下文组装、双窗口 offscreen 冒烟测试（无需显示器/硬件）。
- 硬件测试标记为 `@pytest.mark.hardware`，默认不运行；当前阶段没有任何硬件测试可执行。
- 核心模块测试不加载 PySide6；UI 冒烟测试使用 `QT_QPA_PLATFORM=offscreen`。

## 6. 配置与日志

- 统一配置：`configs/default.toml`（TOML，`tomllib` 读取，dataclass 校验）。
  启动可用 `--config 路径` 覆盖。**仓库内禁止写入密钥/口令**；本地私有配置用
  `configs/local*.toml`（已被 .gitignore 排除）。
- 统一日志：`logs/echomeet.log`（滚动，UTF-8）+ 控制台输出 + 控制台窗口日志面板。
- 软件版本号（`echomeet.__version__`）与事件协议版本号（`core.protocol.EVENT_SCHEMA_VERSION`）
  分开管理；正式事件 schema 在 P1 冻结。

## 7. 真实硬件状态（P0）

| 设备 | 状态 | 说明 |
|---|---|---|
| ReSpeaker XVF3800 麦克风阵列 | PENDING_HARDWARE | 仅做 Windows 音频端点枚举；四路原始通道验证属 P2/G1 |
| WT901C-TTL IMU | PENDING_HARDWARE | 仅枚举 COM 口；WIT 协议解析属 P3/G2 |
| USB 摄像头 | NOT_VERIFIED | P0 不打开摄像头；实景预览属 P5 |

## 8. 已知限制（P0）

1. 无事件总线/会话管理，双窗口仅共享静态上下文（P1 补齐）。
2. 设备"探测"只做枚举，不做任何采集、通道验证或姿态解析。
3. HUD 雷达为占位绘制，不显示任何方向估计；字幕区未启用。
4. 未实现实验录制/回放/SQLite 索引/账号。
5. `install.bat` 依赖本机已有 Python 3.12，不会自动下载安装 Python。

## 9. 文档索引（docs/）

- `01_声遇_最终需求规格与总体架构.md` —— 需求冻结基线
- `02_声遇_分阶段开发路线图与验收标准.md` —— P0–P10 路线与验收关卡
- `03_Codex_逐阶段开发提示词.md` —— 逐阶段开发指令
- `04_声遇_技术架构与接口设计详解.md` —— 模块边界/数据合同/线程/坐标
- `environment.md` —— 本机真实环境勘测记录
- `P0_验收记录.md` —— 本阶段实际测试输出与验收结论

## 10. 下一阶段（P1，待 P0 验收后启动）

统一 EventEnvelope 数据合同、monotonic_ns/UTC 双时间戳、Live/Replay/Simulated 三模式
DataSource 骨架、事件总线与会话生命周期、确定性模拟夹具与对应测试。