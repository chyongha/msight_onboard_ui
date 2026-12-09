<script setup>
// independent layers: alert pin, ego "You" marker, SDSM (reporting station + detected objects)
import { ref, onMounted, onBeforeUnmount, watch } from 'vue'
import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import EgoCoordinatesBox from './EgoCoordinatesBox.vue'
import MapLegend from './MapLegend.vue'
import SdsmInfoBox from './SdsmInfoBox.vue'
import { bearingBetween, metersPerPixel, roughMetersBetween } from '../utils/geo.js'

const props = defineProps({
  isWarning: Boolean, // is there an active alert
  lat: { type: Number, default: null }, // alert latitude
  lon: { type: Number, default: null }, // alert longitude
  warningText: { type: String, default: '' }, // shown in the alert pin's tooltip
  egoPosition: { type: Object, default: null }, // this vehicle's own live GPS fix - { lat, lon, timestamp } or null
  settings: { type: Object, required: true }, // { followEgo, showGpsBox, showSdsmBox, showLegend, showWarningRange } - see App.vue
  goToTarget: { type: Object, default: null }, // { lat, lon, requestedAt } - jump the map here (the 'go to intersection' menu)
  sdsmFrame: { type: Object, default: null }, // latest SDSM sensor frame - { source_id, equipment_type, lat, lon, objects[] } or null - shown whenever present, no separate toggle (App.vue's view mode controls whether the map itself renders at all)
  conflicts: { type: Array, default: () => [] }, // active collision predictions, most urgent first - [{ key, vruId, otherVehicleId, vehicleId, involvesYou, point: {lat, lon}, warningCircle, ttc }] (see useSocket.js)
})
const emit = defineEmits(['stop-following'])


const DEFAULT_CENTER = [
  Number(import.meta.env.VITE_DEFAULT_LAT) || 42.3009, // Mcity test facility
  Number(import.meta.env.VITE_DEFAULT_LON) || -83.6980,
]

// colors follow msight_warning_app's live map (warning/visualization/realtime_plot.py):
// vehicle #3388ff, VRU #22aa44, ego #00e5ff, conflict #cc0000, anything else #888888
const ALERT_STROKE_COLOR = '#ffffff'
const ALERT_FILL_COLOR = '#cc0000' // same red as a predicted collision - one red for "danger" everywhere
const EGO_COLOR = '#00e5ff'
// SDSM is real detected-object data from a roadside sensor. The lab app has no
// obstacle/animal colors; these two are its warning-banner yellows
const SDSM_CATEGORY_COLOR = { vehicle: '#3388ff', vru: '#22aa44', obstacle: '#ffcc00', animal: '#ffe08a' }
// msight_warning_app's marker look: vehicle boxes see-through (35% fill) with a
// solid outline, VRU circles mostly solid (75% fill), outline in the same color
const VEHICLE_FILL_OPACITY = 0.35
const VRU_FILL_OPACITY = 0.75
// the reporting station (refPos) itself - a muted grey rather than a bold
// color like the categories above, since it's just a fixed reference point
// (where the sensor is), not something that needs to grab attention the
// way a detected object does
const SDSM_STATION_COLOR = '#888888'
// collision prediction: the at-risk object turns this color, your car gets an
// outline in it, and an X marks where they're predicted to meet
const CONFLICT_COLOR = '#cc0000'
// a predicted collision between two OTHER road users (COLLISION_SCOPE=all):
// orange instead of red, matching the NEARBY card (--color-nearby)
const NEARBY_COLOR = '#e07b00'

// vehicles are drawn to scale: SDSM's own size when it has one, else these
const DEFAULT_VEHICLE_SIZE_M = { length: 4.5, width: 1.8 }
const EGO_SIZE_M = { length: 5.0, width: 2.0 } // same size the collision algorithm assumes for this car
const MIN_VEHICLE_LENGTH_PX = 14 // still visible when zoomed out

