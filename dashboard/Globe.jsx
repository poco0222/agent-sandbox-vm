import React, { useEffect, useRef } from "react";
import Glass from "./Glass";
import atlas from "./assets/earth.webp";

const width = 720,
  height = 502,
  panel = { centerX: 410.25, centerY: 280.5, size: 249 },
  artwork = { centerX: width / 2, centerY: height / 2, size: 219 };
const rad = Math.PI / 180;
let texture;
function loadTexture() {
  if (!texture) {
    const image = new Image();
    image.src = atlas;
    texture = image.decode().then(() => {
      const canvas = document.createElement("canvas");
      canvas.width = image.width;
      canvas.height = image.height;
      const ctx = canvas.getContext("2d");
      ctx.drawImage(image, 0, 0);
      return ctx.getImageData(0, 0, canvas.width, canvas.height);
    });
  }
  return texture;
}

// Reuse only the two default projections. Never retain an exit's coordinates or pixels.
const defaults = new Map();
function draw(canvas, map, phi, lambda, illustration, located) {
  const view = illustration ? artwork : panel;
  const { centerX, centerY, size } = view;
  const ctx = canvas.getContext("2d");
  if (!located && defaults.has(view)) return ctx.putImageData(defaults.get(view), 0, 0);
  const pixels = ctx.createImageData(width, height);
  const sin = Math.sin(phi),
    cos = Math.cos(phi);
  const right = Math.min(width-1, centerX+size), bottom = Math.min(height-1, centerY+size);
  for (let row = Math.max(0, Math.ceil(centerY-size)); row <= bottom; row++) {
    const y = (centerY - row) / size;
    for (let col = Math.max(0, Math.ceil(centerX-size)); col <= right; col++) {
      const x = (col - centerX) / size;
      const rr = x * x + y * y;
      if (rr > 1) continue;
      const z = Math.sqrt(1 - rr);
      const lat = Math.asin(Math.max(-1, Math.min(1, y * cos + z * sin)));
      const lon = lambda + Math.atan2(x, z * cos - y * sin);
      const u =
        ((Math.floor((lon / (2 * Math.PI) + 1.5) * map.width) % map.width) +
          map.width) %
        map.width;
      const v = Math.max(
        0,
        Math.min(
          map.height - 1,
          Math.floor((0.5 - lat / Math.PI) * map.height),
        ),
      );
      const pos = 4 * (v * map.width + u);
      const land = map.data[pos] / 255;
      const i = 4 * (row * width + col);
      pixels.data[i + 3] = Math.min(255, 255 * size * (1 - Math.sqrt(rr)));
      if (illustration) {
        // Print the existing atlas in two inks. Grid lines follow the same spherical projection.
        const light = Math.max(0, .56 * z + .52 * y - .5 * x);
        const grid = Math.min(Math.abs(Math.sin(lat * 12)), Math.abs(Math.sin(lon * 12))) < .025;
        const tint = Math.min(1, land * (.35 + .57 * light) + (grid ? .14 : 0) + .28 * (1 - z) ** 4);
        pixels.data[i] = 17 + light * 63 + 151 * tint;
        pixels.data[i+1] = 27 + light * 83 + 151 * tint;
        pixels.data[i+2] = 43 + light * 104 + 146 * tint;
        continue;
      }
      const lights = map.data[pos + 1] / 255;
      const sun = Math.max(0, Math.min(1, x * 0.48 + y * 0.92 + z * 0.05));
      const illumination = 0.58 + 0.84 * sun,
        day = sun ** 1.35;
      const rim =
        (1 - z) ** 5 * Math.max(0.07, Math.min(1, x * 0.56 + y * 0.9 + 0.42));
      pixels.data[i] =
        255 *
        ((0.065 + land * 0.36) * illumination +
          day * 0.19 +
          lights * 0.96 +
          rim * 0.33);
      pixels.data[i + 1] =
        255 *
        ((0.11 + land * 0.57) * illumination +
          day * 0.23 +
          lights * 0.67 +
          rim * 0.53);
      pixels.data[i + 2] =
        255 *
        ((0.19 + land * 0.78) * illumination +
          day * 0.28 +
          lights * 0.29 +
          rim * 0.75);
    }
  }
  if (!located) defaults.set(view, pixels);
  ctx.putImageData(pixels, 0, 0);
}

