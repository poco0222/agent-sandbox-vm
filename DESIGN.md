---
name: Sandbox VM 状态面板
description: 双桌面基线的本机诊断面板，以深色出口读数和白色 Firefox 报告为首屏。
colors:
  page: "#f5f5f7"
  surface: "#ffffff"
  ink: "#1c1d21"
  muted: "#60636d"
  exit: "#121a2a"
  expected: "#abb9cc"
  action: "#0067d5"
  coverage: "#6999d5"
  unmeasured: "#dde0e7"
  historical: "#929ba9"
typography:
  body:
    fontFamily: "-apple-system, BlinkMacSystemFont, PingFang SC, Helvetica Neue, Arial, sans-serif"
    fontSize: "1rem"
    lineHeight: 1.46
  page-heading:
    fontSize: "2.55rem"
    fontWeight: 640
    lineHeight: 1.15
    letterSpacing: "-0.035em"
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
  module: "1.5rem"
  list: "1.05rem"
  report: "1.1rem"
  action: "1.5rem"
spacing:
  columns: "1.25rem"
  card-inset: "1.85rem"
  card-inset-large: "2rem"
components:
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

**Creative North Star: "macOS 系统设置"**

进入面板就能核对公网出口，再读 Firefox 的检测结论。灰白画布留出两侧空白，两张并排的卡片分别承载一件常做的事。检查项按组收起，需要核实结果时再查看观测值与来源。

**Key Characteristics:**

- 公网出口使用深底与地球图，Firefox 报告使用白底与黑色读数。
- 主要数据和采样时间分层，状态用短句说明。
- 异常可从首屏进入证据，常规明细按需展开。

## Colors

深色卡用白字表示实测 IP，蓝灰字表示预期 IP。白色报告的主操作使用蓝色，灰色用于第二操作与采样模式。覆盖条的蓝段表示已采信号，缺项与历史样本分别使用浅灰和灰蓝。错误有文字说明，IP 差异另加下划线。

## Typography

系统无衬线字体用于正文，中文回退到苹方。IP、分值和时间使用等宽数字。两行 IPv4 用相同字号，实测稍重，预期使用 395 字重；四段地址和分隔点逐列对齐。Firefox 结论在左，较大的参考分或已采项数在右，分母和读数名称退为次级文字。

## Layout

桌面容器居中，宽度为视口的 87.5%，最大 105rem。1920×1080 基线的根字号为 16px，内容宽 1680px。视口宽度达到 2240px 后根字号为 20px，2560×1440 下内容宽 2100px。

两卡等宽等高，主读数、分隔线与底部操作带在同一水平线上。下方三组检查默认折叠，右侧显示实际数量和展开箭头。异常提示放在卡片上方，报告在双卡下方展开。切换到较大桌面时放大字号、容器和组行高度，保留相同的阅读顺序。

## Elevation & Depth

顶栏随滚动吸顶，淡色底透出轻微模糊；系统要求减少透明度时使用实色。卡片边缘通过柔和阴影和细线与画布区分。分组内部用一条细线区分相邻行。

## Shapes

主要检测卡的圆角最大，报告面板和设置列表的圆角略小。操作按钮两端呈圆弧。分组图标使用小圆角方底，展开后箭头旋转 90°。

## Components

- **公网出口。** 并列核对两行 IP，HTTPS、时区和采样时间在下方。地球上的地点来自当前所示样本，旧样本带历史提示。
- **Firefox 环境检测。** 完整采样显示第三方参考分，部分采样显示已采项数。分段条始终表示采样覆盖。卡片右侧的达里奥插画在采样时举起放大镜，仅为完整且有效的结果显示对应风险档的表情。报告内保留逐项证据。
- **操作与反馈。** 深底上的出口按钮为浅色，白底上的「运行 Firefox 检测」为蓝色主按钮。「仅检查浏览器配置」放在检测明细内，首次采样前即可使用。停止 VM 使用独立的二次确认。键盘焦点有高对比轮廓，收起报告后回到触发控件。系统要求减少动态效果时关闭动效。

## Do's and Don'ts

- **Do** 保留实测和预期的完整标签，以及采样时间。
- **Do** 让完整采样、部分采样、过期样本和检测失败各有明确文字。
- **Don't** 把采样覆盖条当作风险表盘。
- **Don't** 用固定地点标记填补缺失的坐标。
