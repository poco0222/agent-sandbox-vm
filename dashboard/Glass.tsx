import {useEffect, useRef, type RefObject} from "react";
import {GlassLayer} from "./liquid-glass/glass-layer";
import {getGlassEngine, type GlassView} from "./liquid-glass/engine";

const navigationSlack = {x: 160};

export function NavigationGlass() {
  return <GlassLayer swell={false} slack={navigationSlack} tint={.37} blur={4} optics={{bendMode:"bezel",rimShine:1,refraction:2.6,
    saturation:1.35, borderColor:"#fff",borderAlpha:.62, shadow:1.2}}/>;
}

export const action = {
  borderColor:"#fff", borderAlpha:.46,
  rim:1.45, rimWidth:1.2, fresnel:1.35, caustic:1.6, shadow:1, saturation:1.05,
};

// The globe uses its own projection as the lens texture, directly below the orbit.
export default function Glass({atlas, radius}: {atlas:RefObject<HTMLCanvasElement | null>; radius:number}) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current!;
    const earth = atlas.current!;
    const ctx = canvas.getContext("2d");
    const engine = ctx && getGlassEngine();
    if (!ctx || !engine) return;
    const view: GlassView = {
      canvas, ctx, dirty:true, visible:false, step:()=>false,
      lens() {
        const {width:w, height:h, left, top} = earth.getBoundingClientRect();
        if (!w || !h) return null;
        const r = h * radius;
        return {
          left:0, top:0, width:w, height:h, cx:w/2, cy:h/2, unit:1,
          screenX:left+w/2, screenY:top+h/2, hx:r, hy:r, radius:r, bodyX:0,
          bevel:36, shadow:0, shadowSoftness:24, shadowOffset:13,
          strength:1.2, color:[.64,.87,1], surface:[.88,.94,1],
          edgeClear:.5, cursorLight:false, pointerLight:false,
          refraction:{
            paint(back) { back.drawImage(earth, 0, 0, w, h); },
            bezel:{depth:r*.3, bend:r*.18, split:.065, shine:1},
            refract:0, magnify:0, dispersion:0, blurCenter:0, blurEdge:0, frost:.03,
          },
        };
      },
      lost() { canvas.hidden = true; },
    };
    const dirty = () => { view.dirty = true; engine.wake(); };
    const resize = new ResizeObserver(dirty);
    const visibility = new IntersectionObserver(([entry]) => {
      view.visible = entry.isIntersecting;
      dirty();
    });
    engine.add(view);
    visibility.observe(earth);
    resize.observe(earth);
    earth.addEventListener("atlasready", dirty);
    return () => {
      engine.remove(view);
      resize.disconnect();
      visibility.disconnect();
      earth.removeEventListener("atlasready", dirty);
    };
  }, [atlas, radius]);
  return <canvas ref={ref} className="glass-layer" aria-hidden="true"/>;
}
