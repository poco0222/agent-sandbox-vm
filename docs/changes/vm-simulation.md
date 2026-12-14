# 内置 VM 模拟演练

2026-12-13 · 高风险变更，涉及本机控制台的权限边界。基线为 `123a3ee`，已有差异 `a8b82fe5`，派单快照 159 文件 `bef87d88`。Astra 与 Neon 联合评估，codex 实现。独立复核由协调者另开 Neon 会话。

## 使用

从正式控制台的「更多工具」打开「模拟演练」。在新标签页为 `sandbox-demo` 选一个虚构节点或首跳 VPS，填入只读示例并一键部署。四个阶段共九步，约 20 秒。部署完成后可以启停、全面检查、查看模拟终端回执或重新选择首跳。顶栏可切换隧道断开、出口不匹配和 Firefox 异常，切回正常后再检查。刷新、关闭或重新开始都会清空本页进度。

## 隔离与发布

- `vmsetup/web.py` 只接受通过现有本机来源检查的固定 `GET /simulation`。演练页使用独立随机 nonce，移除控制令牌标签。响应头使用 `sandbox allow-scripts`，不给同源权限，禁止连接、表单提交和嵌入，仅允许带 nonce 的脚本与样式和内嵌图片。原控制台的请求校验保持不变。
- `dashboard/main.tsx` 用 `noopener noreferrer` 新开标签页，内部使用 MemoryRouter。只挂载演练部署和 VM 状态页。复用正式的部署进度和检查判定，隐藏真实授权、导入、复制命令、主机和维护入口。重选首跳的网络确认仅更新演练数据。
- `dashboard/api.ts` 在解析写令牌或读取浏览器存储前分流。演练只访问 `dashboard/simulation.js` 的内存数据，未知请求直接失败，不替换全局 fetch，不广播检查结果。重置和退出会取消延时响应并卸载旧页面。
- `node dashboard/build.mjs` 仍只生成 `host/status-panel.html`。不需要外部演练文件、额外服务或新增发布文件。独立面板保留原入口。

## 验证范围

- RAN-PASS · 离线构建及 `node dashboard/build.mjs --check`，`node dashboard/check.mjs` 包含四种首跳、重新部署、故障恢复、启停、模拟终端、取消测量和请求隔离检查。
- RAN-PASS · 公开源码隔离副本运行 `PYTHONPATH=tests python3 -B -m unittest test_vm_web`，26 项通过。初次 RAN-FAIL 是断言把脚本中的选择器误判为令牌标签，改查实际 HTML 标签后通过。另有断言确认两类正式凭据均不出现在响应中，且演练 nonce 无法用于正式写操作。
- RAN-PASS · 协调者在公开源码副本核对初版 162 文件快照 `438cc64f` 和修正版 `757a0e11`（按路径排序拼接文件名、NUL、原始内容计算 SHA-256，取前八位）。隔离环境首次未找到 Lima，改用本机已安装的工具校验公开示例。两版均通过 `python3 tests/test_suite.py`、190 项 Python 单元测试及 `node dashboard/check.mjs`。
- Neon 独立单审，仓库禁派 Claude。初审发现 Firefox 模拟失败在摘要刷新后会被标为历史。Astra 用跨轮询断言复现后修复，并更正停机提示。Neon 对修正版复验通过，确认 6 秒后仍显示本次失败，180 秒后正常过期。
- RAN-PASS · Orca 内置浏览器在隔离副本实测「更多工具」新开演练、客户端选点、部署、全面检查、出口不匹配时跳过 Firefox、进入重选首跳及中途重置。修正版另测首跳 VPS 的两跳示例、Firefox 异常跨刷新和关闭演练。未逐项计时或在浏览器中单独验证停机提示。
- RAN-PASS · 本地 0.0.4 安装后逐一核对 53 个文件，核实正式页与演练页的响应、独立 nonce 和连接限制。未发布到公网，未在真实 VM、代理或终端上执行演练操作。模拟结果不能证明实际环境可用。
