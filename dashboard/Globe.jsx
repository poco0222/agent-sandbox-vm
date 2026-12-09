import React, { useEffect, useRef } from "react";
import atlas from "./assets/earth.webp";

const width = 720,
  height = 502,
  cx = 410.25,
  cy = 280.5,
  radius = 249;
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

function draw(canvas, map, phi, lambda) {
  const ctx = canvas.getContext("2d");
  const pixels = ctx.createImageData(width, height);
  const sin = Math.sin(phi),
    cos = Math.cos(phi);
  for (let row = 0; row < height; row++) {
    const y = (cy - row) / radius;
    for (let col = 0; col < width; col++) {
      const x = (col - cx) / radius;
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
      const land = map.data[pos] / 255,
        lights = map.data[pos + 1] / 255;
      const sun = Math.max(0, Math.min(1, x * 0.48 + y * 0.92 + z * 0.05));
      const illumination = 0.58 + 0.84 * sun,
        day = sun ** 1.35;
      const rim =
        (1 - z) ** 5 * Math.max(0.07, Math.min(1, x * 0.56 + y * 0.9 + 0.42));
      const i = 4 * (row * width + col);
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
      pixels.data[i + 3] = Math.min(255, 255 * radius * (1 - Math.sqrt(rr)));
    }
  }
  ctx.putImageData(pixels, 0, 0);
}

export default function Globe({ meta, historical }) {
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
    : 31 * rad;
  const lambda = located ? lon - 23.75 * rad : -142 * rad;
  useEffect(() => {
    let active = true;
    loadTexture()
      .then((map) => {
        if (active && ref.current) draw(ref.current, map, phi, lambda);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [phi, lambda]);
  const x = cx + radius * Math.cos(lat) * Math.sin(lon - lambda);
  const y =
    cy -
    radius *
      (Math.cos(phi) * Math.sin(lat) -
        Math.sin(phi) * Math.cos(lat) * Math.cos(lon - lambda));
  const place = meta?.city || meta?.region || meta?.country || "";
  return (
    <div
      className={"earthview" + (historical ? " historic" : "")}
      aria-hidden="true"
    >
      <canvas ref={ref} width={width} height={height} />
      {located && (
        <svg viewBox={`0 0 ${width} ${height}`}>
          <g transform={`translate(${x} ${y})`}>
            <circle r="9" fill="#91c5ff" fillOpacity=".45" />
            <circle r="4" fill="white" />
            {place && (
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
