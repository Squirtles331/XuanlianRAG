import { createApp } from 'vue'
import { createPinia } from 'pinia'
import {
  Alert, Avatar, Badge, Button, Checkbox, DatePicker, Descriptions, Divider, Drawer, Dropdown, Empty,
  Form, Input, InputNumber, Link, Modal, OverflowList, Pagination, Popconfirm, Popover, Progress, Radio, Result, Select,
  Space, Switch, Table, Tabs, Tag, Textarea, Tooltip, Tree,
} from '@arco-design/web-vue'
import {
  IconApps, IconBarChart, IconCommon, IconIdcard, IconMessage, IconMobile, IconBook, IconBookmark, IconBranch, IconCheckCircle, IconCheckCircleFill, IconMinusCircleFill, IconClose, IconCode, IconComputer,
  IconDashboard, IconDelete, IconDesktop, IconDown, IconDownload, IconEmail, IconExport, IconFile,
  IconFolder, IconFolderAdd, IconFullscreen, IconHome, IconList, IconLock, IconMenu,
  IconMenuFold, IconMenuUnfold, IconMoon, IconNotification, IconPhone, IconPlus, IconRefresh,
  IconRight, IconSafe, IconSchedule, IconSearch, IconSettings, IconStorage, IconSun, IconUpload,
  IconUser, IconUserGroup, IconHistory,
} from '@arco-design/web-vue/es/icon'
import '@arco-design/web-vue/dist/arco.css'
import './styles/global.css'
import App from './App.vue'
import PanelTable from './components/PanelTable.vue'
import { router } from './router'

const app = createApp(App).use(createPinia())
for (const plugin of [
  Alert, Avatar, Badge, Button, Checkbox, DatePicker, Descriptions, Divider, Drawer, Dropdown, Empty,
  Form, Input, InputNumber, Link, Modal, OverflowList, Pagination, Popconfirm, Popover, Progress, Radio, Result, Select,
  Space, Switch, Table, Tabs, Tag, Textarea, Tooltip, Tree,
  IconApps, IconBarChart, IconCommon, IconIdcard, IconMessage, IconMobile, IconBook, IconBookmark, IconBranch, IconCheckCircle, IconCheckCircleFill, IconMinusCircleFill, IconClose, IconCode, IconComputer,
  IconDashboard, IconDelete, IconDesktop, IconDown, IconDownload, IconEmail, IconExport, IconFile,
  IconFolder, IconFolderAdd, IconFullscreen, IconHome, IconList, IconLock, IconMenu,
  IconMenuFold, IconMenuUnfold, IconMoon, IconNotification, IconPhone, IconPlus, IconRefresh,
  IconRight, IconSafe, IconSchedule, IconSearch, IconSettings, IconStorage, IconSun, IconUpload,
  IconUser, IconUserGroup, IconHistory,
]) plugin.install(app)
app.component('PanelTable', PanelTable).use(router).mount('#admin')
