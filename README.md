# 声遇 EchoMeet

面向听障/听力障碍群体的户外多模态声源可视化与交流辅助系统 —— 科研基础版（V1.0 路线）。

> **当前阶段：P1 完成（含后续阶段接口预留）。**
> 已实现：模块化工程骨架、双窗口 UI、统一 EventEnvelope（schema 1.0）、
> Session/EventBus、Live/Replay/Simulated 三模式 DataSource 骨架、确定性模拟夹具，
> 以及 P2–P7 全部核心接口的**预留**（ABC + 显式拒绝占位实现）。
> **尚未实现**：真实音频/IMU/摄像头采集（P2/P3/P5）、GCC-PHAT 定位（P4）、
> 实验录制与回放调度（P6）、账号体系（P7）、NPC/字幕/AI 助手（V2.0+）。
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
- 控制台「事件流」面板：点击 **开始模拟事件流** 建立会话并按时间表分发统一事件
  （音频帧/姿态/方向估计/相机帧引用，全部标注 simulated），结束后自动关闭会话。
- 眼镜模拟器（HUD）独立窗口：左侧雷达显示**模拟**方向点（amber，按事件有效期自动消失，
  明确标注"非实测"），右侧字幕区仅保留布局并标注"尚未启用（V2.0 计划）"；
  背景不使用 Unity/虚拟 3D 场景。
- 两个窗口订阅同一个 EventBus，共享同一 `session_id` 与事件流（P1 已实现）。

### 预留接口（P2–P7，全部为 ABC + 显式拒绝的占位实现）

| 接口 | 位置 | 实现阶段 | 关键约束 |
|---|---|---|---|
| `AudioCapture` / `MultichannelRecorder` | `devices/audio/capture.py` | P2/G1 | 只有实测独立四路原始麦才可 `raw_channels_verified=True` |
| `ImuStream` / `WitFrameParser` | `devices/imu/stream.py` | P3/G2 | 容忍粘连/半包/坏校验；yaw wrap；磁力计不作绝对方向 |
| `CameraStream` | `devices/camera/stream.py` | P5/G4 | 不可用时显示空状态，不得伪装实景 |
| `BufferRegistry`（Stub 已可用） | `sources/buffers.py` | P2/P5 实装 | buffer_id 唯一；不存在的 id 抛 KeyError |
| `DoaEstimator` / `ArrayGeometry` | `algorithms/doa/base.py` | P4/G3 | 无法定向输出 unknown；几何必须参数化 |
| `HeadMotionCompensator` | `algorithms/motion/compensator.py` | P4/G3 | 保留补偿前后结果；IMU 失效显式降级 |
| `ExperimentRepository` / `PlaybackController` | `experiments/repository.py` | P6/G5 | raw 文件 SHA-256 只读；跳时间清空过期 HUD |
| `AccountStore` | `accounts/store.py` | P7/G6 | Argon2id；日志无明文口令 |
| `RemoteHealthClient` / `GlassesLink` | `services/contracts.py` | V3.0 | 断连降级本地能力 |

占位实现（`Stub*`）调用即抛带阶段编号的显式异常（如"尚未实现（P2/G1）"），
不存在可被误用的"假可用"路径；契约测试见 `tests/unit/test_interface_contracts.py`。

### 事件协议（P1，schema 1.0）

- 统一信封 `core.events.EventEnvelope`：`schema_version / event_id / session_id /
  sequence / event_type / source_mode / source_id / monotonic_ns / utc / time_domain /
  coordinate_frame / calibration_id / confidence / expires_monotonic_ns / payload / origin`。
- payload 类型：`AudioPayload / ImuPayload / CameraPayload / DoaPayload / DeviceStatusPayload`；
  音频/视频大数据只携带 `buffer_id` 引用，不进入 JSON。
- 事件构造即校验；过期事件（`expires_monotonic_ns`）、来源模式与会话不一致、
  序号回绕都会被 EventBus **显式拒绝**，不存在静默覆写。
- 回放（`sources.replay`）会把事件重新封装为 replay 模式并平移时间戳，但 `event_id`
  与 `origin`（原始采集模式/源 ID）原样保留，可追溯到录制事件。
- JSON Schema 文档：`schemas/event_envelope.schema.json`（测试保证其与代码互洽）。
- 确定性夹具：`sources.scenarios`（固定/移动单声源、IMU 旋转、设备失联、过期事件、
  跳时间线、演示流），event_id 由 `(scenario_id, index)` 派生，重放/重建保持不变。

## 4. 目录结构

