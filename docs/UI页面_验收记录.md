# UI 页面层验收记录（P5 任务 1/2 + P6 页面 + P7 页面骨架）

> 日期：2026-11-20 · 环境：Windows 11 · Python 3.12.16 · PySide6 6.12.0
> 性质：**页面层软件实现完成；硬件未接入，所有依赖硬件的动作保持禁用/拒答状态。**
> 用户指示："硬件都还没有，先把页面部分都完成，留好接口。"

## 1. 页面清单与状态

### 1.1 科研控制台（7 个标签页）

| 标签页 | 内容 | 状态 |
|---|---|---|
| **实时监视** | 波形 / 频谱 / DOA 极坐标 / IMU 姿态四宫格 + 会话/方向/IMU/摄像头四个状态灯 + 事件流控制 + DOA 启停 | ✅ |
| **设备与探测** | 设备状态表、刷新、HUD 开关、环境诊断、音频/IMU 探测 | ✅（沿用 P2/P3） |
| **算法参数** | 8 个参数，**严格区分「即时生效」与「需重启」** | ✅ |
| **实验与回放** | 录制控制（授权门控）、实验列表、同步回放控件、评测报告查看 | ✅ |
| **标定** | 阵列几何表、通道映射表、标定动作（硬件未接入时禁用） | ✅ 接口预留 |
| **隐私与账户** | 隐私开关、账户状态、权限判定 | ✅ 接口预留 |
| **日志** | 运行日志（滚动 2000 行） | ✅（沿用 P1） |

### 1.2 实时绘图组件（`ui/widgets/plots.py`）

全部 **QPainter 手绘**，不依赖 QtCharts（高频刷新开销可控）：

- `WaveformPlot` —— 多通道波形，每通道保留 512 点滚动窗口，支持显示增益；
- `SpectrumPlot` —— 幅度谱柱状图（**worker 算好 dB 喂入，UI 不做 FFT**），
  自动降采样 128 柱，显示峰值频率/dB；
- `DoaPolarPlot` —— 极坐标三射线：数组系（琥珀）/ 头系（绿）/ 世界系（蓝），
  直观显示头动补偿前后；`valid=False` 时显示"未知（不输出猜测值）"；
- `ImuPosePlot` —— roll/pitch/yaw 三通道滑条 + 数据龄提示
  （>200 ms 显式标注"已过期，补偿将降级"）；
- `StatusLamp` —— 状态灯，**颜色之外必有文字**（可访问性要求）。

**诚实性**：所有绘图在无数据时显示明确空状态文案（如"等待音频（未启动数据源 /
未接入麦克风阵列）"），**绝不画假波形**。

### 1.3 参数面板（`ui/widgets/parameter_panel.py`）

- `ParamScope.LIVE`（即时生效）：显示增益、HUD 刷新率 —— 修改立刻通过
  `param_changed` 信号回调应用；
- `ParamScope.RESTART_REQUIRED`（需重启）：FFT 窗长、重叠率、阵元间距、
  能量门限、IMU 有效期 —— 修改只进入**待应用区**，面板亮起琥珀提示条：
  "已修改但**尚未生效**：…必须停止并重新启动对应数据源才会真正应用"；
- 测试锁定：**同一参数不得既是即时又是需重启**；需重启参数不得走即时通道。

### 1.4 实验面板（`ui/widgets/experiment_panel.py`）

- 录制控制：科研模式 / 录制授权 / 真值标注三个勾选框，
  **持久化提示实时反映组合状态**（未授权 → 琥珀色"不会持久化任何音视频"）；
- 实验列表：ID / 会话 / 事件数 / **真值（有/无）** / 音频（已存/未存）/ 完整性；
- 回放控件：载入、暂停/继续、进度条拖动（**拖动即跳转并触发 HUD 清空**）、
  0.5×/1×/2× 变速、位置显示；
- 报告查看：直接渲染 `derived/doa_evaluation.md`；占位文案明示
  "无真值标注的实验会显示「未验证」说明，并且不显示任何平均误差等数字"。

### 1.5 标定面板（`ui/widgets/calibration_panel.py`）

- 显示当前几何的 `calibration_id` 与**是否实测验证**：
  `sim-calib-linear` 显式标注"⚠ 未验证（合成几何假设）"；
