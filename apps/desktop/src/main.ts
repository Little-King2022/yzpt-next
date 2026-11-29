import './app/zodConfig'
import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'
import './app/style.css'
import './ui/ui.css'
import './ui/element.css'
import './shell/loading.css'
import { applyAppearance, cachedAppearance } from './app/appearance'
void applyAppearance(cachedAppearance())
const route = window.location.hash
const root =
  route === '#developer'
    ? import('./developer/DeveloperWindow.vue')
    : route === '#monitor'
      ? import('./shell/MonitorWindow.vue')
      : import('./App.vue')
void root
  .then(({ default: component }) => {
    createApp(component).use(createPinia()).use(ElementPlus, { locale: zhCn }).mount('#app')
  })
  .catch((error: unknown) => {
    console.error(error)
    if (route !== '#developer' && route !== '#monitor') window.yzpt?.app.reportLaunch?.('unavailable')
  })
