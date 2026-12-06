<script setup>
// What each warning card's colour means - a slim key at the top of the alert
// panel, next to the cards it explains, so it never covers the map.
import { CARD_COLOR_KEY } from '../../utils/alertVisuals.js'
</script>

<template>
  <div class="card-key" aria-label="Warning card colours">
    <span v-for="item in CARD_COLOR_KEY" :key="item.label" class="item">
      <i class="swatch" :style="{ background: `var(${item.colorVar})` }"></i>{{ item.label }}
    </span>
  </div>
</template>

<style scoped>
.card-key {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  padding: 7px 10px;
  background: var(--color-surface-2);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  font-family: var(--font-sans);
  flex-shrink: 0;
}
.item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 0.76rem;
  font-weight: 500;
  color: var(--color-text-muted);
  white-space: nowrap;
}
.swatch {
  width: 10px;
  height: 10px;
  border-radius: 2px;
  flex-shrink: 0;
}
</style>
