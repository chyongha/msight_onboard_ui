<script setup>
// No hardcoded colors here - takes whatever MapView.vue is actually
// drawing, so the legend can't silently drift out of sync with the map.
defineProps({
  items: { type: Array, default: () => [] }, // [{ color, label, shape: 'circle' (default) | 'rect' | 'ring' | 'x', see: true for see-through }]
})
</script>

<template>
  <div class="legend">
    <div v-for="item in items" :key="item.label" class="row">
      <span v-if="item.shape === 'x'" class="swatch-x" :style="{ color: item.color }">✕</span>
      <span v-else-if="item.shape === 'ring'" class="swatch ring" :style="{ borderColor: item.color }"></span>
      <!-- see: drawn see-through with a solid outline, like the vehicle boxes on the map -->
      <span v-else-if="item.see" class="swatch" :class="{ rect: item.shape === 'rect' }"
        :style="{ background: `color-mix(in srgb, ${item.color} 35%, transparent)`, border: `1.5px solid ${item.color}` }"></span>
      <span v-else class="swatch" :class="{ rect: item.shape === 'rect' }" :style="{ background: item.color }"></span>
      <span class="label">{{ item.label }}</span>
    </div>
  </div>
</template>

<style scoped>
.legend {
  position: absolute;
  bottom: 28px; /* clears Leaflet's attribution line ("Leaflet | Tiles © Esri") at the bottom */
  right: var(--space-3);
  z-index: 1000;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 8px 12px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-card);
  font-family: var(--font-sans);
  pointer-events: none;
}
.row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.swatch {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex-shrink: 0;
  border: 1px solid rgba(0, 0, 0, 0.15);
}
.swatch.rect {
  width: 14px;
  height: 7px;
  border-radius: 2px;
}
.swatch.ring {
  width: 12px;
  height: 12px;
  background: rgba(255, 68, 0, 0.12);
  border: 1.5px dashed;
}
.swatch-x {
  width: 14px;
  text-align: center;
  font-size: 13px;
  font-weight: 900;
  line-height: 1;
  flex-shrink: 0;
}
.label {
  font-size: 0.76rem;
  font-weight: 500;
  color: var(--color-text-muted);
}
</style>