// single legend box - identity markers (alert/you) first, then SDSM's
// detected-object categories
const legendItems = [
  { color: ALERT_FILL_COLOR, label: 'Alert location (ICA/RSA)' },
  { color: CONFLICT_COLOR, label: 'Predicted collision', shape: 'x' },
  { color: NEARBY_COLOR, label: 'Nearby collision (others)', shape: 'x' },
  { color: '#ff4400', label: 'Warning range', shape: 'ring' },
  { color: EGO_COLOR, label: 'You (GPS)', shape: 'rect', see: true },
  { color: SDSM_CATEGORY_COLOR.vehicle, label: 'SDSM vehicle', shape: 'rect', see: true },
  { color: SDSM_STATION_COLOR, label: 'SDSM reporting station' },
  { color: SDSM_CATEGORY_COLOR.vru, label: 'SDSM pedestrian / cyclist' },
  { color: SDSM_CATEGORY_COLOR.obstacle, label: 'SDSM obstacle' },
  { color: SDSM_CATEGORY_COLOR.animal, label: 'SDSM animal' },
]

const mapContainer = ref(null) // this is how Leaflet gets a real DOM element to attach to
let map = null // leaflet map instance
let resizeObserver = null // keeps Leaflet's internal size in sync when .map-pane is resized by CSS (view-mode switches), not just window resizes
let alertMarker = null // single red circle marking the most recent alert's location
let hasCenteredOnAlert = false // true after the map has auto-centered on an alert once — prevents re-centering (and fighting your manual panning) on every later alert
const sdsmObjectMarkers = {} // SDSM detected-object markers
const sdsmObjectShapes = {} // object id -> the shape its current icon was built for (rebuilt when it changes)
const conflictMarkers = {} // conflict key (vehicle + vru) -> X marker at the predicted collision point
const warningRangeCircles = {} // conflict key (vehicle + vru) -> msight_warning_app-style warning range circle
// msight_warning_app's warning range style (realtime_plot.py)
const WARNING_RANGE_STYLE = { color: '#ff4400', fillColor: '#ff4400', opacity: 0.9, fillOpacity: 0.12, weight: 1.5, dashArray: '6 4', interactive: false }
let sdsmStationMarker = null // the SDSM reporting station itself (refPos) - a fixed sensor location, not a detected object
let egoMarker = null // this vehicle's own position
let egoHeadingDeg = null // last known direction of travel, null until computed from two real fixes - never fabricated from a single point
let lastHeadingRefLatLon = null // the position egoHeadingDeg was last computed FROM

// "Follow me" (settings.followEgo) - like a nav app, the map keeps panning to
// the vehicle's latest GPS fix. Turned on/off from the control panel; a
// manual drag also turns it off so it never fights a deliberate pan.
// Zooming doesn't, since that doesn't move you away from the marker.
watch(() => props.settings.followEgo, (following) => {
  if (following && map && egoMarker) map.panTo(egoMarker.getLatLng())
})

watch(() => props.goToTarget, (target) => {
  if (map && target && typeof target.lat === 'number') map.setView([target.lat, target.lon], 18)
})

function updateAlertMarker() {
  if (!map) return  

  if (!props.isWarning || props.lat === null || props.lon === null) {
    // no active alert — remove the marker if one currently exists
    if (alertMarker) {
      map.removeLayer(alertMarker)
      alertMarker = null
    }
    return
  }

  const latlng = [props.lat, props.lon]

  if (alertMarker) {
    // marker already exists — move it and refresh its tooltip text rather than destroying/recreating it
    alertMarker.setLatLng(latlng)
    alertMarker.setTooltipContent(props.warningText || 'Warning')
  } else {
    // first time seeing an alert (or the marker was just removed above) — create it fresh
    alertMarker = L.circleMarker(latlng, {
      radius: 6, // ~14 px across with the outline, about a vehicle's length on the map
      color: ALERT_STROKE_COLOR,
      fillColor: ALERT_FILL_COLOR,
      fillOpacity: 0.9,
      weight: 1.5,
    })
      .bindTooltip(props.warningText || 'Warning', { permanent: false }) // permanent: false = only shows on hover, not always visible
      .addTo(map)
  }

  // center the first ever alert location 
  if (!hasCenteredOnAlert) {
    map.setView(latlng, 18)  /// 18 - zoom level 
    hasCenteredOnAlert = true
  }
}

