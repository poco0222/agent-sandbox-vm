import { useLayoutEffect, useRef, useState } from "react";
import { api } from "./api";
import { canDeploy, deploymentRequest } from "./request";

export interface Exit {
  egress_ip: string;
  timezone: string;
  meta?: {country?:string; city?:string; loc?:string};
}
interface ProbeState {
  result?: Exit;
  checking?: boolean;
  failure?: string;
}

// Cancelling fetch doesn't stop an in-flight Mihomo check. Wait for it to release
// the server's single check slot, skipping superseded edits and unmounted forms.
let pending = Promise.resolve();

export function useExitProbe(node: string, host = false) {
  const form = useRef<HTMLFormElement>(null);
  const [{step, back}, move] = useState({step:1, back:false});
  const setStep = (next:number) => move({step:next, back:next<step});
  const measuring = step > 1 && !!node;
  const [revision, setRevision] = useState(0);
  const [state, setState] = useState<ProbeState>({});
  const ready = canDeploy(step, state);
  const refresh = () => setRevision(n => n + 1);
  const prefix = host ? "local/" : "";

  useLayoutEffect(() => {
    const element = form.current;
    if (!element || !measuring || element.matches(":invalid")) {
      setState({});
      return;
    }
    setState({checking:true});
    let stale = false;
    const timer = window.setTimeout(() => {
      pending = pending.then(async () => {
        if (stale) return;
        try {
          const fields = await deploymentRequest(new FormData(element));
          if (stale) return;
          const result = await api<Exit>(prefix+"measure", fields);
          if (!result.egress_ip || !result.timezone) throw new Error("未能获取公网 IP 和时区。");
          if (!stale) setState({result});
        } catch (e) {
          if (!stale) setState({failure:(e as Error).message});
        }
      });
    }, 600);
    return () => { stale = true; clearTimeout(timer); };
  }, [node, revision, prefix, measuring]);

  async function prepare<T>(signal: AbortSignal, resume?: boolean) {
    if (!ready || !form.current || !state.result) throw new Error("请等待出口检测通过。");
    const {egress_ip, timezone} = state.result;
    try {
      const fields = await deploymentRequest(new FormData(form.current));
      return await api<T>(prefix+"prepare", {...fields, resume, seen_exit:{egress_ip, timezone}}, signal);
    } catch (e) {
      if (!signal.aborted) setState({failure:(e as Error).message});
    }
  }

  return {...state, form, step, back, setStep, ready, refresh, prepare};
}
export type ExitProbe = ReturnType<typeof useExitProbe>;
