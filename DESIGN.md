---
name: Sandbox VM 状态面板
description: 在本机部署 VM 或主机环境，核对公网出口和浏览器检测结果。
colors:
  page: "#f5f6f7"
  surface: "#ffffff"
  ink: "#181b20"
  muted: "#505760"
  exit: "#15202c"
  expected: "#abb9cc"
  action: "#232932"
  route: "#253241"
  signal: "#8ddcfe"
  route-label: "#dce8f4"
  coverage: "#527ea0"
  unmeasured: "#dde0e7"
  historical: "#929ba9"
typography:
  body:
    fontFamily: "-apple-system, BlinkMacSystemFont, PingFang SC, Helvetica Neue, Arial, sans-serif"
    fontSize: "1rem"
    lineHeight: 1.46
  page-heading:
    fontSize: "2.18rem"
    fontWeight: 640
    lineHeight: 1.15
    letterSpacing: "-0.035em"
  setup-heading:
    fontSize: "2.32rem"
    fontWeight: 685
    lineHeight: 1.15
    letterSpacing: "-0.03em"
  setup-section:
    fontSize: "1.17rem"
    fontWeight: 640
    lineHeight: 1.3
    letterSpacing: "-0.02em"
  address:
    fontSize: "2.82rem"
    fontWeight: 565
    lineHeight: 1.06
    letterSpacing: "-0.034em"
  result:
    fontSize: "2.38rem"
    fontWeight: 620
    lineHeight: 1.18
  score:
    fontSize: "2.75rem"
    fontWeight: 490
    lineHeight: 1
  sample-meta:
    fontSize: "0.78rem"
rounded:
  field: "0.92rem"
  deploy: "2rem"
  module: "1rem"
  list: "1.05rem"
  report: "1.1rem"
  action: "1.5rem"
spacing:
  section-gap: "1.55rem"
  columns: "1.25rem"
  card-inset: "1.85rem"
  card-inset-large: "2rem"
components:
  deploy-action:
    backgroundColor: "{colors.action}"
    textColor: "{colors.surface}"
    rounded: "{rounded.deploy}"
    padding: "0.75rem 1rem"
  landing-input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.field}"
    padding: "0.5rem 0.78rem 0.5rem 2.8rem"
  route-summary:
    backgroundColor: "{colors.route}"
    textColor: "{colors.surface}"
    padding: "0 2.45rem 2rem"
  exit-card:
    backgroundColor: "{colors.exit}"
    textColor: "{colors.surface}"
    rounded: "{rounded.module}"
  report-card:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.module}"
  primary-action:
    backgroundColor: "{colors.action}"
    textColor: "{colors.surface}"
    rounded: "{rounded.action}"
    padding: "0.25rem 0.9rem"
  check-list:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.list}"
---

# Design System: Sandbox VM 状态面板

## Overview

**Creative North Star: "银灰网格上的 Liquid Glass 控制台"**

顶栏并列放置「VM 环境」和「主机环境」。在同一页选择首跳、粘贴出口 VPS 链接并核对出口。主按钮启动 Claude Code 环境部署，进度页显示当前任务和实际完成情况。

VM 部署后回到同一实例。左侧深色出口区显示已有的实测地址、地区、时区和采样时间，右侧提供「在终端启动 Claude Code」、命令与首次登录帮助。下方「环境状态」汇总网络连接、网络隔离、系统环境和 Claude Code。异常原因和处理操作就近显示，正常时收起明细。部署进度只在配置、执行或需要恢复时出现。

**Key Characteristics:**

- VM 和主机的部署表单顺序一致，主按钮写明部署目标。
- 出口区只显示一次 IP、地区和时区。更改配置后清除旧值。
- VM 控制台在首页显示全面检查进度，在弹窗中查看结果。独立面板仍并列呈现出口和 Firefox 检测。

## Colors

### Primary

石墨灰标出当前导航和主操作。浅色区域内的键盘焦点用蓝色轮廓标明。出口区用深蓝灰色作底，白字显示实测地址。

