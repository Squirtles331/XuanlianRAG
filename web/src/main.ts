import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { createWorkspaceRouter } from './router'
import './style.css'

createApp(App).use(createPinia()).use(createWorkspaceRouter()).mount('#app')
