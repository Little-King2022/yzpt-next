// SPDX-License-Identifier: AGPL-3.0-only
import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ElementPlus from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import 'element-plus/dist/index.css'
import 'element-plus/theme-chalk/dark/css-vars.css'
import 'dockview-vue/dist/styles/dockview.css'
import 'ol/ol.css'
import './app/style.css'
import App from './App.vue'
createApp(App).use(createPinia()).use(ElementPlus, { locale: zhCn }).mount('#app')