// SDSM's detected objects ({id, lat, lon, category, speed, heading_deg,
// size_m, detail}). Objects render with the same fixed-size icon as the
// ego marker (see buildMarkerIcon()) rather than a true-to-scale shape -
// heading is always known directly here (unlike ego, which has to derive
// it from consecutive fixes), so the arrow is shown immediately.
function syncSdsmObjectMarkers(objects) {
  const seen = new Set()  // tracks which object ids are present in THIS frame, so stale markers can be removed below

  objects.forEach((obj) => {
    seen.add(obj.id)
    const color = SDSM_CATEGORY_COLOR[obj.category] || '#888888'  // grey fallback for any unrecognized category
    const tip = `ID ${obj.id} &bull; ${obj.category}<br>` +
      `speed ${obj.speed.toFixed(1)} m/s<br>` +
      `heading ${obj.heading_deg.toFixed(1)}&deg;` +
      (obj.size_m ? `<br>size ${obj.size_m}` : '') +
      (obj.detail ? `<br>${obj.detail}` : '')
    const latlng = [obj.lat, obj.lon]
    // vehicles: to-scale rectangle; everything else: circle
    const shape = obj.category === 'vehicle'
      ? {
          kind: 'vehicle', color,
          length: obj.length_m || DEFAULT_VEHICLE_SIZE_M.length,
          width: obj.width_m || DEFAULT_VEHICLE_SIZE_M.width,
        }
      : { kind: 'circle', color }

    let marker = sdsmObjectMarkers[obj.id]
    if (marker) {
      marker.setLatLng(latlng)
      marker.setTooltipContent(tip)
      if (!sameShape(sdsmObjectShapes[obj.id], shape)) marker.setIcon(iconFor(shape, obj.lat))
    } else {
      marker = L.marker(latlng, { icon: iconFor(shape, obj.lat) })
        .bindTooltip(tip, { permanent: false })
        .addTo(map)
      sdsmObjectMarkers[obj.id] = marker
    }
    sdsmObjectShapes[obj.id] = shape

    setMarkerHeading(marker, obj.heading_deg)
  })

  // anything not in this frame gets removed
  Object.keys(sdsmObjectMarkers).forEach((id) => {
    if (!seen.has(Number(id))) {
      map.removeLayer(sdsmObjectMarkers[id])
      delete sdsmObjectMarkers[id]
      delete sdsmObjectShapes[id]
    }
  })
  applyConflictStyling()
}

function sameShape(a, b) {
  return a && a.kind === b.kind && a.color === b.color && a.length === b.length && a.width === b.width
}

function iconFor(shape, lat) {
  return shape.kind === 'vehicle'
    ? buildVehicleIcon(shape.color, shape.length, shape.width, lat)
    : buildMarkerIcon(shape.color)
}

// A vehicle drawn at its real length/width for the current zoom, pointing up
// (north) until setMarkerHeading() rotates it. Kept as a marker icon rather
// than a map polygon so it glides like the other markers (.marker-smooth);
// rebuilt on zoom so it stays to scale (see the 'zoomend' handler).
function buildVehicleIcon(color, lengthM, widthM, lat) {
  const mpp = metersPerPixel(lat, map.getZoom())
  const scale = Math.max(1, MIN_VEHICLE_LENGTH_PX / (lengthM / mpp)) // never smaller than the minimum, same proportions
  const lengthPx = (lengthM / mpp) * scale
  const widthPx = (widthM / mpp) * scale
  const box = Math.ceil(lengthPx + 8) // square, so it can rotate in place around its center
  const x = (box - widthPx) / 2
  const y = (box - lengthPx) / 2
  return L.divIcon({
    className: 'marker-smooth',
    html: `
      <div class="marker-icon-rotate" style="width: ${box}px; height: ${box}px; transform: rotate(0deg);">
        <svg width="${box}" height="${box}" viewBox="0 0 ${box} ${box}">
          <rect class="marker-body" x="${x}" y="${y}" width="${widthPx}" height="${lengthPx}"
            rx="${Math.min(3, widthPx / 4)}" fill="${color}" fill-opacity="${VEHICLE_FILL_OPACITY}" stroke="${color}" stroke-width="2" />
          <rect x="${x + widthPx * 0.15}" y="${y + lengthPx * 0.12}" width="${widthPx * 0.7}" height="${lengthPx * 0.16}"
            rx="1" fill="rgba(255, 255, 255, 0.75)" />
        </svg>
      </div>
    `,
    iconSize: [box, box],
    iconAnchor: [box / 2, box / 2],
  })
}

