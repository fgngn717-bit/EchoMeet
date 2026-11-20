"""算法层（P4 实现）：无 Qt 依赖，可在纯 Python 环境单元测试。

doa/：GCC-PHAT TDOA、多对融合（须 G1 通过的真实阵列几何）。
motion/：array -> head -> world_relative 姿态补偿。
P0 不实现任何算法，不输出任何方向估计。
"""