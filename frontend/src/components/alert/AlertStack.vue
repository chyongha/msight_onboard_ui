<script setup>
import { computed, ref, toRef, watch } from 'vue'
import { useVoiceAlarm } from '../../composables/useVoiceAlarm.js'
import AlertCardFull from './AlertCardFull.vue'
import AlertControls from './AlertControls.vue'
import CardColorKey from './CardColorKey.vue'

const props = defineProps({
  alerts: { type: Array, default: () => [] }, // newest/top of stack first
  connected: Boolean,
  viewMode: { type: String, default: 'both' }, // 'both' | 'map' | 'alerts'
  settings: { type: Object, required: true }, // map display settings, see App.vue
  intersections: { type: Array, default: () => [] },
})
defineEmits(['set-view-mode', 'update-setting', 'go-to-intersection'])

const hasActiveAlerts = computed(() => props.alerts.length > 0)
// the alarm sounds for everything except NEARBY (a collision between two other
// road users): the card and map still show those, but a beep would wrongly
// suggest this car is in danger
const alarmActive = computed(() => props.alerts.some((a) => a.type !== 'NEARBY'))
const { soundEnabled, soundBlockedMessage, toggleSound } = useVoiceAlarm(toRef(alarmActive))

// every alert renders in full (see AlertCardFull.vue) so a burst of
// simultaneous alerts can outgrow the viewport - .stack scrolls internally
// in that case (see CSS below); when a new one arrives, snap back to the
// top so it's never missed by someone scrolled down reading an older card
const stackEl = ref(null)
watch(
  () => props.alerts.length,
  (next, prev) => {
    if (next <= prev) return
    // TransitionGroup forwards `ref` to its component instance (`.$el`) in
    // some Vue builds and straight to the rendered DOM node in others -
    // covering both rather than assuming one
    const el = stackEl.value?.$el ?? stackEl.value
    el?.scrollTo?.({ top: 0, behavior: 'smooth' })
  }
)
</script>

<template>
  <!-- docked side panel, not an overlay floating on top of the map - a real
       flex sibling of .map-col in App.vue, so the map and the alert feed
       are both visible and usable at the same time. Hidden entirely in
       'map' mode - not even the connecting-status text, since that's
       alert-system chrome too. Full-width in 'alerts' mode (no map
       alongside it to share space with). Slides in/out on mode changes
       rather than popping instantly, so it reads as a panel docking into
       place instead of content just appearing. -->
  <Transition name="panel">
    <div v-if="viewMode !== 'map'" class="side-panel" :class="{ full: viewMode === 'alerts' }">
      <!-- what each card colour means (option A from the legend options) -->
      <CardColorKey v-if="settings.showCardKey" class="card-key" />
      <div v-if="!connected" class="status">Connecting to backend...</div>

      <TransitionGroup v-else ref="stackEl" tag="div" name="stack" class="stack">
        <AlertCardFull v-for="alert in alerts" :key="alert.id" :alert="alert" />
      </TransitionGroup>

      <div v-if="connected && !hasActiveAlerts" class="idle">No messages received</div>
    </div>
  </Transition>

  <!-- AlertControls always renders regardless of viewMode - it's the
       switcher, so it can never itself be mode-hidden or there'd be no way back -->
  <AlertControls
    :view-mode="viewMode"
    :settings="settings"
    :intersections="intersections"
    :sound-enabled="soundEnabled"
    :sound-blocked-message="soundBlockedMessage"
    @set-view-mode="$emit('set-view-mode', $event)"
    @update-setting="(key, value) => $emit('update-setting', key, value)"
    @go-to-intersection="$emit('go-to-intersection', $event)"
    @toggle-sound="toggleSound"
  />
</template>

<style scoped>
.side-panel {
  position: relative; /* real flex item now, not an overlay - see App.vue's .app row */
  z-index: 1000;
  flex: 0 0 420px;
  width: 420px;
  height: 100%;
  font-family: var(--font-sans);
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: var(--space-2);
  padding: var(--space-4);
  background: var(--color-surface);
  /* no border or shadow: the white gap around the map (App.vue's .map-col) runs
     straight into this white panel, so they read as one surface */
  overflow: hidden;
}
/* 'alerts' mode has no map alongside it to share space with */
.side-panel.full {
  flex-basis: 100%;
  width: 100%;
  align-items: center;
}

/* panel docks in/out from the right edge on mode changes, rather than
   popping in place - matches the "slide-in" feel of individual cards below */
.panel-enter-active,
.panel-leave-active {
  transition: transform 0.22s ease, opacity 0.22s ease;
}
.panel-enter-from,
.panel-leave-to {
  transform: translateX(24px);
  opacity: 0;
}

.status,
.idle {
  /* .side-panel uses align-items: stretch (so the card stack/cards below
     can be full-width) - without this these two would stretch to the full
     panel width too, instead of staying a content-sized, centered pill */
  align-self: center;
}

.status {
  padding: 6px 14px;
  background: var(--color-surface-2);
  color: var(--color-text-muted);
  border-radius: var(--radius-sm);
  font-size: 0.9rem;
  border: 1px solid var(--color-border);
}

.idle {
  padding: 6px 14px;
  color: var(--color-text-faint);
  font-size: 0.9rem;
}

.stack {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: var(--space-2);
  width: 100%;
  flex: 1 1 auto;
  min-height: 0; /* let this (not the panel) be the thing that scrolls */
  overflow-y: auto;
  overflow-x: hidden;
  scrollbar-gutter: stable;
}
.side-panel.full .card-key {
  align-self: center; /* alerts-only view: centered with the cards */
  width: min(420px, 100%);
}
.side-panel.full .stack {
  align-items: center;
}

/* existing cards slide smoothly into the gap a removed/expired one leaves */
.stack-move {
  transition: transform 0.3s ease;
}
.stack-enter-active {
  transition: opacity 0.2s ease, transform 0.2s ease;
  animation: card-arrive 0.45s ease-out;
}
.stack-leave-active {
  transition: opacity 0.25s ease, transform 0.25s ease;
  position: absolute; /* drop out of flow while fading so siblings can animate into its spot via .stack-move */
}
.stack-enter-from {
  opacity: 0;
  transform: translateY(-8px);
}
.stack-leave-to {
  opacity: 0;
  transform: scale(0.96);
}

@keyframes card-arrive {
  0% {
    box-shadow: var(--shadow-card), 0 0 0 0 color-mix(in srgb, var(--accent) 45%, transparent);
  }
  100% {
    box-shadow: var(--shadow-card), 0 0 0 10px transparent;
  }
}

@media (prefers-reduced-motion: reduce) {
  /* keep the slide/fade transition (it's a brief list-reorder cue, not a
     bounce/pulse effect) - only drop the decorative accent-ring pulse */
  .stack-enter-active { animation: none; }
}
</style>
