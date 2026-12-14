import React, { useEffect, useRef, useState } from "react";
import doze from "./assets/dario/ceo-doze.webp";
import search from "./assets/dario/ceo-search.webp";
import happy from "./assets/dario/ceo-happy.webp";
import suspect from "./assets/dario/ceo-suspect.webp";
import alert from "./assets/dario/ceo-gun.webp";
import hit1 from "./assets/dario/ceo-hit-1.webp";
import hit2 from "./assets/dario/ceo-hit-2.webp";
import hit3 from "./assets/dario/ceo-hit-3.webp";
import hammer from "./assets/dario/hammer.svg";

// Only a fresh, complete audit gets one of the upstream verdict lines.
const moods = {
  home: [doze, "我在，随时可以敲我。"],
  idle: [doze, "来，点它。大家都在点。"],
  scanning: [search, "让我用放大镜瞧瞧……"],
  partial: [search, "还有几项没看全，先不下结论。"],
  stale: [doze, "那是上次的结果，要再看一眼。"],
  unavailable: [doze, "等有了新样本，我再开口。"],
  pass: [happy, "🐶你不是「Claude 中国用户」🐶"],
  warn: [suspect, "🐶你可能是「Claude 中国用户」🐶"],
  fail: [alert, "🐶你绝对是「Claude 中国用户」🐶"],
};
const reactions = [hit1, hit2, hit3];
const quips = [
  "好疼。已记录为“可疑点击”。",
  "你的申诉已收到，预计回复时间：永不。",
  "风险分 +1。",
  "我只看了时区，真的。",
  "这次点击已转人工复核。",
  "检测到异常行为：又是你。",
  "请绑定手机号验证你是真人。",
  "账号因点击过于频繁被限制。",
];

export default function Dario({ mood }) {
  const [strike, setStrike] = useState(null);
  const [remark, setRemark] = useState(null);
  const combo = useRef({ at: -Infinity, count: 0, lastLine: -1, serial: 0 });
  const timers = useRef({});
  useEffect(() => {
    setStrike(null);
    setRemark(null);
    const active = timers.current;
    return () => {
      clearTimeout(active.pose);
      clearTimeout(active.speech);
    };
  }, [mood]);

  function knock(event) {
    const button = event.currentTarget;
    const box = button.getBoundingClientRect();
    const x = event.detail ? event.clientX - box.left : box.width / 2;
    const y = event.detail ? event.clientY - box.top : box.height * 0.38;
    const now = performance.now();
    const run = combo.current;
    run.count = now - run.at < 2500 ? run.count + 1 : 1;
    run.at = now;
    const level = run.count >= 12 ? 2 : run.count >= 5 ? 1 : 0;
    const draw = Math.floor(Math.random() * quips.length);
    run.lastLine = draw === run.lastLine ? (draw + 1) % quips.length : draw;

    setStrike({ id: ++run.serial, level, x, y, mood });
    setRemark({ text: quips[run.lastLine], mood });
    clearTimeout(timers.current.pose);
    clearTimeout(timers.current.speech);
    timers.current.pose = setTimeout(
      () => setStrike(null),
      level === 2 ? 1200 : 550,
    );
    timers.current.speech = setTimeout(() => setRemark(null), 2600);
  }

  const [portrait, line] = moods[mood];
  const active = strike?.mood === mood ? strike : null;
  return (
    <>
      <p className="dario-line" aria-live="polite" aria-atomic="true">
        <span>达里奥</span>
        {remark?.mood === mood ? remark.text : line}
      </p>
      <button
        type="button"
        className="dario-stage"
        onClick={knock}
        aria-label="用锤子敲达里奥"
        title="用锤子敲达里奥"
      >
        <img
          key={active?.id ?? "rest"}
          className={"dario" + (active ? " dario-hit" : "")}
          src={active ? reactions[active.level] : portrait}
          alt=""
          draggable={false}
        />
        {active && (
          <svg
            key={"hammer-" + active.id}
            className="dario-impact"
            aria-hidden="true"
          >
            <g transform={`translate(${active.x} ${active.y})`}>
              <g className="dario-swing">
                <image href={hammer} x="-14" y="-14" width="52" height="52" />
              </g>
            </g>
          </svg>
        )}
      </button>
    </>
  );
}