### Secondary

冰蓝色标出出口重测按钮和部署进度。Firefox 覆盖条用钢蓝色表示已采信号，浅灰表示缺项，中灰表示历史样本。

### Neutral

银灰色背景铺设 40 × 40 像素的方格，1 像素的细线向四周淡出。表单和报告使用接近白色的半透明底，让文字下方的格线更淡。深色出口卡上，白字显示实测 IP，蓝灰字显示预期 IP，有差异的地址段另加下划线。

## Typography

沿用系统无衬线字体，中文回退到苹方。IP、分值和时间使用等宽数字。

### Hierarchy

- 部署标题下用一行说明区分运行位置。首跳和出口 VPS 用同级小标题，字段下方留给识别结果或错误提示。
- 两行 IPv4 使用相同字号，实测稍重，预期使用 395 字重。四段地址和分隔点逐列对齐。
- Firefox 结论在左，较大的参考分或已采项数在右，分母和读数名称退为次级文字。

## Layout

**部署页。** 桌面表单与出口共用一个最大宽度为 78rem 的容器。两列宽度比为 1.44∶1。左列依次是标题、首跳、出口 VPS 和部署按钮。右列上方是地球，下方先说明自动联网检测，再显示出口读数。视口宽度不超过 59rem 时，出口移到表单和部署按钮之间。不超过 40rem 时，隐藏装饰地球，手填字段改为单列。

**诊断页。** 桌面容器居中，宽度为视口的 87.5%，最大 105rem。1920×1080 下根字号为 16px，内容宽 1680px。视口宽度达到 2240px 后根字号为 20px，2560×1440 下内容宽 2100px。

两卡等宽等高，主读数、分隔线与底部操作带对齐。异常提示放在卡片上方，检测明细在双卡下方展开。下方三组检查默认折叠，右侧显示实际数量和展开箭头。视口宽度不超过 70rem 时，两卡改为上下排列。

## Elevation & Depth

浮动顶栏吸顶，圆弧边缘折射下方的网格线。部署区共用一道柔和阴影，表单内部用细线分组。切换环境和首跳来源时，透镜在移动中放大沿途的文字和图标，停下后显示浅色选中块。诊断卡与检查列表各自投影，组内相邻行用细线分开。

## Shapes

部署区外沿与内侧地图使用同心圆角。输入框、选择器与主要操作使用胶囊形。分组图标用小圆角方底，箭头随分组展开和收起翻转。

## Components

