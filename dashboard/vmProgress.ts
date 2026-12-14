import type {Progress} from "./api";

export const vmPhases = [
  {name:"准备环境", ids:["catalog","preview","first_hop","prepare"]},
  {name:"创建与联网", ids:["create","network","egress"]},
  {name:"安装应用", ids:["apps"]},
  {name:"完成验收", ids:["verify"]},
];

export type Step = Progress["steps"][number];
export const processed = (step:Step) => step.state==="complete" || step.state==="skipped";

export function vmProgress({state,steps,record_error}:Progress, stale:boolean) {
  const running = state==="running";
  const stopped = state==="failed" || state==="action_required";
  const active = (running || stopped) ? steps.find(step=>step.state===state) : undefined;
  // A new run may still carry the previous ledger, including all its completed steps.
  if (!steps.length || ((running || stopped) && !active)) return null;
  const current = vmPhases.findIndex(phase=>active && phase.ids.includes(active.id));
  return {
    running, stopped, active, current,
    count:steps.filter(processed).length,
    playing:running && current>=0 && !stale && !record_error,
    detail:active?.message.trimEnd().split("\n").at(-1) || active?.label,
  };
}
