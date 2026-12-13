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

顶栏并列放置「VM 环境」和「主机环境」。新建环境时，左侧浅色半透明表单用四步引导配置和部署，右侧深蓝灰色区域用地球插画和节点列表展示路径。填好首跳和 VPS 后，页面自动测量公网 IP 与时区，在确认步骤集中列出结果，地球保留地点标记。

打开已部署的 VM，先核对公网出口，再读 Dario 旁的 Firefox 检测结论。深浅两张卡片并排，主要读数和采样时间分开。异常提示能直达证据，常规检查按组收起。

**Key Characteristics:**

- VM 和主机的部署表单顺序一致，主按钮写明部署目标。
- 路径区用外环标出当前配置项，实心圆表示已填写，虚线圆表示待填写。公网出口单独显示实测状态。
- 诊断页以深色出口卡和白色 Firefox 报告并列呈现两项检测。

## Colors

### Primary

石墨灰标出当前导航、部署步骤和主操作。浅色区域内的键盘焦点用蓝色轮廓标明。路径区用深蓝灰色作底，白字显示已填值，浅蓝色标注字段和待填状态。

### Secondary

部署路径上的冰蓝色圆点表示已填，两个相邻节点都填好才连接实线。未填项保留虚线圆框和文字提示。Firefox 覆盖条用钢蓝色表示已采信号，浅灰表示缺项，中灰表示历史样本。

### Neutral

银灰色背景铺设 40 × 40 像素的方格，1 像素的细线向四周淡出。表单和报告使用接近白色的半透明底，让文字下方的格线更淡。深色出口卡上，白字显示实测 IP，蓝灰字显示预期 IP，有差异的地址段另加下划线。

## Typography

沿用系统无衬线字体，中文回退到苹方。IP、分值和时间使用等宽数字。

### Hierarchy

- 部署标题下用一行说明区分运行位置。首跳和落地 VPS 用同级小标题，字段下方留给识别结果或错误提示。
- 两行 IPv4 使用相同字号，实测稍重，预期使用 395 字重。四段地址和分隔点逐列对齐。
- Firefox 结论在左，较大的参考分或已采项数在右，分母和读数名称退为次级文字。

## Layout

**部署页。** 桌面表单与路径共用一个最大宽度为 78rem 的容器。两列宽度比为 1.44∶1，中间不留缝。左列依次是标题、步骤条、当前步骤的内容、操作按钮和检测说明。步骤条标出选择首跳、配置落地、确认出口、部署环境。已完成的步骤可返回修改，提交期间暂停切换。右列上方是地球，下方是节点和出口读数。视口宽度不超过 59rem 时，路径移到表单下方，容器最大宽度为 44rem。不超过 40rem 时，手填字段改为单列，配置方式占满一行。

**诊断页。** 桌面容器居中，宽度为视口的 87.5%，最大 105rem。1920×1080 下根字号为 16px，内容宽 1680px。视口宽度达到 2240px 后根字号为 20px，2560×1440 下内容宽 2100px。

两卡等宽等高，主读数、分隔线与底部操作带对齐。异常提示放在卡片上方，检测明细在双卡下方展开。下方三组检查默认折叠，右侧显示实际数量和展开箭头。视口宽度不超过 70rem 时，两卡改为上下排列。

## Elevation & Depth

浮动顶栏吸顶，圆弧边缘折射下方的网格线。部署区共用一道柔和阴影，表单内部用细线分组。切换环境、步骤和配置方式时，透镜在移动中放大沿途的文字和图标，停下后显示浅色选中块。诊断卡与检查列表各自投影，组内相邻行用细线分开。

## Shapes

部署区外沿与内侧地图使用同心圆角。输入框、选择器与主要操作使用胶囊形。分组图标用小圆角方底，箭头随分组展开和收起翻转。

## Components

