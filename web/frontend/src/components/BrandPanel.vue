<template>
  <section class="brand-panel" aria-label="知库助手">
    <div class="brand-heading"><img src="@/assets/v3/pages.svg" alt="">知库助手</div>
    <p class="brand-title">从一份资料，到一份<br>有据可查的方案。</p>
    <p class="brand-subtitle">核对原文、确认事实，和团队一起交付。</p>
    <img class="factory-illustration" src="@/assets/v3/factory.svg" alt="">
    <span class="brand-caption">{{ '工业智能体平台     /     桌面版' }}</span>
  </section>
</template>

<style scoped>
.brand-panel { position:relative; color:white; background:#16273f; min-height:100dvh; overflow:hidden; container-type:inline-size }
.brand-heading,.brand-title,.brand-subtitle,.brand-caption,.factory-illustration {position:absolute;margin:0;line-height:1.5;left:8.333%;white-space:pre}
.brand-heading {display:flex;align-items:center;gap:2.17cqw;top:6.18%;left:8.07%;font-weight:700;font-size:3.212cqw}
.brand-heading img {width:5.38cqw}
.brand-title {left:7.8125%;top:17.53%;font-size:min(5.73cqw,5.6vh);font-weight:700}
.brand-subtitle {top:36%;font-size:min(2.17cqw,2.7vh);color:#c5d1e0}
.factory-illustration {top:40.517%;left:4.254%;width:91.493%;height:47.126%;object-fit:contain}
.brand-caption {top:91.236%;color:#a8bbcc;font-size:1.823cqw}
@media (max-width:767px){
  .brand-panel {min-height:0;height:74px;display:flex;align-items:center}
  .brand-heading {position:static;margin-left:24px;font-size:22px;gap:12px}
  .brand-heading img {width:32px}
  .factory-illustration,.brand-title,.brand-subtitle,.brand-caption {display:none}
}
</style>
