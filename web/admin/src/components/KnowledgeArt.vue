<template>
  <svg viewBox="0 0 480 350" aria-hidden="true" class="knowledge-art">
    <defs>
      <linearGradient id="edge" x2="1" y2="1"><stop stop-color="#8cbaff"/><stop offset=".56" stop-color="#2568ff"/><stop offset="1" stop-color="#1844d9"/></linearGradient>
      <linearGradient id="surface" x2=".8" y2=".9"><stop stop-color="#fff"/><stop offset="1" stop-color="#c9deff"/></linearGradient>
      <linearGradient id="glass" x2=".3" y2="1"><stop stop-color="#93ecff"/><stop offset="1" stop-color="#437bff"/></linearGradient>
      <radialGradient id="shadow"><stop stop-color="#336dff" stop-opacity=".28"/><stop offset="1" stop-color="#76abff" stop-opacity="0"/></radialGradient>
    </defs>
    <ellipse cx="236" cy="269" rx="224" ry="72" fill="url(#shadow)"/>
    <g fill="none" stroke="#99c4ff" stroke-width="1.5" stroke-linecap="round">
      <path d="M43 218 155 283 89 320M43 123 110 160 51 193M305 284 385 326M264 71 345 27M391 136 456 174 377 218 424 246"/>
      <ellipse cx="237" cy="203" rx="205" ry="99" stroke-dasharray="4 7"/>
    </g>
    <g v-for="(offset,i) in [90,56,22]" :key="offset" :transform="'translate(0 '+offset+')'">
      <path d="M101 132 240 64 379 132V150Q379 156 370 161L251 223Q240 229 229 223L110 161Q101 156 101 150Z" :fill="i===1?'url(#glass)':'url(#edge)'"/>
      <path d="M109 123 228 60Q240 54 252 60L371 123Q388 132 371 141L252 204Q240 210 228 204L109 141Q92 132 109 123Z" fill="url(#surface)" stroke="white" stroke-width="3"/>
      <path d="M130 133 240 76 350 133 240 191Z" fill="none" stroke="#9dc8ff" stroke-width="2"/>
      <circle v-for="n in 3" :key="n" :cx="353-n*10" :cy="165+n*5" r="2" fill="#caf8ff"/>
    </g>
    <g transform="translate(0 -3)">
      <path d="M165 74 240 113 315 74V150L240 191 165 150Z" fill="url(#edge)" />
      <path d="M165 74 240 113V191L165 150Z" fill="url(#glass)"/>
      <path d="M165 74 240 34 315 74 240 115Z" fill="#98c7ff" stroke="#fff" stroke-width="2"/>
      <path d="M206 74 240 56 274 74 240 93Z" fill="#fff"/>
      <path d="m187 107 31 17v7l-31-17zm0 17 31 17v7l-31-17zm0 17 19 10v7l-19-10z" fill="white" opacity=".9"/>
    </g>
    <g v-for="point in ['50 157','390 74','372 263','106 62']" :key="point" :transform="'translate('+point+')'">
      <path d="M-14 0 0 7 14 0V15L0 23 -14 15Z" fill="url(#edge)"/><path d="M-14 0 0-8 14 0 0 8Z" fill="white"/>
    </g>
  </svg>
</template>