按 Liquid Glass 的[布局指南](https://liquidglass.onemorethink.dev/docs/layout)把玻璃留给交互控件。网格背景、表单底板和进度面板保持平整。控制台与独立状态面板共用[快速动效](https://liquidglass.onemorethink.dev/docs/select)。选择器和帮助浮层约 250 毫秒展开、200 毫秒收起。检测、部署和状态刷新沿用各自的真实节奏。

| 位置 | 组件与交互 |
| --- | --- |
| 环境导航、单页部署 | GlassLayer 和 GlassLens 标出当前环境。GlassTabs 切换首跳来源和检查筛选，GlassSelect 切换配置方式。 |
| 配置字段 | GlassInput 输入和清空，GlassSelect 选择协议和加密方式，Checkbox 勾选 TLS、Vision。订阅和节点用 GlassPopup 搭配 UI SDK Combobox，过滤结果一起出现，只有选定值进入表单。文件导入保留浏览器文件选择器。 |
| 操作与进度 | GlassButton 和 GlassButtonGroup 提供按钮与翻页。部署按钮用 GlassLayer 的液滴与 GlassSwap 保留表单校验，GlassCounter 显示已处理任务数。 |
| 检查与维护 | GlassAccordion 展开检查分组和主机设置，Switch 切换自动检测，GlassPopover 展示分流与隐私说明。停止、维护和备份使用 GlassDialog 二次确认。 |

- **导航。** 方块标志在左，两种环境居中。当前页用石墨灰文字和滑动选中块标明。窄屏保留两种环境的文字。右上角「更多工具」收纳项目更新、缓存与备份。
- **节点配置。** 首跳可用 Clash 订阅或独立 VPS。选择「首跳 VPS」后，在同页配置首跳和落地，切换来源保留落地。输入框遮住原文，解析结果或错误就近显示。默认粘贴识别，也可从下拉菜单选择「手动填写」或「导入文件」，切换方式时清除上一次的解析提示。
- **一键部署。** 石墨灰按钮占据操作行的可用宽度，悬停和按压时箭头液滴逐渐融入按钮，禁用时显示浅灰底。点击后自动预检，处理期间按钮显示当前动作。主机部署自动生成当前订阅扩展。涉及下载或可能中断网络的操作时，先展示影响，再由用户单独确认。
- **部署进度。** VM 左侧深蓝卡片显示当前动作和已处理数量，右侧把九步分为准备环境、创建与联网、安装应用、完成验收。微型 VM 随这四个阶段依次呈现底板、接入网络的核心层、应用模块和验收扫描。当前阶段和失败阶段优先展开，已完成的阶段可回看。分段条每段对应一项任务，跳过项使用斜纹，也计入已处理数量。进度更新中断时保留最近读数并停止动效，等待操作或失败时显示静态图、原因及下一步。
- **材质。** 部署表单和进度任务清单使用浅色半透明底，顶栏和主操作使用 GlassLayer，选中块使用 GlassLens。部署表单和主机长任务进度页的地球折射本地地图纹理。背景采样跳过整个应用区，只保留 CSS 绘制的网格背景。表单、地址和检测结果保持为可读文本。缺少 WebGL2、图形上下文丢失、强制颜色或减少透明度时保留普通按钮和原有地图。
- **交互动效。** 出口读数和当前任务随结果更新短移，持续 260 毫秒。任务变化时才更新高亮和完成标记。系统启用减少动态效果时直接展示结果，保留文字、颜色与图标。
- **部署页出口。** 自动测出出口后显示 IP、可用的国家与城市、时区，地球标记实际坐标。修改连接立即清除旧结果，检测失败时显示原因和重试按钮。沿用已保存的主机连接时显示「沿用原出口」。
- **公网出口。** 上下核对两行 IP，HTTPS、时区和采样时间在下方。IP 匹配但时区有偏差或证据不足时，用琥珀色提示核对。诊断地球上的地点来自当前所示样本，旧样本带历史提示。
- **Firefox 环境检测。** 完整采样显示第三方参考分，部分采样显示已采项数。分段条始终表示采样覆盖。报告内保留逐项证据。
- **Dario（达里奥）。** 采样时举起放大镜，仅为完整且有效的结果显示对应风险档的表情和原版台词。点击或用键盘敲击角色时，气泡短暂显示吐槽，随后恢复当前采样状态的台词，检测结果保持不变。
- **诊断操作与反馈。** 刷新本地状态不联网。单独检测出口不启动 Firefox。「全面检查」先说明联网和临时会话，左侧取消、右侧开始检查，确认后按真实执行顺序展示进度。点击公网出口明细、检查详情或四项环境状态时打开弹窗。标题和右上角关闭键固定，正文独立滚动。全面检查先展示本次结论和三阶段结果，随后展示出口和 Firefox 证据，五列信号表独占一行。环境状态一次列出该组所有证据，异常优先，修复操作保留在首页。独立面板保留 Firefox 单项检测。停止 VM 使用二次确认。键盘焦点有高对比轮廓，收起报告后回到触发控件。系统要求减少动态效果时关闭动效。

## Do's and Don'ts

### Do:

- **Do** 在部署按钮下方说明将检测的内容。
- **Do** 保留实测和预期的完整标签，以及采样时间。
- **Do** 让完整采样、部分采样、过期样本和检测失败各有明确文字。

### Don't:

- **Don't** 把本地检查通过当作公网出口已验证。
- **Don't** 把采样覆盖条当作风险表盘。
- **Don't** 用固定地点标记填补缺失的坐标。