- 阵列几何表（阵元/通道号/x/y/z）+ 琥珀提示"这是合成假设几何，不是实测结果"；
- 通道映射表列出 `EXPECTED_CHANNEL_ROLES`，每行标"待实测确认"；
- 三个标定动作按钮（通道核对/几何测量/IMU 归零）—— **设备 `is_usable=False`
  时一律禁用**，tooltip 写明"PENDING_HARDWARE，标定流程不可执行"；
  动作日志区显示音频/IMU 设备的真实探测状态。

### 1.6 隐私与账户面板（`ui/widgets/privacy_panel.py`）

- 账户状态显示"**未登录（账户系统未实现（P7 待接入））**"——不假装已登录；
- 登录按钮禁用，tooltip 写明"账户系统属 P7，尚未实现。此处不模拟登录成功状态"；
- `PermissionGate.can(action)` 当前**一律返回 False**，权限摘要区逐条列出
  五个敏感动作的拒绝原因，注明"以上是真实状态，不是占位符"；
- 隐私设置（`PrivacySettings`）支持本地 JSON 持久化 + 损坏文件回退默认值。

### 1.7 HUD 增强

- 右侧新增**方向/来源/置信状态条**：
  - 有效事件：`方向：-42.5°（数组系（未补偿头动））` +
    `置信：0.83 · 来源：模拟数据（simulated） · 坐标系：array`；
  - 无效事件：`方向：未知（静音或信号质量不足，不输出猜测值）`——**不显示角度**；
- `clear_transient_state()`：回放跳转时清空雷达点（防止旧方位残留误导）；
- 雷达图例更新："方向点按来源着色：amber=模拟 · 蓝=回放 · 绿=实时"。

## 2. 改动文件清单

**新建**：
- `src/echomeet/ui/widgets/__init__.py`、`plots.py`、`parameter_panel.py`、
  `experiment_panel.py`、`privacy_panel.py`、`calibration_panel.py`
- `tests/integration/test_ui_pages.py`（51 项）

**修改**：
- `ui/console/main_window.py` —— 重构为 QTabWidget 七标签页；
  `_on_event` 分发事件到各绘图组件；会话结束清空全部视图
- `ui/hud/hud_window.py` —— 方向/置信状态条、`clear_transient_state`、
  `SimulatedRadar.clear_points`、`_frame_label` 坐标系标签
- `app/bootstrap.py` —— `AppContext.__post_init__` 预置默认合成几何
  （标定面板未启动 DOA 源时也能如实展示当前假设）
- `tests/integration/test_hud_background.py` —— 新增 7 项 HUD 状态条测试
- `tests/integration/test_doa_ui.py` —— 标题断言 P4 → P5

## 3. 自动测试（实际执行）

命令：`.venv\Scripts\python.exe -m pytest -q`

**结果：503 passed, 6 deselected in ~47 s, 0 failed**
（P6 核心基线 445 → 新增 58 项页面层测试。）

| 文件 | 数量 | 覆盖点 |
|---|---:|---|
| test_ui_pages.py | 51 | 四种绘图空状态/喂数据/清空/缓冲上限；参数面板即时 vs 需重启分流、待应用提示、恢复默认；标定面板未验证标注、按钮禁用、通道角色待确认；隐私面板未登录真实态、权限全拒、设置损坏回退；实验面板授权提示、录制启停、真值列、无授权不落盘；控制台七标签装配、DOA 事件喂图、无效事件无角度 |
| test_hud_background.py（新增部分） | 7 | HUD 初始未知态、有效事件显示角度/置信/坐标系、无效事件隐藏角度、reliability=None 不崩、跳转清空雷达、模式/坐标系标签完备性 |

**实现过程中由测试暴露并修复的真实缺陷**：

1. **`MicPosition` 不可下标访问** —— 标定面板用 `mic[0]` 取坐标导致
   `TypeError`；改为属性访问 `mic.x/y/z`，表格增加通道号列。
2. **`EXPECTED_CHANNEL_ROLES` 导入路径错误** —— 实际在
   `devices.audio.probe` 而非猜测的 `channel_map` 模块。
3. **`DoaPayload.reliability` 为 None 时 UI 崩溃** —— `valid=False` 的事件
   没有可靠性值，`float(None)` 抛 `TypeError`；绘图组件与 HUD 状态条均改为
   None 容错（显示"—"）。
4. **参数面板 `notice_text()` 依赖 `isVisible()`** —— 窗口未 show 时恒为
   False，程序化检查误判；改为按待应用区是否有值判断。
