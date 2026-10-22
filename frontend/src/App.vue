<script setup>
import { ref } from 'vue'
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
  sdsmFrame,   // latest SDSM sensor frame (real detected objects, not an alert) - always shown when the map is, no separate toggle
} = useMsightSocket()

// 'both' (default, today's behavior) | 'map' | 'alerts' - alert cards used
// to always overlay the map whenever any were active, blocking it; this
// lets the map be viewed alone, or the alerts alone, not just both-or-banner.
// Also now the only way to control SDSM's visibility: Map-only for
// checking SDSM without alert clutter, Alerts-only for ICA/RSA in
// isolation (no map at all there), Both for the normal combined view.
const viewMode = ref('both')
// independent of viewMode - shown by default (matches the box's prior
// always-on behavior), but toggleable on its own now
const showGpsBox = ref(true)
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
        :show-gps-box="showGpsBox"
        :sdsm-frame="sdsmFrame"
      />
    </div>
    <!-- Always rendered regardless - AlertControls (the mode switcher)
         lives inside this and needs to stay reachable in every mode -->
    <AlertStack
      :alerts="alerts"
      :connected="connected"
      :view-mode="viewMode"
      :show-gps-box="showGpsBox"
      @set-view-mode="viewMode = $event"
      @toggle-gps-box="showGpsBox = !showGpsBox"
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
}
</style>