// while a collision is predicted:
//   your own (CONFLICT): the at-risk VRU turns red, or (vehicle-to-vehicle) the
//   other vehicle gets a red outline, and your car gets a red outline
//   nearby (NEARBY, two other road users): that VRU turns orange and the SDSM
//   vehicles involved get an orange outline
function applyConflictStyling() {
  if (!map) return
  const mine = props.conflicts.filter((c) => c.involvesYou)
  const nearby = props.conflicts.filter((c) => !c.involvesYou)
  const vruMine = new Set(mine.map((c) => c.vruId).filter((id) => id !== null))
  const vehMine = new Set(mine.map((c) => c.otherVehicleId).filter((id) => id !== null && id !== undefined))
  const vruNearby = new Set(nearby.map((c) => c.vruId).filter((id) => id !== null))
  const vehNearby = new Set(nearby.flatMap((c) => [c.vehicleId, c.otherVehicleId]).filter((id) => id !== null && id !== undefined))
  Object.entries(sdsmObjectMarkers).forEach(([id, marker]) => {
    const n = Number(id)
    const el = marker.getElement()
    el?.classList.toggle('conflict-vru', vruMine.has(n))
    el?.classList.toggle('conflict-vru-nearby', !vruMine.has(n) && vruNearby.has(n))
    el?.classList.toggle('conflict-veh', vehMine.has(n))
    el?.classList.toggle('conflict-veh-nearby', !vehMine.has(n) && vehNearby.has(n))
    marker.setZIndexOffset(vruMine.has(n) || vehMine.has(n) || vruNearby.has(n) || vehNearby.has(n) ? 500 : 0)
  })
  egoMarker?.getElement()?.classList.toggle('conflict-ego', mine.length > 0)
}

// an X at each predicted collision point, labelled with the time left
function updateConflictMarkers() {
  if (!map) return
  const active = new Set()
  props.conflicts.forEach((conflict) => {
    if (!conflict.point || typeof conflict.point.lat !== 'number') return
    active.add(conflict.key)
    const latlng = [conflict.point.lat, conflict.point.lon]
    const color = conflict.involvesYou ? CONFLICT_COLOR : NEARBY_COLOR
    let marker = conflictMarkers[conflict.key]
    if (marker) {
      marker.setLatLng(latlng)
    } else {
      marker = L.marker(latlng, { icon: buildConflictIcon(color), interactive: false, zIndexOffset: conflict.involvesYou ? 1000 : 900 }).addTo(map)
      conflictMarkers[conflict.key] = marker
    }
  })
  Object.keys(conflictMarkers).forEach((id) => {
    if (!active.has(id)) {
      map.removeLayer(conflictMarkers[id])
      delete conflictMarkers[id]
    }
  })
  updateWarningRanges()
  applyConflictStyling()
}

// msight_warning_app's warning range: a circle (real meters) centered halfway
// between the vehicle and the VRU, as wide as the gap between them - computed
// by the backend, see _warning_circle() in turn_conflict.py
function updateWarningRanges() {
  if (!map) return
  const active = new Set()
  if (props.settings.showWarningRange) {
    props.conflicts.forEach((conflict) => {
      const c = conflict.warningCircle
      if (!c || typeof c.lat !== 'number' || !(c.radius_m > 0)) return
      active.add(conflict.key)
      const circle = warningRangeCircles[conflict.key]
      if (circle) {
        circle.setLatLng([c.lat, c.lon])
        circle.setRadius(c.radius_m)
      } else {
        const style = conflict.involvesYou ? WARNING_RANGE_STYLE : { ...WARNING_RANGE_STYLE, color: NEARBY_COLOR, fillColor: NEARBY_COLOR }
        warningRangeCircles[conflict.key] = L.circle([c.lat, c.lon], { radius: c.radius_m, ...style }).addTo(map)
      }
    })
  }
  Object.keys(warningRangeCircles).forEach((id) => {
    if (!active.has(id)) {
      map.removeLayer(warningRangeCircles[id])
      delete warningRangeCircles[id]
    }
  })
}

