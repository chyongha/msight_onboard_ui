// SOcket.io connection
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { io } from 'socket.io-client'

// how long an alert stays on screen a
export const CLEAR_AFTER_MS = 7000
// cap on simultaneously stacked alerts
const MAX_ALERTS = 4
// wait 5 secs to receive further alert
export const EGO_STALE_AFTER_MS = 5000
// wait 5 secs to receive further sdsm messages
export const SDSM_STALE_AFTER_MS = 5000
// A sensor can split one frame across several SDSM messages (Ouster sends
// each 0.1 s frame as two halves), so an object missing from one message
// isn't gone. Keep showing it until no message has mentioned it for this long.
export const SDSM_OBJECT_LINGER_MS = 1000
// The map's collision highlight (red object, X, banner) clears this soon after
// the last CONFLICT update - much sooner than the alert card's CLEAR_AFTER_MS,
// so a pedestrian isn't left marked red after the danger has passed
export const CONFLICT_HIGHLIGHT_MS = 1000

// backend url
// - built UI (npm run build): served by the backend itself, so it is the page's own address
// - dev server (npm run dev, port 3000): VITE_BACKEND_URL, else port 5000 on the
//   same machine the page was opened from (also works from a tablet on the network)
const BACKEND_URL = import.meta.env.DEV
  ? import.meta.env.VITE_BACKEND_URL || `${window.location.protocol}//${window.location.hostname}:5000`
  : window.location.origin

// identity to tell rsu is re-broadcasting the same ongoing hazard instead of new alert
// ica - offending vehicle's source ide
// rsa - identical description 
function alertKey(data) {
  return `${data.type}:${data.subject?.source_id ?? data.text}`
}

function alertFields(data) {
  return {
    key: alertKey(data),
    type: data.type,
    category: data.category ?? null,
    severity: data.severity ?? null, // computed on the backend, not currently displayed
    text: data.text,
    headline: data.headline ?? null, // RSA's primary event
    events: Array.isArray(data.events) && data.events.length ? data.events : [data.text],
    subject: data.subject ?? null,
    extent: data.extent ?? null, // RSA only - see alert_formatter.py
    directionSlices: data.direction_slices ?? null, // RSA only - see alert_formatter.py
    timeToConflict: typeof data.time_to_conflict === 'number' ? data.time_to_conflict : null, // CONFLICT / NEARBY only - seconds until the predicted collision
    involvesYou: data.involves_you ?? null, // CONFLICT = this car is at risk, NEARBY = two other road users are
    trajectory: data.trajectory ?? null,
    timestamp: data.timestamp ?? Date.now() / 1000,
    occurredAt: data.occurred_at ?? data.timestamp ?? Date.now() / 1000, // "when it happened" - see alert_formatter.py's _event_epoch
    lat: data.lat ?? null,
    lon: data.lon ?? null,
  }
}

