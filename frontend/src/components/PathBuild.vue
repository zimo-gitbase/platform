<template>
  <el-select v-model="target" aria-label="路径重放版本">
    <el-option label="探索时版本" value="lab://observed"/>
    <el-option label="修正版" value="lab://corrected"/>
  </el-select>
</template>
<script setup lang="ts">
const target=defineModel<string>({required:true})
</script>
