<script setup>
import { reactive, ref } from 'vue'
import { useMsightSocket } from './composables/useSocket.js' // owns the Socket.IO connection
import AlertStack from './components/alert/AlertStack.vue' // stacked alert cards + control buttons
import MapView from './components/MapView.vue' // leaflet map

const {
  alerts,      // active alerts, newest/top of stack first
  isWarning,   // true while at least one ICA/RSA alert is active
  warningText, // human-readable text for the newest alert (empty string when none)
  connected,   // whether the socketio connection to the backend is open
  lat, lon,    // location of the newest alert (both null initially)
  egoPosition, // this vehicle's own latest GPS fix
  conflicts,   // active collision predictions - red highlight, X and warning range on the map
  intersections, // mapped intersections for the 'go to' menu
  sdsmFrame,   // latest SDSM sensor frame (real detected objects, not an alert) - always shown when the map is, no separate toggle
} = useMsightSocket()

// 'both' (default, today's behavior) | 'map' | 'alerts' - alert cards used
// to always overlay the map whenever any were active, blocking it; this
// lets the map be viewed alone, or the alerts alone, not just both-or-banner.
// Also now the only way to control SDSM's visibility: Map-only for
// checking SDSM without alert clutter, Alerts-only for ICA/RSA in
// isolation (no map at all there), Both for the normal combined view.
const viewMode = ref('both')
// map display settings, all changed from the bottom-left control panel
const settings = reactive({
  followEgo: true,         // keep the map on this car's GPS position (dragging the map turns it off)
  showGpsBox: true,        // GPS position box
  showSdsmBox: true,       // SDSM sensor box
  showLegend: true,        // map legend
  showCardKey: true,       // card-colour key at the top of the alert panel
  showWarningRange: true,  // circle around a predicted collision, like msight_warning_app's
})
function updateSetting(key, value) {
  settings[key] = value
}

// 'go to intersection': the map jumps there, and stops following GPS so it stays
const goToTarget = ref(null)
function goToIntersection(intersection) {
  settings.followEgo = false
  goToTarget.value = { ...intersection, requestedAt: Date.now() }
}
</script>

<template>
  <div class="app">
    <!-- map and the alert panel are real flex siblings now, not a card
         stack floating on top of the map - both can be seen and used at
         once instead of the alerts covering the map's center (see
         AlertStack.vue's .side-panel for the docked-sidebar styling) -->
    <div v-if="viewMode !== 'alerts'" class="map-col">
      <MapView
        :is-warning="isWarning"
        :lat="lat"
        :lon="lon"
        :warning-text="warningText"
        :ego-position="egoPosition"
        :settings="settings"
        :go-to-target="goToTarget"
        :sdsm-frame="sdsmFrame"
        :conflicts="conflicts"
        @stop-following="settings.followEgo = false"
      />
    </div>
    <!-- Always rendered regardless - AlertControls (the mode switcher)
         lives inside this and needs to stay reachable in every mode -->
    <AlertStack
      :alerts="alerts"
      :connected="connected"
      :view-mode="viewMode"
      :settings="settings"
      :intersections="intersections"
      @set-view-mode="viewMode = $event"
      @update-setting="updateSetting"
      @go-to-intersection="goToIntersection"
    />
  </div>
</template>

<style scoped>
.app {
  display: flex;
  flex-direction: row;
  width: 100vw;
  height: 100vh;
  overflow: hidden;
  background: var(--color-bg);
}

.map-col {
  position: relative;
  flex: 1 1 auto;
  min-width: 0; /* let it shrink below the map's intrinsic size next to the side panel */
  height: 100%;
  /* same gap above, below and left of the map; the right side meets the alert panel */
  padding: var(--space-2) 0 var(--space-2) var(--space-2);
  background: var(--color-surface); /* white gap around the map, same as the alert panel */
}
</style>
