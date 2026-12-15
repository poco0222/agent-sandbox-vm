import { useLayoutEffect, useRef, useState } from "react";
import { api, simulation } from "./api";
import { canDeploy, deploymentRequest, ruleAddress, shouldMeasure } from "./request";

export interface Exit {
  proof?: string;
  egress_ip: string;
  timezone: string;
  meta?: {country?:string; city?:string; loc?:string};
}
interface ProbeState {
  result?: Exit;
  checking?: boolean;
  failure?: string;
  missingRule?: string;
}

// Cancelling fetch doesn't stop an in-flight Mihomo check. Wait for it to release
// the server's single check slot, skipping superseded edits and unmounted forms.
let pending = Promise.resolve();

export function useExitProbe(node: string, host = false) {
  const form = useRef<HTMLFormElement>(null);
  const [request, schedule] = useState({explicit:false});
  const [state, setState] = useState<ProbeState>({});
  const ready = !!node && canDeploy(state);
  const refresh = () => schedule({explicit:false});
  const retry = () => { if (!state.checking) schedule({explicit:true}); };
  const prefix = host ? "local/" : "";

  useLayoutEffect(() => {
    const element = form.current;
    if (!element || !node || element.matches(":invalid") || !shouldMeasure(host,request.explicit)) {
      setState({});
      return;
    }
    setState({checking:true});
    let stale = false;
    const controller = simulation ? new AbortController() : undefined;
    const timer = window.setTimeout(() => {
      const measure = async () => {
        if (stale) return;
        let fields:Record<string,unknown> = {};
        try {
          fields = await deploymentRequest(new FormData(element));
          if (host) fields.resume = element.dataset.resume === "true";
          if (stale) return;
          const result = await api<Exit>(prefix+"measure", fields, controller?.signal);
          if (!result.egress_ip || !result.timezone) throw new Error("未能获取公网 IP 和时区。");
          if (!stale) setState({result});
        } catch (e) {
          if (!stale) setState({failure:(e as Error).message,
            missingRule:(e as {status?:number}).status===428 ? ruleAddress(fields) : undefined});
        }
      };
      if (controller) void measure();
      else pending = pending.then(measure);
    }, request.explicit ? 0 : 600);
    return () => { stale = true; clearTimeout(timer); controller?.abort(); };
  }, [node, request, prefix, host]);

  async function prepare<T>(signal: AbortSignal, resume?: boolean, manualHelp=false) {
    if (!ready || !form.current || !state.result) throw new Error("请等待出口检测通过。");
    const {egress_ip, timezone, proof} = state.result;
    try {
      const fields = await deploymentRequest(new FormData(form.current));
      return await api<T>(prefix+"prepare", {...fields, resume, manual_help:manualHelp || undefined, seen_exit:{egress_ip, timezone, proof}}, signal);
    } catch (e) {
      if (!signal.aborted) setState({failure:(e as Error).message});
    }
  }

  return {...state, form, ready, refresh, retry, prepare};
}
export type ExitProbe = ReturnType<typeof useExitProbe>;