5. **`ArrayGeometry.mics` 属性名** —— 不是 `microphones`。
6. **HUD 置信行拼接逻辑重复** —— 一次编辑残留两段 setText，清理为单段。

## 4. 页面与硬件边界（接口预留清单）

| 页面动作 | 当前行为 | 硬件接入后 |
|---|---|---|
| 标定-通道核对 | 按钮禁用（G1 未通过） | `CalibrationService` 执行核对，确认后写 `channel_map.json` 且 `verified=True` |
| 标定-几何测量 | 按钮禁用 | 实测阵元坐标替换 `sim-calib-linear` |
| 标定-IMU 归零 | 按钮禁用（G2 未通过） | 软件归零 + 漂移记录 |
| 账户登录 | 输入框禁用 + "未登录" | Argon2id 校验（P7） |
| 权限判定 | 全部拒绝 + 原因明示 | `PermissionGate` 按角色放行 |
| 实验录制 | 事件流可录；**音视频按授权门控**（已实现） | 音频/IMU worker 实时写入（服务层已就绪，UI 无需改） |
| 波形/频谱 | 空状态"等待音频" | ✅ **通路已打通**（见 §2），换数据源即可 |

**关键设计**：硬件接入只需在 worker 层喂数据、在服务层执行动作，
**页面层零修改** —— 所有数据入口都是 `push_*` 方法/Qt Signal，
所有硬件门槛都收敛在 `is_usable`/`PermissionGate`/授权勾选。

## 5. 硬件接入通路验证（第二轮，实测）

### 5.1 发现并修复的真实断点

核查"页面能否在硬件到位后接进去"时，发现**波形图与频谱图没有任何数据入口**：

- `WaveformPlot.push_samples()` / `SpectrumPlot.push_spectrum()` 定义完整、
  但全项目**零调用者** —— 硬件接上麦克风也不会出图。

### 5.2 已打通的完整链路

```
AudioLiveSource._read_loop（采集线程）
  └─ set_sample_callback(block)          ← 新增钩子（AudioLiveSource）
       └─ Qt Signal（跨线程排队投递）
            └─ UI 线程槽
                 ├─ WaveformPlot.push_samples(block)
                 └─ SpectrumPlot.push_spectrum(magnitudes_db, peak_freq_hz)
```

关键约束（均已测试锁定）：

| 约束 | 实现 | 测试 |
|---|---|---|
| 采集线程不做绘图 | `AudioVisualizer` 只搬运样本 | `test_worker_push_reaches_waveform` |
| FFT 在 worker 侧完成，UI 不做 FFT | `_compute_spectrum` 在采集线程执行 | `test_spectrum_computed_on_worker_side` |
| 跨线程投递正确 | Qt queued connection | `test_cross_thread_delivery` |
| 采样率必须真实 | `sample_rate_hz` 由配置传入 | `test_peak_frequency_scales_with_sample_rate` |
| 可视化异常不拖垮采集 | 回调异常被隔离 | `test_plot_exception_does_not_propagate_to_worker` |
| 丢帧可见 | `AudioBridgeStats.describe()` | `test_describe_flags_high_drop` |
| 无钩子的源不崩 | 返回 False | `test_attach_source_without_hook_returns_false` |

### 5.3 其他页面的接口就绪度

| 页面 | 数据入口 | 硬件到位后 |
|---|---|---|
| 波形/频谱 | `push_samples` / `push_spectrum` | ✅ 通路已实测打通 |
| DOA 极坐标 | `push_estimate(array/head/world)` | ✅ 事件驱动，已用真实事件验证 |
| IMU 姿态 | `push_pose(roll/pitch/yaw, age_ms)` | ✅ 事件驱动，已用真实事件验证 |
| HUD 实景 | `LiveBackground.on_frame` | ✅ 摄像头 #0 实测可用 |
| 标定 | `calibration_requested` 信号 | ⏳ 按钮禁用，待 G1/G2 |
| 账户 | `PermissionGate.can()` | ⏳ 一律 False，待 P7 |
| 实验录制 | `ExperimentService` | ✅ 服务层已就绪（授权门控生效） |

**结论**：波形/频谱是最后一块拼图，本轮已补齐并用模拟源端到端验证。
硬件到位后只需替换数据来源（`AudioLiveSource` → 真实 XVF3800），
**页面层零修改**。

## 6. 视觉升级（第二轮）

### 6.1 设计系统（`ui/theme.py` 重写）

