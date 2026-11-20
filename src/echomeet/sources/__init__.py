"""统一数据源层（P1 实现）。

规划接口：DataSource（mode/open/start/stop）+ LiveSource / ReplaySource /
SimulatedSource，统一事件总线与 session 生命周期。
P0 不实现任何数据源；应用上下文固定 SourceMode.SIMULATED 并明确标注。
"""