/** @param {{meta?: {loc?:string, city?:string, region?:string, country?:string}, historical?:boolean, illustration?:boolean, progress?:number}} props */
export default function Globe({ meta, historical, illustration = false, progress }) {
  const ref = useRef(null);
  const coords =
    typeof meta?.loc === "string" &&
    /^-?\d+(?:\.\d+)?,-?\d+(?:\.\d+)?$/.test(meta.loc)
      ? meta.loc.split(",").map(Number)
      : null;
  const located =
    coords && Math.abs(coords[0]) <= 90 && Math.abs(coords[1]) <= 180;
  const lat = located ? coords[0] * rad : 0,
    lon = located ? coords[1] * rad : 0;
  const phi = located
    ? Math.max(-88 * rad, Math.min(88 * rad, lat - 3.05 * rad))
    : (illustration ? 24 : 31) * rad;
  const lambda = located ? lon - 23.75 * rad : (illustration ? 52 : -142) * rad;
  useEffect(() => {
    let active = true;
    loadTexture()
      .then((map) => {
        if (active && ref.current) {
          draw(ref.current, map, phi, lambda, illustration, located);
          if (illustration) ref.current.dispatchEvent(new Event("atlasready"));
        }
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [phi, lambda, illustration, located]);
  const { centerX, centerY, size } = illustration ? artwork : panel;
  const x = centerX + size * Math.cos(lat) * Math.sin(lon - lambda);
  const y =
    centerY -
    size *
      (Math.cos(phi) * Math.sin(lat) -
        Math.sin(phi) * Math.cos(lat) * Math.cos(lon - lambda));
  const place = meta?.city || meta?.region || meta?.country || "";
  return (
    <div
      className={"earthview" + (historical ? " historic" : "")}
      aria-hidden="true"
    >
      {illustration && <svg viewBox="0 0 720 502" fill="none" stroke="var(--route-label)" strokeOpacity=".5">
        <circle cx="360" cy="251" r="236" strokeDasharray="1 7" strokeWidth="2"/>
        <ellipse cx="360" cy="251" rx="322" ry="94" transform="rotate(-24 360 251)" />
        <ellipse cx="360" cy="251" rx="289" ry="62" transform="rotate(22 360 251)" strokeDasharray="4 7"/>
      </svg>}
      <canvas ref={ref} width={width} height={height} />
      {illustration && <Glass atlas={ref} radius={size/height}/>}
      {illustration && <svg viewBox="0 0 720 502" fill="none">
        <circle cx="360" cy="251" r="219" stroke="var(--route-label)" strokeOpacity=".7"/>
        <g transform="rotate(-24 360 251)">
          <path d="M38 251a322 94 0 0 0 644 0" stroke="var(--route-label)" strokeWidth="2.2"/>
          {progress == null ? <circle cx="150" cy="322.26" r="10" fill="var(--signal)"/> :
            <g stroke="var(--signal)" strokeLinecap="round">
              <path d="M38 251a322 94 0 0 0 644 0" pathLength="1" strokeWidth="5"
                strokeDasharray="1 1" strokeDashoffset={1-progress}/>
              <path d="M38 251a322 94 0 0 0 644 0" pathLength="1" strokeWidth="23"
                strokeDasharray=".001 2" strokeDashoffset={-progress}/>
            </g>}
        </g>
        <g transform="rotate(22 360 251)">
          <path d="M71 251a289 62 0 0 0 578 0" stroke="var(--route-label)" strokeDasharray="4 7"/>
          <circle cx="592" cy="287.97" r="5" fill="white"/>
        </g>
      </svg>}
      {located && (
        <svg viewBox={`0 0 ${width} ${height}`}>
          <g transform={`translate(${x} ${y})`}>
            <circle r="9" fill="var(--signal)" fillOpacity=".45" />
            <circle r={illustration ? 7 : 4} fill={illustration ? "var(--signal)" : "white"} />
            {place && (!illustration || place.length <= 16) && (
              <text x="11" y="5">
                {place}
              </text>
            )}
          </g>
        </svg>
      )}
    </div>
  );
}