按 Liquid Glass 的[布局指南](https://liquidglass.onemorethink.dev/docs/layout)把玻璃留给交互控件。网格背景、表单底板和进度面板保持平整。控制台与独立状态面板共用[快速动效](https://liquidglass.onemorethink.dev/docs/select)。选择器和帮助浮层约 250 毫秒展开、200 毫秒收起。检测、部署和状态刷新沿用各自的真实节奏。

| 位置 | 组件与交互 |
| --- | --- |
| 环境导航、四步部署 | GlassLayer 和 GlassLens 保留路由、当前步骤和返回限制。GlassTabs 切换首跳来源、配置方式和检查筛选。 |
| 配置字段 | GlassInput 输入和清空，GlassSelect 选择协议和加密方式，Checkbox 勾选 TLS、Vision。订阅和节点用 GlassPopup 搭配 UI SDK Combobox，过滤结果一起出现，只有选定值进入表单。文件导入保留浏览器文件选择器。 |
| 操作与进度 | GlassButton 和 GlassButtonGroup 提供按钮与翻页。部署按钮用 GlassLayer 的液滴与 GlassSwap 保留表单校验，GlassCounter 显示已处理任务数。 |
| 检查与维护 | GlassAccordion 展开检查分组和主机设置，Switch 切换自动检测，GlassPopover 展示分流与隐私说明。停止、维护和备份使用 GlassDialog 二次确认。 |

- **导航。** 方块标志在左，两种环境居中。当前页用石墨灰文字和滑动选中块标明。窄屏保留两种环境的文字。主机页底部提供「缓存与备份」。
- **节点配置。** 首跳可用 Clash 订阅或独立 VPS。选择「首跳 VPS」后，分两步配置首跳和落地，切换来源保留落地。输入框遮住原文，解析结果或错误就近显示。「手动填写」和「导入文件」与「粘贴解析」并列，切换方式时清除上一次的解析提示。
- **一键部署。** 石墨灰按钮占据操作行的可用宽度，左侧按需显示「上一步」，悬停和按压时箭头液滴逐渐融入按钮，禁用时显示浅灰底。点击后自动预检，处理期间按钮显示当前动作。主机部署自动生成当前订阅扩展。涉及下载或可能中断网络的操作时，先展示影响，再由用户单独确认。
- **部署进度。** 左侧显示当前任务和已处理数量，右侧展开本次任务清单。分段条每段对应一项任务。长流程中，地球轨道上的绿点随已处理任务数移动。正在执行的任务用旋转图标和文字标识，等待操作或失败时停止动画并展示原因。
- **材质。** 部署表单和进度面板使用浅色半透明底，顶栏和主操作使用 GlassLayer，选中块使用 GlassLens。部署和进度页的地球折射本地地图纹理。背景采样跳过整个应用区，只保留 CSS 绘制的网格背景。表单、地址和检测结果保持为可读文本。缺少 WebGL2、图形上下文丢失、强制颜色或减少透明度时保留普通按钮和原有地图。
- **交互动效。** 表单前进和返回沿相反方向短移，持续 260 毫秒。任务变化时才更新高亮和完成标记。系统启用减少动态效果时直接展示结果，保留文字、颜色与图标。
- **部署路径。** 地球下方按顺序列出虚拟机或主机入口、首跳节点、落地 VPS。出口栏在检测、重测和失败时保持原位。确认步骤集中显示公网 IP、可用的国家与城市、时区，路径区只提示核对。有坐标时将地球转向出口并标记位置。更换节点立即清除旧结果。检测失败时显示原因和重试按钮。沿用已保存的主机连接时显示「沿用原出口」。
- **公网出口。** 上下核对两行 IP，HTTPS、时区和采样时间在下方。IP 匹配但时区有偏差或证据不足时，用琥珀色提示核对。诊断地球上的地点来自当前所示样本，旧样本带历史提示。
- **Firefox 环境检测。** 完整采样显示第三方参考分，部分采样显示已采项数。分段条始终表示采样覆盖。报告内保留逐项证据。
- **Dario（达里奥）。** 采样时举起放大镜，仅为完整且有效的结果显示对应风险档的表情和原版台词。点击或用键盘敲击角色时，气泡短暂显示吐槽，随后恢复当前采样状态的台词，检测结果保持不变。
- **诊断操作与反馈。** 已部署的环境直接展示状态，顶部的「刷新状态」只做本地检查。VM 运行且可核验时，联合联网检测在状态概览下方。深底上的出口按钮为浅色，白底上的「运行 Firefox 检测」为石墨灰主按钮。「仅检查浏览器配置」放在检测明细内，首次采样前即可使用。停止 VM 使用独立的二次确认。键盘焦点有高对比轮廓，收起报告后回到触发控件。系统要求减少动态效果时关闭动效。

## Do's and Don'ts

### Do:

- **Do** 在部署按钮下方说明将检测的内容。
- **Do** 保留实测和预期的完整标签，以及采样时间。
- **Do** 让完整采样、部分采样、过期样本和检测失败各有明确文字。

### Don't:

- **Don't** 将已填节点的亮色标记当作连通性验证结果。
- **Don't** 把采样覆盖条当作风险表盘。
- **Don't** 用固定地点标记填补缺失的坐标。
