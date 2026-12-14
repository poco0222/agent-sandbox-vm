import vm from "./Deployment.module.css";

export default function VMAssembly({phase,playing}:{phase:number;playing:boolean}) {
  return <svg className={vm.assembly} viewBox="0 0 480 200" aria-hidden="true" fill="none"
    strokeLinecap="round" strokeLinejoin="round" data-phase={phase}>
    <defs>
      <linearGradient id="vm-metal">
        <stop stopColor="#497896"/><stop offset=".06" stopColor="#345676"/>
        <stop offset=".46" stopColor="#1d3e5a"/><stop offset=".5" stopColor="#497b9d"/>
        <stop offset=".54" stopColor="#112f49"/><stop offset=".95" stopColor="#254361"/>
        <stop offset="1" stopColor="#4d86a6"/>
      </linearGradient>
      <linearGradient id="vm-ice" x2=".8" y2="1">
        <stop stopColor="#dbfaff"/><stop offset=".47" stopColor="#83dcff"/>
        <stop offset="1" stopColor="#369ae6"/>
      </linearGradient>
      <radialGradient id="vm-halo">
        <stop stopColor="#36bdff" stopOpacity=".47"/><stop offset="1" stopColor="#2797ef" stopOpacity="0"/>
      </radialGradient>
      <pattern id="vm-mesh" width="36" height="16" patternUnits="userSpaceOnUse">
        <path d="M0 8 18 0 36 8 18 16Z" stroke="#c2efff" strokeWidth=".6"/>
      </pattern>
      <g id="vm-port">
        <circle r="8" stroke="#77cdff" strokeOpacity=".45"/>
        <circle r="3.4" fill="#acf2ff"/>
      </g>
      <g id="vm-links" stroke="currentColor">
        <path d="M18 106h40l29-15h32l47 24M50 149h33l26-13h64M63 55l32 16h38l43 22"/>
        <path d="M23 85h19m57 64h24m-5-99h19" opacity=".6"/>
      </g>
      <g id="vm-tile">
        <path d="M-34 0v11L0 27l34-16V0" fill="url(#vm-metal)" stroke="#72d3ff"/>
        <path d="M-34 0 0-16 34 0 0 16Z" fill="url(#vm-ice)" stroke="#d6faff" strokeWidth="1.4"/>
        <path d="M-27 9l14 6m4 2 3 1" stroke="#98f2ff" strokeWidth="2"/>
      </g>
    </defs>
    <ellipse cx="240" cy="108" rx="210" ry="99" fill="url(#vm-halo)"/>
    <path d="M24 36h8m-4-4v8m422 113h8m-4-4v8M84 173h8m-4-4v8M378 36h8m-4-4v8" stroke="#9de5ff" opacity=".5"/>
    <g className={vm.machine}>
      {[false,true].map(right=><g key={String(right)} transform={right ? "translate(480) scale(-1 1)" : undefined}>
        <use href="#vm-links" color="#548bb1" opacity=".55"/>
        {phase>=1 && <>
          <use href="#vm-links" className={vm.packets} color="#8ee8ff" strokeWidth="2" strokeDasharray="12 150"/>
          <use href="#vm-port" x="18" y="106"/>
          <circle cx="50" cy="149" r="2.5" fill="#8ee8ff"/>
          <circle cx="63" cy="55" r="2.5" fill="#8ee8ff"/>
        </>}
      </g>)}
      <g className={vm.chassis}>
        <path d="M128 134 240 83 352 134 240 188Z" stroke="#70d5ff" strokeDasharray="2 5" opacity=".6"/>
        <path d="M138 118v14q0 5 7 8l86 40q9 4 18 0l86-40q7-3 7-8v-14" fill="url(#vm-metal)" stroke="#65a6cf"/>
        <path d="M143 119 231 78q9-4 18 0l88 41q10 5 0 10l-88 41q-9 4-18 0l-88-41q-10-5 0-10Z" fill="#0c2740" stroke="#5fd4ff" strokeWidth="2"/>
        <path d="M143 113 231 72q9-4 18 0l88 41q10 5 0 10l-88 41q-9 4-18 0l-88-41q-10-5 0-10Z" fill="#285274" stroke="#b8ecff" strokeWidth="1.4"/>
        <path d="M144 118 240 73 336 118 240 163Z" fill="url(#vm-mesh)" opacity=".44"/>
        <path d="M161 118 240 81 319 118 240 155Z" fill="#122f4b" stroke="#75bada"/>
        <path d="M175 118 240 88 305 118 240 148Z" fill="#184361" stroke="#5294ba" strokeDasharray="3 4"/>
        <path d="M147 132l25 12m5 2 6 3m89 15 20-10m6-3 6-3" stroke="#8bdfff" strokeWidth="2.5"/>
        <path d="M217 118h-14l-11 5m31 1h-5l-12 6m57-12h14l11-5m-31-1h5l12-6" stroke="#8ac9ed" strokeWidth="1.5"/>
        <g className={vm.beacon}>
          <path d="M212 118 240 105 268 118 240 131Z" fill="url(#vm-ice)" stroke="#c7f7ff"/>
          <path d="M227 118 240 112 253 118 240 124Z" fill="#245d85"/>
          <path d="M203 158l2 1m6 3 2 1m6 3 2 1" stroke="#b6ffff" strokeWidth="3"/>
        </g>
      </g>
      {phase>=1 && <g className={vm.core}>
        <path d="M160 90v28m160-28v28m-80 10v26" stroke="#7fddff" strokeWidth="2" strokeDasharray="2 4"/>
        <path d="M150 87v12l90 42 90-42V87" fill="url(#vm-metal)" stroke="#6bd1ff"/>
        <path d="M150 87 240 45 330 87 240 129Z" fill="url(#vm-ice)" fillOpacity=".86" stroke="#d0f7ff" strokeWidth="1.5"/>
        <path d="M162 87 240 51 318 87 240 123Z" fill="#205683" stroke="#b6f6ff"/>
        <path d="M162 87 240 51 318 87 240 123Z" fill="url(#vm-mesh)" opacity=".6"/>
        <path d="M194 87 240 66 286 87 240 108Z" fill="#122d4a" stroke="#a2edff" strokeWidth="5" strokeDasharray="1 5"/>
        <path d="M210 87 240 73 270 87 240 101Z" fill="url(#vm-ice)" stroke="white"/>
        <path d="M165 101l21 10m4 2 6 3m63 8 14-7m4-2 28-13" stroke="#a5f5ff" strokeWidth="2"/>
      </g>}
      {phase>=2 && <g className={vm.apps}>
        <g transform="translate(240 40)">
          <use href="#vm-tile"/>
          <path d="M-12 0 0-6 12 0 0 6Z" stroke="#245883" strokeWidth="2.5"/>
        </g>
        <g transform="translate(202 59)">
          <use href="#vm-tile"/>
          <path d="m-13 0 9 1-1 5m4-9 10-5" stroke="#153d62" strokeWidth="2.5"/>
        </g>
        <g transform="translate(278 59)">
          <use href="#vm-tile"/>
          <ellipse rx="10" ry="5" stroke="#174568" strokeWidth="2.5"/>
        </g>
        <g transform="translate(240 78)">
          <use href="#vm-tile"/>
          <path d="m-12 0 12-6m-6 9 12-6m-6 9 12-6" stroke="#15547d" strokeWidth="2.5"/>
        </g>
      </g>}
      {phase===3 && <>
        <path d="M147 119V55L240 12 333 55v64l-93 43Z" fill="#92edff" fillOpacity=".09" stroke="#a2e9ff" strokeOpacity=".72"/>
        <path d="m147 55 93 43 93-43m-93 43v64" stroke="#ccf6ff" strokeOpacity=".8"/>
        {playing && <path className={vm.scan} d="M141 85 240 39 339 85 240 131Z" fill="#89feff" fillOpacity=".27" stroke="#bffcff" strokeWidth="2"/>}
      </>}
    </g>
  </svg>;
}
