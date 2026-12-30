<script setup lang="ts">
import { computed, ref } from 'vue'
import { useDrafts } from '@/stores/modules/drafts'

const drafts = useDrafts()
const title = computed(() => drafts.entries['/workspace/writing/create']?.values.标题 ||
  drafts.entries['/workspace/results/publish']?.values.成果名称 || '未命名材料')
const format = ref('Word 文档 .docx')
const scope = ref('')
const scale = ref(100)
</script>
<template>
  <div class="v3-split delivery">
    <section class="v3-primary">
      <header><span>封面预览　/　草稿</span><div class="bench-actions">
        <button aria-label="缩小封面" :disabled="scale <= 60" @click="scale -= 10">−</button>
        <output>{{ scale }}%</output>
        <button aria-label="放大封面" :disabled="scale >= 140" @click="scale += 10">＋</button>
      </div></header>
      <article :style="{ '--scale': scale / 100 }">
        <span>成果中心　/　{{ drafts.entries['/workspace/writing/create']?.values.材料类型 || '本次材料' }}</span>
        <h2>{{ title }}</h2>
        <p>{{ drafts.entries['/workspace/results/publish']?.values.版本说明 || '尚未关联正式签核版本' }}</p>
        <footer>草稿预览　·　未签核</footer>
      </article>
    </section>
    <aside class="v3-inspector detail-rail">
      <h2>下载与分发</h2>
      <div class="bench-stack">
        <label>正式版本<select disabled><option>等待已签核版本</option></select></label>
        <label>导出格式<select v-model="format"><option>Word 文档 .docx</option><option>PDF 文档 .pdf</option></select></label>
        <label>下载范围<select v-model="scope"><option value="">请选择拟申请的范围</option><option>仅项目授权成员</option><option>仅本人</option></select></label>
        <RouterLink to="/workspace/templates/signatures" class="button">查看签核记录　›</RouterLink>
      </div>
      <p class="rail-note">下载前需要重新检查权限和签核版本。当前选择仅用于核对，无法生成或下载正式件。</p>
      <div class="rail-actions"><RouterLink class="button" to="/workspace/results/publish">编辑发布草稿</RouterLink><button class="primary" disabled>下载正式版</button></div>
    </aside>
  </div>
</template>
<style scoped>
.delivery header{display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;font-size:.87em;color:var(--muted);gap:12px}
.delivery header button{padding:0;min-width:34px;min-height:34px;background:none;border:none}
.delivery .v3-primary{background:var(--bg);padding-block:clamp(22px,1.6vw,41px)}
.delivery .v3-inspector{background:var(--surface)}
article{background:var(--surface);width:min(100%,calc(34.06vw * var(--scale)));min-height:calc(41.1vw * var(--scale));margin:clamp(18px,1.55vw,40px) auto 0;border-radius:12px;border:1px solid light-dark(#e6e6e6,var(--border));padding:clamp(22px,3.3vw,85px);display:flex;flex-direction:column;gap:34px}
article:before{content:"";background:var(--brand);width:54px;height:6px}
article span,article p{color:var(--muted)}
.delivery article h2{font-size:clamp(25px,calc(1.9vw * var(--scale)),78px);margin:18% 0 0;color:var(--text)}
article footer{margin-top:auto;border-top:1px solid var(--border);padding-top:34px}
.delivery select{width:100%;margin-top:16px}
.delivery .bench-stack{margin-bottom:42px}
@media(max-width:1199px){article{width:min(100%,calc(70vw * var(--scale)));min-height:55vw}}
</style>
