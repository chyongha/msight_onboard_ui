<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'

// Bottom-left control panel: view, map navigation, what's shown, sound
const props = defineProps({
  viewMode: String, // 'both' | 'map' | 'alerts'
  settings: { type: Object, required: true }, // { followEgo, showGpsBox, showSdsmBox, showLegend, showCardKey, showWarningRange }
  intersections: { type: Array, default: () => [] }, // [{ id, name, lat, lon }] from the backend
  soundEnabled: Boolean,
  soundBlockedMessage: String,
})
const emit = defineEmits(['set-view-mode', 'update-setting', 'go-to-intersection', 'toggle-sound'])

const SHOW_OPTIONS = [
  { key: 'showGpsBox', label: 'GPS box' },
  { key: 'showSdsmBox', label: 'SDSM box' },
  { key: 'showLegend', label: 'Map legend' },
  { key: 'showCardKey', label: 'Card colours' },
  { key: 'showWarningRange', label: 'Warning range' },
]

function goTo(event) {
  const intersection = props.intersections.find((i) => i.id === event.target.value)
  if (intersection) emit('go-to-intersection', intersection)
  event.target.value = '' // back to the placeholder, so the same one can be picked again
}

// the "Show" menu closes when clicking anywhere else
const showMenu = ref(null)
function closeShowMenu(event) {
  if (showMenu.value?.open && !showMenu.value.contains(event.target)) showMenu.value.open = false
}
onMounted(() => document.addEventListener('click', closeShowMenu))
onBeforeUnmount(() => document.removeEventListener('click', closeShowMenu))
</script>

<template>
  <div class="controls">
    <label class="field">
      <span class="field-label">View</span>
      <select class="control-select" :value="viewMode" @change="$emit('set-view-mode', $event.target.value)">
        <option value="both">Map + alerts</option>
        <option value="map">Map only</option>
        <option value="alerts">Alerts only</option>
      </select>
    </label>

    <template v-if="viewMode !== 'alerts'">
      <label class="field">
        <span class="field-label">Go to</span>
        <select class="control-select" value="" :disabled="!intersections.length" @change="goTo">
          <option value="" disabled>{{ intersections.length ? 'Intersection…' : 'No intersections' }}</option>
          <option v-for="i in intersections" :key="i.id" :value="i.id">{{ i.name }}</option>
        </select>
      </label>

      <button
        type="button"
        class="control-btn"
        :class="{ active: settings.followEgo }"
        @click="$emit('update-setting', 'followEgo', !settings.followEgo)"
      >
        <span class="dot" :class="{ on: settings.followEgo }"></span>
        {{ settings.followEgo ? 'Following GPS' : 'Follow GPS' }}
      </button>

      <details ref="showMenu" class="menu">
        <summary class="control-btn">Show legends <span class="caret">▾</span></summary>
        <div class="menu-panel">
          <label v-for="option in SHOW_OPTIONS" :key="option.key" class="menu-item">
            <input
              type="checkbox"
              :checked="settings[option.key]"
              @change="$emit('update-setting', option.key, $event.target.checked)"
            />
            {{ option.label }}
          </label>
        </div>
      </details>
    </template>

    <button type="button" class="control-btn" :class="{ active: soundEnabled }" @click="$emit('toggle-sound')">
      {{ soundEnabled ? 'Voice alarm on' : 'Voice alarm off' }}
    </button>
    <div v-if="soundBlockedMessage" class="sound-blocked">{{ soundBlockedMessage }}</div>
  </div>
</template>

<style scoped>
.controls {
  --select-width: 172px; /* View and Go to */
  --button-width: 128px; /* Follow GPS, Show legends, voice alarm - sized to fit "Following GPS" */
  position: fixed;
  /* the map starts 8px (App.vue's .map-col padding) from the window edge */
  bottom: calc(var(--space-2) + 28px); /* same height above the map's bottom edge as MapLegend.vue */
  left: calc(var(--space-2) + var(--space-3));
  z-index: 1000;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--space-2);
  font-family: var(--font-sans);
}
.field {
  width: var(--select-width);
}
.control-btn,
.menu {
  width: var(--button-width);
}
.field {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 3px 4px 3px 10px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
}
.field-label {
  font-size: 11px;
  font-weight: 700;
  color: var(--color-text-faint);
  text-transform: uppercase;
  letter-spacing: 0.04em;
}
.control-select {
  flex: 1;
  min-width: 0; /* long intersection names are cut off in the closed box; the open list shows them in full */
  padding: 4px 6px;
  border: none;
  background: transparent;
  font: 600 12px var(--font-sans);
  color: var(--color-text);
  cursor: pointer;
}
.control-select:disabled {
  color: var(--color-text-faint);
  cursor: default;
}
.control-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 12px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  cursor: pointer;
  font-size: 12px;
  font-weight: 600;
  background: var(--color-surface);
  color: var(--color-text-muted);
  transition: border-color 0.15s ease, color 0.15s ease;
  list-style: none;
}
.control-btn::-webkit-details-marker {
  display: none;
}
.control-btn:hover {
  color: var(--color-text);
  border-color: var(--color-text-faint);
}
.control-btn.active {
  color: var(--color-info);
  border-color: var(--color-info);
}
.caret {
  margin-left: auto;
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--color-idle);
}
.dot.on {
  background: var(--color-info);
}
.menu {
  position: relative;
}
/* a compact list like the View / Go to dropdowns, but with checkboxes */
.menu-panel {
  position: absolute;
  bottom: calc(100% + 4px); /* opens upward - the panel sits at the bottom of the screen */
  left: 0;
  min-width: 100%;
  display: flex;
  flex-direction: column;
  padding: 4px 0;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  box-shadow: 0 4px 12px rgba(28, 32, 39, 0.16);
}
.menu-item {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px;
  font-size: 12px;
  font-weight: 500;
  color: var(--color-text);
  white-space: nowrap;
  cursor: pointer;
}
.menu-item input {
  margin: 0;
  width: 12px;
  height: 12px;
}
.menu-item:hover {
  background: var(--color-surface-2);
}
.sound-blocked {
  max-width: var(--select-width);
  padding: 4px 10px;
  background: var(--color-surface);
  border: 1px solid var(--color-critical);
  color: var(--color-critical);
  border-radius: var(--radius-sm);
  font-size: 11px;
}
</style>