function buildConflictIcon(color = CONFLICT_COLOR) {
  return L.divIcon({
    className: 'marker-smooth conflict-x',
    html: `
      <svg width="18" height="18" viewBox="0 0 18 18">
        <path d="M4 4 L14 14 M14 4 L4 14" stroke="#ffffff" stroke-width="6" stroke-linecap="round" />
        <path d="M4 4 L14 14 M14 4 L4 14" stroke="${color}" stroke-width="3" stroke-linecap="round" />
      </svg>
    `,
    iconSize: [18, 18],
    iconAnchor: [9, 9],
  })
}

// a small diamond (rotated square), deliberately NOT the circle+arrow
// shape every detected-object/ego marker uses - this is a fixed sensor
// location, not a moving tracked entity, so it needs to read as a
// different kind of thing at a glance. Muted/low-opacity on purpose - it's
// a reference point, not something that should compete for attention with
// the (moving, actively-detected) object markers
function buildStationIcon() {
  return L.divIcon({
    className: '',
    html: `
      <svg width="22" height="22" viewBox="0 0 22 22" style="opacity: 0.6;">
        <rect x="5" y="5" width="12" height="12" fill="${SDSM_STATION_COLOR}" stroke="#ffffff" stroke-width="1.5" transform="rotate(45 11 11)" />
      </svg>
    `,
    iconSize: [22, 22],
    iconAnchor: [11, 11],
  })
}

function updateSdsmStationMarker() {
  const hasFix = props.sdsmFrame
    && typeof props.sdsmFrame.lat === 'number' && typeof props.sdsmFrame.lon === 'number'

  if (!hasFix) {
    if (sdsmStationMarker) {
      map.removeLayer(sdsmStationMarker)
      sdsmStationMarker = null
    }
    return
  }

  const latlng = [props.sdsmFrame.lat, props.sdsmFrame.lon]
  const tip = `SDSM reporting station<br>${props.sdsmFrame.source_id ?? 'unknown source'} (${props.sdsmFrame.equipment_type ?? 'unknown type'})`

  if (sdsmStationMarker) {
    sdsmStationMarker.setLatLng(latlng)
    sdsmStationMarker.setTooltipContent(tip)
  } else {
    sdsmStationMarker = L.marker(latlng, { icon: buildStationIcon() })
      .bindTooltip(tip, { permanent: false })
      .addTo(map)
  }
}

function updateSdsmMarkers() {
  if (!map) return

  if (!props.sdsmFrame) {
    // no frame yet, or it's gone stale - clear everything rather than
    // leaving stale markers on screen, same fix as the ego marker's
    // staleness handling
    Object.keys(sdsmObjectMarkers).forEach((id) => {
      map.removeLayer(sdsmObjectMarkers[id])
      delete sdsmObjectMarkers[id]
    })
    updateSdsmStationMarker()
    return
  }

  syncSdsmObjectMarkers(props.sdsmFrame.objects || [])
  updateSdsmStationMarker()
}

// circle (always) + a small triangular arrow (hidden via opacity until a
// real heading is known) - one icon shape/size for EVERY marker on this map
// (ego, SDSM objects), just a different fill color per category/purpose, so
// they read as one consistent visual language instead of ego being a crisp
// icon while SDSM objects were tiny real-world-scaled dots/boxes at typical
// zoom. The arrow is toggled/rotated in place rather than swapping icons,
// see setMarkerHeading().
function buildMarkerIcon(color) {
  // bigger than the first version (26->36px), and the arrow redrawn to sit
  // mostly ABOVE the circle (tip near the very top of the icon, base just
  // touching the circle's edge) instead of deep inside it - the previous
  // arrow's base (y=11.5) sat well past the circle's own edge (y=5) in a
  // 16px-diameter circle, so the two blended into one blob. Anchoring stays
  // on the circle's center (the real lat/lon point), unaffected by the
  // arrow extending upward past it.
  return L.divIcon({
    className: 'marker-smooth', // replaces Leaflet's default 'leaflet-div-icon' (a white box + border) - the SVG below is the whole visual; see .marker-smooth for the glide
    html: `
      <div class="marker-icon-rotate" style="transform: rotate(0deg);">
        <svg width="26" height="26" viewBox="0 0 26 26">
          <circle class="marker-body" cx="13" cy="13" r="6" fill="${color}" fill-opacity="${VRU_FILL_OPACITY}" stroke="${color}" stroke-width="2" />
          <path class="marker-icon-arrow" d="M13 1.5 L17.5 8.5 L13 6.5 L8.5 8.5 Z" fill="${color}" stroke="#ffffff" stroke-width="1.2" style="opacity: 0; transition: opacity 0.25s ease;" />
        </svg>
      </div>
    `,
    iconSize: [26, 26],
    iconAnchor: [13, 13],
  })
}

