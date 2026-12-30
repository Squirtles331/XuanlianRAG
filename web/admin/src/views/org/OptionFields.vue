<script setup lang="ts">
import { colors, keyHint, type Option } from './model'

const option = defineModel<Option>({ required: true })
</script>

<template>
  <a-form-item label="选项名称" required><a-input v-model="option.label" :max-length="48" /></a-form-item>
  <a-form-item label="选项编码" :extra="keyHint" required><a-input v-model="option.value" :max-length="32" /></a-form-item>
  <a-form-item label="标签颜色">
    <a-radio-group v-model="option.color">
      <a-radio v-for="(name, value) in colors" :key="value" :value="value"><a-tag :color="value">{{ name }}</a-tag></a-radio>
    </a-radio-group>
  </a-form-item>
  <a-form-item label="排序" required><a-input-number v-model="option.sort" :precision="0" :min="0" :max="9999" /></a-form-item>
  <a-form-item label="启用选项"><a-switch v-model="option.enabled" /></a-form-item>
</template>