// single socketio connection carries alerts, ego GPS, and SDSM
export function useMsightSocket() {
  const alerts = ref([])  // newest/top of stack first
  const connected = ref(false)
  // this vehicle's own latest GPS fix - { lat, lon, timestamp } or null before the first one arrives
  const egoPosition = ref(null)
  // latest SDSM sensor frame - { source_id, equipment_type, lat, lon, timestamp, occurred_at, objects[] } or null
  const sdsmFrame = ref(null)

  let socket = null
  let nextId = 1
  const clearTimers = new Map() // alert id -> timeout handle
  let egoStaleTimer = null // single timer - there's only ever one ego position, unlike the per-alert Map above
  let sdsmStaleTimer = null // same idea, one timer for the one latest SDSM frame
  const sdsmObjects = new Map() // object id -> { obj, seenAt } across recent messages, see SDSM_OBJECT_LINGER_MS
  // active collision predictions for the map, most urgent first:
  // [{ key, vruId, otherVehicleId (vehicle-to-vehicle; then vruId is null), vehicleId (null = this car),
  //    involvesYou, point: {lat, lon}, warningCircle, ttc, severity }]
  const conflicts = ref([])
  const intersections = ref([]) // [{ id, name, lat, lon }] sent by the backend on connect
  const conflictEntries = new Map() // vehicle + vru pair key -> entry + seenAt
  let conflictTimer = null

  function refreshConflicts() {
    const now = Date.now()
    for (const [id, entry] of conflictEntries) {
      if (now - entry.seenAt > CONFLICT_HIGHLIGHT_MS) conflictEntries.delete(id)
    }
    conflicts.value = [...conflictEntries.values()].sort((a, b) => a.ttc - b.ttc)
    if (conflictTimer) clearTimeout(conflictTimer)
    conflictTimer = conflictEntries.size ? setTimeout(refreshConflicts, CONFLICT_HIGHLIGHT_MS / 4) : null
  }

  function noteConflict(data) {
    // the road user at risk: a pedestrian / cyclist, or (vehicle-to-vehicle) another vehicle
    const vruId = data.vru_id ?? null
    const otherVehicleId = data.other_vehicle_id ?? null
    if (vruId === null && otherVehicleId === null) return
    const vehicleId = data.vehicle_id ?? null // null = this car
    const key = `${vehicleId ?? 'you'}-${vruId !== null ? `vru${vruId}` : `veh${otherVehicleId}`}`
    conflictEntries.set(key, {
      key,
      vruId,
      otherVehicleId,
      vehicleId,
      involvesYou: data.involves_you ?? true,
      point: data.conflict_point ?? null,
      warningCircle: data.warning_circle ?? null, // { lat, lon, radius_m }
      ttc: typeof data.time_to_conflict === 'number' ? data.time_to_conflict : Infinity,
      severity: data.severity ?? null,
      seenAt: Date.now(),
    })
    refreshConflicts()
  }

  function scheduleEgoStale() {
    if (egoStaleTimer) clearTimeout(egoStaleTimer)
    egoStaleTimer = setTimeout(() => { egoPosition.value = null }, EGO_STALE_AFTER_MS)
  }

  function scheduleSdsmStale() {
    if (sdsmStaleTimer) clearTimeout(sdsmStaleTimer)
    sdsmStaleTimer = setTimeout(() => {
      sdsmFrame.value = null
      sdsmObjects.clear()
    }, SDSM_STALE_AFTER_MS)
  }

  function stopTimer(id) {
    const timer = clearTimers.get(id)
    if (timer) {
      clearTimeout(timer)
      clearTimers.delete(id)
    }
  }

  function removeAlert(id) {
    stopTimer(id)
    alerts.value = alerts.value.filter((a) => a.id !== id)
  }

  function startTimer(id) {
    clearTimers.set(id, setTimeout(() => removeAlert(id), CLEAR_AFTER_MS))
  }

  function upsertAlert(data) {
    const key = alertKey(data)
    const existing = alerts.value.find((a) => a.key === key)

    if (existing) {
      // same ongoing situation re-broadcasting - refresh its content/timer
      // and bump it back to the top rather than stacking a duplicate
      stopTimer(existing.id)
      const updated = { id: existing.id, ...alertFields(data) }
      alerts.value = [updated, ...alerts.value.filter((a) => a.id !== existing.id)]
      startTimer(existing.id)
      return
    }

    const id = nextId++
    const next = [{ id, ...alertFields(data) }, ...alerts.value]
    if (next.length > MAX_ALERTS) {
      next.splice(MAX_ALERTS).forEach((evicted) => stopTimer(evicted.id))
    }
    alerts.value = next
    startTimer(id)
  }

  // where the network connection actually opens
  onMounted(() => {
    socket = io(BACKEND_URL)

    socket.on('connect', () => {
      connected.value = true
    })

    socket.on('disconnect', () => {
      connected.value = false
    })

    socket.on('intersections', (data) => {
      intersections.value = Array.isArray(data) ? data : []
    })

    socket.on('warning', (data) => {
      if (data.type === 'CONFLICT' || data.type === 'NEARBY') noteConflict(data)
      if (data.warning) upsertAlert(data)
    })

    // this vehicle's own GPS - new fix replaces the previous one, and
    // restarts the staleness timer so it doesn't just freeze if the feed
    // goes quiet (see EGO_STALE_AFTER_MS above)
    socket.on('ego', (data) => {
      egoPosition.value = data
      scheduleEgoStale()
    })

    // SDSM sensor frames - distinct from 'warning' on purpose (see
    // decoder.py/alert_formatter.py) - these are detected objects, not an
    // event, so they never touch the alert stack
    socket.on('sdsm', (data) => {
      const now = Date.now()
      for (const obj of data.objects || []) sdsmObjects.set(obj.id, { obj, seenAt: now })
      for (const [id, entry] of sdsmObjects) {
        if (now - entry.seenAt > SDSM_OBJECT_LINGER_MS) sdsmObjects.delete(id)
      }
      sdsmFrame.value = { ...data, objects: [...sdsmObjects.values()].map((entry) => entry.obj) }
      scheduleSdsmStale()
    })
  })

  // cleanup
  onUnmounted(() => {
    clearTimers.forEach((timer) => clearTimeout(timer))
    clearTimers.clear()
    if (egoStaleTimer) clearTimeout(egoStaleTimer)
    if (sdsmStaleTimer) clearTimeout(sdsmStaleTimer)
    if (conflictTimer) clearTimeout(conflictTimer)
    if (socket) socket.disconnect()
  })

  // MapView only shows one alert pin (map isn't the focus right now) - use
  // the newest/top-of-stack alert for that, same as before the stack existed
  // the map's red alert pin is for ICA/RSA - collision predictions get their
  // own X at the predicted collision point instead (see `conflicts`)
  // collision cards have their own X on the map, so only ICA/RSA get the alert pin
  const pinAlert = computed(() => alerts.value.find((a) => a.type !== 'CONFLICT' && a.type !== 'NEARBY') ?? null)
  const isWarning = computed(() => pinAlert.value !== null)
  const warningText = computed(() => pinAlert.value?.text ?? '')
  const lat = computed(() => pinAlert.value?.lat ?? null)
  const lon = computed(() => pinAlert.value?.lon ?? null)

  return { alerts, isWarning, warningText, lat, lon, connected, egoPosition, sdsmFrame, conflicts, intersections }
}