// rotates a marker built by buildMarkerIcon() to headingDeg and reveals its
// arrow (opacity 0 -> 1) - shared by the ego marker (heading derived from
// consecutive fixes, so this is only called once one's known) and SDSM
// object markers (heading arrives directly in every frame, so this is
// called immediately on every update)
function setMarkerHeading(marker, headingDeg) {
  marker._headingDeg = headingDeg // remembered so the icon can be rebuilt (zoom) without losing it
  const el = marker.getElement()
  const rotateEl = el?.querySelector('.marker-icon-rotate')
  const arrowEl = el?.querySelector('.marker-icon-arrow')
  if (rotateEl) rotateEl.style.transform = `rotate(${headingDeg}deg)`
  if (arrowEl) arrowEl.style.opacity = '1'
}

function buildEgoIcon(lat) {
  return buildVehicleIcon(EGO_COLOR, EGO_SIZE_M.length, EGO_SIZE_M.width, lat)
}

// keep vehicles to scale: their icons are sized in pixels for one zoom level
function rescaleVehicles() {
  Object.entries(sdsmObjectMarkers).forEach(([id, marker]) => {
    const shape = sdsmObjectShapes[id]
    if (shape?.kind !== 'vehicle') return
    const heading = marker._headingDeg
    marker.setIcon(iconFor(shape, marker.getLatLng().lat))
    if (heading !== undefined) setMarkerHeading(marker, heading)
  })
  if (egoMarker) {
    egoMarker.setIcon(buildEgoIcon(egoMarker.getLatLng().lat))
    if (egoHeadingDeg !== null) setMarkerHeading(egoMarker, egoHeadingDeg)
  }
  applyConflictStyling()
}

function updateEgoMarker() {
  if (!map) return

  if (!props.egoPosition || typeof props.egoPosition.lat !== 'number' || typeof props.egoPosition.lon !== 'number') {
    if (egoMarker) {
      map.removeLayer(egoMarker)
      egoMarker = null
    }
    egoHeadingDeg = null
    lastHeadingRefLatLon = null
    return
  }

  const { lat, lon } = props.egoPosition
  const latlng = [lat, lon]

  // only recompute heading (and only rotate) once the vehicle has actually
  // moved a meaningful distance since the last computed heading - guards
  // against the arrow jittering/spinning on GPS noise while stationary
  if (lastHeadingRefLatLon) {
    const movedMeters = roughMetersBetween(lastHeadingRefLatLon.lat, lastHeadingRefLatLon.lon, lat, lon)
    if (movedMeters > 1.0) {
      egoHeadingDeg = bearingBetween(lastHeadingRefLatLon.lat, lastHeadingRefLatLon.lon, lat, lon)
      lastHeadingRefLatLon = { lat, lon }
    }
  } else {
    lastHeadingRefLatLon = { lat, lon } // first-ever fix - nothing to compute a bearing from yet
  }

  if (egoMarker) {
    egoMarker.setLatLng(latlng)
  } else {
    egoMarker = L.marker(latlng, { icon: buildEgoIcon(lat), zIndexOffset: 400 })
      .bindTooltip('You (GPS)', { permanent: false })
      .addTo(map)
  }

  if (egoHeadingDeg !== null) {
    setMarkerHeading(egoMarker, egoHeadingDeg)
  }
  applyConflictStyling()

  // keep panning to every new fix while following (settings.followEgo) -
  // not just the first one. Zoom level is left alone; this only moves the
  // view, same as panning by hand would, just automatic.
  if (props.settings.followEgo) {
    map.panTo(latlng)
  }
}