- **表面层次**：bg `#0F1620` → panel `#18222F` → card `#1E2A38` → card_alt `#243244`，
  配合 border/border_soft 双层描边，形成纵深而非"一片平色"；
- **语义色**：绿=正常/实时、琥珀=注意/模拟、蓝=回放、红=错误、紫=专属呼唤（V2.0 预留）；
- **间距体系**：4/8/12/16/24 八倍数；**圆角**：4/8/12 三档；
- **控件重绘**：页签下划线选中态、圆角按钮（主按钮绿填充 / 危险按钮红描边）、
  自绘复选框、细滚动条、渐变式 `QSlider` 把手、悬浮提示深色卡片。

### 6.2 四个绘图组件重绘

| 组件 | 升级前 | 升级后 |
|---|---|---|
| 波形 | 单色细线 + 通道号 | **渐变填充裙边**、CH 标签带底片、通道分隔线、逐通道自适应增益 |
| 频谱 | 单色矩形柱 | 高能量柱**渐变填充**、低能量柱半透明"频谱裙边"、**峰值虚线标记 + 标签底片**、dB 网格 |
| DOA 极坐标 | 单圈 + 十字 | **三同心环 + 对角淡线 + 方位刻度（0/±90/180°）**、射线端点渐变与光晕、中心点、脚注底片 |
| IMU 姿态 | 细横条 + 小圆点 | **胶囊仪表**：中心零线、正负方向异色填充、指针光晕、`±0.1°` 精度、轴名等宽对齐 |
| 状态灯 | 圆点 + 文本 | **胶囊底 + 发光晕圆点 + 标签弱化/状态加粗**双段排版 |

### 6.3 控制台布局

- **Hero 头部卡片**：项目名 + 副标题（版本/协议/模式/硬件关卡）+ 阶段徽章；
- 主按钮（开始模拟事件流）绿填充，危险操作（结束会话）红描边；
- 设备表与实验表开启**斑马纹 + 去网格线**，行高 28–30 px。

### 6.4 视觉验证方式

本会话的视觉模型不支持读取图片，因此采用**程序化验证**：

- 渲染 PNG 后用 OpenCV 统计颜色数/均值/标准差，确认渐变真实存在
  （波形 1106 色、频谱 881 色、DOA 805 色、IMU 364 色，均远高于纯色平图的数十色）；
- 分区域采样关键像素，验证主按钮绿色填充（2236 px）、Hero 强调线（192 px）
  等设计元素确实渲染出来；
- 七个标签页逐个渲染截图（`reports/_ui_tab0..6_*.png`），无渲染异常。

**已知限制**：本轮未能由人眼确认最终观感，建议在有显示器的机器上直接运行
`python -m echomeet` 目视验收。

## 7. 真实硬件状态

| 设备 | 状态 | 页面表现 |
|---|---|---|
| 摄像头 #0 | ✅ 实测可用（640×480 DirectShow） | 状态灯绿色 READY；HUD 可启动实景 |
| XVF3800（G1） | ❌ 未接入 | 状态灯"未启动"；标定按钮禁用；波形空状态 |
| WT901C（G2） | ❌ 未接入 | IMU 绘图空状态；归零按钮禁用 |
| 账户系统 | 未实现（P7） | "未登录" + 权限全拒 |

## 8. 已知限制

1. 波形/频谱当前无**真实**数据源（麦克风未接入），但通路已实测打通 ——
   模拟源推送样本后波形/频谱正常出图（见 §5）。
2. 频谱由 worker 侧计算后喂入，UI 不做 FFT（架构约束，非缺陷）。
3. 实验面板的回放定时器由控制台持有（100 ms tick）；脱离控制台单独使用
   面板时需自行驱动 `tick_replay`。
4. 隐私面板的"人脸打码""保留期"是**设置项占位**，对应功能属 P7/P8。
5. 长时间运行的内存：波形每通道 512 点、频谱 128 柱、雷达 16 点，均有界。
6. 视觉最终观感未经人眼确认（见 §6.4）。

## 9. 回退方法

```bat
git checkout <本记录对应提交之前> -- src/echomeet/ui/ src/echomeet/app/bootstrap.py src/echomeet/sources/audio_live.py tests/
```

页面层全部位于 `ui/widgets/`（新增目录）与 `ui/console`、`ui/hud`（修改），
回退不影响算法/设备/实验核心层。

`audio_live.py` 的改动仅为**新增一个可选钩子**（`set_sample_callback`），
默认 `None`，回退该文件不影响音频采集主流程。