```text
EchoMeet/
├── pyproject.toml            # 工程与依赖定义（src layout，Python 3.12）
├── install.bat / start.bat / doctor.bat
├── schemas/
│   └── event_envelope.schema.json  # 事件信封 JSON Schema（schema 1.0，P1 冻结）
├── configs/
│   ├── default.toml          # 统一默认配置（不含任何密钥）
│   └── examples/             # 通道映射/IMU 装配示例（均为未验证占位）
├── src/echomeet/
│   ├── app/                  # 组合根：bootstrap（上下文+总线+会话）、main（双窗口入口）
│   ├── core/                 # 配置、日志、错误、状态、事件合同、时间基、角度、会话
│   ├── devices/              # 设备适配层（不依赖 UI）
│   │   ├── audio/            #   音频端点探测（P2 才做通道验证/采集）
│   │   ├── imu/              #   串口枚举（P3 才做 WIT 协议解析）
│   │   └── camera/           #   摄像头接口占位（P5 实测）
│   ├── sources/              # bus（事件总线）、base/live/replay/simulated、scenarios 夹具
│   ├── algorithms/           # doa / motion（P4 实现，无 Qt 依赖）
│   ├── experiments/          # 实验仓库/manifest/回放（P6 实现）
│   ├── accounts/             # 管理员/成员双角色（P7 实现）
│   ├── services/             # 未来 AI 服务器/眼镜端接口合同（仅 Protocol 预留）
│   ├── ui/                   # console 科研控制台 + hud 眼镜模拟器 + 事件桥 + 主题
│   └── tools/                # doctor 环境诊断 CLI
├── tests/                    # unit / integration / fixtures（pytest，含 helpers 工厂）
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

- `tests/unit`：配置加载/校验、版本号、设备状态语义、事件合同校验/序列化、
  会话与总线（过期拒绝/模式守卫/序号递增）、场景夹具确定性、模拟/回放/实时源、
  JSON Schema 一致性。
- `tests/integration`：应用上下文组装、双窗口 offscreen 冒烟、双窗口共享同一事件流。
- 硬件测试标记为 `@pytest.mark.hardware`，默认不运行；当前阶段没有任何硬件测试可执行。
- 核心模块测试不加载 PySide6；UI 冒烟测试使用 `QT_QPA_PLATFORM=offscreen`。

## 6. 配置与日志

- 统一配置：`configs/default.toml`（TOML，`tomllib` 读取，dataclass 校验）。
  启动可用 `--config 路径` 覆盖。**仓库内禁止写入密钥/口令**；本地私有配置用
  `configs/local*.toml`（已被 .gitignore 排除）。
- 统一日志：`logs/echomeet.log`（滚动，UTF-8）+ 控制台输出 + 控制台窗口日志面板。
- 软件版本号（`echomeet.__version__`）与事件协议版本号（`core.protocol.EVENT_SCHEMA_VERSION`）
  分开管理；事件 schema 已在 P1 冻结为 `1.0`（不兼容变更须升主版本）。

## 7. 真实硬件状态（P1）

| 设备 | 状态 | 说明 |
|---|---|---|
| ReSpeaker XVF3800 麦克风阵列 | PENDING_HARDWARE | 仅做 Windows 音频端点枚举；四路原始通道验证属 P2/G1 |
| WT901C-TTL IMU | PENDING_HARDWARE | 仅枚举 COM 口；WIT 协议解析属 P3/G2 |
| USB 摄像头 | NOT_VERIFIED | 未打开摄像头；实景预览属 P5 |

LiveSource 在 P2/P3/P5 之前对 `start()` 显式抛错，代码中不存在可发布 live 事件的路径。

## 8. 已知限制（P1）

1. 回放为同步顺序重放（`ReplaySource.publish_due`）；暂停/恢复/跳时间/变速属 P6。
2. `AudioPayload`/`CameraPayload` 只有 buffer_id 引用，BufferRegistry 本体在 P2/P5 实现。
3. DOA 夹具角度为合成数据，`algorithm="sim-gcc-phat/0-fixture"`，与真实 GCC-PHAT（P4）无关。
4. 设备"探测"仍只做枚举，不做任何采集、通道验证或姿态解析。
5. 未实现实验录制界面/SQLite 索引/账号（P6/P7）。
6. `install.bat` 依赖本机已有 Python 3.12，不会自动下载安装 Python。

## 9. 文档索引（docs/）

- `01_声遇_最终需求规格与总体架构.md` —— 需求冻结基线
- `02_声遇_分阶段开发路线图与验收标准.md` —— P0–P10 路线与验收关卡
- `03_Codex_逐阶段开发提示词.md` —— 逐阶段开发指令
- `04_声遇_技术架构与接口设计详解.md` —— 模块边界/数据合同/线程/坐标
- `environment.md` —— 本机真实环境勘测记录
- `P0_验收记录.md` / `P1_验收记录.md` —— 各阶段实际测试输出与验收结论
- `可复用环境盘点.md` —— 本机可复用软件/环境清单

## 10. 下一阶段（P2，XVF3800 硬件能力关卡 G1）

音频端点探测、官方固件通道布局核对、多通道录制与每路统计、`channel_map.json` 与
硬件验收报告；无设备时保持 PENDING_HARDWARE。