<script setup>
import AppShell from './components/AppShell.vue'
import { useRoute } from 'vue-router'
const route = useRoute()
</script>

<template>
  <RouterView v-if="route.name === 'desktop'" />
  <AppShell v-else />
</template>