onMounted(() => {
  map = L.map(mapContainer.value).setView(DEFAULT_CENTER, 18)

  L.tileLayer(
    'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    // Esri has no imagery past ~19 at these intersections; stretch level-19
    // tiles beyond that instead of showing "Map data not yet available"
    { maxZoom: 21, maxNativeZoom: 19, attribution: 'Tiles &copy; Esri' }
  ).addTo(map)

  // any real drag means the person wants to look somewhere else - stop
  // auto-panning until they turn "Follow GPS" back on. Leaflet only fires
  // 'dragstart' for actual mouse/touch drags, not for our own panTo()/
  // setView() calls, so this never self-triggers.
  map.on('dragstart', () => { if (props.settings.followEgo) emit('stop-following') })
  map.on('zoomend', rescaleVehicles)

  // Leaflet caches the pixel size of its container at creation time and
  // doesn't notice it changing on its own - it only listens for the
  // window's own 'resize' event. Switching view mode resizes .map-pane via
  // CSS flex (the side panel appearing/disappearing), which the window
  // never fires a resize for, so without this the map keeps rendering at
  // its old (narrower) size and leaves the newly revealed area blank. A
  // ResizeObserver on the actual container catches that case too.
  resizeObserver = new ResizeObserver(() => map?.invalidateSize())
  resizeObserver.observe(mapContainer.value)

  updateAlertMarker()
  updateEgoMarker()
  updateSdsmMarkers()
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  resizeObserver = null
  if (map) {
    map.remove()
    map = null
  }
})

watch(() => [props.isWarning, props.lat, props.lon, props.warningText], updateAlertMarker)
watch(() => props.egoPosition, updateEgoMarker)
watch(() => props.sdsmFrame, updateSdsmMarkers)
watch(() => props.conflicts, updateConflictMarkers)
watch(() => props.settings.showWarningRange, updateWarningRanges)
</script>

<template>
  <div class="map-pane">
    <div ref="mapContainer" class="map"></div>
    <EgoCoordinatesBox v-if="settings.showGpsBox" :ego-position="egoPosition" />
    <SdsmInfoBox v-if="settings.showSdsmBox" :sdsm-frame="sdsmFrame" :category-color="SDSM_CATEGORY_COLOR" />
    <MapLegend v-if="settings.showLegend" :items="legendItems" />
  </div>
</template>

<style scoped>
/* moving markers (ego + SDSM objects) glide to each new position instead of
   jumping. Leaflet positions markers with a CSS transform, so transitioning
   it animates the move; turned off mid-zoom so markers don't drift then */
:global(.marker-smooth) {
  transition: transform 0.15s linear;
}
:global(.leaflet-zoom-anim .marker-smooth) {
  transition: none;
}

/* collision prediction: at-risk object red, your car outlined red */
:global(.conflict-vru .marker-body),
:global(.conflict-vru .marker-icon-arrow) {
  fill: #cc0000;
}
:global(.conflict-vru .marker-body) {
  stroke: #cc0000;
}
:global(.conflict-ego .marker-body),
:global(.conflict-veh .marker-body) {
  stroke: #cc0000;
  stroke-width: 3.5;
}
/* nearby collision between two other road users: orange instead of red */
:global(.conflict-vru-nearby .marker-body),
:global(.conflict-vru-nearby .marker-icon-arrow) {
  fill: #e07b00;
}
:global(.conflict-vru-nearby .marker-body) {
  stroke: #e07b00;
}
:global(.conflict-veh-nearby .marker-body) {
  stroke: #e07b00;
  stroke-width: 3.5;
}
/* the X at the predicted collision point */
:global(.conflict-x) {
  overflow: visible;
}

.map-pane {
  position: relative;
  width: 100%;
  height: 100%;
  overflow: hidden;
  border-radius: var(--radius-sm);
}
.map {
  position: absolute;
  inset: 0;
  z-index: 0;
}
</style>
