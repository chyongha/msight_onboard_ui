import { createApp } from 'vue'
import App from './App.vue'
// Atkinson Hyperlegible Next for the warning cards - bundled (not loaded from
// Google Fonts) so it works offline in the vehicle
import '@fontsource/atkinson-hyperlegible-next/400.css'
import '@fontsource/atkinson-hyperlegible-next/500.css'
import '@fontsource/atkinson-hyperlegible-next/600.css'
import '@fontsource/atkinson-hyperlegible-next/700.css'
import '@fontsource/atkinson-hyperlegible-next/800.css'
import './styles/tokens.css'

createApp(App).mount('#app')