<template>
  <el-select v-model="target" aria-label="隔离订单版本">
    <el-option v-for="(label,key) in builds" :key="key" :label="label" :value="'order://'+key" />
  </el-select>
</template>
<script setup lang="ts">
const target = defineModel<string>({required:true})
const builds = {
  reference:'正常版', double:'重复退款版', stock:'库存未恢复版',
  lost:'写入丢失版', projection:'页面与订单不一致版', oversell:'超卖版',
}
</script>
