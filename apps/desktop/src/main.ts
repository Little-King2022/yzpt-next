import './app/zodConfig'
import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'
import 'dockview-vue/dist/styles/dockview.css'
import 'ol/ol.css'
import './app/style.css'
import './ui/ui.css'
import './ui/element.css'
import App from './App.vue'
import DeveloperWindow from './developer/DeveloperWindow.vue'
import { isDeveloperWindow } from './stores/developer'
import { applyAppearance, cachedAppearance } from './app/appearance'
void applyAppearance(cachedAppearance())
createApp(isDeveloperWindow() ? DeveloperWindow : App)
  .use(createPinia())
  .use(ElementPlus, { locale: zhCn })
  .mount('#app')
