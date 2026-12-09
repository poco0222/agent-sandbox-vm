---
version: 1
slug: "host-status-panel-html"
primary_target: "host/status-panel.html"
related_targets:
  - "dashboard/Dashboard.jsx"
  - "dashboard/Diagnostics.jsx"
  - "dashboard/panel.css"
---

# 本机状态面板

模式为 Operate。操作人员最常查看公网出口和 Firefox 环境检测。正式页面沿用已确认的 React 桌面样稿，以 1920×1080 和 2560×1440 为验收基线。

## 首屏

- 顶栏标识当前实例和面板权限。概览行显示 VM、Orca、Firefox 会话与隔离状态，提供本地刷新及已授权的启停操作。
- 左侧深色出口卡将实测 IP 与预期 IP 按段对齐，下面给出 HTTPS 连通性、时区和采样时间。地球使用内嵌底图，标记取自出口服务返回的有效坐标。
- 右侧浅色 Firefox 卡分别呈现参考结论和采样覆盖。部分采样以已采集项数作为主读数，完整采样才显示百分制参考分。首屏的「运行 Firefox 检测」包含公网 STUN 采样。「仅检查浏览器配置」位于检测明细中。卡片右侧的达里奥插画跟随采样状态，取得完整参考分后显示相应表情和原版台词。点击角色或用键盘敲击时，气泡短暂显示吐槽，随后恢复当前采样状态的台词。
- 本机与客机检查分为三组，默认收起。异常提示可直达相关证据。每项均有实测状态、预期基线、来源及时间。
- 已停止、读取失败、正在采样及历史样本都以文字标明。停止 VM 需二次确认，支持键盘取消并返回原按钮。

## 实现与交付

页面文案使用简体中文，IP、时区与服务名保持原值。React、样式与图片构建为单个带 nonce 的 HTML，由现有 Python 回环服务提供。界面设计值见根目录 DESIGN.md，图片出处见 dashboard/assets/NOTICE。
