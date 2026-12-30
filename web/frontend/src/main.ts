import { createApp } from 'vue'
import App from '@/App.vue'
import { createWorkspacePinia } from '@/stores'
import { createWorkspaceRouter } from '@/router'
import '@/assets/styles/index.css'

const pinia = createWorkspacePinia()
createApp(App).use(pinia).use(createWorkspaceRouter(undefined, pinia)).mount('#app')
